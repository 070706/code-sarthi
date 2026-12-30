"""Task 6: Deduplication, exact code-evidence verification, and confidence threshold gating."""

from __future__ import annotations

from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from typing import Iterable

from loguru import logger

from src.review.schemas import ReviewFinding, Severity


@dataclass
class FilterReport:
    """Detailed audit of kept vs dropped review findings."""

    kept: list[ReviewFinding] = field(default_factory=list)
    dropped: list[tuple[ReviewFinding, str]] = field(default_factory=list)

    @property
    def drop_reasons(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for _, reason in self.dropped:
            counts[reason] = counts.get(reason, 0) + 1
        return counts


def _issue_similarity(a: str, b: str) -> float:
    return SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()


def _normalize_whitespace(text: str) -> str:
    return " ".join(text.split())


class NoiseFilter:
    """Eliminates low-value, duplicate, and hallucinated review findings."""

    def __init__(
        self,
        min_confidence: float = 0.65,
        min_severity: str | Severity = Severity.LOW,
        issue_similarity_threshold: float = 0.72,
        require_evidence_match: bool = True,
        line_proximity_window: int = 3,
        max_comments_per_pr: int = 15,
    ) -> None:
        self.min_confidence = min_confidence
        self.min_severity = min_severity if isinstance(min_severity, Severity) else Severity(min_severity)
        self.issue_similarity_threshold = issue_similarity_threshold
        self.require_evidence_match = require_evidence_match
        self.line_proximity_window = line_proximity_window
        self.max_comments_per_pr = max_comments_per_pr

    def filter_findings(
        self,
        findings: Iterable[ReviewFinding],
        source_files: dict[str, str] | None = None,
        repo_root: str | Path | None = None,
        diff_text: str = "",
    ) -> FilterReport:
        """Apply confidence gating, evidence verification, severity floor, and deduplication."""
        report = FilterReport()
        file_cache: dict[str, str] = dict(source_files or {})
        root = Path(repo_root).resolve() if repo_root else None

        # Sort highest quality first so deduplication preserves the strongest finding
        ordered = sorted(
            findings,
            key=lambda f: (1 if f.patch_verified else 0, f.severity.rank(), f.confidence),
            reverse=True,
        )

        for finding in ordered:
            # 1. Confidence threshold gate
            if finding.confidence < self.min_confidence:
                report.dropped.append((finding, "below_confidence_threshold"))
                continue

            # 2. Severity floor gate
            if finding.severity.rank() < self.min_severity.rank():
                report.dropped.append((finding, "below_min_severity"))
                continue

            # 3. Exact code-evidence verification (against target file or PR diff)
            if self.require_evidence_match:
                if finding.file not in file_cache and root is not None:
                    candidate = root / finding.file
                    if candidate.exists():
                        file_cache[finding.file] = candidate.read_text(encoding="utf-8", errors="replace")

                target_code = file_cache.get(finding.file, "")
                if not self._evidence_exists(finding.evidence, target_code, diff_text):
                    report.dropped.append((finding, "missing_code_evidence"))
                    continue

            # 4. Deduplication by (file, nearby line, issue similarity)
            duplicate_match = self._find_duplicate(finding, report.kept)
            if duplicate_match is not None:
                report.dropped.append((finding, "duplicate_finding"))
                continue

            # 5. Per-PR cap
            if len(report.kept) >= self.max_comments_per_pr:
                report.dropped.append((finding, "max_comments_cap"))
                continue

            report.kept.append(finding)

        logger.info(
            "NoiseFilter kept {}/{} findings (drops={})",
            len(report.kept),
            len(report.kept) + len(report.dropped),
            report.drop_reasons,
        )
        return report

    @staticmethod
    def _evidence_exists(evidence: str, target_code: str, diff_text: str) -> bool:
        needle = evidence.strip()
        if not needle:
            return False
        if target_code and (needle in target_code or _normalize_whitespace(needle) in _normalize_whitespace(target_code)):
            return True
        if diff_text and (needle in diff_text or _normalize_whitespace(needle) in _normalize_whitespace(diff_text)):
            return True
        return False

    def _find_duplicate(
        self,
        candidate: ReviewFinding,
        existing: list[ReviewFinding],
    ) -> ReviewFinding | None:
        for kept in existing:
            if kept.file != candidate.file:
                continue
            if abs(kept.line - candidate.line) > self.line_proximity_window:
                continue
            if _issue_similarity(kept.issue, candidate.issue) >= self.issue_similarity_threshold:
                return kept
        return None
