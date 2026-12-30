# CodeSarthi V2 Audit Report & V3 Implementation Plan

## 1. Existing Working Features (Verified)
- **Authentication & Settings:** JWT auth (`register`, `login`, `logout`, `me`, `profile`), per-user review settings, and activity logs (`server.ts`, `server/auth.ts`, `server/store.ts`).
- **Repository Ingestion & Indexing:** Complete GitHub tarball/tree retrieval, Compare API incremental refresh, SHA-256 hash caching, and HMAC-verified webhook endpoint (`POST /api/github/webhook`).
- **Tree-sitter Parsing:** Real WebAssembly Tree-sitter (`web-tree-sitter@0.25.10` + `tree-sitter-wasms@0.1.13`) supporting Python, JavaScript/JSX, TypeScript/TSX, Java, Go, Rust, C, and C++. Verified live via `GET /api/status` and `13/13` automated tests (`server/__tests__/treeSitter.test.ts`).
- **Cross-File Graph & Local Vector Index:** Import-verified dependency/call graph and persistent local dense vector index (`LocalVectorIndex` in `.codesarthi_data/faiss_indexes/` using FAISS CPU when installed or float32 cosine fallback).
- **Live Persisted Data:** `.codesarthi_data/store.json` holds 1 user, 3 indexed repos (`070706/nagarseva`: 313 chunks/211 edges, `4koushik4/ZENPDF`: 62 chunks/87 edges, `seanfisk/python-project-template`: 8 chunks/3 edges).
- **Training Artifacts (Preserved Unchanged):** V1 dataset (`78` examples, frozen `test.jsonl` SHA-256 `368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a`), V2 targeted dataset (`114` examples, `77` train / `23` val / `14` frozen test), audited `kaggle_train_qlora.py`, and downloadable Kaggle ZIP bundles.

## 2. Verified V2 Limitations & Weaknesses
- **Python-only review rules:** `engine/codesarthi_engine.py` (`analyze_code_defects`) skips all non-`.py` files despite Tree-sitter parsing 8 language families.
- **SQL f-string false positive without SQL sink:** Regex `=\s*f['"](SELECT|INSERT|UPDATE|DELETE)` flags harmless string formatting even when no executable DB sink exists.
- **Missing defect classes:** No detection for N+1 database queries inside loops, insecure randomness (`random.*` / `Math.random` in token/secret contexts), weak password hashing vs safe SHA-256 checksums/ETags, resource leaks (`open()` without `with`), path traversal, or JS/TS security (`eval`, `innerHTML`, `dangerouslySetInnerHTML`, SQL template literals, empty `catch {}`).
- **Weak evidence localization:** `filter_findings` checks if `evidence` appears *anywhere* in the file or diff instead of verifying the reported line number and surrounding context.
- **Global bare-name signature collision:** V2 cross-file signature checks index `fn_sigs` globally by bare symbol name instead of verified call-graph edges, risking false positives when two files share names like `process()` or `validate()`.
- **No `category` field or confirmation tier:** V2 findings omit `category` (`security | correctness | performance | reliability`) and `confirmed` vs `potential` distinction.
- **Incomplete context retrieval:** `retrieve_context` does not include covering test files, related config files, or enclosing class context.
- **Patch verification gap:** `POST /api/patches/:id/test` only calls `handle_patch` with `defect_type: ''` rather than applying patches in an isolated temporary copy and running available offline checks.
- **Evaluation gap:** `/api/evaluation/run` measures retrieval tokens/latency/counts only—no Precision, Recall, F1, TN/TP/FP/FN, JSON/schema validity, localization accuracy, or per-category breakdown. `codesarthi/src/review/reviewer.py` also silently downgrades `critical` severity to `MEDIUM` because `schemas.py` omits `critical`.
- **Webhook gap:** `POST /api/github/webhook` logs verified events without recording PR/push review triggers.
- **Host runtime reality:** Docker, Ruff, Bandit, pytest, PyTorch, and GPU are not installed in this container (`MODEL_PROVIDER=ast_only`). V3 must report this honestly and never fabricate Docker test passes or LLM inference scores.

## 3. V3 Implementation Plan (Separate, Non-Destructive Modules)
1. **Phase 1 — V3 Multi-Layer Review, Evidence Validator & Evaluation Engine:**
   - Create `engine/codesarthi_v3.py` (preserving `engine/codesarthi_engine.py` untouched for V2 rollback).
   - Multi-layer detection (Python, JS/TS, Java, Go, Rust, C/C++), graph-verified cross-file contract checks, N+1 loop query detection, safe-pattern suppression (named constants, normal returns, narrow/re-raised exceptions, input normalization, SHA-256 ETags/checksums, parameterized SQL).
   - Strict line-verified evidence validation (`validate_findings_v3`), deduplication, and `confirmed` vs `potential` tiering.
   - Enhanced context retrieval adding covering test files and relevant config files within the token budget.
   - Isolated temporary-copy patch generation & verification (honest `isolated_temp_sandbox` status, max 2 repair attempts).
   - Side-by-side V2-vs-V3 benchmark evaluator on frozen V1 test (read-only) + independent V3 adversarial synthetic benchmark.
2. **Phase 2 — Backward-Compatible API & Webhook Wiring:**
   - Add opt-in `engineVersion: 'v3'` support to review/patch/evaluation endpoints (keeping V2 as rollback).
   - Add `POST /api/v3/evaluate/benchmark` returning real Precision, Recall, F1, TP/TN/FP/FN, schema validity, localization accuracy, and per-category breakdown.
   - Extend `POST /api/github/webhook` to safely record PR/push metadata and trigger incremental status updates when configured.
3. **Phase 3 — Separate V3 Benchmark & Developer UI Enhancements:**
   - Add `codesarthi/evaluation/data/v3_adversarial_benchmark.jsonl` (explicitly marked `is_synthetic: true`).
   - Add minimal V2/V3 selector, category/tier badges, and V2-vs-V3 benchmark table to `CodeReviewsPage.tsx` and `EvaluationPage.tsx` without removing existing features.
4. **Phase 4 — Regression Tests & Final Report:**
   - Run V3 unit/integration/benchmark tests, existing Tree-sitter tests (`server/__tests__/treeSitter.test.ts`), `py_compile`, `compile_applet`, `lint_applet`, and live endpoint verification.
   - Verify V1/V2 datasets, `store.json`, and `faiss_indexes/` remain intact.
