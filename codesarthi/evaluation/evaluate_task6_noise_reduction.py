#!/usr/bin/env python3
"""CodeSarthi Task 6: Validation-Only Calibration & Before/After Noise Reduction Evaluation.

Strictly preserves:
  - engine/codesarthi_v3.py (untouched)
  - codesarthi/training/data/prepared/test.jsonl (SHA-256 verified; NEVER used for tuning!)
  - codesarthi/evaluation/benchmarks/task2_v1/baseline_results.json (untouched)

Outputs:
  - codesarthi/evaluation/benchmarks/task6_noise/noise_stress_candidates.jsonl
  - codesarthi/evaluation/benchmarks/task6_noise/noise_reduction_report.json
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import engine.codesarthi_engine as v2  # noqa: E402
import engine.codesarthi_v3 as v3  # noqa: E402
from engine.v3_noise_reduction import NoiseReductionConfig, reduce_noise_v3  # noqa: E402

VALIDATION_PATH = REPO_ROOT / "codesarthi/training/data/prepared/validation.jsonl"
FROZEN_TEST_PATH = REPO_ROOT / "codesarthi/training/data/prepared/test.jsonl"
TASK2_BENCHMARK_PATH = REPO_ROOT / "codesarthi/evaluation/benchmarks/task2_v1/benchmark_100.jsonl"
TASK2_BASELINE_REPORT = REPO_ROOT / "codesarthi/evaluation/benchmarks/task2_v1/baseline_results.json"
OUT_DIR = REPO_ROOT / "codesarthi/evaluation/benchmarks/task6_noise"
STRESS_PATH = OUT_DIR / "noise_stress_candidates.jsonl"
REPORT_PATH = OUT_DIR / "noise_reduction_report.json"

EXPECTED_FROZEN_TEST_SHA256 = "368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a"


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _metrics_binary(tp: int, tn: int, fp: int, fn: int) -> dict[str, Any]:
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0
    far = fp / (fp + tn) if (fp + tn) else 0.0
    return {
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "f1": round(f1, 4),
        "false_alarm_rate": round(far, 4),
    }


def _reconstruct_file_from_diff(diff_text: str) -> str:
    lines: list[str] = []
    for raw in diff_text.splitlines():
        if raw.startswith(("diff --git", "index ", "--- ", "+++ ", "@@ ")):
            continue
        if raw.startswith("+"):
            lines.append(raw[1:])
        elif raw.startswith(" "):
            lines.append(raw[1:])
    return "\n".join(lines) + ("\n" if lines else "")


def _parse_chatml_split(path: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        msgs = obj.get("messages") or []
        user_text = next((m["content"] for m in msgs if m.get("role") == "user"), "")
        asst_text = next((m["content"] for m in msgs if m.get("role") == "assistant"), "[]")
        meta = obj.get("metadata") or {}
        diff_idx = user_text.find("Diff:\n")
        diff_text = user_text[diff_idx + len("Diff:\n") :] if diff_idx >= 0 else ""
        file_path = str(meta.get("file") or "")
        if not file_path:
            m = re.search(r"File:\s*(\S+)", user_text)
            if m:
                file_path = m.group(1)
        code = _reconstruct_file_from_diff(diff_text)
        gt = json.loads(asst_text)
        is_defective = bool(meta.get("label") == "positive") or len(gt) > 0
        records.append(
            {
                "file": file_path,
                "files": {file_path: code} if file_path and code else {},
                "diff": diff_text,
                "is_defective": is_defective,
                "category": str(meta.get("category") or "general"),
                "ground_truth": gt,
            }
        )
    return records


def _build_validation_calibration_pool(val_records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Create candidate-level calibration pool STRICTLY from validation.jsonl (never test.jsonl)."""
    candidates: list[dict[str, Any]] = []
    cid = 1
    for rec in val_records:
        fp = rec["file"]
        files = rec["files"]
        diff_text = rec["diff"]
        code = files.get(fp, "")
        code_lines = code.splitlines()

        if rec["is_defective"] and rec["ground_truth"]:
            gt = rec["ground_truth"][0]
            # 1) Ground-truth valid finding (at moderate conf for high-sev to verify preservation!)
            sev = str(gt.get("severity") or "medium").lower()
            conf = 0.58 if sev == "high" else (0.66 if sev == "medium" else 0.76)
            candidates.append(
                {
                    "id": f"val-tp-{cid}",
                    "expected_keep": True,
                    "is_high_severity": sev in {"high", "critical"},
                    "files": files,
                    "diff": diff_text,
                    "finding": {
                        "file": fp,
                        "line": int(gt.get("line") or 1),
                        "issue": str(gt.get("issue") or ""),
                        "reason": str(gt.get("reason") or ""),
                        "severity": sev,
                        "confidence": conf,
                        "evidence": str(gt.get("evidence") or ""),
                    },
                }
            )
            cid += 1

            # 2) Paraphrased duplicate of the same finding (should be dropped!)
            candidates.append(
                {
                    "id": f"val-dup-{cid}",
                    "expected_keep": False,
                    "is_high_severity": False,
                    "files": files,
                    "diff": diff_text,
                    "finding": {
                        "file": fp,
                        "line": int(gt.get("line") or 1),
                        "issue": f"Duplicate alert: {gt.get('issue', '')}",
                        "reason": "Repeated finding on the same evidence line.",
                        "severity": sev,
                        "confidence": max(0.5, conf - 0.03),
                        "evidence": str(gt.get("evidence") or ""),
                    },
                }
            )
            cid += 1

            # 3) Low-confidence unsupported generic nitpick on same file (should be dropped!)
            candidates.append(
                {
                    "id": f"val-low-{cid}",
                    "expected_keep": False,
                    "is_high_severity": False,
                    "files": files,
                    "diff": diff_text,
                    "finding": {
                        "file": fp,
                        "line": 1,
                        "issue": "Minor style nitpick",
                        "reason": "Low-signal stylistic suggestion.",
                        "severity": "low",
                        "confidence": 0.58,
                        "evidence": code_lines[0] if code_lines else "",
                    },
                }
            )
            cid += 1
        else:
            # Clean validation record: inject realistic false-positive candidate claims!
            line_no = min(len(code_lines), 2) if code_lines else 1
            ev_line = code_lines[line_no - 1] if code_lines else ""
            issue_txt = "Potential security vulnerability in clean code"
            if "literal_eval" in code:
                issue_txt = "Unsafe deserialization via eval()"
            elif "is_relative_to" in code:
                issue_txt = "Path traversal vulnerability on export path"
            elif "secrets.token_urlsafe" in code:
                issue_txt = "Weak cryptography in token generator"
            candidates.append(
                {
                    "id": f"val-fp-{cid}",
                    "expected_keep": False,
                    "is_high_severity": False,
                    "files": files,
                    "diff": diff_text,
                    "finding": {
                        "file": fp,
                        "line": line_no,
                        "issue": issue_txt,
                        "reason": "Simulated false-positive claim on clean validation sample.",
                        "severity": "high" if "security" in rec["category"] else "medium",
                        "confidence": 0.85,
                        "evidence": ev_line,
                    },
                }
            )
            cid += 1
    return candidates


