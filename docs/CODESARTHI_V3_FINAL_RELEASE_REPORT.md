# CodeSarthi V3 — Final Release Technical Report

**Generated:** 2026-12-30  
**Release Verdict:** **NOT production-ready for live GPU inference, live Docker sandbox execution, or live GitHub webhook traffic.** The web workbench, WebAssembly Tree-sitter parser, persisted local vector indexes, V3 deterministic review engine, Task 6 noise filter, V2 rollback path, and security controls are verified and operational in **AST-only local/staging mode** on this host.

---

## 1. Release Audit Summary

| Check | Status | Evidence / Notes |
| --- | --- | --- |
| Frontend & backend audit | Verified | React 19 + Vite SPA + Express `server.ts` + 6 Python stdlib engine modules reviewed |
| API & application routes | Verified | 50+ REST endpoints audited; unknown `/api/*` now return JSON `404`; `/api/health` added |
| Persisted data & FAISS indexes | Verified | 3 indexed GitHub repos in `.codesarthi_data/store.json`; all 3 `.meta.json` + `.vectors.f32` byte-exact match |
| Frozen `test.jsonl` integrity | Verified | `prepared/test.jsonl` & `prepared_v2/test.jsonl` identical SHA-256 (`368ab227...2339a`, 14 lines each) |
| GitHub webhook security | Verified | Fail-closed `503` if secret unset; `crypto.timingSafeEqual` HMAC-SHA256 on raw body; `401` on invalid signature; delivery/comment dedup |
| Model provider configuration | Verified | Defaults safely to `ast_only`; refuses to fabricate Qwen/vLLM readiness when adapter/GPU absent |
| AST vs Qwen distinction | Verified | UI & `/api/v3/model/health` explicitly separate `ast_only` (`dev_fallback`) from `not_connected` Qwen/vLLM |
| Sandbox isolation honesty | Verified | Reports `status: "degraded_no_docker"`, `active_backend: "isolated_temp_sandbox"`, `sandbox_isolation_available: false` |
| TypeScript automated tests | **79 / 79 passed** | All 8 test suites under `server/__tests__/` passed |
| Python FastAPI test suite | **Blocked (host)** | `codesarthi/tests/test_pipeline.py` fails to import `fastapi` (not installed in this Node.js host) |
| Frontend production build | Verified | `npm run build` (`vite build`) succeeds cleanly |
| Backend type & static checks | Verified | `npm run lint` (`tsc --noEmit`) passes cleanly; `server.ts` hardened |
| Secrets & env hygiene | Verified | Zero hardcoded tokens, zero `VITE_` secrets, zero `localStorage` tokens, zero `shell: true` / XSS sinks; `bun.lock` removed |
| Debug endpoints / test creds | Verified | None present (`/api/debug`, `/api/test`, seeded demo passwords absent) |
| Logging & error handling | Hardened | Structured JSON request logger (`X-Request-Id`), security headers, allowlisted CORS, JSON `404`/error handler, `realpath` check, graceful shutdown |

---

## 2. Host Environment & Honest Limitations

