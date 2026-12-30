"""Reproducible CodeSarthi QLoRA dataset preparation pipeline.

Builds Qwen ChatML-compatible, schema-verified JSONL splits directly consumable by
`codesarthi/training/kaggle_train_qlora.py --require-valid-json-output`:

  - `train.jsonl`       (training split — pass to `--dataset`)
  - `validation.jsonl`  (held-out validation split — pass to `--eval-dataset`)
  - `test.jsonl`        (strictly held-out test split — NEVER pass to training!)
  - `dataset_stats.json`
  - `validation_report.json`

Verified legally usable external sources supported (see `training/README.md`):
  - Microsoft CodeReviewer (Zenodo DOI: 10.5281/zenodo.6900648) — CC BY 4.0
  - BigCode CommitPackFT (Hugging Face: bigcode/commitpackft)    — MIT License
  - BugsInPy (GitHub: soarsmu/BugsInPy)                          — MIT License
  - Original CodeSarthi curated seed bank (synthetic teaching)   — CC0-1.0

NOTE: Curated seed examples are explicitly flagged (`is_synthetic: true`) and are NOT
claimed to be real-world vulnerabilities or production pull requests.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from dataset_seed_bank import get_seed_examples  # noqa: E402
import kaggle_train_qlora as kt  # noqa: E402

SYSTEM_PROMPT = (
    "You are CodeSarthi, a repository-aware code reviewer. "
    "Analyze the provided diff and optional repository context. "
    "If you find genuine, evidence-backed defects, respond ONLY with a strict JSON array matching "
    '{"file": str, "line": int, "issue": str, "reason": str, '
    '"severity": "low|medium|high", "confidence": float, "evidence": str}. '
    "If the code is clean or a potential warning is a false positive, respond ONLY with []."
)

EXPECTED_FIELDS = {"file", "line", "issue", "reason", "severity", "confidence", "evidence"}
VALID_SEVERITIES = {"low", "medium", "high"}
REQUIRED_CATEGORIES = [
    "bug_detection",
    "logic_error",
    "security_vulnerability",
    "performance_issue",
    "code_quality",
    "error_handling",
    "input_validation",
    "false_positive_rejection",
    "evidence_backed_review",
    "corrected_code_suggestion",
]

VAGUE_RE = [
    re.compile(r"^\s*(lgtm|looks good|nice|thanks|thank you|approved|ship it|nit|ditto|\+1)\W*$", re.I),
    re.compile(r"^\s*(fix this|change this|update this|typo|oops|done)\W*$", re.I),
    re.compile(r"^\s*(why\??|what\??|huh\??|can you check\??)\s*$", re.I),
]
RUDE_WORDS = {
    "stupid", "idiot", "terrible", "horrible", "trash", "garbage",
    "lazy", "dumb", "wtf", "awful", "clueless", "pathetic",
}
WORD_RE = re.compile(r"[a-z0-9_]+")

DATASET_SOURCES_REGISTRY: dict[str, dict[str, Any]] = {
    "codesarthi_curated_seed": {
        "name": "CodeSarthi Curated Seed Bank (Original Synthetic Examples)",
        "url": "local:codesarthi/training/dataset_seed_bank.py",
        "license": "CC0-1.0 (project-authored teaching examples)",
        "is_real_world": False,
        "attribution": "Authored directly for CodeSarthi schema and false-positive alignment; NOT real-world CVE disclosures.",
    },
    "microsoft_codereviewer": {
        "name": "Microsoft CodeReviewer Dataset (Zenodo)",
        "url": "https://doi.org/10.5281/zenodo.6900648",
        "license": "CC BY 4.0 (dataset); code/model Apache-2.0",
        "is_real_world": True,
        "attribution": "Li et al., 'Automating Code Review Activities by Large-Scale Pre-Training', FSE 2022.",
    },
    "bigcode_commitpackft": {
        "name": "BigCode CommitPackFT",
        "url": "https://huggingface.co/datasets/bigcode/commitpackft",
        "license": "MIT License (per-sample upstream GitHub repo license retained in metadata)",
        "is_real_world": True,
        "attribution": "Muennighoff et al., 'OctoPack: Instruction Tuning Code Large Language Models', 2023.",
    },
    "bugsinpy": {
        "name": "BugsInPy",
        "url": "https://github.com/soarsmu/BugsInPy",
        "license": "MIT License (target Python repositories retain their original licenses)",
        "is_real_world": True,
        "attribution": "Widyasari et al., 'BugsInPy: A Database of Existing Bugs in Python Programs', ESEC/FSE 2020.",
    },
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def _sha(text: str) -> str:
    return hashlib.sha256(_norm(text).encode("utf-8")).hexdigest()


def _estimate_tokens(messages: list[dict[str, str]], tokenizer: Any = None) -> int:
    rendered = "".join(f"<|im_start|>{m['role']}\n{m['content']}<|im_end|>\n" for m in messages)
    if tokenizer is not None:
        return len(tokenizer.encode(rendered, add_special_tokens=False))
    # Transparent heuristic when Qwen tokenizer is not installed locally
    return max(1, round(len(rendered) / 3.8))


def _is_vague_or_rude(comment: str) -> bool:
    stripped = comment.strip()
    if any(rx.match(stripped) for rx in VAGUE_RE):
        return True
    words = WORD_RE.findall(stripped.lower())
    if len(words) < 5:
        return True
    if set(words) & RUDE_WORDS:
        return True
    return False


def _infer_severity_and_category(comment: str) -> tuple[str, str]:
    lower = comment.lower()
    if any(k in lower for k in ("sql injection", "xss", "command injection", "secret", "csrf", "eval(", "pickle", "traversal", "security")):
        return "high", "security_vulnerability"
    if any(k in lower for k in ("slow", "o(n", "performance", "latency", "n+1", "memory", "regex")):
        return "medium", "performance_issue"
    if any(k in lower for k in ("except", "exception", "traceback", "rollback", "timeout", "error handling")):
        return "medium", "error_handling"
    if any(k in lower for k in ("none", "null", "empty", "validate", "validation", "bounds", "zero division")):
        return "medium", "input_validation"
    if any(k in lower for k in ("logic", "condition", "inverted", "off-by-one", "precedence", "wrong")):
        return "medium", "logic_error"
    if any(k in lower for k in ("bug", "crash", "race", "leak", "unbound", "runtimeerror")):
        return "high", "bug_detection"
    return "low", "code_quality"


def _extract_added_evidence(diff: str, explicit: str | None = None) -> str:
    if explicit and explicit.strip() and explicit.strip() in diff:
        return explicit.strip()
    for line in diff.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            cand = line[1:].strip()
            if len(cand) >= 6:
                return cand[:140]
    for line in diff.splitlines():
        cand = line.strip()
        if len(cand) >= 6:
            return cand[:140]
    return ""


def _build_user_prompt(file_path: str, diff: str, context: str = "") -> str:
    parts = [f"File: {file_path}"]
    if context.strip():
        parts.append(f"Repository Context:\n{context.strip()}")
    parts.append(f"Diff:\n{diff.strip()}")
    return "\n\n".join(parts)


def _format_and_validate_record(raw: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    file_path = str(raw.get("file_path", "")).strip()
    diff = str(raw.get("diff", "")).strip()
    context = str(raw.get("context", "") or "").strip()
    category = str(raw.get("category", "code_quality")).strip()
    source = str(raw.get("source", "unknown")).strip()
    license_name = str(raw.get("license", "unspecified")).strip()
    findings = raw.get("findings")
    is_synthetic = bool(raw.get("is_synthetic", False))

    if not file_path or not diff:
        return None, "missing_file_or_diff"
    if not isinstance(findings, list):
        return None, "invalid_findings_type"

    user_content = _build_user_prompt(file_path, diff, context)
    normalized_findings: list[dict[str, Any]] = []

    for f in findings:
        if not isinstance(f, dict):
            return None, "invalid_finding_item"
        if set(f.keys()) != EXPECTED_FIELDS:
            return None, "schema_field_mismatch"
        try:
            line_no = int(f["line"])
            confidence = float(f["confidence"])
        except (TypeError, ValueError):
            return None, "invalid_numeric_field"

        severity = str(f["severity"]).strip().lower()
        issue = str(f["issue"]).strip()
        reason = str(f["reason"]).strip()
        evidence = str(f["evidence"]).strip()
        f_file = str(f["file"]).strip()

        if line_no < 1 or not (0.0 <= confidence <= 1.0):
            return None, "out_of_range_field"
        if severity not in VALID_SEVERITIES:
            return None, "invalid_severity"
        if not f_file or len(issue) < 3 or len(reason) < 5 or not evidence:
            return None, "empty_required_field"
        if evidence not in user_content:
            return None, "ungrounded_evidence"

        normalized_findings.append(
            {
                "file": f_file,
                "line": line_no,
                "issue": issue,
                "reason": reason,
                "severity": severity,
                "confidence": round(confidence, 4),
                "evidence": evidence,
            }
        )

    label = "positive" if normalized_findings else "negative"
    assistant_content = json.dumps(normalized_findings, ensure_ascii=False)

    record = {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_content},
            {"role": "assistant", "content": assistant_content},
        ],
        "metadata": {
            "category": category,
            "label": label,
            "source": source,
            "license": license_name,
            "is_synthetic": is_synthetic,
            "file": file_path,
            "diff_hash": _sha(diff),
            "prompt_hash": _sha(user_content),
            "group_key": f"{_norm(file_path)}::{_sha(diff)[:12]}",
        },
    }
    return record, None


def _ingest_codereviewer_jsonl(path: Path, max_records: int) -> tuple[list[dict[str, Any]], int]:
    """Ingest Microsoft CodeReviewer JSONL (Zenodo CC BY 4.0)."""
    out: list[dict[str, Any]] = []
    skipped = 0
    with path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            if max_records > 0 and len(out) >= max_records:
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue

            patch = str(rec.get("patch") or rec.get("diff") or "").strip()
            comment = str(rec.get("msg") or rec.get("comment") or "").strip()
            file_path = str(rec.get("oldf") or rec.get("file") or "unknown.py").strip()
            if not patch or len(patch) > 8000:
                skipped += 1
                continue

            # CodeReviewer `y == 0` indicates clean / no review comment needed if present
            if rec.get("y") == 0 and not comment:
                out.append(
                    {
                        "category": "false_positive_rejection",
                        "source": "microsoft_codereviewer",
                        "license": "CC BY 4.0",
                        "is_synthetic": False,
                        "file_path": file_path,
                        "diff": patch,
                        "findings": [],
                    }
                )
                continue

            if not comment or len(comment) < 24 or _is_vague_or_rude(comment):
                skipped += 1
                continue

            evidence = _extract_added_evidence(patch, rec.get("evidence"))
            if not evidence:
                skipped += 1
                continue

            severity, category = _infer_severity_and_category(comment)
            issue = comment.split(".")[0].strip()[:110]
            if len(issue) < 8:
                issue = comment[:110]

            out.append(
                {
                    "category": category,
                    "source": "microsoft_codereviewer",
                    "license": "CC BY 4.0",
                    "is_synthetic": False,
                    "file_path": file_path,
                    "diff": patch,
                    "findings": [
                        {
                            "file": file_path,
                            "line": max(1, int(rec.get("line") or 1)),
                            "issue": issue,
                            "reason": comment,
                            "severity": severity,
                            "confidence": 0.85,
                            "evidence": evidence,
                        }
                    ],
                }
            )
    return out, skipped


def _ingest_commitpackft_jsonl(path: Path, max_records: int) -> tuple[list[dict[str, Any]], int]:
    """Ingest BigCode CommitPackFT JSONL (MIT; retains original repo license if present)."""
    out: list[dict[str, Any]] = []
    skipped = 0
    with path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            if max_records > 0 and len(out) >= max_records:
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue

            old_code = str(rec.get("old_contents") or "").strip()
            new_code = str(rec.get("new_contents") or "").strip()
            msg = str(rec.get("subject") or rec.get("message") or "").strip()
            file_path = str(rec.get("new_file") or rec.get("old_file") or "module.py").strip()
            upstream_lic = str(rec.get("license") or "permissive (see CommitPackFT metadata)")

            if not old_code or not new_code or old_code == new_code or len(old_code) > 4000:
                skipped += 1
                continue
            if not msg or len(msg) < 20 or _is_vague_or_rude(msg):
                skipped += 1
                continue

            diff = f"--- a/{file_path}\n+++ b/{file_path}\n" + "\n".join(f"+{ln}" for ln in new_code.splitlines()[:60])
            msg_lower = msg.lower()
            is_bugfix = any(k in msg_lower for k in ("fix ", "bug", "error", "crash", "security", "leak", "prevent"))
            if is_bugfix:
                # Present the buggy old snippet as a positive defect example
                bug_diff = f"--- a/{file_path}\n+++ b/{file_path}\n" + "\n".join(f"+{ln}" for ln in old_code.splitlines()[:60])
                evidence = _extract_added_evidence(bug_diff)
                if not evidence:
                    skipped += 1
                    continue
                severity, category = _infer_severity_and_category(msg)
                out.append(
                    {
                        "category": category,
                        "source": "bigcode_commitpackft",
                        "license": f"MIT (upstream: {upstream_lic})",
                        "is_synthetic": False,
                        "file_path": file_path,
                        "diff": bug_diff,
                        "findings": [
                            {
                                "file": file_path,
                                "line": 1,
                                "issue": msg[:110],
                                "reason": f"Commit fix context: {msg}",
                                "severity": severity,
                                "confidence": 0.78,
                                "evidence": evidence,
                            }
                        ],
                    }
                )
            else:
                out.append(
                    {
                        "category": "code_quality",
                        "source": "bigcode_commitpackft",
                        "license": f"MIT (upstream: {upstream_lic})",
                        "is_synthetic": False,
                        "file_path": file_path,
                        "diff": diff,
                        "findings": [],
                    }
                )
    return out, skipped


def _ingest_bugsinpy_jsonl(path: Path, max_records: int) -> tuple[list[dict[str, Any]], int]:
    """Ingest pre-extracted BugsInPy diff JSONL (MIT)."""
    out: list[dict[str, Any]] = []
    skipped = 0
    with path.open("r", encoding="utf-8") as fh:
        for raw_line in fh:
            if max_records > 0 and len(out) >= max_records:
                break
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                skipped += 1
                continue

            diff = str(rec.get("diff") or rec.get("patch") or "").strip()
            desc = str(rec.get("description") or rec.get("reason") or rec.get("issue") or "").strip()
            file_path = str(rec.get("file") or rec.get("file_path") or "unknown.py").strip()
            if not diff or not desc or len(desc) < 12:
                skipped += 1
                continue
            evidence = _extract_added_evidence(diff, rec.get("evidence"))
            if not evidence:
                skipped += 1
                continue
            severity, category = _infer_severity_and_category(desc)
            out.append(
                {
                    "category": category,
                    "source": "bugsinpy",
                    "license": "MIT (target repo keeps original license)",
                    "is_synthetic": False,
                    "file_path": file_path,
                    "diff": diff,
                    "findings": [
                        {
                            "file": file_path,
                            "line": max(1, int(rec.get("line") or 1)),
                            "issue": desc[:110],
                            "reason": desc,
                            "severity": severity,
                            "confidence": 0.88,
                            "evidence": evidence,
                        }
                    ],
                }
            )
    return out, skipped


def stratified_group_split(
    records: list[dict[str, Any]],
    train_ratio: float,
    val_ratio: float,
    test_ratio: float,
    seed: int,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministic group-aware 3-way split preserving category and label balance."""
    if abs((train_ratio + val_ratio + test_ratio) - 1.0) > 1e-6:
        raise ValueError("train_ratio + val_ratio + test_ratio must equal 1.0")

    # Group records so identical file+diff never spans splits
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rec in records:
        groups[rec["metadata"]["group_key"]].append(rec)

    # Stratify groups by (category, label)
    strata: dict[tuple[str, str], list[str]] = defaultdict(list)
    for gkey, items in groups.items():
        primary = items[0]["metadata"]
        strata[(primary["category"], primary["label"])].append(gkey)

    rng = random.Random(seed)
    train_keys: list[str] = []
    val_keys: list[str] = []
    test_keys: list[str] = []

    toggle_val_test = 0
    for stratum_key in sorted(strata.keys()):
        gkeys = sorted(strata[stratum_key])
        rng.shuffle(gkeys)
        n = len(gkeys)
        if n >= 3:
            n_val = max(1, round(n * val_ratio))
            n_test = max(1, round(n * test_ratio))
            if n_val + n_test >= n:
                n_val = 1
                n_test = 1
            val_keys.extend(gkeys[:n_val])
            test_keys.extend(gkeys[n_val : n_val + n_test])
            train_keys.extend(gkeys[n_val + n_test :])
        elif n == 2:
            train_keys.append(gkeys[0])
            if toggle_val_test % 2 == 0:
                val_keys.append(gkeys[1])
            else:
                test_keys.append(gkeys[1])
            toggle_val_test += 1
        else:
            train_keys.extend(gkeys)

    rng.shuffle(train_keys)
    rng.shuffle(val_keys)
    rng.shuffle(test_keys)

    train_out = [r for k in train_keys for r in groups[k]]
    val_out = [r for k in val_keys for r in groups[k]]
    test_out = [r for k in test_keys for r in groups[k]]

    # Hard 3-way leakage checks on BOTH prompt_hash and diff_hash
    for name_a, a, name_b, b in [
        ("train", train_out, "validation", val_out),
        ("train", train_out, "test", test_out),
        ("validation", val_out, "test", test_out),
    ]:
        p_overlap = {r["metadata"]["prompt_hash"] for r in a} & {r["metadata"]["prompt_hash"] for r in b}
        d_overlap = {r["metadata"]["diff_hash"] for r in a} & {r["metadata"]["diff_hash"] for r in b}
        if p_overlap or d_overlap:
            raise RuntimeError(
                f"Leakage detected between {name_a} and {name_b}: "
                f"prompt_overlap={len(p_overlap)}, diff_overlap={len(d_overlap)}"
            )

    return train_out, val_out, test_out


