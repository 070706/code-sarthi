#!/usr/bin/env python3
"""Reproducible Task 3 Context Retrieval comparison across diff, similarity, graph, and combined.

Uses:
  - `codesarthi/evaluation/benchmarks/task2_v1/benchmark_100.jsonl` (unchanged)
  - Existing Tree-sitter WebAssembly parser (`server/treeSitterParser.ts`) for non-Python files
  - Existing Python AST parser + dependency graph builder (`engine/codesarthi_engine.py`, read-only)
  - Existing persisted vector indexes (`.codesarthi_data/faiss_indexes/`, read-only with SHA-256 proof)
  - Task 3 context retrieval + V3 review engine (`engine/codesarthi_context_v3.py`, read-only)
"""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent.parent
ENGINE_DIR = ROOT / "engine"
if str(ENGINE_DIR) not in sys.path:
    sys.path.insert(0, str(ENGINE_DIR))

import codesarthi_context_v3 as ctx3  # noqa: E402
import codesarthi_engine as v2  # noqa: E402

BENCH_PATH = ROOT / "codesarthi" / "evaluation" / "benchmarks" / "task2_v1" / "benchmark_100.jsonl"
OUT_DIR = ROOT / "codesarthi" / "evaluation" / "benchmarks" / "task3_context"
FAISS_DIR = ROOT / ".codesarthi_data" / "faiss_indexes"

# Realistic unrelated distractor files injected into every benchmark workspace
# to measure whether each strategy avoids unrelated repository context.
DISTRACTOR_FILES: dict[str, str] = {
    "unrelated/weather_widget.py": (
        "def format_forecast_banner(city_name: str, temp_celsius: float) -> str:\n"
        "    return f'{city_name}: {temp_celsius:.1f}C sunny skies'\n"
    ),
    "unrelated/color_palette.py": (
        "class ThemePalette:\n"
        "    def primary_hex(self) -> str:\n"
        "        return '#1e293b'\n"
    ),
    "unrelated/office_config.json": (
        '{"cafeteria_hours": "08:00-16:00", "parking_floors": 4}\n'
    ),
}
DISTRACTOR_PATHS = set(DISTRACTOR_FILES.keys())


def _hash_dir(directory: Path) -> dict[str, str]:
    if not directory.exists():
        return {}
    return {
        p.name: hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(directory.iterdir())
        if p.is_file()
    }


def _parse_non_python_via_tree_sitter(non_py_files: dict[str, str]) -> dict[str, dict[str, Any]]:
    """Invoke the existing Tree-sitter WebAssembly parser (read-only) for non-Python files."""
    if not non_py_files:
        return {}
    js_script = """
import {initTreeSitter, parseWithTreeSitter} from './server/treeSitterParser';
let raw = '';
process.stdin.on('data', (c) => { raw += c; });
process.stdin.on('end', async () => {
  await initTreeSitter();
  const input = JSON.parse(raw);
  const out = {};
  for (const [fp, content] of Object.entries(input)) {
    out[fp] = await parseWithTreeSitter(fp, String(content), 'HEAD');
  }
  process.stdout.write(JSON.stringify(out));
});
"""
    proc = subprocess.run(
        ["npx", "tsx", "-e", js_script],
        input=json.dumps(non_py_files),
        text=True,
        capture_output=True,
        cwd=str(ROOT),
        timeout=60,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"Tree-sitter helper failed: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def _build_workspace_index(
    item: dict[str, Any],
    preparsed_non_py: dict[str, dict[str, Any]],
) -> tuple[dict[str, str], list[dict[str, Any]], dict[str, Any]]:
    """Build genuine chunks and dependency graph without modifying existing indexes."""
    # Start with benchmark files + unrelated distractor repository files
    ws_files: dict[str, str] = dict(item.get("files") or {})
    ws_files.update(DISTRACTOR_FILES)

    # If the benchmark item already ships exact verified chunks/graph (cross-file contract cases),
    # keep those exact chunks/edges and append parsed distractor chunks cleanly.
    if item.get("chunks") and item.get("graph") is not None:
        chunks: list[dict[str, Any]] = list(item["chunks"])
        for dfp, dcode in DISTRACTOR_FILES.items():
            if dfp.endswith(".py"):
                chunks.extend(v2.parse_python_source(dfp, dcode, "HEAD")["chunks"])
            else:
                chunks.append({
                    "chunk_id": f"{dfp}::office_config::1",
                    "file_path": dfp,
                    "symbol_name": "office_config",
                    "symbol_type": "module",
                    "start_line": 1,
                    "end_line": 1,
                    "code": dcode,
                    "commit_sha": "HEAD",
                })
        return ws_files, chunks, item["graph"]

    preparsed_list = [
        preparsed_non_py[fp]
        for fp in ws_files
        if fp in preparsed_non_py and preparsed_non_py[fp]
    ]
    raw_only = {fp: content for fp, content in ws_files.items() if fp not in preparsed_non_py}
    # NOTE: repository_id and index_dir are intentionally omitted so NO files are written!
    idx = v2.handle_index({
        "commit_sha": "HEAD",
        "files": raw_only,
        "preparsed_files": preparsed_list,
    })
    chunks = list(idx.get("chunks") or [])
    # Add JSON config distractor chunk so unrelated-config rejection is exercised
    for dfp, dcode in DISTRACTOR_FILES.items():
        if dfp.endswith(".json") and not any(c["file_path"] == dfp for c in chunks):
            chunks.append({
                "chunk_id": f"{dfp}::office_config::1",
                "file_path": dfp,
                "symbol_name": "office_config",
                "symbol_type": "module",
                "start_line": 1,
                "end_line": 1,
                "code": dcode,
                "commit_sha": "HEAD",
            })
    return ws_files, chunks, idx.get("graph") or {"nodes": [], "edges": []}


