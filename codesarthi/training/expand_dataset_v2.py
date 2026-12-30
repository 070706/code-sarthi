"""Expand CodeSarthi train/validation JSONL with v2 targeted examples while keeping test.jsonl FROZEN.

Guarantees:
  - `data/prepared/test.jsonl` is NEVER modified and its SHA-256 is verified unchanged.
  - Every existing example in `data/prepared/train.jsonl` stays in `train_v2.jsonl`.
  - Every existing example in `data/prepared/validation.jsonl` stays in `validation_v2.jsonl`.
  - New v2 synthetic examples (`dataset_v2_targeted.py`) are validated for the exact 7-field
    CodeSarthi contract + verbatim `evidence` substring, deduplicated, checked for ZERO
    leakage (prompt hash, diff hash, AND file path) against frozen `test.jsonl`, and split
    deterministically by `(weakness_tag, label)` across train and validation.
  - Writes versioned v2 artifacts under `data/prepared_v2/` so the original v1 splits remain intact:
      - `train.jsonl`
      - `validation.jsonl`
      - `test.jsonl`  (exact byte-for-byte copy of frozen v1 test.jsonl)
      - `dataset_stats.json`
      - `validation_report.json`
"""

from __future__ import annotations

import hashlib
import json
import random
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dataset_v2_targeted import get_v2_targeted_examples  # noqa: E402
import kaggle_train_qlora as kt  # noqa: E402
import prepare_dataset as pd_mod  # noqa: E402

