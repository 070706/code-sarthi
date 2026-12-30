# CodeSarthi: Repository-Aware Code Review LLM

CodeSarthi parses a Python repository into AST symbols and call graphs, retrieves PR-relevant context within a fixed token budget, runs a QLoRA fine-tuned `Qwen/Qwen2.5-Coder-7B-Instruct` model to emit strict JSON findings, verifies candidate patches inside an isolated Docker sandbox, suppresses low-confidence or ungrounded noise, and posts verified inline comments to GitHub Pull Requests.

## Quick Start (Dry-Run Mode on a Laptop)

No 24 GB GPU is required to verify parsing, call-graph retrieval, noise filtering, LangGraph orchestration, and the FastAPI webhook locally:

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 1. Run smoke & unit tests
pytest -q

# 2. Run full ablation & export 50-comment human rating CSV (uses dry-run mode)
python -m src.evaluation.evaluate_all

# 3. Start the GitHub webhook receiver and HTML dashboard
uvicorn src.api.webhook:app --reload --port 8000
```

Visit `http://localhost:8000/` to view recent PR reviews, findings, and suppressed noise metrics.

## Free-Tier Operation

CodeSarthi runs with **zero paid LLM APIs**, **zero paid vector databases** (local persistent FAISS CPU), and **optional external services**:

- `MODEL_PROVIDER=ast_only` (default): deterministic AST + call-graph analysis, no GPU or vLLM required.
- `MODEL_PROVIDER=local_transformers`: loads your own QLoRA fine-tuned adapter (`CODESARTHI_ADAPTER_PATH`) via Transformers + PEFT (supports private Hugging Face repos via `HF_TOKEN`).
- `MODEL_PROVIDER=vllm`: optional future GPU deployment when `VLLM_BASE_URL` is provided.
- `DATABASE_URL` (optional Supabase PostgreSQL free tier) and `REDIS_URL` (optional Upstash Redis free tier) are never required to start the app.

See [`FREE_TIER_HOSTING.md`](FREE_TIER_HOSTING.md) for verified free-tier limits, Render/Cloudflare Pages deployment, and Docker Compose profiles (`--profile local-infra`, `--profile worker`).

## GPU Training (Task 4 — Free Kaggle T4 x2 or Local GPU)

Clean raw `CodeReviewer` / `CommitPackFT` JSONL files and run 4-bit QLoRA fine-tuning outside the app backend:

```bash
python -m src.training.data_cleaner --input data/raw_reviews.jsonl --output data/cleaned_reviews.jsonl

# Recommended free-tier training on Kaggle T4 x2 (saves to /kaggle/working/codesarthi-qlora)
python training/kaggle_train_qlora.py --data data/cleaned_reviews.jsonl --output /kaggle/working/codesarthi-qlora

# Optional upload of trained adapter to a private Hugging Face repo (set HF_TOKEN in env)
python training/kaggle_train_qlora.py --data data/cleaned_reviews.jsonl --hf-repo your-user/codesarthi-qlora-private

# Local GPU training (24 GB: 4096 ctx, 16 GB: 2048 ctx)
python -m src.training.train_qlora --config config.yaml --gpu-mode 16gb

# Coding regression check (HumanEval+ / MBPP+)
python -m src.training.eval_coding --base-model Qwen/Qwen2.5-Coder-7B-Instruct --tuned-model outputs/codesarthi-qlora
```

## Isolated Docker Sandbox (Task 5)

Build the minimal network-disabled sandbox image before enabling `sandbox.enabled: true` in `config.yaml`:

```bash
docker build -f docker/Dockerfile.sandbox -t codesarthi-sandbox:latest .
```

The runner enforces `network_mode="none"`, `mem_limit="512m"`, non-root execution, `timeout=60s`, and feeds test failures back to the LLM for at most 2 repair attempts.

## Repository Layout

| Path | Task | Responsibility |
| :--- | :--- | :--- |
| `config.yaml` | All | Repo paths, ignored folders, GPU mode, thresholds, `MODEL_PROVIDER`, and `dry_run` flag |
| `FREE_TIER_HOSTING.md` | Infra | Verified free-tier limits for Supabase, Upstash, Kaggle, HF, Render, and Cloudflare Pages |
| `render.yaml` | Infra | Render free web service deployment blueprint |
| `backend/app/config.py` | Backend | Optional-by-default environment configuration loader |
| `src/indexer/parser.py` | Task 1 | Tree-sitter Python AST extractor (stdlib `ast` fallback) |
| `src/indexer/graph_store.py` | Task 1 | NetworkX call graph with incremental commit-based re-indexing |
| `src/indexer/vector_store.py` | Task 1 | FAISS CPU local vector store with disk persistence, metadata JSON, and incremental sync |
| `src/retrieval/context_builder.py` | Task 3 | Unified `build_context(diff, strategy, max_tokens)` |
| `src/training/data_cleaner.py` | Task 4 | Filter vague, rude, duplicate comments from training corpora |
| `src/training/train_qlora.py` | Task 4 | 4-bit QLoRA fine-tuning outputting strict 7-field JSON |
| `training/kaggle_train_qlora.py` | Task 4 | Standalone Kaggle free T4 x2 QLoRA training & optional private HF upload |
| `src/training/eval_coding.py` | Task 4 | HumanEval+ / MBPP+ coding regression wrapper |
| `src/review/schemas.py` | All | Shared Pydantic models |
| `src/review/provider.py` | Task 4 | Provider protocol, `ModelNotReadyError`, and `ProviderStatus` |
| `src/review/baselines.py` | Task 2 | Ruff, Bandit, and untuned LLM baselines |
| `src/review/reviewer.py` | Task 4 | Configurable `ast_only` (default), `local_transformers` (PEFT), and optional `vllm` |
| `src/sandbox/patcher.py` | Task 5 | Unified diff patch generator & applier |
| `src/sandbox/runner.py` | Task 5 | Isolated Docker pytest runner (max 2 repair loops) |
| `src/filtering/noise_filter.py` | Task 6 | Dedup, exact evidence verification, confidence gating |
| `src/orchestration/workflow.py` | All | LangGraph state machine (`retrieve -> review -> patch -> test -> filter`) |
| `src/evaluation/benchmark.py` | Task 2 | 60 defective + 40 clean PR benchmark loader & scorer |
| `src/evaluation/evaluate_all.py` | Task 7 | Ablation suite + 50-comment stratified human rating CSV |
| `src/api/webhook.py` | Task 8 | FastAPI GitHub webhook + HMAC check + HTML dashboard |
| `tests/test_pipeline.py` | All | End-to-end smoke & unit test suite |