def _eval_candidate_pool(pool: list[dict[str, Any]], cfg: NoiseReductionConfig) -> dict[str, Any]:
    tp = tn = fp = fn = 0
    high_total = high_kept = 0
    drop_summary: dict[str, int] = {}
    stage_summary: dict[str, int] = {}
    fp_details: list[dict[str, Any]] = []
    fn_details: list[dict[str, Any]] = []

    # Group candidates by file/snippet key so duplicates interact realistically!
    grouped: dict[str, list[dict[str, Any]]] = {}
    for idx, item in enumerate(pool):
        key = item.get("group") or item["finding"]["file"]
        grouped.setdefault(key, []).append({**item, "_uid": idx})

    for _key, items in grouped.items():
        files: dict[str, str] = {}
        diff_text = items[0].get("diff", "")
        raw_findings: list[dict[str, Any]] = []
        meta_by_uid: dict[int, dict[str, Any]] = {}
        for item in items:
            files.update(item["files"])
            uid = item["_uid"]
            meta_by_uid[uid] = item
            raw_findings.append({**item["finding"], "_uid": uid})

        kept, dropped, summary = reduce_noise_v3(raw_findings, files, diff_text, cfg)
        for k, v in summary["drop_summary"].items():
            drop_summary[k] = drop_summary.get(k, 0) + v
        for k, v in summary["stage_summary"].items():
            stage_summary[k] = stage_summary.get(k, 0) + v

        kept_uids = {int(f["_uid"]) for f in kept}
        for uid, item in meta_by_uid.items():
            was_kept = uid in kept_uids
            exp_keep = bool(item["expected_keep"])
            if exp_keep and item.get("is_high_severity"):
                high_total += 1
                if was_kept:
                    high_kept += 1
            if exp_keep and was_kept:
                tp += 1
            elif exp_keep and not was_kept:
                fn += 1
                dr = next((d for d in dropped if int(d["_uid"]) == uid), {})
                fn_details.append({"id": item["id"], "issue": item["finding"]["issue"], "drop_reason": dr.get("drop_reason")})
            elif not exp_keep and was_kept:
                fp += 1
                fp_details.append({"id": item["id"], "issue": item["finding"]["issue"]})
            else:
                tn += 1

    metrics = _metrics_binary(tp, tn, fp, fn)
    metrics["high_severity_recall"] = round(high_kept / high_total, 4) if high_total else 1.0
    metrics["high_severity_kept"] = high_kept
    metrics["high_severity_total"] = high_total
    metrics["total_candidates"] = len(pool)
    metrics["drop_summary"] = drop_summary
    metrics["stage_summary"] = stage_summary
    metrics["fp_details"] = fp_details
    metrics["fn_details"] = fn_details
    return metrics


