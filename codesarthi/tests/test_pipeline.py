"""Unit and smoke tests covering parser, graph store, context builder, noise filter, and webhook."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.webhook import create_app, verify_github_signature
from src.filtering.noise_filter import NoiseFilter
from src.indexer.graph_store import CallGraphStore
from src.indexer.parser import PythonASTParser
from src.indexer.vector_store import FAISSVectorStore
from src.orchestration.workflow import CodeSarthiWorkflow
from src.retrieval.context_builder import build_context
from src.review.schemas import ReviewFinding, Severity


def test_parser_and_incremental_refresh(tmp_path: Path) -> None:
    app_file = tmp_path / "service.py"
    helper_file = tmp_path / "helper.py"

    helper_file.write_text(
        "def normalize_name(value: str) -> str:\n    return value.strip().lower()\n",
        encoding="utf-8",
    )
    app_file.write_text(
        "from helper import normalize_name\n\n"
        "def create_user(name: str) -> str:\n"
        "    return normalize_name(name)\n",
        encoding="utf-8",
    )

    parser = PythonASTParser()
    graph_store = CallGraphStore(tmp_path, parser=parser)
    total_chunks = graph_store.build_full_index(commit_hash="commit_1")
    assert total_chunks >= 2

    # Unchanged refresh should skip both files
    skip_report = graph_store.refresh_changed_files(["service.py", "helper.py"], commit_hash="commit_1")
    assert skip_report["updated"] == []
    assert set(skip_report["skipped"]) == {"service.py", "helper.py"}

    # Modifying helper.py should re-index only helper.py
    helper_file.write_text(
        "def normalize_name(value: str) -> str:\n    return value.strip().title()\n",
        encoding="utf-8",
    )
    update_report = graph_store.refresh_changed_files(["service.py", "helper.py"], commit_hash="commit_2")
    assert update_report["updated"] == ["helper.py"]

    service_chunks = graph_store.find_chunks_in_file("service.py")
    assert service_chunks
    neighbors = graph_store.get_neighbors([service_chunks[0].chunk_id], depth=1, direction="callees")
    assert any(chunk.symbol_name == "normalize_name" for chunk, _, _ in neighbors)


def test_context_builder_strategies(tmp_path: Path) -> None:
    db_file = tmp_path / "db.py"
    api_file = tmp_path / "api.py"
    db_file.write_text("def fetch_user(uid):\n    return {'id': uid}\n", encoding="utf-8")
    api_file.write_text("def get_profile(uid):\n    return fetch_user(uid)\n", encoding="utf-8")

    graph_store = CallGraphStore(tmp_path)
    graph_store.build_full_index(commit_hash="abc123")
    faiss_dir = tmp_path / "faiss_indexes"
    vector_store = FAISSVectorStore(index_dir=faiss_dir, repository_id="repo_demo", use_hash_fallback=True)
    sync_stats = vector_store.sync_chunks(graph_store.chunks.values())
    assert sync_stats["added"] >= 2

    # Reload from disk in a fresh instance to verify persistence across restarts
    reloaded = FAISSVectorStore(index_dir=faiss_dir, repository_id="repo_demo", use_hash_fallback=True)
    hits_with_meta = reloaded.search_with_metadata("fetch user profile", top_k=2)
    assert hits_with_meta
    _chunk, _score, meta = hits_with_meta[0]
    assert meta["repository_id"] == "repo_demo"
    assert meta["file_path"] in {"db.py", "api.py"}
    assert meta["start_line"] >= 1
    assert meta["end_line"] >= meta["start_line"]
    assert isinstance(meta["embedding_id"], int)

    # Incremental sync reuses unchanged chunks without re-embedding
    resync = reloaded.sync_chunks(graph_store.chunks.values())
    assert resync["reused"] >= 2
    assert resync["added"] == 0
    assert resync["updated"] == 0

    diff = (
        "diff --git a/db.py b/db.py\n"
        "--- a/db.py\n"
        "+++ b/db.py\n"
        "@@ -1,2 +1,2 @@\n"
        "-def fetch_user(uid):\n"
        "+def fetch_user(uid, strict=True):\n"
        "     return {'id': uid}\n"
    )

    diff_ctx = build_context(diff, strategy="diff", max_tokens=2048)
    sim_ctx = build_context(diff, strategy="similarity", max_tokens=2048, vector_store=reloaded)
    graph_ctx = build_context(diff, strategy="graph", max_tokens=2048, graph_store=graph_store, vector_store=reloaded)
    combined_ctx = build_context(diff, strategy="combined", max_tokens=2048, graph_store=graph_store, vector_store=reloaded)

    assert diff_ctx.chunks == []
    assert sim_ctx.used_tokens <= 2048
    assert graph_ctx.used_tokens <= 2048
    assert combined_ctx.used_tokens <= 2048
    assert any(c.symbol_name == "get_profile" for c in graph_ctx.chunks)
    assert any(c.symbol_name == "get_profile" for c in combined_ctx.chunks)


def test_noise_filter_evidence_confidence_and_dedup() -> None:
    source = {"app.py": "def query(uid):\n    cursor.execute(f'SELECT * FROM t WHERE id={uid}')\n"}
    findings = [
        ReviewFinding(
            file="app.py",
            line=2,
            issue="SQL injection via formatted query",
            reason="Untrusted input interpolated into SQL command.",
            severity=Severity.HIGH,
            confidence=0.92,
            evidence="cursor.execute(f'SELECT * FROM t WHERE id={uid}')",
        ),
        ReviewFinding(
            file="app.py",
            line=2,
            issue="SQL injection via formatted SQL query",
            reason="Duplicate phrasing of the same vulnerability.",
            severity=Severity.MEDIUM,
            confidence=0.80,
            evidence="cursor.execute(f'SELECT * FROM t WHERE id={uid}')",
        ),
        ReviewFinding(
            file="app.py",
            line=2,
            issue="Hallucinated missing lock",
            reason="Evidence string does not appear in source code.",
            severity=Severity.HIGH,
            confidence=0.95,
            evidence="lock.acquire()",
        ),
        ReviewFinding(
            file="app.py",
            line=2,
            issue="Low confidence speculative remark",
            reason="Below threshold should be dropped.",
            severity=Severity.LOW,
            confidence=0.35,
            evidence="def query(uid):",
        ),
    ]

    nf = NoiseFilter(min_confidence=0.65, require_evidence_match=True)
    report = nf.filter_findings(findings, source_files=source)
    assert len(report.kept) == 1
    assert report.drop_reasons["duplicate_finding"] == 1
    assert report.drop_reasons["missing_code_evidence"] == 1
    assert report.drop_reasons["below_confidence_threshold"] == 1


def test_workflow_dry_run_end_to_end(tmp_path: Path) -> None:
    target = tmp_path / "repo.py"
    target.write_text("def load(items=[]):\n    return items\n", encoding="utf-8")

    diff = (
        "diff --git a/repo.py b/repo.py\n"
        "--- a/repo.py\n"
        "+++ b/repo.py\n"
        "@@ -1,2 +1,2 @@\n"
        "+def load(items=[]):\n"
        "     return items\n"
    )
    wf = CodeSarthiWorkflow(enable_sandbox=False, dry_run=True)
    state = wf.run(diff=diff, repo_root=tmp_path, strategy="diff", source_files={"repo.py": target.read_text()})
    assert state["stage_trace"] == ["retrieve", "review", "patch", "test", "filter"]
    assert len(state["final_findings"]) == 1
    assert state["final_findings"][0].defect_type == "mutable_default"


def test_webhook_hmac_and_dashboard(monkeypatch) -> None:
    secret = "test_secret_123"
    monkeypatch.setenv("GITHUB_WEBHOOK_SECRET", secret)

    body = json.dumps(
        {
            "action": "opened",
            "repository": {"full_name": "acme/codesarthi-demo"},
            "pull_request": {"number": 42, "title": "Add query helper", "head": {"sha": "deadbeef123456"}},
            "diff": "diff --git a/db.py b/db.py\n--- a/db.py\n+++ b/db.py\n@@ -1,1 +1,1 @@\n+cursor.execute(f\"SELECT * FROM users WHERE id={uid}\")\n",
        }
    ).encode("utf-8")

    sig = "sha256=" + hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    assert verify_github_signature(body, sig, secret) is True
    assert verify_github_signature(body, "sha256=invalid", secret) is False

    app = create_app()
    client = TestClient(app)

    bad_resp = client.post(
        "/webhook/github",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": "sha256=wrong"},
    )
    assert bad_resp.status_code == 401

    ok_resp = client.post(
        "/webhook/github",
        content=body,
        headers={"X-GitHub-Event": "pull_request", "X-Hub-Signature-256": sig},
    )
    assert ok_resp.status_code == 200
    assert ok_resp.json()["findings_count"] >= 1

    html_resp = client.get("/")
    assert html_resp.status_code == 200
    assert "CodeSarthi Review Dashboard" in html_resp.text
