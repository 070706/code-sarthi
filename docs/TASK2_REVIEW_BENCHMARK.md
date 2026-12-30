# Task 2: Review Benchmark (`task2-bench-v1.0.0`) & Baseline Evaluation Report

## 1. Overview & Deliverables
This deliverable completes **Task 2: Review Benchmark** as a separately versioned, strictly additive 100-example evaluation suite that preserves all existing CodeSarthi V1/V2/V3 files, adapters, Tree-sitter parsing, frozen test data, and persisted user state untouched.

### Delivered Artifacts
- **Versioned 100-example benchmark:** `codesarthi/evaluation/benchmarks/task2_v1/benchmark_100.jsonl`
  - SHA-256: `8476809632a1b6bf86b1df77b3256f4c52f3babaa5309ca9fdb967b9649432f4`
  - Deterministic builder: `codesarthi/evaluation/build_task2_benchmark.py`
- **Manifest & license documentation:**
  - `codesarthi/evaluation/benchmarks/task2_v1/manifest.json`
  - `codesarthi/evaluation/benchmarks/task2_v1/LICENSES.md`
- **Validation script & report:**
  - `codesarthi/evaluation/validate_task2_benchmark.py`
  - `codesarthi/evaluation/benchmarks/task2_v1/validation_report.json`
- **Evaluation script & raw results:**
  - `codesarthi/evaluation/evaluate_task2_benchmark.py`
  - `codesarthi/evaluation/benchmarks/task2_v1/baseline_results.json`
- **Preserved unchanged:**
  - Frozen 14-example V1 test set: `codesarthi/training/data/prepared/test.jsonl` (SHA-256 verified: `368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a`)
  - V3 adversarial benchmark: `codesarthi/evaluation/data/v3_adversarial_benchmark.jsonl`
  - V1/V2 training splits, V1/V2 adapters, `engine/codesarthi_engine.py`, `engine/codesarthi_v3.py`, Tree-sitter, and `.codesarthi_data/`.

## 2. Dataset Composition
- **Total:** `100` realistic pull-request code changes (`60` defective, `40` clean).
- **Ground-truth schema:**
  - Every defective example contains exact `file`, `line`, `category`, `issue`, `severity` (`low` | `medium` | `high` | `critical`), `reason`, and verbatim `evidence` (verified substring of the target file line).
  - Every clean example has `expected_findings: []`.
- **Category distribution:**

| Category | Defective | Clean | Total |
|---|---:|---:|---:|
| `security` | 14 | 8 | 22 |
| `correctness` | 14 | 8 | 22 |
| `performance` | 11 | 8 | 19 |
| `reliability` | 11 | 8 | 19 |
| `maintainability` | 10 | 8 | 18 |
| **Total** | **60** | **40** | **100** |

- **Language distribution:** Python (`85`), TypeScript/TSX (`7`), JavaScript (`3`), Go (`2`), C (`2`), Java (`1`).
- **Multi-file & cross-file cases:** `5` multi-file changes (`3` broken imported cross-file contracts + `2` clean cross-file cases including an unrelated same-name collision trap).
- **Origin & Licensing Breakdown:**
  - `synthetic` (`is_synthetic: true`): **90** project-authored changes (**CC0-1.0**).
  - `public_advisory_minimal` (`is_synthetic: false`): **10** minimal reproducible reconstructions of published permissive/public advisories (**MIT** PyYAML CVE-2017-18342 / CVE-2020-14343, **Apache-2.0** PyCQA Bandit B307/B605, **MITRE CWE Usage Terms** CWE-22/CWE-78/CWE-89/CWE-798). No fabricated upstream git commit SHAs are included.

## 3. Validation & Leakage Check Results
Executed via `python3 codesarthi/evaluation/validate_task2_benchmark.py` → **`status: "PASS"`** (`errors: []`, `warnings: []`).

| Check | Result |
|---|---|
| Total / Defective / Clean counts | 100 / 60 / 40 |
| Schema errors | `0` |
| Verbatim evidence errors | `0` |
| Provenance / license errors | `0` |
| Duplicate IDs / diffs / code | `0` / `0` / `0` |
| Exact leakage vs V1 & V2 train/val/test + V3 adversarial | `0` |
| File path overlap vs all 7 external datasets | `0` |
| High-Jaccard (`>= 0.85`) near-overlap vs all 7 external datasets | `0` |
| Frozen V1 `test.jsonl` SHA-256 intact | `true` |

## 4. Baseline Evaluation Results (Executed Live)
Executed via `python3 codesarthi/evaluation/evaluate_task2_benchmark.py`.

### Runtime Environment & Unavailable Baselines
- `MODEL_PROVIDER=ast_only` — **NO LLM baseline was executed or claimed.**
- `ruff`: not installed on host (`status: "not_run"`).
- `bandit`: not installed on host (`status: "not_run"`).
- `docker` / `pytest`: not installed on host.
- `Untuned Base LLM (Qwen2.5-Coder-7B-Instruct)`: `status: "not_run"` (no GPU/weights attached).
- `Fine-Tuned QLoRA Adapter (V1/V2)`: `status: "not_run"` (requires GPU host such as Kaggle T4).

