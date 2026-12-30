# CodeSarthi V3 — V2 QLoRA Adapter Integration (`local_transformers`)

## 1. Honest Current Runtime Status
**Real adapter-backed inference has NOT been executed in this container** because:
1. No V2 PEFT QLoRA adapter files (`adapter_config.json` + `.safetensors`/`.bin`) exist on disk in this workspace, and `CODESARTHI_ADAPTER_PATH` is unset.
2. This host container has **no CUDA GPU** (`nvidia-smi` absent) and does not have `torch`, `transformers`, `peft`, `bitsandbytes`, or `accelerate` installed.
3. `MODEL_PROVIDER` defaults to `ast_only`. All deterministic reviews executed here are explicitly tagged `analysis_mode: "ast_only"` (or `"ast_only_fallback"`) with `llm_invoked: false` and `real_inference_verified: false`.

## 2. Architecture Overview
Added `/engine/v3_model_provider.py` (without modifying the original V2 adapter, datasets, `engine/codesarthi_engine.py`, `engine/codesarthi_v3.py`, or `engine/codesarthi_context_v3.py`):
- **Supported providers:** `ast_only` (default), `local_transformers` (`Qwen/Qwen2.5-Coder-7B-Instruct` + existing V2 PEFT QLoRA adapter), and optional `vllm`.
- **Hardware-aware loading:** Enables 4-bit NF4 quantization via `BitsAndBytesConfig(load_in_4bit=True, bnb_4bit_quant_type="nf4", bnb_4bit_use_double_quant=True)` with automatic `bfloat16` (Ampere+) / `float16` (T4/Volta) compute dtype when CUDA + `bitsandbytes` are available. Loads the PEFT adapter read-only (`PeftModel.from_pretrained(..., is_trainable=False)`).
- **Singleton reuse:** `LocalTransformersSingleton` uses a thread lock and cache key `(base_model, adapter_path, nf4_enabled)` so the base model and adapter load **once** per process and are reused across requests. Calling `unload()` releases references and calls `gc.collect()` + `torch.cuda.empty_cache()`.
- **Timeout & error handling:** Runs generation inside a bounded `ThreadPoolExecutor` with configurable timeout (`CODESARTHI_INFERENCE_TIMEOUT_S`, default `90s`). Invalid JSON, missing weights, OOM, or timeouts either fall back honestly to `ast_only_fallback` (when `CODESARTHI_ALLOW_AST_FALLBACK=true`) or return structured errors (`model_not_ready` / `inference_failed`).
- **Context & validation preserved:** Pairs existing Task 3 context retrieval (`engine/codesarthi_context_v3.py`) with Qwen ChatML prompts and validates every model finding through `v3.validate_findings_v3` (strict 9-field schema preserving `critical` severity, line-level verbatim evidence check, deduplication).
- **Security boundary:** All model weights, `CODESARTHI_ADAPTER_PATH`, and `HF_TOKEN` remain strictly server-side (verified zero references in `src/`). Health endpoints return boolean flags only (`hf_token_configured: true|false`).

## 3. Server Endpoints Added
- `GET /api/v3/model/health` — Public non-secret readiness, dependency, adapter integrity (`adapter_has_config`, `adapter_has_weights`), hardware (`cuda_available`, `nf4_supported`, `vram_gb`), singleton load state, and `real_inference_verified` flag.
- `POST /api/v3/model/review` — Authenticated V3 context retrieval + provider-abstracted review returning `requested_provider`, `active_provider`, `analysis_mode`, `llm_invoked`, `fallback_active`, `fallback_reason`, `model_health`, `context`, `kept_findings`, and `dropped_findings`.
- `GET /api/v3/status` — Extended with safe `adapterConfigured`, `adapterReady`, `loadIn4Bit`, and `allowAstFallback` flags.

## 4. GPU Memory & Installation Requirements

### Hardware / VRAM Estimates (`Qwen/Qwen2.5-Coder-7B-Instruct` + QLoRA Adapter)
| Precision / Mode | Base Model Weights | Adapter + KV Cache Overhead | Recommended GPU VRAM | Example GPUs |
|---|---:|---:|---:|---|
| **4-bit NF4 + double quant (default)** | ~4.5–5.2 GB | ~1.5–4.0 GB (4k ctx) | **≥ 12–16 GB** | Kaggle T4 (16 GB), L4 (24 GB), RTX 3090/4090 (24 GB) |
| FP16 / BF16 (no 4-bit) | ~14.5 GB | ~2.0–6.0 GB (4k ctx) | **≥ 24 GB** | A10G (24 GB), L4 (24 GB), A100 (40/80 GB) |
| CPU only | ~28–30 GB RAM (FP32) | Very slow (>60s/review) | Not recommended | Interactive fallback: `ast_only` |

### Python Installation (on GPU Host)
```bash
pip install --upgrade torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu121
pip install "transformers>=4.45.0" "peft>=0.13.0" "accelerate>=0.34.0" "bitsandbytes>=0.44.0" "safetensors>=0.4.5"
```

### Server Environment Configuration
```env
MODEL_PROVIDER="local_transformers"
HF_BASE_MODEL="Qwen/Qwen2.5-Coder-7B-Instruct"
CODESARTHI_ADAPTER_PATH="/path/to/codesarthi-v2-qlora-adapter"
CODESARTHI_LOAD_IN_4BIT="true"
CODESARTHI_INFERENCE_TIMEOUT_S="90"
CODESARTHI_MAX_NEW_TOKENS="1024"
CODESARTHI_ALLOW_AST_FALLBACK="true"
# Optional if adapter or base repo is private on Hugging Face (server-side only):
HF_TOKEN=""
```

## 5. Verification Procedure on a GPU Host (When Adapter Is Attached)
1. Confirm adapter directory contains `adapter_config.json` and `adapter_model.safetensors` (or `.bin`).
2. Start server and inspect `GET /api/v3/model/health` — verify `ready: true`, `hardware.nf4_supported: true`, `adapter_has_config: true`, `adapter_has_weights: true`.
3. Send a test request to `POST /api/v3/model/review` on a semantic defect (e.g., `t2-def-021` inverted comparison) — confirm `llm_invoked: true`, `analysis_mode: "llm_adapter"`, and `real_inference_verified: true`.
4. Send a second request — confirm `model_health.model_load_count` stays `1` (singleton reuse verified).
5. Run `codesarthi/evaluation/evaluate_task2_benchmark.py` with `MODEL_PROVIDER=local_transformers` to record actual adapter-backed Precision/Recall/F1 metrics on `task2-bench-v1.0.0`.