def _safe_div(a: float, b: float) -> float:
    return round(a / b, 4) if b else 0.0


def _evaluate_strategy(
    strategy: str,
    workspaces: list[tuple[dict[str, Any], dict[str, str], list[dict[str, Any]], dict[str, Any]]],
    max_tokens: int = 4096,
) -> dict[str, Any]:
    tp = tn = fp = fn = 0
    loc_hits = 0
    total_lat_ms = 0.0
    total_diff_tok = 0
    total_ret_tok = 0
    total_tok = 0
    total_chunks = 0
    dup_chunks_found = 0
    budget_ok = 0
    metadata_ok = 0
    distractor_chunks = 0
    distractor_items = 0
    layer_hits: dict[str, int] = {}
    cross_file_tp = 0
    cross_file_total = 0

    for item, ws_files, chunks, graph in workspaces:
        res = ctx3.handle_review_with_context_task3({
            "files": ws_files,
            "diff": item["diff"],
            "chunks": chunks,
            "graph": graph,
            "strategy": strategy,
            "max_tokens": max_tokens,
            "min_similarity": 0.25,
            "min_confidence": 0.65,
            "min_severity": "low",
        })
        ctx = res["context"]
        total_lat_ms += float(ctx["retrieval_latency_ms"])
        total_diff_tok += int(ctx["diff_tokens"])
        total_ret_tok += int(ctx["retrieved_tokens"])
        total_tok += int(ctx["total_tokens"])
        if ctx["budget_respected"]:
            budget_ok += 1

        sel = ctx["chunks"]
        total_chunks += len(sel)
        seen_ids: set[str] = set()
        item_has_distractor = False
        for c in sel:
            if c["chunk_id"] in seen_ids:
                dup_chunks_found += 1
            seen_ids.add(c["chunk_id"])
            if (
                c.get("file_path")
                and int(c.get("start_line") or 0) >= 1
                and int(c.get("end_line") or 0) >= int(c.get("start_line") or 0)
                and c.get("symbol_name")
            ):
                metadata_ok += 1
            if c.get("file_path") in DISTRACTOR_PATHS:
                distractor_chunks += 1
                item_has_distractor = True
        if item_has_distractor:
            distractor_items += 1
        for layer in ctx.get("context_layers") or []:
            layer_hits[layer] = layer_hits.get(layer, 0) + 1

        findings = res["kept_findings"]
        if item["is_defective"]:
            gt = item["expected_findings"][0]
            if item.get("cross_file_defect"):
                cross_file_total += 1
            if findings:
                tp += 1
                if item.get("cross_file_defect"):
                    cross_file_tp += 1
                if any(
                    Path(str(f.get("file", ""))).as_posix() == Path(str(gt["file"])).as_posix()
                    and abs(int(f.get("line", 0)) - int(gt["line"])) <= 5
                    for f in findings
                ):
                    loc_hits += 1
            else:
                fn += 1
        else:
            if findings:
                fp += 1
            else:
                tn += 1

    precision = _safe_div(tp, tp + fp)
    recall = _safe_div(tp, tp + fn)
    f1 = _safe_div(2 * precision * recall, precision + recall)
    far = _safe_div(fp, fp + tn)
    n = len(workspaces)

    return {
        "strategy": strategy,
        "max_tokens": max_tokens,
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_alarm_rate": far,
        "localization_accuracy": _safe_div(loc_hits, tp),
        "cross_file_recall": _safe_div(cross_file_tp, cross_file_total),
        "cross_file_detected": f"{cross_file_tp}/{cross_file_total}",
        "avg_retrieval_latency_ms": round(total_lat_ms / n, 3),
        "avg_diff_tokens": round(total_diff_tok / n, 1),
        "avg_retrieved_tokens": round(total_ret_tok / n, 1),
        "avg_total_tokens": round(total_tok / n, 1),
        "avg_chunks_retrieved": round(total_chunks / n, 2),
        "budget_compliance_rate": _safe_div(budget_ok, n),
        "duplicate_chunks_found": dup_chunks_found,
        "metadata_completeness_rate": _safe_div(metadata_ok, total_chunks) if total_chunks else 1.0,
        "unrelated_distractor_chunks": distractor_chunks,
        "unrelated_distractor_items": distractor_items,
        "layer_hit_counts": dict(sorted(layer_hits.items())),
    }