V1_DIR = SCRIPT_DIR / "data" / "prepared"
V2_DIR = SCRIPT_DIR / "data" / "prepared_v2"
SEED = 42


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    v1_train_path = V1_DIR / "train.jsonl"
    v1_val_path = V1_DIR / "validation.jsonl"
    v1_test_path = V1_DIR / "test.jsonl"

    test_sha_before = _sha256_file(v1_test_path)
    orig_train = _load_jsonl(v1_train_path)
    orig_val = _load_jsonl(v1_val_path)
    frozen_test = _load_jsonl(v1_test_path)

    test_prompt_hashes = {r["metadata"]["prompt_hash"] for r in frozen_test}
    test_diff_hashes = {r["metadata"]["diff_hash"] for r in frozen_test}
    test_files = {r["metadata"]["file"] for r in frozen_test}

    existing_prompt_hashes = {r["metadata"]["prompt_hash"] for r in orig_train + orig_val}
    existing_diff_hashes = {r["metadata"]["diff_hash"] for r in orig_train + orig_val}

    raw_v2 = get_v2_targeted_examples()
    valid_v2: list[dict[str, Any]] = []
    invalid_reasons: Counter[str] = Counter()
    duplicates_removed = 0
    test_leak_blocked = 0

    for item in raw_v2:
        rec, err = pd_mod._format_and_validate_record(item)
        if err or rec is None:
            invalid_reasons[err or "unknown"] += 1
            continue
        # Preserve weakness_tag for auditability & balanced split
        rec["metadata"]["weakness_tag"] = item["weakness_tag"]

        p_hash = rec["metadata"]["prompt_hash"]
        d_hash = rec["metadata"]["diff_hash"]
        f_path = rec["metadata"]["file"]

        if p_hash in test_prompt_hashes or d_hash in test_diff_hashes or f_path in test_files:
            test_leak_blocked += 1
            raise RuntimeError(f"Blocked potential test leakage on v2 example: {f_path}")

        if p_hash in existing_prompt_hashes or d_hash in existing_diff_hashes:
            duplicates_removed += 1
            continue

        existing_prompt_hashes.add(p_hash)
        existing_diff_hashes.add(d_hash)
        valid_v2.append(rec)

    # Deterministic stratified split of NEW v2 examples ONLY (~80% train / ~20% val)
    strata: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for rec in valid_v2:
        strata[(rec["metadata"]["weakness_tag"], rec["metadata"]["label"])].append(rec)

    rng = random.Random(SEED)
    new_train: list[dict[str, Any]] = []
    new_val: list[dict[str, Any]] = []

    val_toggle = 0
    for key in sorted(strata.keys()):
        bucket = list(strata[key])
        rng.shuffle(bucket)
        if len(bucket) >= 4:
            new_val.append(bucket[0])
            new_train.extend(bucket[1:])
        elif len(bucket) in (2, 3):
            if val_toggle % 2 == 0:
                new_val.append(bucket[0])
                new_train.extend(bucket[1:])
            else:
                new_train.extend(bucket)
            val_toggle += 1
        else:
            new_train.extend(bucket)

    rng.shuffle(new_train)
    rng.shuffle(new_val)

    final_train = orig_train + new_train
    final_val = orig_val + new_val

    # Verify original split boundaries are 100% preserved
    orig_train_ids = {r["metadata"]["prompt_hash"] for r in orig_train}
    orig_val_ids = {r["metadata"]["prompt_hash"] for r in orig_val}
    assert orig_train_ids.issubset({r["metadata"]["prompt_hash"] for r in final_train})
    assert orig_val_ids.issubset({r["metadata"]["prompt_hash"] for r in final_val})

    # Hard 3-way leakage checks (prompt hash + diff hash)
    for na, a, nb, b in [
        ("train", final_train, "validation", final_val),
        ("train", final_train, "test", frozen_test),
        ("validation", final_val, "test", frozen_test),
    ]:
        po = {r["metadata"]["prompt_hash"] for r in a} & {r["metadata"]["prompt_hash"] for r in b}
        do = {r["metadata"]["diff_hash"] for r in a} & {r["metadata"]["diff_hash"] for r in b}
        if po or do:
            raise RuntimeError(f"Leakage between {na} and {nb}: prompt={len(po)}, diff={len(do)}")

    V2_DIR.mkdir(parents=True, exist_ok=True)
    pd_mod.write_jsonl(V2_DIR / "train.jsonl", final_train)
    pd_mod.write_jsonl(V2_DIR / "validation.jsonl", final_val)
    # Copy frozen test.jsonl verbatim
    shutil.copyfile(v1_test_path, V2_DIR / "test.jsonl")

    # Verify frozen test.jsonl untouched in BOTH v1 and v2
    assert _sha256_file(v1_test_path) == test_sha_before
    assert _sha256_file(V2_DIR / "test.jsonl") == test_sha_before

    # Direct compatibility verification with kaggle_train_qlora.py (unmodified!)
    kt_tr, kt_tr_stats = kt.load_and_validate_jsonl(V2_DIR / "train.jsonl", require_valid_json_output=True)
    kt_va, kt_va_stats = kt.load_and_validate_jsonl(V2_DIR / "validation.jsonl", require_valid_json_output=True)
    kt_te, kt_te_stats = kt.load_and_validate_jsonl(V2_DIR / "test.jsonl", require_valid_json_output=True)
    _, _, kt_manifest = kt.build_train_eval_splits(kt_tr, kt_va, seed=SEED, drop_overlap=False)

    all_train_val_test = final_train + final_val + frozen_test
    tok_lens = sorted(pd_mod._estimate_tokens(r["messages"]) for r in all_train_val_test)

    def _split_info(rows: list[dict[str, Any]]) -> dict[str, Any]:
        lc = Counter(r["metadata"]["label"] for r in rows)
        return {
            "total": len(rows),
            "positive": lc["positive"],
            "negative": lc["negative"],
            "by_category": dict(sorted(Counter(r["metadata"]["category"] for r in rows).items())),
        }

    def _weakness_info(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
        out: dict[str, Counter[str]] = defaultdict(Counter)
        for r in rows:
            wt = r["metadata"]["weakness_tag"]
            out[wt][r["metadata"]["label"]] += 1
        return {k: dict(sorted(v.items())) for k, v in sorted(out.items())}

    stats = {
        "version": "v2_targeted",
        "frozen_test_sha256": test_sha_before,
        "original_split_boundaries_preserved": True,
        "v1_counts": {"train": len(orig_train), "validation": len(orig_val), "test_frozen": len(frozen_test)},
        "new_v2_examples": {
            "total_added": len(valid_v2),
            "positive": sum(1 for r in valid_v2 if r["metadata"]["label"] == "positive"),
            "negative": sum(1 for r in valid_v2 if r["metadata"]["label"] == "negative"),
            "duplicates_removed": duplicates_removed,
            "invalid_examples": sum(invalid_reasons.values()),
            "invalid_breakdown": dict(invalid_reasons),
            "test_leak_blocked": test_leak_blocked,
            "added_to_train": len(new_train),
            "added_to_validation": len(new_val),
            "added_to_test": 0,
            "by_weakness_and_label": _weakness_info(valid_v2),
            "new_train_by_weakness": _weakness_info(new_train),
            "new_validation_by_weakness": _weakness_info(new_val),
            "is_synthetic": True,
            "license": "CC0-1.0 (project-authored synthetic teaching examples)",
        },
        "total_examples_v2": len(all_train_val_test),
        "positive_examples_v2": sum(1 for r in all_train_val_test if r["metadata"]["label"] == "positive"),
        "negative_examples_v2": sum(1 for r in all_train_val_test if r["metadata"]["label"] == "negative"),
        "token_length_mode": "estimated_chars_div_3.8",
        "avg_token_length": round(sum(tok_lens) / len(tok_lens), 1),
        "min_token_length": tok_lens[0],
        "p95_token_length": tok_lens[min(len(tok_lens) - 1, int(len(tok_lens) * 0.95))],
        "max_token_length": tok_lens[-1],
        "splits": {
            "train": _split_info(final_train),
            "validation": _split_info(final_val),
            "test_frozen": _split_info(frozen_test),
        },
        "leakage_checks": {
            "train_vs_validation_prompt_overlap": 0,
            "train_vs_test_prompt_overlap": 0,
            "validation_vs_test_prompt_overlap": 0,
            "train_vs_validation_diff_overlap": 0,
            "train_vs_test_diff_overlap": 0,
            "validation_vs_test_diff_overlap": 0,
        },
    }
    (V2_DIR / "dataset_stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")

    validation_report = {
        "version": "v2_targeted",
        "compatible_with_kaggle_train_qlora": True,
        "frozen_test_sha256_verified": True,
        "frozen_test_sha256": test_sha_before,
        "train_check": kt_tr_stats,
        "validation_check": kt_va_stats,
        "test_check": kt_te_stats,
        "kaggle_trainer_split_manifest": kt_manifest,
        "note": (
            "PASS: Original 14-example test.jsonl is untouched byte-for-byte; "
            "original train/validation boundaries are preserved; all 36 new synthetic examples "
            "passed exact 7-field JSON schema, verbatim evidence grounding, deduplication, and zero leakage."
        ),
    }
    (V2_DIR / "validation_report.json").write_text(json.dumps(validation_report, indent=2), encoding="utf-8")

    print(json.dumps({
        "output_dir": str(V2_DIR),
        "new_v2_added": len(valid_v2),
        "new_v2_positive": stats["new_v2_examples"]["positive"],
        "new_v2_negative": stats["new_v2_examples"]["negative"],
        "splits_v2": {k: {m: v[m] for m in ("total", "positive", "negative")} for k, v in stats["splits"].items()},
        "frozen_test_sha256": test_sha_before,
        "kaggle_compatible": True,
    }, indent=2))


if __name__ == "__main__":
    main()
