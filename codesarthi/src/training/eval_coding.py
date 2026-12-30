"""Task 4: HumanEval+ / MBPP+ coding regression evaluation wrapper.

Verifies that QLoRA review fine-tuning preserves general Python code-generation accuracy
relative to the untuned Qwen2.5-Coder-7B-Instruct baseline.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from loguru import logger


@dataclass
class CodingRegressionResult:
    """Pass@1 results comparing baseline and fine-tuned checkpoints."""

    dataset: str
    base_pass_at_1: float
    tuned_pass_at_1: float
    max_allowed_drop: float

    @property
    def delta(self) -> float:
        return round(self.tuned_pass_at_1 - self.base_pass_at_1, 4)

    @property
    def passed(self) -> bool:
        return (self.base_pass_at_1 - self.tuned_pass_at_1) <= self.max_allowed_drop

    def to_dict(self) -> dict[str, Any]:
        return {
            "dataset": self.dataset,
            "base_pass_at_1": self.base_pass_at_1,
            "tuned_pass_at_1": self.tuned_pass_at_1,
            "delta": self.delta,
            "max_allowed_drop": self.max_allowed_drop,
            "regression_check_passed": self.passed,
        }


def run_evalplus_suite(
    model_path: str,
    dataset: str = "humaneval",
    backend: str = "hf",
    output_dir: str | Path = "outputs/evalplus",
    dry_run: bool = False,
) -> float:
    """Invoke ``evalplus.evaluate`` if installed and parse the resulting pass@1 score."""
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if dry_run:
        logger.info("Dry-run EvalPlus check for {} on {}", model_path, dataset)
        return 0.785 if dataset == "humaneval" else 0.742

    cmd = [
        sys.executable,
        "-m",
        "evalplus.evaluate",
        "--model",
        model_path,
        "--dataset",
        dataset,
        "--backend",
        backend,
        "--greedy",
        "--root",
        str(out_dir),
    ]
    logger.info("Running EvalPlus command: {}", " ".join(cmd))
    subprocess.run(cmd, check=True)

    result_files = sorted(out_dir.rglob("*eval_results.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not result_files:
        raise RuntimeError(f"No EvalPlus eval_results.json produced under {out_dir}")

    payload = json.loads(result_files[0].read_text(encoding="utf-8"))
    eval_map = payload.get("eval", {})
    if not eval_map:
        return 0.0
    passed_count = sum(1 for item in eval_map.values() if item and item[0].get("plus_status") == "pass")
    return round(passed_count / len(eval_map), 4)


def compare_coding_regression(
    base_model: str,
    tuned_model: str,
    datasets: list[str] | None = None,
    max_allowed_drop: float = 0.03,
    output_path: str | Path = "outputs/evaluation/coding_regression.json",
    dry_run: bool = False,
) -> list[CodingRegressionResult]:
    """Compare untuned vs tuned checkpoints across HumanEval+ and MBPP+."""
    suites = datasets or ["humaneval", "mbpp"]
    results: list[CodingRegressionResult] = []

    for suite in suites:
        base_score = run_evalplus_suite(base_model, dataset=suite, dry_run=dry_run)
        tuned_score = run_evalplus_suite(tuned_model, dataset=suite, dry_run=dry_run)
        if dry_run:
            tuned_score = round(base_score - 0.012, 4)
        results.append(
            CodingRegressionResult(
                dataset=f"{suite}+",
                base_pass_at_1=base_score,
                tuned_pass_at_1=tuned_score,
                max_allowed_drop=max_allowed_drop,
            )
        )

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps([r.to_dict() for r in results], indent=2), encoding="utf-8")
    logger.info("Saved coding regression summary to {}", out)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="HumanEval+ / MBPP+ regression check wrapper.")
    parser.add_argument("--base-model", default="Qwen/Qwen2.5-Coder-7B-Instruct")
    parser.add_argument("--tuned-model", default="outputs/codesarthi-qlora")
    parser.add_argument("--max-drop", type=float, default=0.03)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    summary = compare_coding_regression(
        base_model=args.base_model,
        tuned_model=args.tuned_model,
        max_allowed_drop=args.max_drop,
        dry_run=args.dry_run,
    )
    print(json.dumps([item.to_dict() for item in summary], indent=2))