def _check_existing_persisted_indexes_readonly() -> list[dict[str, Any]]:
    """Query all existing persisted vector indexes strictly read-only."""
    if not FAISS_DIR.exists():
        return []
    results: list[dict[str, Any]] = []
    for meta_file in sorted(FAISS_DIR.glob("*.meta.json")):
        repo_id = meta_file.name.replace(".meta.json", "")
        vidx = v2.LocalVectorIndex(str(FAISS_DIR), repo_id, dimension=v2.VECTOR_DIM)
        loaded = vidx.load()
        if not loaded:
            continue
        hits = vidx.search("def authenticate user token session", top_k=5)
        results.append({
            "repository_id": repo_id,
            "backend": vidx.backend,
            "vector_count": len(vidx.entries_by_chunk),
            "sample_query_hits": len(hits),
            "top_hit_file": hits[0]["file_path"] if hits else None,
            "top_hit_score": hits[0]["score"] if hits else 0.0,
        })
    return results


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    before_hashes = _hash_dir(FAISS_DIR)

    items = [json.loads(l) for l in BENCH_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]

    # Collect unique non-Python files once and parse through existing Tree-sitter WASM parser
    non_py_map: dict[str, str] = {}
    for item in items:
        for fp, content in (item.get("files") or {}).items():
            if not fp.endswith((".py", ".json")):
                non_py_map[fp] = content
    preparsed_non_py = _parse_non_python_via_tree_sitter(non_py_map)

    workspaces = [
        (item, *_build_workspace_index(item, preparsed_non_py))
        for item in items
    ]

    strategies = [
        _evaluate_strategy(strat, workspaces, max_tokens=4096)
        for strat in ("diff", "similarity", "graph", "combined")
    ]

    budget_sweep = [
        _evaluate_strategy("combined", workspaces, max_tokens=b)
        for b in (512, 1024, 2048, 4096)
    ]

    readonly_index_checks = _check_existing_persisted_indexes_readonly()
    after_hashes = _hash_dir(FAISS_DIR)
    indexes_unchanged = before_hashes == after_hashes

    report = {
        "benchmark_path": str(BENCH_PATH.relative_to(ROOT)),
        "benchmark_items": len(items),
        "non_python_files_parsed_via_tree_sitter": len(preparsed_non_py),
        "distractor_files_injected": sorted(DISTRACTOR_PATHS),
        "persisted_indexes_unchanged": indexes_unchanged,
        "persisted_index_count": len(before_hashes) // 2,
        "readonly_index_checks": readonly_index_checks,
        "strategy_comparison": strategies,
        "token_budget_sweep_combined": budget_sweep,
    }
    out_file = OUT_DIR / "retrieval_comparison.json"
    out_file.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print(json.dumps({
        "persisted_indexes_unchanged": indexes_unchanged,
        "non_python_files_parsed_via_tree_sitter": len(preparsed_non_py),
        "strategy_comparison": [
            {k: s[k] for k in ("strategy", "tp", "tn", "fp", "fn", "precision", "recall", "f1", "cross_file_detected", "avg_retrieval_latency_ms", "avg_retrieved_tokens", "avg_total_tokens", "avg_chunks_retrieved", "duplicate_chunks_found", "unrelated_distractor_chunks", "budget_compliance_rate")}
            for s in strategies
        ],
        "token_budget_sweep_combined": [
            {k: s[k] for k in ("max_tokens", "avg_total_tokens", "avg_retrieved_tokens", "avg_chunks_retrieved", "budget_compliance_rate", "f1")}
            for s in budget_sweep
        ],
        "readonly_index_checks": readonly_index_checks,
    }, indent=2))


if __name__ == "__main__":
    main()