| Component | Host Status | Impact |
| --- | --- | --- |
| Node.js + npm | Available | Runs `server.ts`, Vite build, TypeScript tests |
| Python 3.11.2 (stdlib) | Available | Runs all `engine/*.py` scripts with zero external pip dependencies |
| WebAssembly Tree-sitter | Available | All 8 language families loaded (`c`, `cpp`, `go`, `java`, `javascript`, `python`, `rust`, `typescript`) |
| `git` | Available | Host utility available |
| `docker` daemon | **Unavailable** | Cannot execute untrusted PR tests inside isolated container; patch validation runs AST/`py_compile` in temp dir with `sandbox_isolation_verified=false` |
| `pytest`, `ruff`, `bandit` | **Unavailable** | Full test execution & external static linter baselines marked `not_run` |
| `faiss-cpu`, `networkx`, `tree_sitter` (Py) | **Unavailable** | Vector store uses pure-Python float32 `local-dense-cosine` format; parsing uses Node WASM Tree-sitter |
| `torch`, `transformers`, `peft`, CUDA GPU | **Unavailable** | Cannot run Qwen2.5-Coder-7B base or QLoRA inference live; `ast_only` fallback active |
| `fastapi` | **Unavailable** | Legacy `codesarthi/backend/app/main.py` & `codesarthi/tests/test_pipeline.py` cannot boot on this host |
| `GITHUB_TOKEN` / `GITHUB_WEBHOOK_SECRET` | **Unset** | Live PR diff fetch (private repos), comment posting, and live webhook delivery are unverified |
| `DATABASE_URL` / `REDIS_URL` | **Unset** | Uses local JSON store `.codesarthi_data/store.json`; PostgreSQL/Redis migrations not executed here |

---

## 3. Persisted Data & Frozen Split Verification

### `.codesarthi_data/store.json` & `.codesarthi_data/faiss_indexes/`

| Repository | ID | Status | Files Parsed | Chunks | Graph Nodes / Edges | Vector Dim | `.vectors.f32` Bytes | Byte Check |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `070706/nagarseva` | `repo_5058e3a221e3` | `indexed` | 109 | 313 | 422 / 211 | 384 | 480,768 | Exact match (`313 × 384 × 4`) |
| `4koushik4/ZENPDF` | `repo_165ae1fc7a7a` | `indexed` | 41 | 62 | 103 / 87 | 384 | 95,232 | Exact match (`62 × 384 × 4`) |
| `seanfisk/python-project-template` | `repo_780081d8c21a` | `indexed` | 4 | 8 | 12 / 3 | 384 | 12,288 | Exact match (`8 × 384 × 4`) |

### Dataset Splits & Leakage Check

- **V1 prepared (`codesarthi/training/data/prepared/`):** 49 train, 15 validation, 14 test (78 total; synthetic seed bank, CC0-1.0).
- **V2 targeted (`codesarthi/training/data/prepared_v2/`):** 77 train, 23 validation, 14 test (114 total; +36 targeted examples across 6 weakness families, 0 added to test).
- **Frozen `test.jsonl` SHA-256:** `368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a` (identical in V1 and V2).

---

## 4. Actual Measured Results Across Tasks 1–8

### Task 1 — Multi-Language Tree-sitter Parsing & Incremental Indexing
- Verified via `server/__tests__/treeSitter.test.ts` (**13/13 passed**).
- Supports all 8 language families (`python`, `javascript`/JSX, `typescript`/TSX, `java`, `go`, `rust`, `c`, `cpp`).
- Clean syntax-error reporting on malformed inputs, honest unsupported extension handling, accurate cross-file caller/callee edges, and incremental modify/reuse/delete indexing verified without mutating live `.codesarthi_data/`.

### Task 2 — Review Benchmark (`task2_v1`, 100 PRs: 60 defective + 40 clean)
Source: `codesarthi/evaluation/benchmarks/task2_v1/` and `codesarthi/evaluation/benchmarks/task7_full_eval/full_evaluation_report.json`.

| System | TP | TN | FP | FN | Precision | Recall | F1 | FPR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| V2 Static (diff-only) | 11 | 36 | 4 | 49 | 0.7333 | 0.1833 | 0.2933 | 0.1000 |
| V2 Graph-Aware | 14 | 35 | 5 | 46 | 0.7368 | 0.2333 | 0.3544 | 0.1250 |
| **V3 Full Pipeline (AST-only)** | **43** | **40** | **0** | **17** | **1.0000** | **0.7167** | **0.8350** | **0.0000** |
| Ruff Static Linter | — | — | — | — | `not_run` | `not_run` | `not_run` | — (`ruff` missing) |
| Bandit Security Scanner | — | — | — | — | `not_run` | `not_run` | `not_run` | — (`bandit` missing) |
| Untuned Qwen2.5-Coder-7B | — | — | — | — | `not_run` | `not_run` | `not_run` | — (no GPU/weights) |
| Fine-Tuned V2 QLoRA Adapter | — | — | — | — | `not_run` | `not_run` | `not_run` | — (no GPU/adapter) |

