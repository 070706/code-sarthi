"""Task 7: Full ablation suite (Static vs Base vs Tuned vs Full CodeSarthi).

Emits a Markdown and JSON ablation table plus a stratified 50-comment CSV template
ready for independent 2-developer usefulness ratings.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import tempfile
import time
from pathlib import Path
from typing import Any

from loguru import logger

from src.evaluation.benchmark import (
    BenchmarkScore,
    generate_synthetic_benchmark_100,
    load_benchmark,
    score_predictions,
)
from src.orchestration.workflow import CodeSarthiWorkflow
from src.retrieval.context_builder import build_context
from src.review.baselines import run_static_baselines, run_untuned_base_llm
from src.review.reviewer import CodeSarthiReviewer
from src.review.schemas import BenchmarkItem, ReviewFinding


def render_markdown_table(scores: list[BenchmarkScore]) -> str:
    """Format ablation metrics as a clean Markdown table."""
    lines = [
        "| System | Bug Recall | Precision | False Alarm Rate | TP / FN | FP / TN | Avg Latency (s) | Avg Tokens |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in scores:
        lines.append(
            f"| {s.system_name} | {s.bug_recall * 100:.1f}% | {s.precision * 100:.1f}% | "
            f"{s.false_alarm_rate * 100:.1f}% | {s.true_positives}/{s.false_negatives} | "
            f"{s.false_positives}/{s.true_negatives} | {s.avg_latency_seconds:.2f} | {s.avg_tokens:.0f} |"
        )
    return "\n".join(lines)


def export_human_eval_csv(
    findings_by_system: dict[str, list[tuple[str, ReviewFinding]]],
    output_path: str | Path,
    sample_size: int = 50,
    seed: int = 42,
) -> Path:
    """Export stratified 50-comment CSV for blind 2-developer usefulness ratings."""
    rng = random.Random(seed)
    pools = {name: list(entries) for name, entries in findings_by_system.items() if entries}
    selected: list[tuple[str, str, ReviewFinding]] = []

    if pools:
        system_names = sorted(pools.keys())
        per_system = max(1, sample_size // len(system_names))
        for name in system_names:
            pool = pools[name]
            rng.shuffle(pool)
            for item_id, finding in pool[:per_system]:
                selected.append((name, item_id, finding))

        remaining: list[tuple[str, str, ReviewFinding]] = []
        for name in system_names:
            for item_id, finding in pools[name][per_system:]:
                remaining.append((name, item_id, finding))
        rng.shuffle(remaining)
        selected.extend(remaining[: max(0, sample_size - len(selected))])

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "comment_id",
                "system",
                "benchmark_item_id",
                "file",
                "line",
                "severity",
                "confidence",
                "issue",
                "reason",
                "evidence",
                "dev1_useful_1to5",
                "dev1_actionable_yn",
                "dev1_notes",
                "dev2_useful_1to5",
                "dev2_actionable_yn",
                "dev2_notes",
            ]
        )
        for idx, (sys_name, item_id, f) in enumerate(selected[:sample_size], start=1):
            writer.writerow(
                [
                    f"CS-{idx:03d}",
                    sys_name,
                    item_id,
                    f.file,
                    f.line,
                    f.severity.value,
                    f"{f.confidence:.2f}",
                    f.issue,
                    f.reason,
                    f.evidence,
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            )
    logger.info("Exported {} stratified comments to {}", min(len(selected), sample_size), out)
    return out


def run_ablation_suite(
    benchmark_path: str | Path = "data/benchmark_100.jsonl",
    output_dir: str | Path = "outputs/evaluation",
    dry_run: bool = True,
    human_eval_sample_size: int = 50,
) -> dict[str, Any]:
    """Execute Static, Base LLM, Tuned LLM, and Full CodeSarthi across the benchmark."""
    bpath = Path(benchmark_path)
    items: list[BenchmarkItem] = (
        load_benchmark(bpath) if bpath.exists() else generate_synthetic_benchmark_100(bpath)
    )

    static_preds: dict[str, list[ReviewFinding]] = {}
    base_preds: dict[str, list[ReviewFinding]] = {}
    tuned_preds: dict[str, list[ReviewFinding]] = {}
    full_preds: dict[str, list[ReviewFinding]] = {}

    static_lat: dict[str, float] = {}
    base_lat: dict[str, float] = {}
    tuned_lat: dict[str, float] = {}
    full_lat: dict[str, float] = {}
    full_tok: dict[str, int] = {}
    base_tok: dict[str, int] = {}
    tuned_tok: dict[str, int] = {}

    tuned_reviewer = CodeSarthiReviewer(dry_run=dry_run)
    full_workflow = CodeSarthiWorkflow(reviewer=tuned_reviewer, enable_sandbox=False, dry_run=dry_run)

    for item in items:
        with tempfile.TemporaryDirectory(prefix="cs_eval_") as tmp:
            tmp_root = Path(tmp)
            for rel_path, content in item.files.items():
                dest = tmp_root / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(content, encoding="utf-8")

            # 1. Static Analysis (Ruff + Bandit)
            t0 = time.monotonic()
            py_files = [tmp_root / p for p in item.files if p.endswith(".py")]
            static_preds[item.item_id] = run_static_baselines(py_files, repo_root=tmp_root) if py_files else []
            static_lat[item.item_id] = time.monotonic() - t0

            # 2. Untuned Base LLM (diff-only)
            t0 = time.monotonic()
            diff_ctx = build_context(item.diff, strategy="diff", max_tokens=2048)
            base_preds[item.item_id] = run_untuned_base_llm(diff_ctx.rendered_prompt, item.diff, dry_run=dry_run)
            base_lat[item.item_id] = time.monotonic() - t0
            base_tok[item.item_id] = diff_ctx.used_tokens

            # 3. Tuned LLM (diff-only, no filter/sandbox)
            t0 = time.monotonic()
            tuned_ctx = build_context(item.diff, strategy="diff", max_tokens=2048)
            tuned_preds[item.item_id] = tuned_reviewer.review(tuned_ctx.rendered_prompt, diff=item.diff)
            tuned_lat[item.item_id] = time.monotonic() - t0
            tuned_tok[item.item_id] = tuned_ctx.used_tokens

            # 4. Full CodeSarthi (graph retrieval + LangGraph + NoiseFilter)
            state = full_workflow.run(
                diff=item.diff,
                repo_root=tmp_root,
                strategy="graph",
                max_tokens=4096,
                source_files=item.files,
            )
            full_preds[item.item_id] = state.get("final_findings", [])
            full_lat[item.item_id] = float(state.get("latency_seconds", 0.0))
            full_tok[item.item_id] = int(state.get("total_tokens", 0))

    scores = [
        score_predictions("Static Analysis (Ruff + Bandit)", items, static_preds, static_lat, {}),
        score_predictions("Base LLM (Qwen2.5-Coder, untuned)", items, base_preds, base_lat, base_tok),
        score_predictions("Tuned LLM (QLoRA, diff-only)", items, tuned_preds, tuned_lat, tuned_tok),
        score_predictions("Full CodeSarthi (Graph + Filter)", items, full_preds, full_lat, full_tok),
    ]

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    md_table = render_markdown_table(scores)
    (out_dir / "ablation_report.md").write_text(md_table + "\n", encoding="utf-8")
    (out_dir / "ablation_report.json").write_text(
        json.dumps([s.to_dict() for s in scores], indent=2),
        encoding="utf-8",
    )

    stratified_pools = {
        "static": [(iid, f) for iid, fs in static_preds.items() for f in fs],
        "base_llm": [(iid, f) for iid, fs in base_preds.items() for f in fs],
        "tuned_llm": [(iid, f) for iid, fs in tuned_preds.items() for f in fs],
        "codesarthi": [(iid, f) for iid, fs in full_preds.items() for f in fs],
    }
    csv_path = export_human_eval_csv(
        stratified_pools,
        out_dir / "human_eval_50_comments.csv",
        sample_size=human_eval_sample_size,
    )

    return {
        "markdown": md_table,
        "scores": [s.to_dict() for s in scores],
        "human_eval_csv": str(csv_path),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run full CodeSarthi ablation evaluation suite.")
    parser.add_argument("--benchmark", default="data/benchmark_100.jsonl")
    parser.add_argument("--output-dir", default="outputs/evaluation")
    parser.add_argument("--live", action="store_true", help="Disable dry-run mode and query configured LLM.")
    args = parser.parse_args()

    result = run_ablation_suite(
        benchmark_path=args.benchmark,
        output_dir=args.output_dir,
        dry_run=not args.live,
    )
    print(result["markdown"])
    print(f"\nExported CSV template: {result['human_eval_csv']}")
