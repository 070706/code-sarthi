# CodeSarthi V3 — Engineering & Evaluation Report

## 1. Executive Summary
CodeSarthi V3 evolves the existing CodeSarthi V2 platform into a multi-layer, repository-aware code review engine while preserving V2 (`engine/codesarthi_engine.py`), V1/V2 training datasets, frozen `test.jsonl`, Tree-sitter WebAssembly parsing, authentication, persisted user/repository state, and local vector indexes intact for comparison and rollback.

No paid APIs or cloud LLM services are used. `MODEL_PROVIDER` remains `ast_only` by default in this host environment.

## 2. V2 Audit Findings Addressed
1. **Multi-language review coverage:** V2 analyzed only `.py` files. V3 adds analyzers for Python (AST), JavaScript/TypeScript/JSX/TSX, Java, Go, and C/C++.
2. **Targeted defect detection & false-positive suppression:**
   - Added N+1 database query detection inside loops (skipping `executemany`, `in_`, and `bulk_` batch calls).
   - Required an executable SQL sink (`execute`/`raw`/`query`) for SQL injection findings — eliminating false positives on harmless SQL string formatting.
   - Allowed safe `hashlib.sha256()` for ETags/checksums/digests while flagging fast hashes on password/credential material.
   - Allowed narrow `except ValueError:` and explicit `raise` handlers while flagging bare `except:` and silently swallowed `except Exception: pass`.
   - Suppressed false positives on named uppercase constants, normal `return` statements, and HTTP client `session.get(...).json()` calls.
   - Added detection for unsafe `yaml.load` (missing or non-`SafeLoader`), `requests.*` without `timeout=`, predictable `random.*`/`Math.random` in security token contexts (underscore-normalized), bare `open()` outside `with`, path traversal hints, `os.system`/`shell=True`, `eval`/`exec`, XSS sinks (`dangerouslySetInnerHTML`, `.innerHTML =`), and hardcoded secrets (excluding placeholders).
