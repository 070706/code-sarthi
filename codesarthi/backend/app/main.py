"""Free-tier FastAPI backend entrypoint mounting optional routers and OpenAPI docs.

Starts cleanly with ZERO required paid external services. Optional integrations:
  - PostgreSQL (Supabase free tier via DATABASE_URL)
  - Redis/Celery (Upstash free tier via REDIS_URL — only for background queue)
  - Vector Store (local persistent FAISS CPU via FAISS_INDEX_DIR)
  - Model Provider (ast_only default, local_transformers+PEFT QLoRA, or optional vLLM)
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from loguru import logger

from backend.app.config import load_settings
from src.api.webhook import create_app as create_webhook_app

settings = load_settings()
for warning in settings.warnings:
    logger.warning("Config notice: {}", warning)

app = FastAPI(
    title="CodeSarthi Free-Tier API",
    version="1.0.0",
    description=(
        "Repository-aware code review platform API using zero-cost local FAISS CPU vector search, "
        "NetworkX call graphs, configurable local Transformers + PEFT QLoRA inference, optional "
        "Supabase Postgres / Upstash Redis, and GitHub webhook integration."
    ),
    docs_url="/docs",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allowed_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Hub-Signature-256", "X-GitHub-Event"],
)

# Mount the Task 8 GitHub webhook and lightweight HTML dashboard
app.mount("/webhook-service", create_webhook_app())


@app.get("/api/health")
async def api_health() -> dict[str, object]:
    cfg = load_settings()
    return {
        "status": "ok",
        "service": "codesarthi-backend",
        "model_provider": cfg.model_provider,
        "hf_base_model": cfg.hf_base_model,
        "adapter_configured": cfg.adapter_exists,
        "hf_token_configured": cfg.hf_token_configured,
        "vllm_configured": cfg.vllm_configured,
        "vector_store": "faiss-cpu",
        "faiss_index_dir": cfg.faiss_index_dir,
        "database_configured": cfg.database_url_configured,
        "database_provider": "supabase" if cfg.database_is_supabase else ("postgres" if cfg.database_url_configured else "none"),
        "redis_configured": cfg.redis_url_configured,
        "redis_provider": "upstash" if cfg.redis_is_upstash else ("redis" if cfg.redis_url_configured else "disabled"),
    }
