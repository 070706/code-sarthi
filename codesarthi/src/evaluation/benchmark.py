"""Task 2: 60 defective + 40 clean PR benchmark loader & baseline scorer."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from loguru import logger

from src.review.schemas import BenchmarkItem, ReviewFinding, Severity


@dataclass
class BenchmarkScore:
    """Aggregate detection accuracy against a labeled PR benchmark."""

    system_name: str
    defective_total: int
    clean_total: int
    true_positives: int
    false_negatives: int
    false_positives: int
    true_negatives: int
    avg_latency_seconds: float
    avg_tokens: float

    @property
    def bug_recall(self) -> float:
        return round(self.true_positives / self.defective_total, 4) if self.defective_total else 0.0

    @property
    def false_alarm_rate(self) -> float:
        return round(self.false_positives / self.clean_total, 4) if self.clean_total else 0.0

    @property
    def precision(self) -> float:
        denom = self.true_positives + self.false_positives
        return round(self.true_positives / denom, 4) if denom else 0.0

    def to_dict(self) -> dict[str, object]:
        return {
            "system": self.system_name,
            "bug_recall": self.bug_recall,
            "precision": self.precision,
            "false_alarm_rate": self.false_alarm_rate,
            "tp": self.true_positives,
            "fn": self.false_negatives,
            "fp": self.false_positives,
            "tn": self.true_negatives,
            "avg_latency_s": round(self.avg_latency_seconds, 2),
            "avg_tokens": round(self.avg_tokens, 1),
        }


def load_benchmark(path: str | Path) -> list[BenchmarkItem]:
    """Load Task 2 JSONL benchmark items (expected 60 defective + 40 clean PR changes)."""
    p = Path(path)
    items: list[BenchmarkItem] = []
    with p.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped:
                continue
            items.append(BenchmarkItem.model_validate_json(stripped))

    defective = sum(1 for item in items if item.is_defective)
    clean = len(items) - defective
    logger.info("Loaded {} benchmark items ({} defective, {} clean) from {}", len(items), defective, clean, p)
    return items


def generate_synthetic_benchmark_100(output_path: str | Path = "data/benchmark_100.jsonl") -> list[BenchmarkItem]:
    """Create a schema-valid 60 defective + 40 clean JSONL template for local smoke tests."""
    defect_templates = [
        ("signature_mismatch", Severity.HIGH, "caller passes removed keyword argument", "services/billing.py", 42),
        ("security", Severity.HIGH, "f-string SQL query interpolation", "db/repository.py", 27),
        ("null_deref", Severity.MEDIUM, "unchecked dict.get() attribute access", "handlers/profile.py", 63),
        ("mutable_default", Severity.MEDIUM, "mutable list default argument", "utils/cache.py", 14),
        ("error_handling", Severity.MEDIUM, "bare except clause hides fatal errors", "workers/sync.py", 88),
        ("race_condition", Severity.HIGH, "check-then-write without lock", "core/ledger.py", 105),
    ]
    items: list[BenchmarkItem] = []

    for idx in range(60):
        defect_type, severity, note, path, line = defect_templates[idx % len(defect_templates)]
        diff = (
            f"diff --git a/{path} b/{path}\n"
            f"--- a/{path}\n"
            f"+++ b/{path}\n"
            f"@@ -{line},2 +{line},3 @@\n"
            f" def handler_{idx}(user_id):\n"
            f"+    cursor.execute(f\"SELECT * FROM items WHERE id={{user_id}}\")\n"
            f"     return cursor.fetchone()\n"
            if defect_type == "security"
            else f"diff --git a/{path} b/{path}\n"
            f"--- a/{path}\n"
            f"+++ b/{path}\n"
            f"@@ -{line},2 +{line},3 @@\n"
            f"+def collect_{idx}(items=[]):\n"
            f"+    items.append({idx})\n"
            f"     return items\n"
        )
        items.append(
            BenchmarkItem(
                item_id=f"def-{idx + 1:03d}",
                repo="example/codesarthi-bench",
                commit_hash=f"{idx + 1000:040x}",
                is_defective=True,
                location=f"{path}:{line}",
                defect_type=defect_type,
                severity=severity,
                diff=diff,
                source_dataset="BugsInPy" if idx % 2 == 0 else "CodeReviewer",
                notes=note,
            )
        )

    for idx in range(40):
        path = f"services/clean_module_{idx % 5}.py"
        line = 12 + idx
        diff = (
            f"diff --git a/{path} b/{path}\n"
            f"--- a/{path}\n"
            f"+++ b/{path}\n"
            f"@@ -{line},2 +{line},2 @@\n"
            f"-    total = a + b\n"
            f"+    total = int(a) + int(b)\n"
        )
        items.append(
            BenchmarkItem(
                item_id=f"clean-{idx + 1:03d}",
                repo="example/codesarthi-bench",
                commit_hash=f"{idx + 5000:040x}",
                is_defective=False,
                location="",
                defect_type="none",
                severity=Severity.LOW,
                diff=diff,
                source_dataset="CommitPackFT",
                notes="Safe explicit refactor with no functional regression",
            )
        )

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for item in items:
            fh.write(item.model_dump_json() + "\n")
    return items


def finding_matches_location(finding: ReviewFinding, location: str, tolerance: int = 8) -> bool:
    """Return True if finding targets the same file within ``tolerance`` lines of label."""
    if not location:
        return False
    if ":" in location:
        target_file, raw_line = location.rsplit(":", 1)
        try:
            target_line = int(raw_line)
        except ValueError:
            target_line = None
    else:
        target_file, target_line = location, None

    if Path(finding.file).as_posix() != Path(target_file).as_posix():
        return False
    if target_line is None:
        return True
    return abs(finding.line - target_line) <= tolerance


def score_predictions(
    system_name: str,
    items: Iterable[BenchmarkItem],
    predictions: dict[str, list[ReviewFinding]],
    latencies: dict[str, float] | None = None,
    tokens: dict[str, int] | None = None,
) -> BenchmarkScore:
    """Score per-item findings against ground-truth defective/clean benchmark labels."""
    item_list = list(items)
    tp = fn = fp = tn = 0
    lat_map = latencies or {}
    tok_map = tokens or {}

    for item in item_list:
        found = predictions.get(item.item_id, [])
        if item.is_defective:
            if any(finding_matches_location(f, item.location) for f in found):
                tp += 1
            else:
                fn += 1
        else:
            if found:
                fp += 1
            else:
                tn += 1

    defective_total = tp + fn
    clean_total = fp + tn
    avg_lat = (sum(lat_map.get(i.item_id, 0.0) for i in item_list) / len(item_list)) if item_list else 0.0
    avg_tok = (sum(tok_map.get(i.item_id, 0) for i in item_list) / len(item_list)) if item_list else 0.0

    return BenchmarkScore(
        system_name=system_name,
        defective_total=defective_total,
        clean_total=clean_total,
        true_positives=tp,
        false_negatives=fn,
        false_positives=fp,
        true_negatives=tn,
        avg_latency_seconds=avg_lat,
        avg_tokens=avg_tok,
    )