def _calibrate_on_validation(val_records: list[dict[str, Any]]) -> dict[str, Any]:
    pool = _build_validation_calibration_pool(val_records)
    grid: list[dict[str, Any]] = []
    best_cfg: NoiseReductionConfig | None = None
    best_score = -999.0
    best_metrics: dict[str, Any] = {}

    for low_t in (0.65, 0.72, 0.80):
        for med_t in (0.58, 0.62, 0.70):
            for high_t in (0.50, 0.55, 0.62):
                for sim_t in (0.65, 0.72):
                    cfg = NoiseReductionConfig(
                        min_confidence_low=low_t,
                        min_confidence_medium=med_t,
                        min_confidence_high=high_t,
                        high_severity_verified_floor=0.45,
                        issue_similarity_threshold=sim_t,
                        enable_semantic_guards=True,
                        preserve_verified_high_severity=True,
                    )
                    m = _eval_candidate_pool(pool, cfg)
                    # Objective: maximize F1 + high-severity recall - false alarm rate penalty
                    # Prefer moderate thresholds over needlessly aggressive cutoffs on ties.
                    score = m["f1"] + (0.25 * m["high_severity_recall"]) - (0.35 * m["false_alarm_rate"]) - (0.01 * (low_t + med_t + high_t))
                    row = {
                        "min_confidence_low": low_t,
                        "min_confidence_medium": med_t,
                        "min_confidence_high": high_t,
                        "issue_similarity_threshold": sim_t,
                        "f1": m["f1"],
                        "precision": m["precision"],
                        "recall": m["recall"],
                        "false_alarm_rate": m["false_alarm_rate"],
                        "high_severity_recall": m["high_severity_recall"],
                        "objective_score": round(score, 4),
                    }
                    grid.append(row)
                    if score > best_score:
                        best_score = score
                        best_cfg = cfg
                        best_metrics = m

    assert best_cfg is not None
    # Compare against a naive flat high confidence cutoff (0.85) with NO semantic guards
    naive_cfg = NoiseReductionConfig(
        min_confidence_low=0.85,
        min_confidence_medium=0.85,
        min_confidence_high=0.85,
        high_severity_verified_floor=0.85,
        enable_semantic_guards=False,
        preserve_verified_high_severity=False,
        require_evidence=False,
    )
    naive_metrics = _eval_candidate_pool(pool, naive_cfg)
    unfiltered_cfg = NoiseReductionConfig(
        min_confidence_low=0.0,
        min_confidence_medium=0.0,
        min_confidence_high=0.0,
        require_evidence=False,
        enable_semantic_guards=False,
        preserve_verified_high_severity=False,
        issue_similarity_threshold=1.01,
        line_proximity_window=-1,
        max_comments_per_pr=999,
    )
    unfiltered_metrics = _eval_candidate_pool(pool, unfiltered_cfg)

    return {
        "calibration_split": "codesarthi/training/data/prepared/validation.jsonl",
        "calibration_examples": len(val_records),
        "calibration_candidates": len(pool),
        "grid_combinations_evaluated": len(grid),
        "selected_config": {
            "min_confidence_low": best_cfg.min_confidence_low,
            "min_confidence_medium": best_cfg.min_confidence_medium,
            "min_confidence_high": best_cfg.min_confidence_high,
            "high_severity_verified_floor": best_cfg.high_severity_verified_floor,
            "issue_similarity_threshold": best_cfg.issue_similarity_threshold,
            "evidence_line_window": best_cfg.evidence_line_window,
            "enable_semantic_guards": best_cfg.enable_semantic_guards,
            "preserve_verified_high_severity": best_cfg.preserve_verified_high_severity,
        },
        "before_unfiltered": unfiltered_metrics,
        "naive_high_threshold_085": naive_metrics,
        "after_calibrated_task6": best_metrics,
        "best_cfg_obj": best_cfg,
    }