def write_jsonl(path: Path, records: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description="Prepare validated CodeSarthi QLoRA JSONL datasets.")
    parser.add_argument("--output-dir", default="codesarthi/training/data/prepared")
    parser.add_argument("--no-seed", action="store_true", help="Exclude curated original seed examples.")
    parser.add_argument("--codereviewer-jsonl", default="", help="Optional path to Microsoft CodeReviewer JSONL (CC BY 4.0).")
    parser.add_argument("--commitpackft-jsonl", default="", help="Optional path to BigCode CommitPackFT JSONL (MIT).")
    parser.add_argument("--bugsinpy-jsonl", default="", help="Optional path to pre-extracted BugsInPy JSONL (MIT).")
    parser.add_argument("--max-external-per-source", type=int, default=2000)
    parser.add_argument("--train-ratio", type=float, default=0.70)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--test-ratio", type=float, default=0.15)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--tokenizer", default="", help="Optional Hugging Face tokenizer ID for exact token counts.")
    args = parser.parse_args()

    raw_candidates: list[dict[str, Any]] = []
    external_skipped = 0
    if not args.no_seed:
        raw_candidates.extend(get_seed_examples())

    if args.codereviewer_jsonl:
        items, sk = _ingest_codereviewer_jsonl(Path(args.codereviewer_jsonl), args.max_external_per_source)
        raw_candidates.extend(items)
        external_skipped += sk
    if args.commitpackft_jsonl:
        items, sk = _ingest_commitpackft_jsonl(Path(args.commitpackft_jsonl), args.max_external_per_source)
        raw_candidates.extend(items)
        external_skipped += sk
    if args.bugsinpy_jsonl:
        items, sk = _ingest_bugsinpy_jsonl(Path(args.bugsinpy_jsonl), args.max_external_per_source)
        raw_candidates.extend(items)
        external_skipped += sk

    valid_records: list[dict[str, Any]] = []
    invalid_reasons: Counter[str] = Counter()
    duplicate_count = 0
    seen_prompt_hashes: set[str] = set()
    seen_diff_hashes: set[str] = set()

    for raw in raw_candidates:
        rec, err = _format_and_validate_record(raw)
        if err or rec is None:
            invalid_reasons[err or "unknown"] += 1
            continue
        p_hash = rec["metadata"]["prompt_hash"]
        d_hash = rec["metadata"]["diff_hash"]
        if p_hash in seen_prompt_hashes or d_hash in seen_diff_hashes:
            duplicate_count += 1
            continue
        seen_prompt_hashes.add(p_hash)
        seen_diff_hashes.add(d_hash)
        valid_records.append(rec)

    train_recs, val_recs, test_recs = stratified_group_split(
        valid_records,
        train_ratio=args.train_ratio,
        val_ratio=args.val_ratio,
        test_ratio=args.test_ratio,
        seed=args.seed,
    )

    out_dir = Path(args.output_dir)
    train_path = out_dir / "train.jsonl"
    val_path = out_dir / "validation.jsonl"
    test_path = out_dir / "test.jsonl"
    write_jsonl(train_path, train_recs)
    write_jsonl(val_path, val_recs)
    write_jsonl(test_path, test_recs)

    # Optional exact tokenizer count if requested & installed
    tokenizer_obj = None
    token_count_mode = "estimated_chars_div_3.8"
    if args.tokenizer:
        try:
            from transformers import AutoTokenizer

            tokenizer_obj = AutoTokenizer.from_pretrained(args.tokenizer)
            token_count_mode = f"exact:{args.tokenizer}"
        except Exception as exc:
            print(f"Note: falling back to estimated token count ({exc})", file=sys.stderr)

    all_token_lens = sorted(_estimate_tokens(r["messages"], tokenizer_obj) for r in valid_records)
    avg_tokens = round(sum(all_token_lens) / len(all_token_lens), 1) if all_token_lens else 0.0
    p95_tokens = all_token_lens[min(len(all_token_lens) - 1, int(len(all_token_lens) * 0.95))] if all_token_lens else 0

    cat_counts = Counter(r["metadata"]["category"] for r in valid_records)
    label_counts = Counter(r["metadata"]["label"] for r in valid_records)
    source_counts = Counter(r["metadata"]["source"] for r in valid_records)
    missing_categories = [c for c in REQUIRED_CATEGORIES if cat_counts[c] == 0]

    def _split_summary(split: list[dict[str, Any]]) -> dict[str, Any]:
        c_label = Counter(r["metadata"]["label"] for r in split)
        return {
            "total": len(split),
            "positive": c_label["positive"],
            "negative": c_label["negative"],
            "by_category": dict(sorted(Counter(r["metadata"]["category"] for r in split).items())),
        }

    stats = {
        "total_raw_candidates": len(raw_candidates),
        "external_skipped_during_ingest": external_skipped,
        "total_examples": len(valid_records),
        "duplicate_count": duplicate_count,
        "invalid_examples_count": sum(invalid_reasons.values()),
        "invalid_breakdown": dict(invalid_reasons),
        "examples_per_category": dict(sorted(cat_counts.items())),
        "missing_required_categories": missing_categories,
        "positive_examples": label_counts["positive"],
        "negative_examples": label_counts["negative"],
        "sources_used": dict(sorted(source_counts.items())),
        "source_licenses": {k: DATASET_SOURCES_REGISTRY[k] for k in sorted(source_counts.keys()) if k in DATASET_SOURCES_REGISTRY},
        "token_length_mode": token_count_mode,
        "avg_token_length": avg_tokens,
        "min_token_length": all_token_lens[0] if all_token_lens else 0,
        "p95_token_length": p95_tokens,
        "max_token_length": all_token_lens[-1] if all_token_lens else 0,
        "seed": args.seed,
        "splits": {
            "train": _split_summary(train_recs),
            "validation": _split_summary(val_recs),
            "test": _split_summary(test_recs),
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
    (out_dir / "dataset_stats.json").write_text(json.dumps(stats, indent=2), encoding="utf-8")

    # Directly verify compatibility against kaggle_train_qlora.py --require-valid-json-output
    kt_train, kt_train_stats = kt.load_and_validate_jsonl(train_path, require_valid_json_output=True)
    kt_val, kt_val_stats = kt.load_and_validate_jsonl(val_path, require_valid_json_output=True)
    kt_test, kt_test_stats = kt.load_and_validate_jsonl(test_path, require_valid_json_output=True)
    _, _, kt_split_manifest = kt.build_train_eval_splits(
        train_records=kt_train,
        eval_records=kt_val,
        seed=args.seed,
        drop_overlap=False,
    )

    validation_report = {
        "compatible_with_kaggle_train_qlora": True,
        "schema_fields_verified": sorted(EXPECTED_FIELDS),
        "train_check": kt_train_stats,
        "validation_check": kt_val_stats,
        "test_check": kt_test_stats,
        "kaggle_trainer_split_manifest": kt_split_manifest,
        "note": (
            "PASS: train.jsonl, validation.jsonl, and test.jsonl all passed "
            "kaggle_train_qlora.load_and_validate_jsonl(require_valid_json_output=True) "
            "with zero leakage. Never pass test.jsonl to training."
        ),
    }
    (out_dir / "validation_report.json").write_text(json.dumps(validation_report, indent=2), encoding="utf-8")

    print(json.dumps({
        "output_dir": str(out_dir),
        "total_examples": stats["total_examples"],
        "positive": stats["positive_examples"],
        "negative": stats["negative_examples"],
        "duplicates_removed": stats["duplicate_count"],
        "invalid_examples": stats["invalid_examples_count"],
        "avg_token_length": stats["avg_token_length"],
        "split_sizes": {
            "train": len(train_recs),
            "validation": len(val_recs),
            "test": len(test_recs),
        },
        "kaggle_compatible": validation_report["compatible_with_kaggle_train_qlora"],
    }, indent=2))


if __name__ == "__main__":
    main()