3. **Graph-verified cross-file contract checks:** Uses only verified `imported_symbol` / `imported_module_attr` call edges from the dependency graph instead of colliding globally on bare symbol names.
4. **Line-level evidence validation & tiering:** `validate_findings_v3` verifies evidence near the reported line number, drops fabricated/line-mismatched findings, deduplicates overlapping items, enforces the 9-field schema (`file`, `line`, `issue`, `reason`, `severity` incl. `critical`, `confidence`, `evidence`, `category`, `suggested_fix`), and tags `confirmed` vs `potential`.
5. **Enhanced context retrieval:** `retrieve_context_v3` layers changed diff lines, call-graph neighbors, dense vector similarity, covering test files (`covering_tests`), and related configuration files (`related_config`) within the configured token budget.
6. **Isolated temp-copy patch verification:** `handle_patch_v3` always writes candidate patches into a disposable `tempfile.TemporaryDirectory` (never touching the user's repo), runs AST + `py_compile` for Python files, and honestly reports `sandbox_mode: "isolated_temp_sandbox"` and `verified: false` when Docker/pytest are absent.
7. **Reproducible V2-vs-V3 evaluation harness:** Computes TP, TN, FP, FN, Precision, Recall, F1, False Alarm Rate, Localization Accuracy, JSON Validity, Schema Compliance, average latency, and average tokens — counting True Negatives correctly on clean changes.

## 3. Files Created, Modified, and Preserved
### Created
- `/docs/V2_AUDIT_AND_V3_PLAN.md` — Factual V2 audit and phased V3 plan.
- `/engine/codesarthi_v3.py` — Standalone V3 multi-layer review, context retrieval, evidence validator, isolated temp sandbox patcher, and V2-vs-V3 evaluator.
- `/codesarthi/evaluation/data/v3_adversarial_benchmark.jsonl` — 18 synthetic labeled examples (`is_synthetic: true`, 9 defective + 9 clean) covering former V2 weaknesses, JS/TS XSS/SQLi, resource leaks, insecure randomness, cross-file signature break, and unrelated same-name clean caller.
- `/server/__tests__/v3Review.test.ts` — Standalone automated V3 test suite (12 tests).
- `/docs/CODESARTHI_V3_REPORT.md` — This report.

### Modified (Backward-Compatible)
- `/server/pythonBridge.ts` — Extracted `spawnPythonScript` and added `runV3Engine`.
- `/server/store.ts` — Added optional V3 metadata fields (`engineVersion`, `contextLayers`, `category`, `statusTier`, `crossFileContext`, `'isolated_temp_sandbox'`).
- `/server/repoService.ts` — Extended response types with optional V3 fields.
- `/server.ts` — Added `GET /api/v3/status`, `POST /api/v3/evaluate/benchmark`, structured `pull_request`/`push` webhook metadata logging (HMAC preserved), and routed review/patch/patch-test endpoints to V3 by default with `engineVersion: 'v2'` rollback support.
- `/src/types.ts` — Added optional V3 fields plus `BenchmarkSystemMetrics` and `V3BenchmarkResponse`.
- `/src/components/pages/EvaluationPage.tsx` — Added `"Run V2 vs V3 Benchmark"` action and comparison metrics table.
- `/src/components/pages/CodeReviewsPage.tsx` — Displays `strategy · V2/V3`.

### Preserved Untouched
- `/engine/codesarthi_engine.py` (V2 engine for comparison & rollback)
- `/codesarthi/training/data/prepared/test.jsonl` (SHA-256 verified unchanged: `368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a`)
- `/codesarthi/training/data/prepared_v2/` and `/codesarthi/training/dataset_v2_targeted.py`
- `/.codesarthi_data/store.json` (1 user, 3 indexed repos)
- `/.codesarthi_data/faiss_indexes/` (3 persisted `.meta.json` + `.vectors.f32` pairs)

## 4. Measured Benchmark Results (Executed Live)
Executed via `echo '{}' | python3 engine/codesarthi_v3.py evaluate_benchmark`.

### Frozen V1 Test Set (14 synthetic examples, read-only)
| System | TP | TN | FP | FN | Precision | Recall | F1 | FAR | Loc Acc | JSON | Schema | Avg Latency | Avg Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| V2 Static (diff-only) | 0 | 4 | 1 | 9 | 0.0000 | 0.0000 | 0.0000 | 0.2000 | 0.0000 | 1.0000 | 1.0000 | 0.52 ms | 200.7 |
| V2 Engine (graph) | 0 | 4 | 1 | 9 | 0.0000 | 0.0000 | 0.0000 | 0.2000 | 0.0000 | 1.0000 | 1.0000 | 0.29 ms | 200.7 |
| **V3 Engine (multi-layer + validator)** | **4** | **5** | **0** | **5** | **1.0000** | **0.4444** | **0.6153** | **0.0000** | **1.0000** | **1.0000** | **1.0000** | **0.76 ms** | **200.7** |

The 5 remaining false negatives on the frozen V1 test set (`frozen-04`, `frozen-05`, `frozen-06`, `frozen-09`, `frozen-14`) are semantic/logic/validation bugs (magic delay, magic TTL, inverted comparison, off-by-one slice, missing `int()` validation). They were intentionally **not** patched with brittle regex rules.

### V3 Adversarial Synthetic Benchmark (18 examples: 9 defective, 9 clean)
| System | TP | TN | FP | FN | Precision | Recall | F1 | FAR | Loc Acc | JSON | Schema | Avg Latency | Avg Tokens |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| V2 Static (diff-only) | 1 | 7 | 2 | 8 | 0.3333 | 0.1111 | 0.1666 | 0.2222 | 1.0000 | 1.0000 | 1.0000 | 0.31 ms | 196.3 |
| V2 Engine (graph) | 2 | 6 | 3 | 7 | 0.4000 | 0.2222 | 0.2857 | 0.3333 | 1.0000 | 1.0000 | 1.0000 | 0.41 ms | 202.1 |
| **V3 Engine (multi-layer + validator)** | **9** | **9** | **0** | **0** | **1.0000** | **1.0000** | **1.0000** | **0.0000** | **1.0000** | **1.0000** | **1.0000** | **1.45 ms** | **203.8** |

> Note: Because `v3_adversarial_benchmark.jsonl` targets the deterministic defect classes and false-positive traps introduced in V3, a `1.0000` score on that suite reflects targeted rule regression coverage rather than general semantic recall on unseen pull requests.

## 5. Verification Results (Executed Live)
- `python3 -m py_compile engine/codesarthi_v3.py engine/codesarthi_engine.py`: Passed.
- `npx tsx server/__tests__/v3Review.test.ts`: **12/12 passed**.
- `npx tsx server/__tests__/treeSitter.test.ts`: **13/13 passed** (V2 regression).
- Frozen V1 `test.jsonl` SHA-256 confirmed unchanged: `368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a`.
- Persisted `.codesarthi_data/faiss_indexes/` confirmed intact (3 `.meta.json` + 3 `.vectors.f32` files).

## 6. Honest Runtime Limitations & Next Steps
- **No GPU / PyTorch / fine-tuned LLM attached in this host:** CodeSarthi V3 runs purely deterministically in this container. Closing the remaining semantic/logic recall gap (`frozen-04`, `05`, `06`, `09`, `14`) requires attaching the Qwen2.5-Coder-7B-Instruct QLoRA adapter on a GPU host (e.g., Kaggle T4).
- **No Docker / pytest / ruff / bandit in this host:** Patch verification runs inside an isolated temp directory with AST + `py_compile` only and honestly reports `verified: false` until full container tests are enabled.
- **No native FAISS binary in this host:** Dense retrieval uses the existing persistent float32 binary cosine fallback.