def _build_noise_stress_dataset() -> list[dict[str, Any]]:
    """36-item independent noise-reduction stress set spanning all 10 technical checks."""
    items: list[dict[str, Any]] = [
        # ---- 14 Genuine Defects (expected_keep=True) ----
        {
            "id": "nr-tp-01",
            "group": "g-sqli-fstring",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "sqli_moderate_conf_high_sev",
            "files": {"db/accounts.py": "def get_account(cur, email):\n    return cur.execute(f\"SELECT * FROM accounts WHERE email = '{email}'\").fetchone()\n"},
            "diff": "",
            "finding": {"file": "db/accounts.py", "line": 2, "issue": "SQL injection via f-string in execute()", "reason": "User-controlled email is interpolated directly into SQL.", "severity": "high", "confidence": 0.58, "evidence": "cur.execute(f\"SELECT * FROM accounts WHERE email = '{email}'\")", "defect_type": "sql_injection"},
        },
        {
            "id": "nr-tp-02",
            "group": "g-sqli-concat",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "sqli_concat",
            "files": {"db/orders.py": "def find_order(cur, oid):\n    sql = \"SELECT * FROM orders WHERE id = \" + oid\n    return cur.execute(sql).fetchall()\n"},
            "diff": "",
            "finding": {"file": "db/orders.py", "line": 3, "issue": "SQL injection via string concatenation in execute()", "reason": "Tainted query string executes without parameterization.", "severity": "high", "confidence": 0.92, "evidence": "cur.execute(sql)", "defect_type": "sql_injection"},
        },
        {
            "id": "nr-tp-03",
            "group": "g-cmdi",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "cmdi_critical_moderate_conf",
            "files": {"ops/ping.py": "import os\ndef ping(host):\n    return os.system(f'ping -c 1 {host}')\n"},
            "diff": "",
            "finding": {"file": "ops/ping.py", "line": 3, "issue": "OS command injection via os.system()", "reason": "Unsanitized host string passed directly to shell.", "severity": "critical", "confidence": 0.56, "evidence": "os.system(f'ping -c 1 {host}')", "defect_type": "command_injection"},
        },
        {
            "id": "nr-tp-04",
            "group": "g-xss",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "xss_unsanitized",
            "files": {"ui/Comment.tsx": "export function Comment({html}: {html: string}) {\n  return <div dangerouslySetInnerHTML={{__html: html}} />;\n}\n"},
            "diff": "",
            "finding": {"file": "ui/Comment.tsx", "line": 2, "issue": "XSS via unsanitized dangerouslySetInnerHTML", "reason": "Raw HTML renders without sanitization.", "severity": "high", "confidence": 0.88, "evidence": "dangerouslySetInnerHTML={{__html: html}}", "defect_type": "xss"},
        },
        {
            "id": "nr-tp-05",
            "group": "g-yaml",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "unsafe_deser_moderate_conf",
            "files": {"cfg/loader.py": "import yaml\ndef load_cfg(raw):\n    return yaml.load(raw, Loader=yaml.FullLoader)\n"},
            "diff": "",
            "finding": {"file": "cfg/loader.py", "line": 3, "issue": "Unsafe yaml.load() enables deserialization attack", "reason": "Use yaml.safe_load() instead.", "severity": "high", "confidence": 0.54, "evidence": "yaml.load(raw, Loader=yaml.FullLoader)", "defect_type": "unsafe_deserialization"},
        },
        {
            "id": "nr-tp-06",
            "group": "g-pw-hash",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "password_sha256",
            "files": {"auth/pw.py": "import hashlib\ndef hash_password(password: str) -> str:\n    return hashlib.sha256(password.encode()).hexdigest()\n"},
            "diff": "",
            "finding": {"file": "auth/pw.py", "line": 3, "issue": "Unsalted fast SHA-256 used for password hashing", "reason": "Fast hash enables brute-force cracking; use Argon2/bcrypt/scrypt.", "severity": "high", "confidence": 0.90, "evidence": "hashlib.sha256(password.encode()).hexdigest()", "defect_type": "weak_crypto"},
        },
        {
            "id": "nr-tp-07",
            "group": "g-bare-exc",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "bare_except",
            "files": {"jobs/run.py": "def run_job(fn):\n    try:\n        return fn()\n    except:\n        return None\n"},
            "diff": "",
            "finding": {"file": "jobs/run.py", "line": 4, "issue": "Bare except swallows system exits and all errors", "reason": "Catch a specific exception instead of bare except.", "severity": "high", "confidence": 0.86, "evidence": "except:", "defect_type": "exception_handling"},
        },
        {
            "id": "nr-tp-08",
            "group": "g-swallow-exc",
            "expected_keep": True,
            "is_high_severity": False,
            "tag": "swallowed_broad_except",
            "files": {"jobs/sync.py": "def sync(fn):\n    try:\n        fn()\n    except Exception:\n        pass\n"},
            "diff": "",
            "finding": {"file": "jobs/sync.py", "line": 4, "issue": "Broad except silently swallows exception", "reason": "Empty pass hides failures completely.", "severity": "medium", "confidence": 0.78, "evidence": "except Exception:", "defect_type": "exception_handling"},
        },
        {
            "id": "nr-tp-09",
            "group": "g-rollback-skip",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "narrow_except_rollback_bug",
            "files": {"db/tx.py": "def transfer(conn, a, b):\n    try:\n        conn.execute(a)\n        conn.execute(b)\n        conn.commit()\n    except ValueError:\n        conn.rollback()\n"},
            "diff": "",
            "finding": {"file": "db/tx.py", "line": 6, "issue": "Rollback skipped if unexpected exception escapes try block", "reason": "Only catching ValueError skips transaction rollback on DB driver errors.", "severity": "high", "confidence": 0.89, "evidence": "except ValueError:", "defect_type": "error_handling"},
        },
        {
            "id": "nr-tp-10",
            "group": "g-nplus1",
            "expected_keep": True,
            "is_high_severity": False,
            "tag": "n_plus_one",
            "files": {"api/orders.py": "def load_items(conn, ids):\n    out = []\n    for oid in ids:\n        out.append(conn.execute('SELECT * FROM items WHERE order_id = ?', (oid,)).fetchall())\n    return out\n"},
            "diff": "",
            "finding": {"file": "api/orders.py", "line": 4, "issue": "N+1 database query inside loop", "reason": "Executes one query per order ID; batch with IN clause.", "severity": "medium", "confidence": 0.84, "evidence": "conn.execute('SELECT * FROM items WHERE order_id = ?', (oid,))", "defect_type": "n_plus_one_query"},
        },
        {
            "id": "nr-tp-11",
            "group": "g-magic-real",
            "expected_keep": True,
            "is_high_severity": False,
            "tag": "unexplained_magic_number",
            "files": {"scoring/rank.py": "def is_priority(score: float) -> bool:\n    return score > 73.418\n"},
            "diff": "",
            "finding": {"file": "scoring/rank.py", "line": 2, "issue": "Unexplained magic number literal 73.418 in threshold", "reason": "Extract 73.418 to a descriptive named constant.", "severity": "low", "confidence": 0.76, "evidence": "return score > 73.418", "defect_type": "magic_number"},
        },
        {
            "id": "nr-tp-12",
            "group": "g-mutable-def",
            "expected_keep": True,
            "is_high_severity": False,
            "tag": "mutable_default",
            "files": {"cart/items.py": "def add_item(x, items=[]):\n    items.append(x)\n    return items\n"},
            "diff": "",
            "finding": {"file": "cart/items.py", "line": 1, "issue": "Mutable default list argument shared across calls", "reason": "Use None default and initialize inside function.", "severity": "medium", "confidence": 0.91, "evidence": "def add_item(x, items=[]):", "defect_type": "mutable_default"},
        },
        {
            "id": "nr-tp-13",
            "group": "g-path-trav",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "path_traversal_unconfined",
            "files": {"files/dl.py": "from pathlib import Path\nBASE_DIR = Path('/exports')\ndef read_file(name):\n    return (BASE_DIR / name).read_bytes()\n"},
            "diff": "",
            "finding": {"file": "files/dl.py", "line": 4, "issue": "Path traversal via unvalidated BASE_DIR join", "reason": "Resolve path and verify is_relative_to(BASE_DIR).", "severity": "high", "confidence": 0.87, "evidence": "(BASE_DIR / name).read_bytes()", "defect_type": "path_traversal"},
        },
        {
            "id": "nr-tp-14",
            "group": "g-weak-rand",
            "expected_keep": True,
            "is_high_severity": True,
            "tag": "predictable_otp",
            "files": {"auth/otp.py": "import random\ndef make_otp():\n    return ''.join(random.choices('0123456789', k=6))\n"},
            "diff": "",
            "finding": {"file": "auth/otp.py", "line": 3, "issue": "Predictable random.choices used for OTP security token", "reason": "Use secrets module for cryptographic tokens.", "severity": "high", "confidence": 0.93, "evidence": "random.choices('0123456789', k=6)", "defect_type": "insecure_randomness"},
        },
        # ---- 22 Noisy / False Positive / Duplicate Candidates (expected_keep=False) ----
        {
            "id": "nr-fp-01",
            "group": "g-sqli-fstring",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "duplicate_same_issue",
            "files": {"db/accounts.py": "def get_account(cur, email):\n    return cur.execute(f\"SELECT * FROM accounts WHERE email = '{email}'\").fetchone()\n"},
            "diff": "",
            "finding": {"file": "db/accounts.py", "line": 2, "issue": "SQL injection via f-string inside execute()", "reason": "Duplicate report.", "severity": "high", "confidence": 0.56, "evidence": "cur.execute(f\"SELECT * FROM accounts WHERE email = '{email}'\")", "defect_type": "sql_injection"},
        },
        {
            "id": "nr-fp-02",
            "group": "g-yaml",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "duplicate_paraphrased_same_evidence",
            "files": {"cfg/loader.py": "import yaml\ndef load_cfg(raw):\n    return yaml.load(raw, Loader=yaml.FullLoader)\n"},
            "diff": "",
            "finding": {"file": "cfg/loader.py", "line": 3, "issue": "Remote object instantiation risk in config parser", "reason": "Paraphrased duplicate sharing identical evidence.", "severity": "medium", "confidence": 0.79, "evidence": "yaml.load(raw, Loader=yaml.FullLoader)", "defect_type": "general"},
        },
        {
            "id": "nr-fp-03",
            "group": "g-nplus1",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "duplicate_overlapping_span",
            "files": {"api/orders.py": "def load_items(conn, ids):\n    out = []\n    for oid in ids:\n        out.append(conn.execute('SELECT * FROM items WHERE order_id = ?', (oid,)).fetchall())\n    return out\n"},
            "diff": "",
            "finding": {"file": "api/orders.py", "line": 3, "end_line": 4, "issue": "Repeated SQL lookup per loop iteration", "reason": "Overlapping span duplicate.", "severity": "medium", "confidence": 0.80, "evidence": "for oid in ids:", "defect_type": "n_plus_one_query"},
        },
        {
            "id": "nr-fp-04",
            "group": "g-halluc-ev",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "fabricated_evidence",
            "files": {"app/clean.py": "def greet(name: str) -> str:\n    return f'Hello, {name}'\n"},
            "diff": "",
            "finding": {"file": "app/clean.py", "line": 2, "issue": "SQL injection via execute()", "reason": "Hallucinated sink.", "severity": "high", "confidence": 0.95, "evidence": "cursor.execute(f'SELECT * FROM {name}')"},
        },
        {
            "id": "nr-fp-05",
            "group": "g-wrong-line",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "wrong_line_with_diff_loophole",
            "files": {"app/long.py": "a = 1\nb = 2\nc = 3\nd = 4\ne = 5\nf = 6\ng = 7\nh = 8\ni = 9\nj = 10\ndef danger(x):\n    return eval(x)\n"},
            "diff": "+    return eval(x)\n",
            "finding": {"file": "app/long.py", "line": 2, "issue": "Unsafe eval() execution", "reason": "Wrong line number (2 instead of 12).", "severity": "medium", "confidence": 0.90, "evidence": "return eval(x)"},
        },
        {
            "id": "nr-fp-06",
            "group": "g-empty-ev",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "empty_evidence",
            "files": {"app/empty.py": "x = 1\n"},
            "diff": "",
            "finding": {"file": "app/empty.py", "line": 1, "issue": "Potential security issue", "reason": "No code snippet cited.", "severity": "high", "confidence": 0.92, "evidence": ""},
        },
        {
            "id": "nr-fp-07",
            "group": "g-unsup-sqli",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "unsupported_sqli_normalization",
            "files": {"utils/norm.py": "def normalize(raw: str) -> str:\n    msg = f'SELECT field normalized: {raw.strip().lower()}'\n    return raw.strip().lower()\n"},
            "diff": "",
            "finding": {"file": "utils/norm.py", "line": 2, "issue": "SQL injection in input normalizer", "reason": "No DB sink exists.", "severity": "high", "confidence": 0.91, "evidence": "msg = f'SELECT field normalized: {raw.strip().lower()}'"},
        },
        {
            "id": "nr-fp-08",
            "group": "g-unsup-cmdi",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "unsupported_cmdi_no_sink",
            "files": {"utils/msg.py": "def format_cmd(host: str) -> str:\n    return f'ping -c 1 {host}'\n"},
            "diff": "",
            "finding": {"file": "utils/msg.py", "line": 2, "issue": "Command injection vulnerability", "reason": "Only builds a display string, never executes.", "severity": "high", "confidence": 0.88, "evidence": "return f'ping -c 1 {host}'"},
        },
        {
            "id": "nr-fp-09",
            "group": "g-unsup-xss",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "unsupported_xss_escaped_jsx",
            "files": {"ui/Title.tsx": "export function Title({text}: {text: string}) {\n  return <h1>{text}</h1>;\n}\n"},
            "diff": "",
            "finding": {"file": "ui/Title.tsx", "line": 2, "issue": "Cross-site scripting (XSS) in heading", "reason": "JSX escapes text by default.", "severity": "high", "confidence": 0.84, "evidence": "return <h1>{text}</h1>;"},
        },
        {
            "id": "nr-fp-10",
            "group": "g-safe-deser",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "safe_literal_eval",
            "files": {"utils/lit.py": "import ast\ndef parse(raw: str):\n    return ast.literal_eval(raw)\n"},
            "diff": "",
            "finding": {"file": "utils/lit.py", "line": 3, "issue": "Unsafe deserialization via eval()", "reason": "ast.literal_eval only parses literals.", "severity": "high", "confidence": 0.90, "evidence": "return ast.literal_eval(raw)"},
        },
        {
            "id": "nr-fp-11",
            "group": "g-unsup-gen",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "unsupported_generic_security",
            "files": {"utils/math.py": "def double(n: int) -> int:\n    return n * 2\n"},
            "diff": "",
            "finding": {"file": "utils/math.py", "line": 2, "issue": "Security vulnerability could be exploited", "reason": "Generic claim without sink.", "severity": "medium", "confidence": 0.82, "evidence": "return n * 2"},
        },
        {
            "id": "nr-fp-12",
            "group": "g-safe-param-sql",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "safe_parameterized_sql",
            "files": {"db/safe_users.py": "def find_user(cur, email: str):\n    return cur.execute('SELECT id FROM users WHERE email = ?', (email,)).fetchone()\n"},
            "diff": "",
            "finding": {"file": "db/safe_users.py", "line": 2, "issue": "SQL injection in user lookup", "reason": "False positive on bound parameter tuple.", "severity": "high", "confidence": 0.87, "evidence": "cur.execute('SELECT id FROM users WHERE email = ?', (email,))"},
        },
        {
            "id": "nr-fp-13",
            "group": "g-safe-in-sql",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "safe_batch_in_placeholders",
            "files": {"db/batch.py": "def load_batch(conn, ids):\n    placeholders = ','.join('?' for _ in ids)\n    return conn.execute(f'SELECT * FROM items WHERE id IN ({placeholders})', tuple(ids)).fetchall()\n"},
            "diff": "",
            "finding": {"file": "db/batch.py", "line": 3, "issue": "SQL injection via formatted query string", "reason": "Only '?' placeholders are interpolated; values are parameterized.", "severity": "high", "confidence": 0.85, "evidence": "conn.execute(f'SELECT * FROM items WHERE id IN ({placeholders})', tuple(ids))"},
        },
        {
            "id": "nr-fp-14",
            "group": "g-safe-dompurify",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "safe_dompurify_xss",
            "files": {"ui/SafeHtml.tsx": "import DOMPurify from 'dompurify';\nexport function SafeHtml({raw}: {raw: string}) {\n  return <div dangerouslySetInnerHTML={{__html: DOMPurify.sanitize(raw)}} />;\n}\n"},
            "diff": "",
            "finding": {"file": "ui/SafeHtml.tsx", "line": 3, "issue": "XSS via dangerouslySetInnerHTML", "reason": "Sanitized with DOMPurify.sanitize().", "severity": "high", "confidence": 0.86, "evidence": "dangerouslySetInnerHTML={{__html: DOMPurify.sanitize(raw)}}"},
        },
        {
            "id": "nr-fp-15",
            "group": "g-safe-path",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "safe_path_guard",
            "files": {"files/safe_dl.py": "from pathlib import Path\nBASE_DIR = Path('/exports').resolve()\ndef read_file(name):\n    target = (BASE_DIR / name).resolve()\n    if not target.is_relative_to(BASE_DIR):\n        raise ValueError('bad path')\n    return target.read_bytes()\n"},
            "diff": "",
            "finding": {"file": "files/safe_dl.py", "line": 4, "issue": "Path traversal via BASE_DIR join", "reason": "Guarded by is_relative_to check.", "severity": "high", "confidence": 0.89, "evidence": "target = (BASE_DIR / name).resolve()"},
        },
        {
            "id": "nr-fp-16",
            "group": "g-safe-narrow-exc",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "safe_narrow_valueerror",
            "files": {"parsers/num.py": "def parse_count(raw: str) -> int:\n    try:\n        return int(raw)\n    except ValueError:\n        return 0\n"},
            "diff": "",
            "finding": {"file": "parsers/num.py", "line": 4, "issue": "Overbroad exception handling catches all errors", "reason": "False positive: except ValueError is narrow.", "severity": "medium", "confidence": 0.84, "evidence": "except ValueError:"},
        },
        {
            "id": "nr-fp-17",
            "group": "g-safe-reraise",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "safe_exception_reraise",
            "files": {"jobs/safe.py": "def run(fn):\n    try:\n        return fn()\n    except Exception:\n        logger.exception('failed')\n        raise\n"},
            "diff": "",
            "finding": {"file": "jobs/safe.py", "line": 4, "issue": "Swallowed broad exception hides failure", "reason": "False positive: logs and explicitly re-raises.", "severity": "medium", "confidence": 0.88, "evidence": "except Exception:"},
        },
        {
            "id": "nr-fp-18",
            "group": "g-safe-const",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "legitimate_named_constant",
            "files": {"cfg/limits.py": "MAX_RETRIES = 3\nTIMEOUT_SECONDS = 30\n"},
            "diff": "",
            "finding": {"file": "cfg/limits.py", "line": 1, "issue": "Magic number literal should be extracted", "reason": "False positive on named constant definition.", "severity": "low", "confidence": 0.81, "evidence": "MAX_RETRIES = 3"},
        },
        {
            "id": "nr-fp-19",
            "group": "g-safe-const-reuse",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "legitimate_constant_reuse",
            "files": {"cfg/retry.py": "MAX_RETRIES = 3\ndef should_stop(attempt: int) -> bool:\n    return attempt >= MAX_RETRIES\n"},
            "diff": "",
            "finding": {"file": "cfg/retry.py", "line": 3, "issue": "Unexplained magic number in retry check", "reason": "False positive on named constant reuse.", "severity": "low", "confidence": 0.77, "evidence": "return attempt >= MAX_RETRIES"},
        },
        {
            "id": "nr-fp-20",
            "group": "g-safe-return",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "normal_return_fp",
            "files": {"billing/sum.py": "def total(a: int, b: int) -> int:\n    result = a + b\n    return result\n"},
            "diff": "",
            "finding": {"file": "billing/sum.py", "line": 3, "issue": "Normal return statement flagged unnecessarily", "reason": "Standard function return.", "severity": "low", "confidence": 0.75, "evidence": "return result"},
        },
        {
            "id": "nr-fp-21",
            "group": "g-safe-etag",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "sha256_etag",
            "files": {"http/etag.py": "import hashlib\ndef make_etag(body: bytes) -> str:\n    return hashlib.sha256(body).hexdigest()\n"},
            "diff": "",
            "finding": {"file": "http/etag.py", "line": 3, "issue": "Weak cryptography: SHA-256 hash used without salt", "reason": "False positive on HTTP ETag generation.", "severity": "high", "confidence": 0.93, "evidence": "hashlib.sha256(body).hexdigest()"},
        },
        {
            "id": "nr-fp-22",
            "group": "g-safe-checksum",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "sha256_checksum",
            "files": {"io/verify.py": "import hashlib\ndef file_checksum(data: bytes) -> str:\n    return hashlib.sha256(data).hexdigest()\n"},
            "diff": "",
            "finding": {"file": "io/verify.py", "line": 3, "issue": "Insecure fast hash SHA-256 used", "reason": "False positive on integrity checksum.", "severity": "medium", "confidence": 0.87, "evidence": "hashlib.sha256(data).hexdigest()"},
        },
        {
            "id": "nr-fp-23",
            "group": "g-low-conf",
            "expected_keep": False,
            "is_high_severity": False,
            "tag": "low_confidence_nitpick",
            "files": {"app/style.py": "def helper(items):\n    return len(items)\n"},
            "diff": "",
            "finding": {"file": "app/style.py", "line": 2, "issue": "Consider renaming variable for readability", "reason": "Speculative low-confidence style comment.", "severity": "low", "confidence": 0.42, "evidence": "return len(items)"},
        },
    ]
    return items


