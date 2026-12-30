#!/usr/bin/env python3
"""Integrity, schema, duplicate, provenance, and leakage validator for Task 2 benchmark."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
BENCH_DIR = Path(__file__).resolve().parent / "benchmarks" / "task2_v1"
BENCH_PATH = BENCH_DIR / "benchmark_100.jsonl"
MANIFEST_PATH = BENCH_DIR / "manifest.json"
REPORT_PATH = BENCH_DIR / "validation_report.json"

FROZEN_V1_TEST_PATH = ROOT / "codesarthi" / "training" / "data" / "prepared" / "test.jsonl"
EXPECTED_FROZEN_V1_SHA256 = "368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a"

COMPARE_DATASETS = [
    ("v1_train", ROOT / "codesarthi" / "training" / "data" / "prepared" / "train.jsonl"),
    ("v1_validation", ROOT / "codesarthi" / "training" / "data" / "prepared" / "validation.jsonl"),
    ("v1_test_frozen", FROZEN_V1_TEST_PATH),
    ("v2_train", ROOT / "codesarthi" / "training" / "data" / "prepared_v2" / "train.jsonl"),
    ("v2_validation", ROOT / "codesarthi" / "training" / "data" / "prepared_v2" / "validation.jsonl"),
    ("v2_test_frozen", ROOT / "codesarthi" / "training" / "data" / "prepared_v2" / "test.jsonl"),
    ("v3_adversarial", ROOT / "codesarthi" / "evaluation" / "data" / "v3_adversarial_benchmark.jsonl"),
]

VALID_CATEGORIES = {"security", "correctness", "performance", "reliability", "maintainability"}
VALID_SEVERITIES = {"low", "medium", "high", "critical"}
VALID_ORIGINS = {"synthetic", "public_advisory_minimal"}
REQUIRED_TOP_LEVEL = {
    "id", "version", "language", "category", "is_defective", "is_synthetic",
    "origin_type", "source_id", "license", "source_url", "reference_id",
    "is_multi_file", "cross_file_defect", "file", "target_line",
    "diff", "files", "expected_findings",
}
REQUIRED_GT = {"file", "line", "category", "issue", "severity", "reason", "evidence"}


def _norm_ws(text: str) -> str:
    return " ".join(text.split())


def _token_set(text: str) -> set[str]:
    return {t for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text.lower()) if t not in {"def", "return", "from", "import", "true", "false", "none"}}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _extract_code_from_external_row(row: dict[str, Any]) -> tuple[str, str, str]:
    """Return (file_path, diff_text, normalized_code) from either training ChatML or V3 benchmark row."""
    if "diff" in row:
        fp = str(row.get("file") or "")
        diff = str(row.get("diff") or "")
        files = row.get("files") or {}
        code = str(files.get(fp) or diff)
        return fp, diff, _norm_ws(code)
    meta = row.get("metadata") or {}
    fp = str(meta.get("file") or "")
    msgs = row.get("messages") or []
    user_msg = msgs[1]["content"] if len(msgs) > 1 else ""
    idx = user_msg.find("Diff:")
    diff = user_msg[idx + 5 :].strip() if idx >= 0 else user_msg
    return fp, diff, _norm_ws(diff)


def validate() -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []

    if not BENCH_PATH.exists() or not MANIFEST_PATH.exists():
        raise FileNotFoundError(f"Missing benchmark files in {BENCH_DIR}")

    raw_bytes = BENCH_PATH.read_bytes()
    bench_sha = hashlib.sha256(raw_bytes).hexdigest()
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))

    # 1. Checksum & frozen V1 preservation
    if manifest.get("files", {}).get("sha256") != bench_sha:
        errors.append(f"Manifest SHA-256 mismatch: expected {manifest.get('files', {}).get('sha256')}, got {bench_sha}")

    frozen_sha = hashlib.sha256(FROZEN_V1_TEST_PATH.read_bytes()).hexdigest()
    frozen_ok = frozen_sha == EXPECTED_FROZEN_V1_SHA256
    if not frozen_ok:
        errors.append(f"Frozen V1 test.jsonl SHA-256 changed! Got {frozen_sha}")

    items: list[dict[str, Any]] = []
    for ln_no, line in enumerate(raw_bytes.decode("utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            items.append(json.loads(line))
        except json.JSONDecodeError as exc:
            errors.append(f"Line {ln_no}: invalid JSON ({exc})")

    # 2. Counts & distribution
    def_items = [i for i in items if i.get("is_defective") is True]
    cln_items = [i for i in items if i.get("is_defective") is False]
    if len(items) != 100:
        errors.append(f"Expected 100 total items, got {len(items)}")
    if len(def_items) != 60:
        errors.append(f"Expected 60 defective items, got {len(def_items)}")
    if len(cln_items) != 40:
        errors.append(f"Expected 40 clean items, got {len(cln_items)}")

    # 3. Schema, verbatim evidence, diff integrity, provenance
    seen_ids: set[str] = set()
    seen_diffs: set[str] = set()
    seen_code: set[str] = set()
    dup_ids: list[str] = []
    dup_diffs: list[str] = []
    dup_code: list[str] = []
    schema_errors: list[str] = []
    evidence_errors: list[str] = []
    provenance_errors: list[str] = []

    for item in items:
        iid = str(item.get("id") or "<missing>")
        missing = REQUIRED_TOP_LEVEL - set(item.keys())
        if missing:
            schema_errors.append(f"{iid}: missing top-level fields {sorted(missing)}")
            continue
        if iid in seen_ids:
            dup_ids.append(iid)
        seen_ids.add(iid)

        if item["category"] not in VALID_CATEGORIES:
            schema_errors.append(f"{iid}: invalid category {item['category']!r}")
        if item["origin_type"] not in VALID_ORIGINS:
            provenance_errors.append(f"{iid}: invalid origin_type {item['origin_type']!r}")
        if item["origin_type"] == "synthetic" and item["is_synthetic"] is not True:
            provenance_errors.append(f"{iid}: synthetic origin must have is_synthetic=true")
        if item["origin_type"] == "public_advisory_minimal" and item["is_synthetic"] is not False:
            provenance_errors.append(f"{iid}: public_advisory_minimal must have is_synthetic=false")
        if not str(item.get("license") or "").strip():
            provenance_errors.append(f"{iid}: missing license")

        diff_norm = _norm_ws(str(item["diff"]))
        if diff_norm in seen_diffs:
            dup_diffs.append(iid)
        seen_diffs.add(diff_norm)

        fp = str(item["file"])
        files_map = item["files"]
        if not isinstance(files_map, dict) or fp not in files_map:
            schema_errors.append(f"{iid}: target file {fp!r} missing from files snapshot")
            continue
        if f"b/{fp}" not in item["diff"]:
            schema_errors.append(f"{iid}: diff does not reference b/{fp}")

        code_norm = _norm_ws(str(files_map[fp]))
        if code_norm in seen_code:
            dup_code.append(iid)
        seen_code.add(code_norm)

        exp = item["expected_findings"]
        if item["is_defective"]:
            if not isinstance(exp, list) or len(exp) == 0:
                schema_errors.append(f"{iid}: defective item must have non-empty expected_findings")
                continue
            for gt in exp:
                gt_miss = REQUIRED_GT - set(gt.keys())
                if gt_miss:
                    schema_errors.append(f"{iid}: ground truth missing {sorted(gt_miss)}")
                    continue
                if gt["severity"] not in VALID_SEVERITIES:
                    schema_errors.append(f"{iid}: invalid severity {gt['severity']!r}")
                if gt["category"] not in VALID_CATEGORIES:
                    schema_errors.append(f"{iid}: invalid gt category {gt['category']!r}")
                gt_file = gt["file"]
                gt_line = int(gt["line"])
                if gt_file not in files_map:
                    evidence_errors.append(f"{iid}: gt file {gt_file!r} missing in files")
                    continue
                flines = str(files_map[gt_file]).splitlines()
                if not (1 <= gt_line <= len(flines)):
                    evidence_errors.append(f"{iid}: gt line {gt_line} out of range (1..{len(flines)})")
                    continue
                if gt["evidence"] not in flines[gt_line - 1]:
                    evidence_errors.append(
                        f"{iid}: evidence {gt['evidence']!r} not verbatim in line {gt_line}"
                    )
        else:
            if exp != []:
                schema_errors.append(f"{iid}: clean item must have expected_findings == []")

    errors.extend(schema_errors)
    errors.extend(evidence_errors)
    errors.extend(provenance_errors)
    if dup_ids:
        errors.append(f"Duplicate IDs: {dup_ids}")
    if dup_diffs:
        errors.append(f"Duplicate normalized diffs: {dup_diffs}")
    if dup_code:
        errors.append(f"Duplicate normalized target file contents: {dup_code}")

    # 4. Cross-dataset leakage checks (exact diff, exact file path, exact code, high Jaccard overlap)
    leakage_summary: dict[str, dict[str, Any]] = {}
    total_exact_leakage = 0
    for ds_name, ds_path in COMPARE_DATASETS:
        if not ds_path.exists():
            continue
        ext_rows = [json.loads(l) for l in ds_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        ext_files: set[str] = set()
        ext_diffs: set[str] = set()
        ext_codes: set[str] = set()
        ext_tok_sets: list[tuple[str, set[str]]] = []
        for idx, r in enumerate(ext_rows):
            efp, ediff, ecode = _extract_code_from_external_row(r)
            if efp:
                ext_files.add(efp)
            if ediff:
                ext_diffs.add(_norm_ws(ediff))
            if ecode:
                ext_codes.add(ecode)
                ext_tok_sets.append((efp or f"row-{idx}", _token_set(ecode)))

        file_overlap = sorted({i["file"] for i in items} & ext_files)
        diff_overlap = [i["id"] for i in items if _norm_ws(i["diff"]) in ext_diffs]
        code_overlap = [i["id"] for i in items if _norm_ws(i["files"][i["file"]]) in ext_codes]
        near_dups: list[dict[str, Any]] = []
        for item in items:
            it_toks = _token_set(item["files"][item["file"]])
            if len(it_toks) < 5:
                continue
            for efp, etoks in ext_tok_sets:
                if len(etoks) < 5:
                    continue
                jac = _jaccard(it_toks, etoks)
                if jac >= 0.85:
                    near_dups.append({"id": item["id"], "external_file": efp, "jaccard": round(jac, 3)})

        leakage_summary[ds_name] = {
            "external_count": len(ext_rows),
            "file_path_overlap_count": len(file_overlap),
            "file_path_overlap": file_overlap,
            "exact_diff_overlap_count": len(diff_overlap),
            "exact_code_overlap_count": len(code_overlap),
            "high_jaccard_085_count": len(near_dups),
            "high_jaccard_samples": near_dups[:5],
        }
        total_exact_leakage += len(diff_overlap) + len(code_overlap)
        if file_overlap:
            warnings.append(f"{ds_name}: shared file path(s): {file_overlap}")
        if near_dups:
            warnings.append(f"{ds_name}: {len(near_dups)} high-Jaccard (>=0.85) near-overlap pairs")

    if total_exact_leakage > 0:
        errors.append(f"Detected {total_exact_leakage} exact diff/code leakage matches against external datasets")

    report = {
        "benchmark_version": manifest.get("version"),
        "benchmark_sha256": bench_sha,
        "frozen_v1_test_sha256": frozen_sha,
        "frozen_v1_test_intact": frozen_ok,
        "status": "PASS" if not errors else "FAIL",
        "counts": {
            "total": len(items),
            "defective": len(def_items),
            "clean": len(cln_items),
            "by_category": dict(Counter(i["category"] for i in items)),
            "by_language": dict(Counter(i["language"] for i in items)),
            "by_origin": dict(Counter(i["origin_type"] for i in items)),
            "multi_file": sum(1 for i in items if i.get("is_multi_file")),
            "cross_file_defects": sum(1 for i in items if i.get("cross_file_defect")),
        },
        "checks": {
            "schema_errors": len(schema_errors),
            "evidence_errors": len(evidence_errors),
            "provenance_errors": len(provenance_errors),
            "duplicate_ids": len(dup_ids),
            "duplicate_diffs": len(dup_diffs),
            "duplicate_code": len(dup_code),
            "exact_leakage_total": total_exact_leakage,
        },
        "leakage_checks": leakage_summary,
        "errors": errors,
        "warnings": warnings,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if errors:
        sys.exit(1)


if __name__ == "__main__":
    validate()
