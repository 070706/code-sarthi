# Task 3: Context Retrieval — Audit, Implementation & Comparison Report

## 1. Audit of Existing Retrieval Pipeline
Inspection of `engine/codesarthi_engine.py` (`retrieve_context`) and `engine/codesarthi_v3.py` (`retrieve_context_v3`) identified four concrete gaps:
1. **Parent classes were not explicitly retrieved** when a changed line fell inside a class method.
2. **Import-linked modules (`edge_type == "imports"`) were ignored** during graph traversal (only `calls` edges were followed).
3. **Config file matching was unscoped** (any file matching `config`/`settings`/`package.json` could be pulled even if unrelated to the changed module).
4. **Low similarity floor (`0.05` in V2, `0.20` in initial Task 3 run)** allowed short Python boilerplate tokens (`def`, `return`, `str`) to produce false feature-hash matches against unrelated distractor files (`4` distractor leaks at `0.20`).

## 2. Task 3 Implementation (Strictly Additive & Read-Only)
Created `/engine/codesarthi_context_v3.py` without modifying `engine/codesarthi_engine.py`, `engine/codesarthi_v3.py`, existing persisted indexes, or training models:
- **Priority-ordered context layers (`retrieve_context_task3`):**
  1. `enclosing_function` — functions/methods overlapping changed diff lines.
  2. `related_class` — parent/enclosing class definitions in the same file.
  3. `call_graph` — 1–2 hop callers and callees across verified `calls` edges.
  4. `related_import` — symbols from directly imported/importing repo files (`imports` edges).
  5. `covering_tests` — test files matching the changed module stem or directly importing the changed module.
  6. `related_config` — config files strictly in the same package directory, imported, or referenced by name.
  7. `vector_similarity` — read-only dense cosine search (`LocalVectorIndex.load()` only — never writes/syncs) with `DEFAULT_MIN_SIMILARITY = 0.25` and non-boilerplate domain-identifier overlap filtering (for scores `< 0.45`).
- **Safety invariants:** strict token budget (`max_tokens`), deduplication by both `chunk_id` and `(file_path, start_line, end_line)` span, and full metadata preservation (`file_path`, `symbol_name`, `symbol_type`, `start_line`, `end_line`, `layer`, `reason`, `score`, `tokens`, `commit_sha`).

## 3. Reproducible 4-Strategy Comparison (`task2-bench-v1.0.0`)
Executed via `python3 codesarthi/evaluation/evaluate_task3_retrieval.py`:
- **Benchmark:** `codesarthi/evaluation/benchmarks/task2_v1/benchmark_100.jsonl` (`100` items: `60` defective, `40` clean).
- **Parsing:** Python AST (`engine/codesarthi_engine.py`) for Python files + **existing Tree-sitter WebAssembly parser** (`server/treeSitterParser.ts`) for all `15` non-Python files (TypeScript/TSX, JavaScript, Java, Go, C).
- **Distractors injected into every workspace:** `unrelated/weather_widget.py`, `unrelated/color_palette.py`, `unrelated/office_config.json`.
- **Persisted index integrity:** SHA-256 of all 6 files in `.codesarthi_data/faiss_indexes/` matched identically before and after execution (`persisted_indexes_unchanged: true`).

| Strategy | TP | TN | FP | FN | Precision | Recall | F1 | Cross-File | Avg Latency (ms) | Avg Retrieved Tok | Avg Total Tok | Avg Chunks | Duplicates | Distractors | Budget OK | Metadata OK |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `diff` (diff-only) | 40 | 40 | 0 | 20 | 1.0000 | 0.6667 | 0.8000 | 0/3 | 0.003 ms | 0.0 | 219.7 | 0.00 | 0 | 0 | 100% | 100% |
| `similarity` (dense cosine) | 40 | 40 | 0 | 20 | 1.0000 | 0.6667 | 0.8000 | 0/3 | 1.009 ms | 2.1 | 221.8 | 0.05 | 0 | 0 | 100% | 100% |
| `graph` (AST + call/import graph) | 43 | 40 | 0 | 17 | 1.0000 | 0.7167 | **0.8350** | **3/3** | 0.111 ms | 46.8 | 266.5 | 1.03 | 0 | 0 | 100% | 100% |
| **`combined` (graph + similarity)** | **43** | **40** | **0** | **17** | **1.0000** | **0.7167** | **0.8350** | **3/3** | 1.285 ms | 47.2 | 266.9 | 1.04 | **0** | **0** | **100%** | **100%** |

> **Impact of relevance gating (measured):** Lowering `min_similarity` to `0.20` without domain-identifier overlap caused `4` unrelated distractor chunks to leak into `similarity` and `combined` (`t2-def-007`, `t2-def-017`, `t2-def-057`). Raising to `0.25` + non-boilerplate domain token overlap reduced distractor leaks from **`4` → `0`** while preserving cross-file recall (`3/3`) and F1 (`0.8350`).

### Layer Hit Counts (across 100 benchmark items)
- `diff`: `changed_diff: 100`
- `similarity`: `changed_diff: 100`, `vector_similarity: 5`
- `graph`: `changed_diff: 100`, `enclosing_function: 99` (`t2-def-050` is an intentional `SyntaxError`), `call_graph: 4`
- `combined`: `changed_diff: 100`, `enclosing_function: 99`, `call_graph: 4`, `vector_similarity: 1`

### Token Budget Sweep (`combined`)
| `max_tokens` | Avg Total Tokens | Avg Retrieved Tokens | Avg Chunks | Budget Compliance | F1 |
|---:|---:|---:|---:|---:|---:|
| 512 | 254.9 | 47.2 | 1.04 | 100% | 0.8350 |
| 1024 | 266.9 | 47.2 | 1.04 | 100% | 0.8350 |
| 2048 | 266.9 | 47.2 | 1.04 | 100% | 0.8350 |
| 4096 | 266.9 | 47.2 | 1.04 | 100% | 0.8350 |

### Read-Only Existing Persisted Vector Index Checks
| Repository ID | Backend | Vectors | Query Hits | Top Hit | Score |
|---|---|---:|---:|---|---:|
| `repo_165ae1fc7a7a` | `local-dense-cosine (faiss-cpu not installed in host)` | 62 | 5 | `src/components/FileUpload.js` | 0.1305 |
| `repo_5058e3a221e3` | `local-dense-cosine (faiss-cpu not installed in host)` | 313 | 5 | `src/lib/utils.ts` | 0.2195 |
| `repo_780081d8c21a` | `local-dense-cosine (faiss-cpu not installed in host)` | 8 | 5 | `internal/update_existing_ppt_project.py` | 0.1059 |

## 4. Note on Host Embeddings & Cross-File Review
- Because native `faiss-cpu` and neural embedding models are not installed in this host, dense retrieval uses the existing persisted 384-dim feature-hashed float32 cosine fallback (`local-dense-cosine`).
- On `task2-bench-v1.0.0`, `graph` and `combined` raise recall from `0.6667` to `0.7167` (**+0.0350 F1**, **3/3** cross-file defects caught vs **0/3** for `diff` and `similarity`).

## 5. Reproducing Task 3 & Tests
```bash
python3 codesarthi/evaluation/evaluate_task3_retrieval.py
npx tsx server/__tests__/task3Context.test.ts
```
Raw JSON output: `codesarthi/evaluation/benchmarks/task3_context/retrieval_comparison.json`.