### Overall Metrics (Executed Deterministic Engines)
| Baseline | TP | TN | FP | FN | Precision | Recall | F1 | FAR | Loc Acc | Schema | Avg Latency | Avg Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| V2 Static (diff-only) | 11 | 36 | 4 | 49 | 0.7333 | 0.1833 | 0.2933 | 0.1000 | 1.0000 | 1.0000 | 0.35 ms | 219.7 |
| V2 Engine (graph-aware) | 14 | 35 | 5 | 46 | 0.7368 | 0.2333 | 0.3544 | 0.1250 | 1.0000 | 1.0000 | 0.39 ms | 223.3 |
| **V3 Engine (multi-layer + validator)** | **43** | **40** | **0** | **17** | **1.0000** | **0.7167** | **0.8350** | **0.0000** | **1.0000** | **1.0000** | **0.76 ms** | **223.7** |

### Per-Category Breakdown

#### V2 Static (diff-only)
| Category | TP | TN | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `security` | 5 | 8 | 0 | 9 | 1.0000 | 0.3571 | 0.5263 |
| `correctness` | 3 | 7 | 1 | 11 | 0.7500 | 0.2143 | 0.3334 |
| `performance` | 0 | 7 | 1 | 11 | 0.0000 | 0.0000 | 0.0000 |
| `reliability` | 3 | 6 | 2 | 8 | 0.6000 | 0.2727 | 0.3750 |
| `maintainability` | 0 | 8 | 0 | 10 | 0.0000 | 0.0000 | 0.0000 |

#### V2 Engine (graph-aware)
| Category | TP | TN | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `security` | 5 | 8 | 0 | 9 | 1.0000 | 0.3571 | 0.5263 |
| `correctness` | 6 | 6 | 2 | 8 | 0.7500 | 0.4286 | 0.5455 |
| `performance` | 0 | 7 | 1 | 11 | 0.0000 | 0.0000 | 0.0000 |
| `reliability` | 3 | 6 | 2 | 8 | 0.6000 | 0.2727 | 0.3750 |
| `maintainability` | 0 | 8 | 0 | 10 | 0.0000 | 0.0000 | 0.0000 |

#### V3 Engine (multi-layer + validator)
| Category | TP | TN | FP | FN | Precision | Recall | F1 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `security` | 13 | 8 | 0 | 1 | 1.0000 | 0.9286 | 0.9630 |
| `correctness` | 8 | 8 | 0 | 6 | 1.0000 | 0.5714 | 0.7272 |
| `performance` | 7 | 8 | 0 | 4 | 1.0000 | 0.6364 | 0.7778 |
| `reliability` | 11 | 8 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 |
| `maintainability` | 4 | 8 | 0 | 6 | 1.0000 | 0.4000 | 0.5714 |

### V3 Breakdown by Origin & Multi-File Slice
| Slice | TP | TN | FP | FN | Precision | Recall | F1 | FAR |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `public_advisory_minimal` (10) | 9 | 0 | 0 | 1 | 1.0000 | 0.9000 | 0.9474 | 0.0000 |
| `synthetic` (90) | 34 | 40 | 0 | 16 | 1.0000 | 0.6800 | 0.8095 | 0.0000 |
| `multi_file` (5) | 3 | 2 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 | 0.0000 |
| `cross_file_defect` (3) | 3 | 0 | 0 | 0 | 1.0000 | 1.0000 | 1.0000 | 0.0000 |

## 5. Key Diagnostic Discoveries
1. **Real V3 AST gap surfaced:** `t2-def-002` (`"SELECT qty FROM stock WHERE sku = '" + sku + "'"`) was missed by untouched V3 because chained string concatenation parses as nested `BinOp(BinOp(left=Constant, right=Name), right=Constant)`. This benchmark discovery can guide a targeted future V3.1 patch without altering V3 now.
2. **V2 false positives confirmed:** V2 Engine emitted 5 false positives (`t2-cln-010` safe default `.get('name', 'Guest').strip()`, `t2-cln-013` bare-name collision on `transform()`, `t2-cln-017` parameterized `IN` batch query, `t2-cln-025` / `t2-cln-026` HTTP `.get()` calls). V3 eliminated all 5 (`FP=0`, `FAR=0.0000`).
3. **Clear motivation for GPU LLM layer:** The remaining 16 synthetic false negatives are semantic/logic, algorithmic performance, and maintainability defects (inverted comparison, off-by-one slice, missing positivity guard, naive datetime, float equality, quadratic `+=` string loop, linear list membership, regex inside loop, magic numbers, dead code).

## 6. Reproducing Task 2
```bash
python3 codesarthi/evaluation/build_task2_benchmark.py
python3 codesarthi/evaluation/validate_task2_benchmark.py
python3 codesarthi/evaluation/evaluate_task2_benchmark.py
```
