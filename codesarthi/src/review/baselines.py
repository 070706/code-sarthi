"""Task 2: Static analyzer baselines (Ruff & Bandit) and untuned base LLM runner."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Iterable

from loguru import logger

from src.review.reviewer import CodeSarthiReviewer
from src.review.schemas import ReviewFinding, Severity


def _read_line(file_path: Path, line_no: int) -> str:
    try:
        lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
        if 1 <= line_no <= len(lines):
            return lines[line_no - 1].strip()
    except OSError:
        pass
    return ""


def _map_bandit_severity(raw: str) -> Severity:
    upper = raw.upper()
    if upper == "HIGH":
        return Severity.HIGH
    if upper == "MEDIUM":
        return Severity.MEDIUM
    return Severity.LOW


def run_ruff(target_paths: Iterable[str | Path], repo_root: str | Path = ".") -> list[ReviewFinding]:
    """Execute ``ruff check --output-format json`` and convert findings to ReviewFinding."""
    root = Path(repo_root).resolve()
    paths = [str(Path(p)) for p in target_paths if str(p).endswith(".py")]
    if not paths:
        return []

    try:
        proc = subprocess.run(
            ["ruff", "check", "--output-format", "json", *paths],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (FileNotFoundError, subprocess.SubprocessError) as exc:
        logger.warning("Ruff baseline unavailable ({}); returning empty list.", exc)
        return []

    raw_output = proc.stdout.strip()
    if not raw_output:
        return []

    try:
        issues = json.loads(raw_output)
    except json.JSONDecodeError:
        return []

    findings: list[ReviewFinding] = []
    for item in issues:
        filename = Path(item.get("filename", "unknown.py"))
        try:
            rel_file = filename.resolve().relative_to(root).as_posix()
        except ValueError:
            rel_file = filename.as_posix()

        line = int(item.get("location", {}).get("row", 1))
        code = str(item.get("code", "RUFF"))
        msg = str(item.get("message", "Static analysis issue"))
        evidence = _read_line(root / rel_file, line) or msg[:80]
        severity = Severity.HIGH if code.startswith(("F82", "S")) else Severity.LOW

        findings.append(
            ReviewFinding(
                file=rel_file,
                line=max(1, line),
                issue=f"[{code}] {msg[:90]}",
                reason=f"Reported by Ruff static analyzer ({code}): {msg}",
                severity=severity,
                confidence=0.72,
                evidence=evidence,
                source="static_ruff",
                defect_type=f"ruff:{code}",
            )
        )
    return findings


def run_bandit(target_paths: Iterable[str | Path], repo_root: str | Path = ".") -> list[ReviewFinding]:
    """Execute ``bandit -f json`` security scan and map alerts to ReviewFinding."""
    root = Path(repo_root).resolve()
    paths = [str(Path(p)) for p in target_paths if str(p).endswith(".py")]
    if not paths:
        return []

    try:
        proc = subprocess.run(
            ["bandit", "-f", "json", "-q", *paths],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=60,
        )
    except (FileNotFoundError, subprocess.SubprocessError) as exc:
        logger.warning("Bandit baseline unavailable ({}); returning empty list.", exc)
        return []

    raw_output = proc.stdout.strip()
    if not raw_output:
        return []

    try:
        payload = json.loads(raw_output)
    except json.JSONDecodeError:
        return []

    findings: list[ReviewFinding] = []
    for item in payload.get("results", []):
        filename = Path(item.get("filename", "unknown.py"))
        try:
            rel_file = filename.resolve().relative_to(root).as_posix()
        except ValueError:
            rel_file = filename.as_posix()

        line = int(item.get("line_number", 1))
        test_id = str(item.get("test_id", "B000"))
        issue_text = str(item.get("issue_text", "Security issue detected"))
        code_snippet = str(item.get("code", "")).strip().splitlines()
        evidence = code_snippet[0].strip() if code_snippet else (_read_line(root / rel_file, line) or issue_text[:80])

        conf_map = {"HIGH": 0.9, "MEDIUM": 0.75, "LOW": 0.55}
        confidence = conf_map.get(str(item.get("issue_confidence", "MEDIUM")).upper(), 0.7)

        findings.append(
            ReviewFinding(
                file=rel_file,
                line=max(1, line),
                issue=f"[{test_id}] {issue_text[:90]}",
                reason=f"Reported by Bandit security scanner ({test_id}): {issue_text}",
                severity=_map_bandit_severity(str(item.get("issue_severity", "MEDIUM"))),
                confidence=confidence,
                evidence=evidence,
                source="static_bandit",
                defect_type=f"security:{test_id}",
            )
        )
    return findings


def run_static_baselines(target_paths: Iterable[str | Path], repo_root: str | Path = ".") -> list[ReviewFinding]:
    """Run both Ruff and Bandit baselines and return combined findings."""
    paths = list(target_paths)
    return run_ruff(paths, repo_root=repo_root) + run_bandit(paths, repo_root=repo_root)


def run_untuned_base_llm(
    prompt: str,
    diff: str,
    base_model: str = "Qwen/Qwen2.5-Coder-7B-Instruct",
    dry_run: bool = True,
) -> list[ReviewFinding]:
    """Run the untuned base Qwen2.5-Coder checkpoint as a zero-shot comparison baseline."""
    reviewer = CodeSarthiReviewer(
        base_model=base_model,
        adapter_path=None,
        backend="auto",
        dry_run=dry_run,
    )
    findings = reviewer.review(prompt=prompt, diff=diff)
    for finding in findings:
        finding.source = "base_llm"
    return findings
