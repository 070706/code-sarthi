"""Task 8: FastAPI GitHub webhook, HMAC verification, PR comment poster, and HTML dashboard."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
import yaml
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from loguru import logger

from src.filtering.noise_filter import NoiseFilter
from src.orchestration.workflow import CodeSarthiWorkflow
from src.review.reviewer import CodeSarthiReviewer
from src.review.schemas import ReviewFinding, ReviewReport, Severity


def load_app_config(path: str | Path = "config.yaml") -> dict[str, Any]:
    cfg_path = Path(path)
    if not cfg_path.exists():
        return {}
    with cfg_path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def verify_github_signature(payload: bytes, signature_header: str | None, secret: str) -> bool:
    """Validate X-Hub-Signature-256 HMAC SHA-256 digest using constant-time comparison."""
    if not secret:
        return True
    if not signature_header or not signature_header.startswith("sha256="):
        return False
    expected = "sha256=" + hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature_header.strip())


def is_ignored_path(file_path: str, ignored_folders: set[str]) -> bool:
    """Return True if any path component matches a configured ignored folder."""
    parts = set(Path(file_path).parts)
    return bool(parts & ignored_folders)


def append_review_report(report: ReviewReport, db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with db_path.open("a", encoding="utf-8") as fh:
        fh.write(report.model_dump_json() + "\n")


def load_recent_reports(db_path: Path, limit: int = 25) -> list[ReviewReport]:
    if not db_path.exists():
        return []
    reports: list[ReviewReport] = []
    for line in db_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            reports.append(ReviewReport.model_validate_json(line))
    return list(reversed(reports[-limit:]))


async def post_github_inline_comments(
    repo_full_name: str,
    pr_number: int,
    commit_sha: str,
    findings: list[ReviewFinding],
    token: str,
    api_base_url: str = "https://api.github.com",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Post filtered review findings inline on a GitHub Pull Request."""
    comments = [
        {
            "path": f.file,
            "line": f.line,
            "side": "RIGHT",
            "body": (
                f"**{f.issue}** ({f.severity.value.upper()} · confidence {f.confidence:.2f})\n\n"
                f"{f.reason}\n\n"
                f"Evidence:\n```python\n{f.evidence}\n```"
                + (f"\nVerified patch:\n```diff\n{f.suggested_patch}\n```" if f.patch_verified and f.suggested_patch else "")
            ),
        }
        for f in findings
    ]
    payload = {
        "commit_id": commit_sha,
        "event": "COMMENT",
        "body": f"CodeSarthi Automated Review found {len(findings)} verified issue(s).",
        "comments": comments,
    }

    if dry_run or not token:
        logger.info("Dry-run PR review payload for {}#{} ({} comments)", repo_full_name, pr_number, len(comments))
        return {"mode": "dry_run", "comments_count": len(comments), "payload": payload}

    url = f"{api_base_url.rstrip('/')}/repos/{repo_full_name}/pulls/{pr_number}/reviews"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    async with httpx.AsyncClient(timeout=30.0) as client:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        return response.json()