### Task 3 — Context Retrieval Comparison (`task2_100`, `max_tokens=4096`)
Source: `codesarthi/evaluation/benchmarks/task3_context/retrieval_comparison.json` (`server/__tests__/task3Context.test.ts`: **8/8 passed**).

| Strategy | Precision | Recall | F1 | Cross-File Recall | Avg Tokens | Avg Latency (ms) | Distractors | Duplicates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| `diff` | 1.0000 | 0.6667 | 0.8000 | 0.0000 (0/3) | 219.7 | 0.003 | 0 | 0 |
| `similarity` | 1.0000 | 0.6667 | 0.8000 | 0.0000 (0/3) | 221.8 | 1.009 | 0 | 0 |
| `graph` | 1.0000 | 0.7167 | 0.8350 | **1.0000 (3/3)** | 266.5 | 0.111 | 0 | 0 |
| `combined` | 1.0000 | 0.7167 | 0.8350 | **1.0000 (3/3)** | 266.9 | 1.285 | 0 | 0 |

Token budget sweep (`512`, `1024`, `2048`, `4096`) maintained `budget_compliance_rate = 1.0` and `F1 = 0.835` across all budgets. Read-only checks on all 3 persisted indexes returned 5 hits each with zero mutations.

### Task 4 — Model Provider & QLoRA Integration
Verified via `server/__tests__/v3ModelProvider.test.ts` (**7/7 passed**).
- `GET /api/v3/model/health` reports `requested_provider: "ast_only"`, `ready: true`, `model_loaded: false`, `real_inference_verified: false`.
- `local_transformers` without adapter/GPU safely degrades to `ast_only_fallback` when `allow_ast_fallback=true`, or returns `model_not_ready` when `allow_ast_fallback=false`.
- Live Qwen2.5-Coder-7B inference has **not** been executed on this host.

### Task 5 — Docker Sandbox & Patch Verification
Verified via `server/__tests__/task5Sandbox.test.ts` (**12/12 passed**) and `codesarthi/evaluation/benchmarks/task7_full_eval/full_evaluation_report.json`.
- Docker security audit on generated command template: **secure (`violations: []`)** — `--network none`, `--user 10001:10001`, `--read-only`, `--tmpfs /tmp:rw,noexec,nosuid,size=64m`, `--cpus 1.00`, `--memory 512m`, `--pids-limit 64`, `--cap-drop ALL`, `--security-opt no-new-privileges:true`, `--ipc private`, no Docker socket mount, no secrets in env, `--rm`.
- Measured on 51 Python defective items in `task2_100`:
  - `patch_generated_count`: **11 / 51** (21.57%)
  - `patch_applied_count`: **11 / 51** (21.57%)
  - `syntax_passed_count`: **11 / 11** (100% of applied)
  - `tests_executed_count`: **0** (`pytest` / Docker absent)
  - `sandbox_isolation_verified_count`: **0** (Docker daemon absent)
  - `full_verified_pass_rate`: **0.0000** (honestly reported; never fabricated)

### Task 6 — Noise Reduction & False-Positive Suppression
Verified via `server/__tests__/task6NoiseReduction.test.ts` (**11/11 passed**); `frozen_test_used_for_tuning = false`.

On the 37-candidate noise stress benchmark (14 genuine defects, 23 noisy/duplicate candidates):

