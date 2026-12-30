# CodeSarthi Task 7 — Full Evaluation Report

This report consolidates reproducible measurements across the frozen V1 benchmark (14 items), adversarial benchmark (18 items), Task 2 benchmark (100 items), 3 real unseen public GitHub repositories (154 files, read-only), a 5-configuration ablation study, Task 5 patch verification rates, standalone SVG charts, and an unrated 50-comment dual-developer evaluation sheet.

## 1. Execution Status & Host Environment

| Baseline / System | Status | Reason / Notes |
|---|---|---|
| Ruff Static Linter | **NOT RUN** | `ruff` binary is not installed on this host container. |
| Bandit Security Scanner | **NOT RUN** | `bandit` binary is not installed on this host container. |
| Untuned `Qwen/Qwen2.5-Coder-7B-Instruct` | **NOT RUN** | No PyTorch, CUDA GPU, or local base model weights attached on host. |
| Fine-Tuned V2 QLoRA Adapter | **NOT RUN** | No PyTorch, CUDA GPU, or local adapter weights attached on host. |
| V2 Static (`diff`-only) | **Executed** | Legacy baseline. |
| V2 Graph (`graph`-aware) | **Executed** | Legacy baseline. |
| V3 Core (without Task 6) | **Executed** | AST + multi-lang + cross-file + V3 validator. |
| **Full CodeSarthi V3 (Task 3 + Task 6)** | **Executed** | Tree-sitter (17 non-Python files parsed) + Task 3 combined context + Task 6 noise reduction. |

No unrun linter or LLM baseline scores were fabricated. All frozen/persisted artifacts were verified read-only:
- Frozen V1 `test.jsonl` SHA-256 unchanged: `368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a`
- `.codesarthi_data/store.json` unchanged: `true`
- `.codesarthi_data/faiss_indexes/` unchanged: `true`

## 2. Benchmark Results Summary

| Benchmark | System | Precision | Recall / Bug Recall | F1 | FPR | Localization Acc. | Useful Comment Rate | JSON / Schema | Avg Latency (ms) | Avg Tokens |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| Frozen V1 (14) | V2 Static | `0.0000` | `0.0000` | `0.0000` | `0.2000` | `0.0000` | `0.0000` | `1.00 / 1.00` | `0.71` | `63.4` |
| Frozen V1 (14) | V2 Graph | `0.0000` | `0.0000` | `0.0000` | `0.2000` | `0.0000` | `0.0000` | `1.00 / 1.00` | `0.50` | `63.4` |
| Frozen V1 (14) | V3 Core | `1.0000` | `0.4444` | `0.6154` | `0.0000` | `1.0000` | `1.0000` | `1.00 / 1.00` | `0.92` | `200.7` |
| **Frozen V1 (14)** | **Full V3 + Task 6** | **`1.0000`** | **`0.4444`** | **`0.6154`** | **`0.0000`** | **`1.0000`** | **`1.0000`** | **`1.00 / 1.00`** | **`0.84`** | **`200.7`** |
| Adversarial (18) | V2 Static | `0.3333` | `0.1111` | `0.1667` | `0.2222` | `1.0000` | `0.3333` | `1.00 / 1.00` | `0.34` | `58.9` |
| Adversarial (18) | V2 Graph | `0.4000` | `0.2222` | `0.2857` | `0.3333` | `1.0000` | `0.4000` | `1.00 / 1.00` | `0.38` | `58.9` |
| Adversarial (18) | V3 Core | `1.0000` | `1.0000` | `1.0000` | `0.0000` | `1.0000` | `1.0000` | `1.00 / 1.00` | `1.03` | `208.9` |
| **Adversarial (18)** | **Full V3 + Task 6** | **`1.0000`** | **`1.0000`** | **`1.0000`** | **`0.0000`** | **`1.0000`** | **`1.0000`** | **`1.00 / 1.00`** | **`1.23`** | **`208.9`** |
| Task 2 (100) | V2 Static | `0.7333` | `0.1833` | `0.2933` | `0.1000` | `1.0000` | `0.7333` | `1.00 / 1.00` | `0.41` | `83.5` |
| Task 2 (100) | V2 Graph | `0.7368` | `0.2333` | `0.3544` | `0.1250` | `1.0000` | `0.7368` | `1.00 / 1.00` | `0.39` | `83.5` |
| Task 2 (100) | V3 Core | `1.0000` | `0.7167` | `0.8350` | `0.0000` | `1.0000` | `1.0000` | `1.00 / 1.00` | `0.94` | `230.9` |
| **Task 2 (100)** | **Full V3 + Task 6** | **`1.0000`** | **`0.7167`** | **`0.8350`** | **`0.0000`** | **`1.0000`** | **`1.0000`** | **`1.00 / 1.00`** | **`1.09`** | **`230.9`** |

Charts saved in `codesarthi/evaluation/benchmarks/task7_full_eval/charts/`:
- `benchmark_f1_comparison.svg`
- `ablation_study.svg`
- `task2_category_recall.svg`

## 3. Ablation Study (Task 2 — 100 Items)

