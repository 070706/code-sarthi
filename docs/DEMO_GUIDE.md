# CodeSarthi V3 Demo Guide

This walkthrough covers a complete end-to-end demonstration of CodeSarthi V3 using the live web workbench and persisted repositories—with clear callouts distinguishing active deterministic AST analysis from optional GPU/Docker/GitHub integrations.

## 0. Sign In & Check Host Status

1. Open the app at `http://localhost:3000`.
2. Create an account or sign in (session tokens are stored in browser memory only, never `localStorage`).
3. Note the top-right status bar:
   - `GitHub: public API mode` (when `GITHUB_TOKEN` is unset) or `token connected`.
   - `Model: dev AST engine` (`ast_only`) or `vLLM connected`.
4. Open **Settings** to confirm live host capability flags (`python3`, Tree-sitter WASM 8 languages, Docker availability, GitHub token/webhook secret status).

## 1. Repository Overview (Persisted Snapshot)

1. Navigate to **Repositories**.
2. Inspect the three pre-indexed public GitHub repositories in `.codesarthi_data/store.json`:
   - `070706/nagarseva` — 109 files parsed (103 TypeScript, 6 JavaScript), 313 chunks, 422 graph nodes, 211 edges.
   - `4koushik4/ZENPDF` — 41 files parsed (39 JavaScript, 2 Python), 62 chunks, 103 graph nodes, 87 edges.
   - `seanfisk/python-project-template` — 4 files parsed (Python), 8 chunks, 12 graph nodes, 3 edges.
3. Click **070706/nagarseva** to show the source file explorer, parser backend attribution (`tree-sitter`), and chunk metadata.

## 2. Index & Call Graph Demonstration

1. On **Repositories**, switch to the **Dependency Graph** tab for `070706/nagarseva` or `4koushik4/ZENPDF`.
2. Point out `file` vs `symbol` nodes and `imports` / `calls` edges built from Tree-sitter ASTs (no artificial edges).
3. Run a **Vector Search** query (e.g., `authentication`, `upload`, or `utils`) to demonstrate read-only retrieval against the persisted `.codesarthi_data/faiss_indexes/*.vectors.f32` files (384-dim dense cosine vectors matching `store.json` chunk counts).
4. Highlight that each index reports its honest backend (`local-dense-cosine (faiss-cpu not installed in host)`).

## 3. Three Pull Request Demonstrations

Navigate to **Pull Requests**, select an indexed repository, and create/review these three representative PRs (matching the verified Task 8 signed webhook replay scenarios):

### Demo PR 1 — Security Defect + Policy Filtering (`opened`)
- **Title:** `PR #101: Add invoice lookup endpoint`
- **Unified diff:** Include a Python change with `cursor.execute(f"SELECT id, total FROM invoices WHERE email = '{email}'")` plus a change inside `node_modules/` or `.env.production`.
- **Expected result:**
  - Ignored paths (`node_modules/*`, `.env.production`) are skipped before indexing/review.
  - Emits 1 **critical** finding: SQL injection via unparameterized query construction with exact line-level evidence.
  - **0** false positives.
  - Optional: click **Generate Patch** in **Findings** to preview a parameterized SQL rewrite (`cursor.execute("SELECT ...", (email,))`). Note that patches always require explicit manual approval and are never auto-applied.

### Demo PR 2 — Multi-Language TSX XSS + Noise Suppression (`synchronize`)
- **Title:** `PR #202: Render rich comment preview`
- **Unified diff:** Add a `.tsx` file returning `<div dangerouslySetInnerHTML={{ __html: html }} />` alongside a clean `SafeBadge.tsx` and utility file.
- **Expected result:**
  - Tree-sitter WASM parses TypeScript/TSX incrementally (only changed files re-parsed; unchanged files reused).
  - Emits 1 **high** finding: potential XSS via raw HTML injection sink with exact evidence.
  - Task 6 noise filter suppresses low-confidence/noisy candidates (1 noise item dropped in the Task 8 replay benchmark).

### Demo PR 3 — Reliability Defect + Safe-Pattern Suppression (`reopened`)
- **Title:** `PR #303: Add background ingest worker`
- **Unified diff:** Add a Python worker with a bare `except:` block alongside a safe `hashlib.sha256` ETag/checksum helper.
- **Expected result:**
  - Emits 1 **medium** finding: bare `except` clause suppressing system exits.
  - Safe SHA-256 ETag/checksum helper produces **0** false positives.
  - Repeated delivery IDs or identical finding fingerprints are deduplicated cleanly (verified in Task 8 replay tests).

## 4. Patch Testing & Honest Sandbox Status

1. Navigate to **Patch Testing**.
2. Review the amber banner confirming Docker is unavailable on this host.
3. Inspect the unified diff and side-by-side comparison for the generated patch.
4. Show that re-running validation executes real Python `ast.parse()` / `py_compile` in an isolated temp directory while honestly flagging that full `pytest` container execution requires Docker.
5. Demonstrate manual **Approve** / **Reject** controls (original repo snapshots are never overwritten automatically).

## 5. AI Model Distinction & Evaluation Dashboard

1. Open **AI Model** to verify:
   - Active provider is `ast_only` (Zero-Cost Deterministic AST Engine).
   - `Qwen/Qwen2.5-Coder-7B-Instruct` QLoRA adapter and optional vLLM endpoint are marked `not_connected` with activation disabled until real weights/endpoints are configured.
2. Open **Evaluation**:
   - Run a live **Retrieval Strategy Comparison** (`diff` vs `similarity` vs `graph` vs `combined`) on any indexed repo + PR.
   - Review token budgets, retrieved chunk counts, suppressed noise counts, and latency measured live.
   - Show the **Human Evaluation** rating form (5 dimensions: correctness, relevance, clarity, actionability, overall usefulness) and note that the 50-comment Task 7 CSV (`codesarthi/evaluation/benchmarks/task7_full_eval/human_eval_50_comments.csv`) intentionally leaves ratings blank awaiting independent human review.
   - Reference the standalone SVG charts under `codesarthi/evaluation/benchmarks/task7_full_eval/charts/` (`ablation_study.svg`, `benchmark_f1_comparison.svg`, `task2_category_recall.svg`).