| Stage | TP | TN | FP | FN | Precision | Recall | F1 | False Alarm Rate |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Before (unfiltered) | 14 | 3 | 20 | 0 | 0.4118 | 1.0000 | 0.5833 | 0.8696 |
| Naive flat `0.85` threshold | 8 | 10 | 13 | 6 | 0.3810 | 0.5714 | 0.4571 | 0.5652 |
| **After Task 6 calibration** | **14** | **23** | **0** | **0** | **1.0000** | **1.0000** | **1.0000** | **0.0000** |

Additional Task 6 checks:
- Applied to raw `v2_graph` on `task2_100`: FP dropped from **5 → 1** (precision `0.7368 → 0.9286`, FAR `0.125 → 0.025`, F1 `0.3544 → 0.3514`, 1 TP lost).
- Applied to `v3_raw` on `task2_100`: **0** regressions (`F1 = 0.8350`, `FP = 0`).
- Applied to frozen `test.jsonl` (eval-only): **0** regressions (`TP = 4, TN = 5, FP = 0, FN = 5, Precision = 1.0000, Recall = 0.4444, F1 = 0.6154`).

### Task 7 — Full Evaluation, Ablation Study & Human Eval Sheet
Verified via `server/__tests__/task7FullEvaluation.test.ts` (**8/8 passed**).

#### Labeled Benchmarks (V3 Full Pipeline vs V2)

| Benchmark | Items | V2 Static F1 | V2 Graph F1 | V3 Full Precision | V3 Full Recall | V3 Full F1 | V3 Full FPR |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Frozen V1 `test.jsonl` | 14 | 0.0000 | 0.0000 | 1.0000 | 0.4444 | **0.6154** | 0.0000 |
| V3 Adversarial Suite | 18 | 0.1667 | 0.2857 | 1.0000 | 1.0000 | **1.0000** | 0.0000 |
| Task 2 `benchmark_100` | 100 | 0.2933 | 0.3544 | 1.0000 | 0.7167 | **0.8350** | 0.0000 |

#### Ablation Study Impact
- **Without graph retrieval:** `task2_100` F1 drops `0.8350 → 0.8000` (3 cross-file TPs lost); `adversarial_18` F1 drops `1.0000 → 0.9412` (1 TP lost).
- **Without Tree-sitter (non-Python chunks/edges stripped):** avg context drops modestly on these Python-heavy benchmarks (`230.9 → 223.7` tokens on `task2_100`; `208.9 → 203.8` tokens on `adversarial_18`).

#### Unseen Public Repositories (Read-Only, Unlabeled — No Fabricated P/R/F1)
- `070706/nagarseva` (109 TS/JS files): 17 raw → 14 kept (12 critical, 2 high), 100% schema compliant, 170.6 ms.
- `4koushik4/ZENPDF` (41 JS/Py files): 3 raw → 3 kept (1 high, 2 medium), 100% schema compliant, 832.8 ms.
- `seanfisk/python-project-template` (4 Py files): 0 findings, 100% schema compliant, 114.9 ms.

#### Human Evaluation Sheet
- 50 unique comments exported to `codesarthi/evaluation/benchmarks/task7_full_eval/human_eval_50_comments.csv` (4 frozen V1, 9 adversarial, 27 task2, 10 public repo).
- Status: **`awaiting_independent_human_review`** (`ratings_fabricated: false`).

### Task 8 — GitHub PR Webhook Pipeline (Signed Replays)
Verified via `server/__tests__/task8GitHubPr.test.ts` (**8/8 passed**). Execution mode: **`signed_webhook_replay`** (`live_github_webhook_reachable: false`, `github_token_configured: false`).

| Repo / PR | Action | Reviewed | Ignored | Findings | FP | Noise Dropped | Pub Status | Duration |
| --- | --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| `acme-unseen/billing-api` #101 | `opened` | 2 | 2 (`node_modules`, `.env.production`) | 1 critical (SQLi) | 0 | 0 | `dry_run_no_token` | 177 ms |
| `acme-unseen/web-portal` #202 | `synchronize` | 3 | 0 | 1 high (TSX XSS) | 0 | 1 | `dry_run_no_token` | 1,767 ms |
| `acme-unseen/ingest-worker` #303 | `reopened` | 2 | 0 | 1 medium (bare `except:`) | 0 | 0 | `dry_run_no_token` | 162 ms |

