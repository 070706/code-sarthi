"""Optional-by-default environment settings for the free-tier CodeSarthi FastAPI backend.

Allows the backend to start cleanly even when Supabase Postgres, Upstash Redis, HF_TOKEN,
local QLoRA adapter weights, or optional vLLM endpoints are not yet configured.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class AppSettings:
    """Validated server-side runtime settings (never expose secrets to clients)."""

    model_provider: str
    hf_base_model: str
    adapter_path: str
    adapter_exists: bool
    hf_token_configured: bool
    vllm_base_url: str
    vllm_configured: bool
    faiss_index_dir: str
    database_url_configured: bool
    database_is_supabase: bool
    redis_url_configured: bool
    redis_is_upstash: bool
    cors_allowed_origins: list[str]
    warnings: list[str] = field(default_factory=list)


def load_settings() -> AppSettings:
    warnings: list[str] = []
    raw_provider = (os.getenv("MODEL_PROVIDER") or "ast_only").strip().lower()
    if raw_provider in {"transformers", "peft", "local_transformers"}:
        provider = "local_transformers"
    elif raw_provider == "vllm":
        provider = "vllm"
    elif raw_provider == "ast_only":
        provider = "ast_only"
    else:
        warnings.append(f"Unknown MODEL_PROVIDER='{raw_provider}'; defaulting to 'ast_only'.")
        provider = "ast_only"

    hf_base_model = (os.getenv("HF_BASE_MODEL") or "Qwen/Qwen2.5-Coder-7B-Instruct").strip()
    adapter_path = (os.getenv("CODESARTHI_ADAPTER_PATH") or "").strip()
    adapter_exists = bool(adapter_path) and Path(adapter_path).exists()
    hf_token_configured = bool((os.getenv("HF_TOKEN") or "").strip())

    vllm_url = (os.getenv("VLLM_BASE_URL") or "").strip()
    vllm_configured = bool(vllm_url)

    if provider == "local_transformers" and not adapter_exists and not hf_token_configured:
        warnings.append(
            "MODEL_PROVIDER=local_transformers set without local CODESARTHI_ADAPTER_PATH or HF_TOKEN."
        )
    if provider == "vllm" and not vllm_configured:
        warnings.append("MODEL_PROVIDER=vllm set without VLLM_BASE_URL; optional endpoint disabled.")

    db_url = (os.getenv("DATABASE_URL") or "").strip()
    redis_url = (os.getenv("REDIS_URL") or "").strip()
    faiss_index_dir = (os.getenv("FAISS_INDEX_DIR") or ".codesarthi/faiss_indexes").strip()

    origins = [
        o.strip()
        for o in os.getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:5173").split(",")
        if o.strip()
    ]

    return AppSettings(
        model_provider=provider,
        hf_base_model=hf_base_model,
        adapter_path=adapter_path,
        adapter_exists=adapter_exists,
        hf_token_configured=hf_token_configured,
        vllm_base_url=vllm_url,
        vllm_configured=vllm_configured,
        faiss_index_dir=faiss_index_dir,
        database_url_configured=bool(db_url),
        database_is_supabase=("supabase.co" in db_url or "supabase.com" in db_url),
        redis_url_configured=bool(redis_url),
        redis_is_upstash=("upstash.io" in redis_url),
        cors_allowed_origins=origins,
        warnings=warnings,
    )