def create_app(config_path: str | Path = "config.yaml") -> FastAPI:
    """Factory creating the FastAPI webhook receiver and review dashboard."""
    cfg = load_app_config(config_path)
    proj_cfg = cfg.get("project", {})
    llm_cfg = cfg.get("llm", {})
    filter_cfg = cfg.get("filtering", {})
    gh_cfg = cfg.get("github", {})

    ignored_folders = set(proj_cfg.get("ignored_folders", [".git", "__pycache__", "node_modules", ".venv"]))
    min_severity = Severity(filter_cfg.get("min_severity", "low"))
    db_path = Path(gh_cfg.get("db_path", ".codesarthi/reviews.jsonl"))

    reviewer = CodeSarthiReviewer(
        base_model=os.getenv("HF_BASE_MODEL") or llm_cfg.get("base_model", "Qwen/Qwen2.5-Coder-7B-Instruct"),
        adapter_path=os.getenv("CODESARTHI_ADAPTER_PATH") or llm_cfg.get("adapter_path") or None,
        vllm_base_url=os.getenv("VLLM_BASE_URL") or llm_cfg.get("vllm_base_url") or "",
        hf_token=os.getenv(llm_cfg.get("hf_token_env", "HF_TOKEN")) or None,
        backend=os.getenv("MODEL_PROVIDER") or llm_cfg.get("backend", "ast_only"),
        dry_run=bool(llm_cfg.get("dry_run", True)),
    )
    noise_filter = NoiseFilter(
        min_confidence=float(filter_cfg.get("min_confidence", 0.65)),
        min_severity=min_severity,
        issue_similarity_threshold=float(filter_cfg.get("issue_similarity_threshold", 0.72)),
        require_evidence_match=bool(filter_cfg.get("require_evidence_match", True)),
        max_comments_per_pr=int(filter_cfg.get("max_comments_per_pr", 15)),
    )
    workflow = CodeSarthiWorkflow(
        reviewer=reviewer,
        noise_filter=noise_filter,
        enable_sandbox=bool(cfg.get("sandbox", {}).get("enabled", False)),
        dry_run=bool(llm_cfg.get("dry_run", True)),
    )

    app = FastAPI(title="CodeSarthi PR Review Webhook", version="1.0.0")
    app.state.workflow = workflow
    app.state.db_path = db_path
    app.state.ignored_folders = ignored_folders
    app.state.gh_cfg = gh_cfg

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": "codesarthi"}

    @app.get("/api/reviews")
    async def list_reviews() -> list[dict[str, Any]]:
        reports = load_recent_reports(db_path, limit=50)
        return [r.model_dump(mode="json") for r in reports]

    @app.post("/webhook/github")
    async def github_webhook(
        request: Request,
        x_github_event: str = Header(default=""),
        x_hub_signature_256: str | None = Header(default=None),
    ) -> JSONResponse:
        raw_body = await request.body()
        secret = os.getenv(gh_cfg.get("webhook_secret_env", "GITHUB_WEBHOOK_SECRET"), "")
        if not verify_github_signature(raw_body, x_hub_signature_256, secret):
            raise HTTPException(status_code=401, detail="Invalid X-Hub-Signature-256 HMAC digest.")

        if x_github_event != "pull_request":
            return JSONResponse({"status": "ignored", "event": x_github_event})

        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid JSON payload: {exc}") from exc

        action = payload.get("action", "")
        if action not in {"opened", "synchronize"}:
            return JSONResponse({"status": "ignored", "action": action})

        pr = payload.get("pull_request", {})
        repo = payload.get("repository", {})
        repo_full_name = str(repo.get("full_name", "unknown/repo"))
        pr_number = int(pr.get("number", 0))
        pr_title = str(pr.get("title", ""))
        commit_sha = str(pr.get("head", {}).get("sha", "HEAD"))
        diff_text = str(payload.get("diff") or "")

        token = os.getenv(gh_cfg.get("token_env", "GITHUB_TOKEN"), "")
        diff_url = pr.get("diff_url")
        if not diff_text and diff_url and token:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.get(
                    diff_url,
                    headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github.v3.diff"},
                )
                resp.raise_for_status()
                diff_text = resp.text

        state = workflow.run(
            diff=diff_text,
            repo_root=proj_cfg.get("repo_path", "."),
            strategy=cfg.get("retrieval", {}).get("default_strategy", "graph"),
            max_tokens=int(cfg.get("retrieval", {}).get("max_tokens", 4096)),
        )
        filtered = [
            f for f in state.get("final_findings", []) if not is_ignored_path(f.file, ignored_folders)
        ]

        post_result = await post_github_inline_comments(
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            commit_sha=commit_sha,
            findings=filtered,
            token=token,
            api_base_url=gh_cfg.get("api_base_url", "https://api.github.com"),
            dry_run=bool(gh_cfg.get("dry_run_posting", True)),
        )

        report = ReviewReport(
            review_id=str(uuid.uuid4())[:8],
            repo_full_name=repo_full_name,
            pr_number=pr_number,
            pr_title=pr_title,
            commit_sha=commit_sha,
            strategy=cfg.get("retrieval", {}).get("default_strategy", "graph"),
            findings=filtered,
            dropped_findings_count=int(state.get("dropped_findings_count", 0)),
            drop_reasons=dict(state.get("drop_reasons", {})),
            patch_results=list(state.get("patch_results", [])),
            latency_seconds=float(state.get("latency_seconds", 0.0)),
            total_tokens=int(state.get("total_tokens", 0)),
            created_at=datetime.now(timezone.utc).isoformat(),
        )
        append_review_report(report, db_path)

        return JSONResponse(
            {
                "status": "reviewed",
                "review_id": report.review_id,
                "findings_count": len(filtered),
                "dropped_count": report.dropped_findings_count,
                "post_result": post_result,
            }
        )

    @app.get("/", response_class=HTMLResponse)
    async def dashboard() -> str:
        reports = load_recent_reports(db_path, limit=25)
        total_findings = sum(len(r.findings) for r in reports)
        total_dropped = sum(r.dropped_findings_count for r in reports)
        rows_html = ""
        for r in reports:
            findings_list = "".join(
                f"<li><strong>{f.file}:{f.line}</strong> [{f.severity.value}] {f.issue} "
                f"(conf {f.confidence:.2f})</li>"
                for f in r.findings
            ) or "<li>No verified defects reported.</li>"
            rows_html += (
                f"<tr>"
                f"<td>{r.repo_full_name}#{r.pr_number}</td>"
                f"<td>{r.pr_title or 'Untitled PR'}</td>"
                f"<td><code>{r.commit_sha[:7]}</code></td>"
                f"<td>{len(r.findings)} kept / {r.dropped_findings_count} dropped</td>"
                f"<td>{r.latency_seconds:.2f}s</td>"
                f"<td><ul>{findings_list}</ul></td>"
                f"</tr>"
            )

        if not rows_html:
            rows_html = (
                "<tr><td colspan='6'>No webhook reviews recorded yet. "
                "Send a pull_request event to <code>POST /webhook/github</code>.</td></tr>"
            )

        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>CodeSarthi Review Dashboard</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 2rem auto; max-width: 1120px; padding: 0 1rem; color: #0f172a; background: #f8fafc; }}
    h1 {{ margin-bottom: 0.25rem; }}
    .meta {{ color: #64748b; margin-bottom: 1.5rem; font-size: 0.92rem; }}
    .stats {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 1rem; margin-bottom: 1.5rem; }}
    .card {{ background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 1rem 1.25rem; }}
    .card .val {{ font-size: 1.65rem; font-weight: 700; margin-top: 0.25rem; }}
    table {{ width: 100%; border-collapse: collapse; background: #fff; border: 1px solid #e2e8f0; border-radius: 8px; overflow: hidden; }}
    th, td {{ text-align: left; padding: 0.75rem 1rem; border-bottom: 1px solid #e2e8f0; vertical-align: top; font-size: 0.9rem; }}
    th {{ background: #f1f5f9; font-weight: 600; }}
    ul {{ margin: 0; padding-left: 1.1rem; }}
    code {{ font-family: ui-monospace, Menlo, monospace; font-size: 0.85em; }}
  </style>
</head>
<body>
  <h1>CodeSarthi Review Dashboard</h1>
  <p class="meta">Webhook endpoint: <code>POST /webhook/github</code> · Ignored folders filtered · HMAC-SHA256 verified</p>
  <div class="stats">
    <div class="card"><div>Reviewed PRs</div><div class="val">{len(reports)}</div></div>
    <div class="card"><div>Verified Findings Posted</div><div class="val">{total_findings}</div></div>
    <div class="card"><div>Noisy Findings Suppressed</div><div class="val">{total_dropped}</div></div>
  </div>
  <table>
    <thead>
      <tr><th>Pull Request</th><th>Title</th><th>Commit</th><th>Signal / Noise</th><th>Latency</th><th>Findings</th></tr>
    </thead>
    <tbody>{rows_html}</tbody>
  </table>
</body>
</html>"""

    return app


app = create_app()
