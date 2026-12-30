"""Task 4: Clean CodeReviewer & CommitPackFT records into structured QLoRA training JSONL.

Removes vague comments ('LGTM', 'nit', 'fix this'), rude or toxic phrasing, overly short
remarks, and near-duplicate samples before formatting examples into CodeSarthi's strict
7-field JSON review output schema.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from loguru import logger

VAGUE_PATTERNS = [
    r"^\s*(lgtm|looks good|nice|thanks|thank you|approved|ship it|nit|ditto|\+1)\W*$",
    r"^\s*(fix this|change this|update this|typo|oops|done)\W*$",
    r"^\s*(why\??|what\??|huh\??|can you check\??)\s*$",
]

RUDE_TERMS = {
    "stupid",
    "idiot",
    "terrible",
    "horrible",
    "trash",
    "garbage",
    "lazy",
    "dumb",
    "wtf",
    "awful",
    "clueless",
    "pathetic",
}

_VAGUE_COMPILED = [re.compile(p, re.IGNORECASE) for p in VAGUE_PATTERNS]
_WORD_RE = re.compile(r"[a-z0-9_]+")


@dataclass
class CleaningStats:
    """Counters summarizing dataset filtering decisions."""

    total_seen: int = 0
    kept: int = 0
    dropped_empty_or_short: int = 0
    dropped_vague: int = 0
    dropped_rude: int = 0
    dropped_duplicate: int = 0
    dropped_missing_code: int = 0
    reasons: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, int]:
        return {
            "total_seen": self.total_seen,
            "kept": self.kept,
            "dropped_empty_or_short": self.dropped_empty_or_short,
            "dropped_vague": self.dropped_vague,
            "dropped_rude": self.dropped_rude,
            "dropped_duplicate": self.dropped_duplicate,
            "dropped_missing_code": self.dropped_missing_code,
        }


def _normalize_text(text: str) -> str:
    return " ".join(_WORD_RE.findall(text.lower()))


def _is_vague(comment: str) -> bool:
    stripped = comment.strip()
    if any(pattern.match(stripped) for pattern in _VAGUE_COMPILED):
        return True
    tokens = _WORD_RE.findall(stripped.lower())
    if len(tokens) < 5:
        return True
    return False


def _is_rude(comment: str) -> bool:
    tokens = set(_WORD_RE.findall(comment.lower()))
    return bool(tokens & RUDE_TERMS)


def _infer_severity(comment: str) -> str:
    lower = comment.lower()
    if any(k in lower for k in ("security", "sql injection", "xss", "crash", "memory leak", "race condition", "overflow", "secret", "token")):
        return "high"
    if any(k in lower for k in ("bug", "error", "exception", "none", "null", "missing", "wrong", "mismatch", "timeout", "deadlock")):
        return "medium"
    return "low"


def _extract_evidence(patch: str, explicit_evidence: str | None = None) -> str:
    if explicit_evidence and explicit_evidence.strip() and explicit_evidence.strip() in patch:
        return explicit_evidence.strip()
    for line in patch.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            candidate = line[1:].strip()
            if len(candidate) >= 6:
                return candidate[:140]
    for line in patch.splitlines():
        candidate = line.strip()
        if len(candidate) >= 6:
            return candidate[:140]
    return ""


def clean_review_records(
    records: Iterable[dict],
    min_comment_chars: int = 24,
    max_patch_chars: int = 12000,
) -> tuple[list[dict], CleaningStats]:
    """Filter raw CodeReviewer/CommitPackFT dictionaries into clean JSONL training samples."""
    stats = CleaningStats()
    seen_hashes: set[str] = set()
    cleaned: list[dict] = []

    for rec in records:
        stats.total_seen += 1
        patch = str(rec.get("patch") or rec.get("diff") or rec.get("old_contents") or "").strip()
        comment = str(rec.get("msg") or rec.get("comment") or rec.get("subject") or "").strip()
        file_path = str(rec.get("oldf") or rec.get("file") or rec.get("new_file") or "unknown.py").strip()
        line_no = int(rec.get("line") or 1)

        if not patch or len(patch) > max_patch_chars:
            stats.dropped_missing_code += 1
            continue

        if len(comment) < min_comment_chars:
            stats.dropped_empty_or_short += 1
            continue

        if _is_vague(comment):
            stats.dropped_vague += 1
            continue

        if _is_rude(comment):
            stats.dropped_rude += 1
            continue

        dedup_key = hashlib.sha256(f"{_normalize_text(comment)}::{_normalize_text(patch[:400])}".encode("utf-8")).hexdigest()
        if dedup_key in seen_hashes:
            stats.dropped_duplicate += 1
            continue
        seen_hashes.add(dedup_key)

        evidence = _extract_evidence(patch, rec.get("evidence"))
        if not evidence:
            stats.dropped_missing_code += 1
            continue

        first_sentence = comment.split(".")[0].strip()
        issue = first_sentence[:110] if len(first_sentence) >= 8 else comment[:110]
        severity = str(rec.get("severity") or _infer_severity(comment))
        if severity not in {"low", "medium", "high"}:
            severity = "medium"

        target_obj = {
            "file": file_path,
            "line": max(1, line_no),
            "issue": issue,
            "reason": comment,
            "severity": severity,
            "confidence": float(rec.get("confidence", 0.85)),
            "evidence": evidence,
        }

        cleaned.append(
            {
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "You are CodeSarthi, a repository-aware code reviewer. "
                            "Respond ONLY with a strict JSON array of findings matching "
                            '{"file": str, "line": int, "issue": str, "reason": str, '
                            '"severity": "low|medium|high", "confidence": float, "evidence": str}.'
                        ),
                    },
                    {
                        "role": "user",
                        "content": f"File: {file_path}\nDiff:\n{patch}",
                    },
                    {
                        "role": "assistant",
                        "content": json.dumps([target_obj], ensure_ascii=False),
                    },
                ],
                "metadata": {
                    "source": str(rec.get("source", "codereviewer")),
                    "severity": severity,
                    "file": file_path,
                },
            }
        )
        stats.kept += 1

    logger.info("Data cleaning complete: {}", stats.as_dict())
    return cleaned, stats


def load_jsonl(path: str | Path) -> list[dict]:
    """Read newline-delimited JSON records from disk."""
    p = Path(path)
    items: list[dict] = []
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                items.append(json.loads(stripped))
    return items


def save_jsonl(records: Iterable[dict], path: str | Path) -> Path:
    """Write iterable of dictionaries to JSONL file."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w", encoding="utf-8") as fh:
        for item in records:
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
    return p


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Clean CodeReviewer / CommitPackFT JSONL datasets.")
    parser.add_argument("--input", required=True, help="Path to raw JSONL file")
    parser.add_argument("--output", default="data/cleaned_reviews.jsonl", help="Output cleaned JSONL path")
    args = parser.parse_args()

    raw = load_jsonl(args.input)
    cleaned_records, report = clean_review_records(raw)
    out_path = save_jsonl(cleaned_records, args.output)
    print(f"Saved {len(cleaned_records)} clean samples to {out_path} ({report.as_dict()})")