Additional checks passed: duplicate delivery rejected, 1 duplicate comment skipped on repeat, unhandled events/actions ignored cleanly, 429 retry / 403 rate-limit / 401 auth errors handled, manual patch approval enforced (`patch_approval_required: true`).

---

## 5. Automated Test Results (Executed 2026-12-30)

| Suite | Result |
| --- | --- |
| `server/__tests__/task3Context.test.ts` | 8 / 8 passed |
| `server/__tests__/task5Sandbox.test.ts` | 12 / 12 passed |
| `server/__tests__/task6NoiseReduction.test.ts` | 11 / 11 passed |
| `server/__tests__/task7FullEvaluation.test.ts` | 8 / 8 passed |
| `server/__tests__/task8GitHubPr.test.ts` | 8 / 8 passed |
| `server/__tests__/treeSitter.test.ts` | 13 / 13 passed |
| `server/__tests__/v3ModelProvider.test.ts` | 7 / 7 passed |
| `server/__tests__/v3Review.test.ts` | 12 / 12 passed |
| **Total TypeScript Tests** | **79 / 79 passed (8/8 suites)** |
| `codesarthi/tests/test_pipeline.py` | **Not runnable on host** (`ModuleNotFoundError: No module named 'fastapi'`) |

---

## 6. Security & Hardening Actions Applied for Release

1. **Security headers & CORS:** Added `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`, disabled `X-Powered-By`, and added explicit `CORS_ALLOWED_ORIGINS` allowlist enforcement (ignoring `*`).
2. **Structured logging & tracing:** Added JSON request logger with `X-Request-Id` on `/api/*` (never logs Authorization headers, cookies, webhook secrets, or request bodies) plus `unhandledRejection` / `uncaughtException` handlers and graceful `SIGTERM`/`SIGINT` shutdown.
3. **API error & 404 boundaries:** Added `/api/health` liveness route, JSON `404` handler for unknown `/api/*` paths (preventing SPA HTML fallback on bad API requests in production), and a global JSON error handler preventing raw HTML/stack trace leaks on malformed JSON or runtime errors.
4. **Path & ownership defense-in-depth:** Added `fs.realpathSync` containment verification in `resolveSafeRepoFile()` and explicit `ownerId` checks when resolving repository/PR context in `POST /api/findings/:id/patch`.
5. **Verified pre-existing safeguards:** Server-side `scrypt` password hashing, in-memory-only JWT bearer tokens (no `localStorage`), HMAC-SHA256 `timingSafeEqual` webhook verification with fail-closed `503` when secret unset, host path rejection in `/api/v3/sandbox/verify`, and zero hardcoded secrets or debug endpoints.

---

## 7. Required Steps Before Declaring Live Production Readiness

1. Provision a Docker-enabled host, build `codesarthi/docker/Dockerfile.sandbox`, and verify live `pytest` execution and container isolation flags.
2. Train and mount the Qwen2.5-Coder-7B QLoRA adapter (or configure `VLLM_BASE_URL`) on a GPU host, run Ruff/Bandit/Base-LLM/QLoRA baselines, and verify live inference via `/api/v3/model/health`.
3. Provision PostgreSQL + Redis (or migrate persistence) if moving beyond single-node `.codesarthi_data/store.json`.
4. Configure `JWT_SECRET`, `GITHUB_TOKEN`, `GITHUB_WEBHOOK_SECRET`, and `CORS_ALLOWED_ORIGINS`, then verify one live GitHub `pull_request` webhook delivery end-to-end.
5. Complete independent human scoring of the 50 comments in `human_eval_50_comments.csv`.