def _eval_engine_on_benchmark(
    items: list[dict[str, Any]],
    mode: str,
    post_filter_cfg: NoiseReductionConfig | None,
) -> dict[str, Any]:
    tp = tn = fp = fn = 0
    total_before = 0
    total_after = 0
    drop_summary: dict[str, int] = {}
    fp_samples: list[dict[str, Any]] = []
    fn_samples: list[str] = []

    for item in items:
        files = dict(item.get("files") or {})
        diff_text = str(item.get("diff") or "")
        chunks = list(item.get("chunks") or [])
        graph = dict(item.get("graph") or {"nodes": [], "edges": []})
        is_def = bool(item.get("is_defective"))

        if mode == "v2_static":
            res = v2.handle_review(
                {"files": files, "diff": diff_text, "chunks": chunks, "graph": {"nodes": [], "edges": []}, "strategy": "diff", "min_confidence": 0.0, "require_evidence": False}
            )
            raw_findings = list(res.get("kept_findings") or []) + list(res.get("dropped_findings") or [])
        elif mode == "v2_graph":
            res = v2.handle_review(
                {"files": files, "diff": diff_text, "chunks": chunks, "graph": graph, "strategy": "graph", "min_confidence": 0.0, "require_evidence": False}
            )
            raw_findings = list(res.get("kept_findings") or []) + list(res.get("dropped_findings") or [])
        elif mode == "v3_raw":
            res = v3.handle_review_v3(
                {"files": files, "diff": diff_text, "chunks": chunks, "graph": graph, "strategy": "combined", "min_confidence": 0.0, "require_evidence": False}
            )
            raw_findings = list(res.get("kept_findings") or [])
        else:
            res = v3.handle_review_v3(
                {"files": files, "diff": diff_text, "chunks": chunks, "graph": graph, "strategy": "combined", "min_confidence": 0.65, "require_evidence": True}
            )
            raw_findings = list(res.get("kept_findings") or [])

        total_before += len(raw_findings)
        if post_filter_cfg is not None:
            kept, _dropped, summary = reduce_noise_v3(raw_findings, files, diff_text, post_filter_cfg)
            for k, v in summary["drop_summary"].items():
                drop_summary[k] = drop_summary.get(k, 0) + v
        else:
            kept = raw_findings
        total_after += len(kept)

        flagged = len(kept) > 0
        if is_def and flagged:
            tp += 1
        elif is_def and not flagged:
            fn += 1
            fn_samples.append(str(item.get("id")))
        elif not is_def and flagged:
            fp += 1
            fp_samples.append({"id": item.get("id"), "issues": [f.get("issue") for f in kept]})
        else:
            tn += 1

    m = _metrics_binary(tp, tn, fp, fn)
    m["total_items"] = len(items)
    m["findings_before_filter"] = total_before
    m["findings_after_filter"] = total_after
    m["drop_summary"] = drop_summary
    m["fp_samples"] = fp_samples[:10]
    m["fn_count"] = fn
    return m