| Configuration | Precision | Recall | F1 | FPR | Emitted Findings | Key Observation |
|---|---:|---:|---:|---:|---:|---|
| **Full System** | `1.0000` | `0.7167` | **`0.8350`** | `0.0000` | 44 | Catches all 3/3 cross-file contract defects + parses 17 non-Python files with Tree-sitter. |
| Without Tree-sitter | `1.0000` | `0.7167` | `0.8350` | `0.0000` | 44 | All 3 cross-file contract items in Task 2 are Python; V3 retains line checks for JS/TS/Java/Go/C. Tree-sitter provides structured multi-language chunks/edges for repo indexing and LLM context. |
| **Without Graph Retrieval** | `1.0000` | **`0.6667`** | **`0.8000`** | `0.0000` | 41 | **-0.0350 F1 / -0.0500 Recall**: misses all 3 cross-file contract defects. |
| Without Similarity Retrieval | `1.0000` | `0.7167` | `0.8350` | `0.0000` | 44 | Graph + diff already cover every deterministic Task 2 defect; similarity retrieval supports semantic recall when call edges are absent. |
| Without Evidence / Noise Filter | `1.0000` | `0.7167` | `0.8350` | `0.0000` | 44 | V3 AST generation is already conservative; on noisy/V2 candidate streams (Task 6), removing the filter raises FPR from `0.0000 -> 0.8696` (noise-stress set) and `0.0250 -> 0.1250` (V2 Graph). |

## 4. Patch Verification Pass Rate (Task 5 Sandbox on 51 Python Defective Items)

| Metric | Count / Rate | Notes |
|---|---:|---|
| Python defective items evaluated | 51 | From Task 2 benchmark |
| `patch_generated_rate` | **0.2157** (11/51) | Deterministic safe rewrite rules (`yaml_safe_load`: 3, `mutable_default_to_none`: 2, `wrap_open_with_context`: 2, `parameterize_sql_query`: 1, `disable_shell_true`: 1, `optional_get_guard`: 1, `bare_except_to_exception`: 1) |
| `patch_applied_rate` | **0.2157** (11/51) | Applied only to isolated temp copies |
| `syntax_pass_rate_of_applied` | **1.0000** (11/11) | AST + `py_compile` passed inside temp sandbox |
| `tests_executed_rate` | **0.0000** (0/51) | Host lacks `pytest` and Task 2 items have no attached unit tests |
| `sandbox_isolation_verified_rate` | **0.0000** (0/51) | Honestly `0.0`: Docker daemon absent on host |
| `full_verified_pass_rate` | **0.0000** (0/51) | Never marked verified without tests + Docker isolation |

## 5. Unseen Public Repositories (Read-Only, Unlabeled)

| Repository | Files | Chunks | Graph Edges | V3 After Task 6 | Schema Compliance | Total Latency (ms) | Total Tokens | Severity Breakdown |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| `070706/nagarseva` | 109 | 313 | 211 | 14 | `1.0000` | `170.6` | `132,339` | critical: 12, high: 2 |
| `4koushik4/ZENPDF` | 41 | 62 | 87 | 3 | `1.0000` | `832.8` | `63,101` | high: 1, medium: 2 |
| `seanfisk/python-project-template` | 4 | 8 | 3 | 0 | `1.0000` | `114.9` | `3,473` | none |

Zero pull request diffs are stored locally (`pull_requests_available: 0`). Because external repos have no ground-truth labels, P/R/F1 are intentionally omitted. Literal secret values in exported public-repo evidence snippets are masked as `<REDACTED>`.

## 6. Error Analysis (Task 2 — 17 False Negatives, 0 False Positives)

- **1 deterministic AST gap:** `t2-def-002` (`warehouse/inventory_sql.py:3`) — nested `BinOp` string concatenation SQL injection inside `execute()`.
- **11 semantic / logic / performance defects tagged `requires_llm`:** e.g., inverted discount comparison, off-by-one slice, negative transfer validation, unguarded division by zero, float equality on money, naive timezone mix, quadratic string concat, list membership `O(n*m)`, repeated regex compile. These motivate running the fine-tuned V2 QLoRA adapter on a GPU runtime (e.g., Kaggle T4).
- **5 remaining Task 2 false negatives** require deeper control/data-flow or semantic reasoning beyond single-pass AST checks.
- **0 false positives** across Frozen V1, Adversarial 18, and Task 2 100.

## 7. Dual-Developer Human Evaluation Sheet (50 Comments — Strictly Unrated)

- CSV sheet: `codesarthi/evaluation/benchmarks/task7_full_eval/human_eval_50_comments.csv`
- JSON sheet: `codesarthi/evaluation/benchmarks/task7_full_eval/human_eval_50_comments.json`
- Instructions & 1–5 rubric: `codesarthi/evaluation/benchmarks/task7_full_eval/HUMAN_EVAL_INSTRUCTIONS.md`
- Source mix: **4** frozen V1 + **9** adversarial + **27** Task 2 + **10** unseen public repo (all 50 unique, secret literals redacted).
- **Status:** `awaiting_independent_human_review` (`ratings_fabricated: false`; all Rater 1 and Rater 2 cells intentionally blank).

## 8. Reproduction & Verification

- Pipeline: `python3 codesarthi/evaluation/evaluate_task7_full.py`
- JSON Report: `codesarthi/evaluation/benchmarks/task7_full_eval/full_evaluation_report.json`
- Independent Tests: `npx tsx server/__tests__/task7FullEvaluation.test.ts` (8/8 passed)
