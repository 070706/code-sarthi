# CodeSarthi — Free-Tier Architecture & Setup Guide

CodeSarthi runs end-to-end during development with **zero paid LLM APIs, zero GPU hosting bills, and zero paid vector databases**. Every external cloud service is optional.

## Verified Free-Tier Stack & Limits

| Layer | Service | Verified Free Tier Limits | Notes / Caveats |
| :--- | :--- | :--- | :--- |
| **PostgreSQL (optional)** | **Supabase Free Tier** | 500 MB DB, 2 active projects, 5 GB uncached egress/mo, 1 GB file storage | **Pauses after 7 days of inactivity**; no automatic daily backups. |
| **Redis Queue (optional)** | **Upstash Free Tier** | 250 MB data, 500,000 commands/mo, 10 GB bandwidth/mo, 1 DB | Only required if enabling Celery background workers (`REDIS_URL`). |
| **Vector Store (default)** | **Local FAISS CPU** | Unlimited local usage, $0 | Persisted locally on disk under `FAISS_INDEX_DIR` with JSON metadata (no Qdrant Cloud account needed). |
| **Frontend Hosting** | **Cloudflare Pages** (or Vercel Hobby) | Cloudflare Pages: unlimited static bandwidth, 500 builds/mo (commercial OK). Vercel Hobby: 100 GB bandwidth/mo (non-commercial only). | Set API base URL to your backend URL and allow origin in `CORS_ALLOWED_ORIGINS`. |
| **Backend Hosting** | **Render Free Web Service** | 512 MB RAM, 0.1 CPU, 750 hrs/mo/workspace, 5 GB bandwidth/mo | Spins down after 15 min idle (~1 min cold start); ephemeral filesystem. |
| **Model Training** | **Kaggle Free GPU Notebooks** | GPU T4 x2 (16 GB VRAM/card), ~30 hrs/week quota (resets Sat 00:00 UTC), 12 hr max session | Requires **phone-verified account**. Training is decoupled from the backend. |
| **Model Storage** | **Kaggle Outputs & Hugging Face Private Repos** | HF Free: **100 GB private storage** (models/datasets), ~5 TB public | Use `HF_TOKEN` server-side only to push/pull private LoRA adapters. |
| **Test Sandbox** | **Local Docker** | Free on developer machine | Network disabled (`network_mode="none"`), memory/CPU/timeout caps. |
| **LLM Inference** | **None required in dev** (`ast_only`) | $0 | When ready, switch `MODEL_PROVIDER=local_transformers` with your QLoRA adapter or optional `vllm`. |

## Quick Zero-Cost Local Setup

1. Copy `.env.example` to `.env` (you can leave all optional cloud variables blank).
2. Keep `MODEL_PROVIDER=ast_only` during development — zero paid LLM API calls are made, and AST/call-graph findings are clearly labeled as deterministic (never impersonating Qwen2.5-Coder).
3. Build the local Docker sandbox only when running isolated patch tests:
   ```bash
   docker build -f docker/Dockerfile.sandbox -t codesarthi-sandbox:latest .
   ```

## Training & Attaching Your Own Qwen2.5-Coder QLoRA Adapter

1. Upload your cleaned JSONL dataset (generated via `src/training/data_cleaner.py`) as a Kaggle Dataset.
2. Create a Kaggle Notebook with **GPU T4 x2** and Internet ON.
3. Run:
   ```bash
   python training/kaggle_train_qlora.py \
     --dataset /kaggle/input/<your-dataset>/cleaned_reviews.jsonl \
     --output-dir /kaggle/working/codesarthi-qlora \
     --hf-repo <your-hf-username>/codesarthi-qwen25-coder-qlora
   ```
4. Download the adapter from Kaggle outputs or configure `HF_TOKEN` server-side, then set:
   ```env
   MODEL_PROVIDER=local_transformers
   HF_BASE_MODEL=Qwen/Qwen2.5-Coder-7B-Instruct
   CODESARTHI_ADAPTER_PATH=/path/to/codesarthi-qlora
   ```
   *(If you later deploy a self-hosted GPU endpoint, set `MODEL_PROVIDER=vllm` and `VLLM_BASE_URL`.)*