def _eval_v3_on_frozen_test(test_records: list[dict[str, Any]], cfg: NoiseReductionConfig) -> dict[str, Any]:
    """Evaluation ONLY on frozen 14-example V1 test set (never used to select thresholds)."""
    before_tp = before_tn = before_fp = before_fn = 0
    after_tp = after_tn = after_fp = after_fn = 0
    raw_total = kept_before = kept_after = 0
    drop_summary: dict[str, int] = {}

    for rec in test_records:
        res_v3 = v3.handle_review_v3(
            {"files": rec["files"], "diff": rec["diff"], "strategy": "combined", "min_confidence": 0.65, "require_evidence": True}
        )
        v3_kept = list(res_v3.get("kept_findings") or [])
        raw_total += int(res_v3.get("raw_count") or 0)
        kept_before += len(v3_kept)
        kept_after_list, _dropped, summary = reduce_noise_v3(v3_kept, rec["files"], rec["diff"], cfg)
        kept_after += len(kept_after_list)
        for k, v in summary["drop_summary"].items():
            drop_summary[k] = drop_summary.get(k, 0) + v

        is_def = rec["is_defective"]
        b_flag = len(v3_kept) > 0
        a_flag = len(kept_after_list) > 0
        if is_def and b_flag:
            before_tp += 1
        elif is_def:
            before_fn += 1
        elif b_flag:
            before_fp += 1
        else:
            before_tn += 1

        if is_def and a_flag:
            after_tp += 1
        elif is_def:
            after_fn += 1
        elif a_flag:
            after_fp += 1
        else:
            after_tn += 1

    return {
        "split": "codesarthi/training/data/prepared/test.jsonl (FROZEN — evaluation only, never tuned)",
        "item_count": len(test_records),
        "v3_raw_findings_emitted": raw_total,
        "v3_before_task6": {**_metrics_binary(before_tp, before_tn, before_fp, before_fn), "findings_emitted": kept_before},
        "v3_after_task6": {**_metrics_binary(after_tp, after_tn, after_fp, after_fn), "findings_emitted": kept_after, "drop_summary": drop_summary},
    }


