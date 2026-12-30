#!/usr/bin/env python3
"""Baseline evaluator for CodeSarthi Task 2 Review Benchmark (task2-bench-v1.0.0).

Imports existing V2 (`engine/codesarthi_engine.py`) and V3 (`engine/codesarthi_v3.py`)
engines strictly read-only — zero modifications to V1/V2/V3 engine architecture.

Never claims an LLM baseline or unavailable static analyzer ran when absent on the host.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parent.parent.parent
ENGINE_DIR = ROOT / "engine"
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

import codesarthi_engine as v2  # noqa: E402
import codesarthi_v3 as v3  # noqa: E402

BENCH_DIR = Path(__file__).resolve().parent / "benchmarks" / "task2_v1"
BENCH_PATH = BENCH_DIR / "benchmark_100.jsonl"
OUT_PATH = BENCH_DIR / "baseline_results.json"

CATEGORIES = ("security", "correctness", "performance", "reliability", "maintainability")


def _safe_div(num: float, den: float) -> float:
    return round(num / den, 4) if den else 0.0


def _compute_prf(tp: int, tn: int, fp: int, fn: int) -> dict[str, Any]:
    p = _safe_div(tp, tp + fp)
    r = _safe_div(tp, tp + fn)
    f1 = _safe_div(2 * p * r, p + r)
    far = _safe_div(fp, fp + tn)
    return {
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "precision": p,
        "recall": r,
        "f1": f1,
        "false_alarm_rate": far,
    }


def _evaluate_system(
    system_name: str,
    items: list[dict[str, Any]],
    runner: Callable[[dict[str, Any]], dict[str, Any]],
    require_v3_schema: bool,
) -> dict[str, Any]:
    tp = tn = fp = fn = 0
    loc_hits = 0
    total_findings = 0
    schema_ok = 0
    total_lat_ms = 0.0
    total_tokens = 0

    cat_counts: dict[str, dict[str, int]] = {
        cat: {"tp": 0, "tn": 0, "fp": 0, "fn": 0} for cat in CATEGORIES
    }
    origin_counts: dict[str, dict[str, int]] = {}
    slice_counts: dict[str, dict[str, int]] = {
        "multi_file": {"tp": 0, "tn": 0, "fp": 0, "fn": 0},
        "cross_file_defect": {"tp": 0, "tn": 0, "fp": 0, "fn": 0},
    }
    fn_samples: list[dict[str, Any]] = []
    fp_samples: list[dict[str, Any]] = []

    for item in items:
        cat = str(item["category"])
        origin = str(item["origin_type"])
        cat_counts.setdefault(cat, {"tp": 0, "tn": 0, "fp": 0, "fn": 0})
        origin_counts.setdefault(origin, {"tp": 0, "tn": 0, "fp": 0, "fn": 0})

        t0 = time.monotonic()
        res = runner(item)
        elapsed_ms = float(res.get("latency_ms") or ((time.monotonic() - t0) * 1000))
        total_lat_ms += elapsed_ms
        total_tokens += int((res.get("context") or {}).get("total_tokens") or 0)

        findings = res.get("kept_findings") or []
        for f in findings:
            total_findings += 1
            if v3._check_finding_schema(f, require_v3=require_v3_schema):
                schema_ok += 1

        if item["is_defective"]:
            gt = item["expected_findings"][0]
            if findings:
                tp += 1
                cat_counts[cat]["tp"] += 1
                origin_counts[origin]["tp"] += 1
                if item.get("is_multi_file"):
                    slice_counts["multi_file"]["tp"] += 1
                if item.get("cross_file_defect"):
                    slice_counts["cross_file_defect"]["tp"] += 1
                if any(
                    Path(str(f.get("file", ""))).as_posix() == Path(str(gt["file"])).as_posix()
                    and abs(int(f.get("line", 0)) - int(gt["line"])) <= 5
                    for f in findings
                ):
                    loc_hits += 1
            else:
                fn += 1
                cat_counts[cat]["fn"] += 1
                origin_counts[origin]["fn"] += 1
                if item.get("is_multi_file"):
                    slice_counts["multi_file"]["fn"] += 1
                if item.get("cross_file_defect"):
                    slice_counts["cross_file_defect"]["fn"] += 1
                fn_samples.append({
                    "id": item["id"],
                    "category": cat,
                    "file": gt["file"],
                    "line": gt["line"],
                    "issue": gt["issue"],
                    "tags": item.get("tags", []),
                })
        else:
            if findings:
                fp += 1
                cat_counts[cat]["fp"] += 1
                origin_counts[origin]["fp"] += 1
                if item.get("is_multi_file"):
                    slice_counts["multi_file"]["fp"] += 1
                fp_samples.append({
                    "id": item["id"],
                    "category": cat,
                    "file": item["file"],
                    "reported_issues": [f.get("issue") for f in findings[:2]],
                })
            else:
                tn += 1
                cat_counts[cat]["tn"] += 1
                origin_counts[origin]["tn"] += 1
                if item.get("is_multi_file"):
                    slice_counts["multi_file"]["tn"] += 1

    overall = _compute_prf(tp, tn, fp, fn)
    return {
        "system": system_name,
        "status": "executed",
        "total_items": len(items),
        **overall,
        "localization_accuracy": _safe_div(loc_hits, tp),
        "schema_compliance": _safe_div(schema_ok, total_findings) if total_findings else 1.0,
        "total_findings_emitted": total_findings,
        "avg_latency_ms": round(total_lat_ms / len(items), 2) if items else 0.0,
        "avg_tokens": round(total_tokens / len(items), 1) if items else 0.0,
        "by_category": {
            cat: _compute_prf(c["tp"], c["tn"], c["fp"], c["fn"]) for cat, c in cat_counts.items()
        },
        "by_origin": {
            orig: _compute_prf(c["tp"], c["tn"], c["fp"], c["fn"]) for orig, c in origin_counts.items()
        },
        "by_slice": {
            sl: _compute_prf(c["tp"], c["tn"], c["fp"], c["fn"]) for sl, c in slice_counts.items()
        },
        "fn_count": len(fn_samples),
        "fp_count": len(fp_samples),
        "fn_samples": fn_samples[:10],
        "fp_samples": fp_samples[:10],
    }


def main() -> None:
    items = [json.loads(l) for l in BENCH_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    model_provider = str(os.getenv("MODEL_PROVIDER") or "ast_only").strip().lower()

    def run_v2_static(item: dict[str, Any]) -> dict[str, Any]:
        return v2.handle_review({
            "files": item.get("files") or {},
            "diff": item.get("diff") or "",
            "chunks": [],
            "graph": {"nodes": [], "edges": []},
            "strategy": "diff",
            "max_tokens": 2048,
            "min_confidence": 0.65,
            "min_severity": "low",
            "require_evidence": True,
        })

    def run_v2_graph(item: dict[str, Any]) -> dict[str, Any]:
        return v2.handle_review({
            "files": item.get("files") or {},
            "diff": item.get("diff") or "",
            "chunks": item.get("chunks") or [],
            "graph": item.get("graph") or {"nodes": [], "edges": []},
            "strategy": "graph",
            "max_tokens": 4096,
            "min_confidence": 0.65,
            "min_severity": "low",
            "require_evidence": True,
        })

    def run_v3_combined(item: dict[str, Any]) -> dict[str, Any]:
        return v3.handle_review_v3({
            "files": item.get("files") or {},
            "diff": item.get("diff") or "",
            "chunks": item.get("chunks") or [],
            "graph": item.get("graph") or {"nodes": [], "edges": []},
            "strategy": "combined",
            "max_tokens": 4096,
            "min_confidence": 0.65,
            "min_severity": "low",
            "require_evidence": True,
        })

    executed = [
        _evaluate_system("V2 Static (diff-only)", items, run_v2_static, False),
        _evaluate_system("V2 Engine (graph-aware)", items, run_v2_graph, False),
        _evaluate_system("V3 Engine (multi-layer + validator)", items, run_v3_combined, True),
    ]

    unavailable_baselines = [
        {
            "system": "Ruff Static Linter",
            "status": "available" if shutil.which("ruff") else "not_run",
            "reason": "Installed on host" if shutil.which("ruff") else "ruff binary is not installed in this host container.",
        },
        {
            "system": "Bandit Security Scanner",
            "status": "available" if shutil.which("bandit") else "not_run",
            "reason": "Installed on host" if shutil.which("bandit") else "bandit binary is not installed in this host container.",
        },
        {
            "system": "Untuned Base LLM (Qwen2.5-Coder-7B-Instruct)",
            "status": "not_run",
            "reason": f"MODEL_PROVIDER={model_provider}; no local GPU/PyTorch weights or LLM endpoint are attached in this host. No LLM baseline was executed or fabricated.",
        },
        {
            "system": "Fine-Tuned QLoRA Adapter (V1/V2)",
            "status": "not_run",
            "reason": f"MODEL_PROVIDER={model_provider}; QLoRA adapter requires a GPU runtime (e.g. Kaggle T4) to execute.",
        },
    ]

    results = {
        "benchmark_version": "task2-bench-v1.0.0",
        "benchmark_path": str(BENCH_PATH.relative_to(ROOT)),
        "item_count": len(items),
        "defective_count": sum(1 for i in items if i["is_defective"]),
        "clean_count": sum(1 for i in items if not i["is_defective"]),
        "runtime_environment": {
            "model_provider": model_provider,
            "ruff_available": bool(shutil.which("ruff")),
            "bandit_available": bool(shutil.which("bandit")),
            "docker_available": bool(shutil.which("docker")),
            "pytest_available": bool(shutil.which("pytest")),
            "llm_baseline_executed": False,
        },
        "executed_baselines": executed,
        "unavailable_baselines": unavailable_baselines,
    }
    OUT_PATH.write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")

    # Compact console summary
    summary = {
        "benchmark_version": results["benchmark_version"],
        "runtime_environment": results["runtime_environment"],
        "overall": [
            {k: s[k] for k in ("system", "tp", "tn", "fp", "fn", "precision", "recall", "f1", "false_alarm_rate", "localization_accuracy", "schema_compliance", "avg_latency_ms", "avg_tokens")}
            for s in executed
        ],
        "v3_by_category": executed[2]["by_category"],
        "v3_by_origin": executed[2]["by_origin"],
        "v3_by_slice": executed[2]["by_slice"],
    }
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