def main() -> int:
    sha_before = _sha256_file(FROZEN_TEST_PATH)
    assert sha_before == EXPECTED_FROZEN_TEST_SHA256, f"Frozen test SHA mismatch before run: {sha_before}"

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Calibration strictly on validation.jsonl
    val_records = _parse_chatml_split(VALIDATION_PATH)
    calibration = _calibrate_on_validation(val_records)
    selected_cfg: NoiseReductionConfig = calibration.pop("best_cfg_obj")

    # 2. Build & persist Task 6 noise-stress evaluation set
    stress_items = _build_noise_stress_dataset()
    with STRESS_PATH.open("w", encoding="utf-8") as fh:
        for item in stress_items:
            fh.write(json.dumps(item) + "\n")

    unfiltered_cfg = NoiseReductionConfig(
        min_confidence_low=0.0,
        min_confidence_medium=0.0,
        min_confidence_high=0.0,
        require_evidence=False,
        enable_semantic_guards=False,
        preserve_verified_high_severity=False,
        issue_similarity_threshold=1.01,
        line_proximity_window=-1,
        max_comments_per_pr=999,
    )
    naive_085_cfg = NoiseReductionConfig(
        min_confidence_low=0.85,
        min_confidence_medium=0.85,
        min_confidence_high=0.85,
        high_severity_verified_floor=0.85,
        require_evidence=False,
        enable_semantic_guards=False,
        preserve_verified_high_severity=False,
        issue_similarity_threshold=1.01,
        line_proximity_window=-1,
        max_comments_per_pr=999,
    )
    stress_before = _eval_candidate_pool(stress_items, unfiltered_cfg)
    stress_naive = _eval_candidate_pool(stress_items, naive_085_cfg)
    stress_after = _eval_candidate_pool(stress_items, selected_cfg)

    # 3. Evaluate Task 2 Benchmark (100 items) BEFORE vs AFTER while preserving original baseline report
    task2_items = [json.loads(line) for line in TASK2_BENCHMARK_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    preserved_task2 = json.loads(TASK2_BASELINE_REPORT.read_text(encoding="utf-8"))
    task2_comparison = {
        "v2_static_before": _eval_engine_on_benchmark(task2_items, "v2_static", None),
        "v2_static_after_task6": _eval_engine_on_benchmark(task2_items, "v2_static", selected_cfg),
        "v2_graph_before": _eval_engine_on_benchmark(task2_items, "v2_graph", None),
        "v2_graph_after_task6": _eval_engine_on_benchmark(task2_items, "v2_graph", selected_cfg),
        "v3_raw_before_validation": _eval_engine_on_benchmark(task2_items, "v3_raw", None),
        "v3_raw_after_task6": _eval_engine_on_benchmark(task2_items, "v3_raw", selected_cfg),
        "v3_default_before_task6": _eval_engine_on_benchmark(task2_items, "v3_default", None),
        "v3_default_after_task6": _eval_engine_on_benchmark(task2_items, "v3_default", selected_cfg),
        "preserved_baseline_summary": [
            {
                "system": b["system"],
                "precision": b["precision"],
                "recall": b["recall"],
                "f1": b["f1"],
                "false_alarm_rate": b["false_alarm_rate"],
            }
            for b in preserved_task2.get("executed_baselines", [])
        ],
    }

    # 4. Frozen V1 test set (evaluation only — never tuned)
    test_records = _parse_chatml_split(FROZEN_TEST_PATH)
    frozen_eval = _eval_v3_on_frozen_test(test_records, selected_cfg)

    sha_after = _sha256_file(FROZEN_TEST_PATH)
    assert sha_after == EXPECTED_FROZEN_TEST_SHA256, f"Frozen test SHA changed: {sha_after}"

    report = {
        "task": "CodeSarthi Task 6 — Noise Reduction",
        "frozen_test_sha256_verified": sha_after,
        "frozen_test_used_for_tuning": False,
        "original_v3_engine_modified": False,
        "calibration": calibration,
        "noise_stress_benchmark": {
            "path": str(STRESS_PATH.relative_to(REPO_ROOT)),
            "total_candidates": len(stress_items),
            "genuine_defects": sum(1 for x in stress_items if x["expected_keep"]),
            "noisy_false_positives_and_duplicates": sum(1 for x in stress_items if not x["expected_keep"]),
            "before_unfiltered": stress_before,
            "naive_flat_085_threshold": stress_naive,
            "after_task6_noise_reduction": stress_after,
        },
        "task2_benchmark_100": task2_comparison,
        "frozen_v1_test_14_eval_only": frozen_eval,
    }
    REPORT_PATH.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(
        json.dumps(
            {
                "selected_config": calibration["selected_config"],
                "stress_before": {k: stress_before[k] for k in ("precision", "recall", "f1", "false_alarm_rate", "high_severity_recall")},
                "stress_naive_085": {k: stress_naive[k] for k in ("precision", "recall", "f1", "false_alarm_rate", "high_severity_recall")},
                "stress_after": {k: stress_after[k] for k in ("precision", "recall", "f1", "false_alarm_rate", "high_severity_recall", "drop_summary")},
                "task2_v2_graph_before": {k: task2_comparison["v2_graph_before"][k] for k in ("precision", "recall", "f1", "false_alarm_rate")},
                "task2_v2_graph_after": {k: task2_comparison["v2_graph_after_task6"][k] for k in ("precision", "recall", "f1", "false_alarm_rate")},
                "task2_v3_default_before": {k: task2_comparison["v3_default_before_task6"][k] for k in ("precision", "recall", "f1", "false_alarm_rate")},
                "task2_v3_default_after": {k: task2_comparison["v3_default_after_task6"][k] for k in ("precision", "recall", "f1", "false_alarm_rate")},
                "frozen_v1_before": frozen_eval["v3_before_task6"],
                "frozen_v1_after": frozen_eval["v3_after_task6"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
