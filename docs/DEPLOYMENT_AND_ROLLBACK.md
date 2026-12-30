# CodeSarthi V3 Deployment & Rollback Guide

> **Release Readiness Status:** Ready for local/staging AST-only operation. **NOT** production-ready for live GPU inference, live Docker sandbox execution, or live GitHub PR webhook traffic until those external host integrations are provisioned and verified end-to-end.

## 1. Runtime Architecture

- **Web/API Server:** Express + TypeScript (`server.ts`) listening on `0.0.0.0:${PORT}` (default `3000`).
- **Frontend:** React 19 + Vite SPA built to `dist/` (`npm run build`) and served by Express when `NODE_ENV=production` (or via `vite.middlewares` in dev).
- **Parsing Engine:** WebAssembly Tree-sitter (`web-tree-sitter` + `tree-sitter-wasms`) supporting 8 languages (`python`, `javascript`, `typescript`, `java`, `go`, `rust`, `c`, `cpp`), with `@babel/parser` and Python stdlib `ast` fallback.
- **Review / Context / Noise / Sandbox Engine:** Python 3.11 stdlib bridge scripts in `engine/` (`codesarthi_engine.py`, `codesarthi_v3.py`, `codesarthi_context_v3.py`, `v3_noise_reduction.py`, `v3_model_provider.py`, `v3_sandbox.py`).
- **Persistence (current host):** `.codesarthi_data/store.json` and `.codesarthi_data/faiss_indexes/` (`*.meta.json` + `*.vectors.f32`).
- **Production Database Target (external host):** PostgreSQL + Redis definitions live in `codesarthi/backend/app/models/schema.py` and `codesarthi/infrastructure/docker-compose.yml` (not provisioned on this host).

## 2. Environment Variables

Configure secrets strictly via server-side environment variables (never prefix private keys with `VITE_`). See `.env.example` for the full list:

| Variable | Purpose | Required For |
| --- | --- | --- |
| `JWT_SECRET` | HS256 JWT signing secret (falls back to ephemeral random bytes per boot if unset) | Stable sessions across restarts |
| `CORS_ALLOWED_ORIGINS` | Comma-separated explicit origin allowlist (wildcards `*` are ignored) | Cross-origin browser clients |
| `GITHUB_TOKEN` | GitHub PAT / App installation token (`pull_requests: write`, `contents: read`, `metadata: read`) | Live PR diff fetch & comment publishing |
| `GITHUB_WEBHOOK_SECRET` | HMAC-SHA256 secret matching GitHub webhook config | `POST /api/github/webhook` (fails closed with `503` if unset) |
| `MODEL_PROVIDER` | `ast_only` (default), `local_transformers`, or `vllm` | Switching review inference backend |
| `HF_BASE_MODEL` | Base Hugging Face model ID (default `Qwen/Qwen2.5-Coder-7B-Instruct`) | Qwen adapter / vLLM inference |
| `CODESARTHI_ADAPTER_PATH` | Local directory containing `adapter_config.json` and `.safetensors`/`.bin` weights | Local QLoRA PEFT inference |
| `HF_TOKEN` | Hugging Face token for private repos | Private adapter download |
| `CODESARTHI_LOAD_IN_4BIT` | Enable 4-bit NF4 quantization (default `true`) | Local GPU memory efficiency |
| `CODESARTHI_ALLOW_AST_FALLBACK` | Fall back to `ast_only` when adapter/GPU is unavailable (default `true`) | Safe degradation vs strict failure |
| `CODESARTHI_INFERENCE_TIMEOUT_S` | Per-review model timeout in seconds (default `90`) | Bounding LLM latency |
| `CODESARTHI_MAX_NEW_TOKENS` | Max generated tokens per review (default `1024`) | Bounding generation size |
| `VLLM_BASE_URL` / `VLLM_MODEL_NAME` | External OpenAI-compatible vLLM server | Optional GPU serving |
| `CODESARTHI_SANDBOX_IMAGE` | Hardened sandbox image tag (`codesarthi-sandbox:latest`) | Docker patch verification |
| `FAISS_INDEX_DIR` | Override vector index storage directory (default `.codesarthi_data/faiss_indexes`) | Persistent index volume |
| `DATABASE_URL` / `REDIS_URL` | External PostgreSQL / Redis connection strings | Optional Python FastAPI stack |

## 3. Build & Run Commands

```bash
# Install dependencies (npm only)
npm install

# Type-check and build frontend production bundle
npm run lint
npm run build

# Start production server on 0.0.0.0:3000
NODE_ENV=production npm start
```

### Health & Readiness Checks

```bash
curl -fsS http://localhost:3000/api/health
curl -fsS http://localhost:3000/api/status
curl -fsS http://localhost:3000/api/v3/status
curl -fsS http://localhost:3000/api/v3/model/health
curl -fsS http://localhost:3000/api/v3/sandbox/health
```

Security headers (`X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy`) and `X-Request-Id` are attached to API responses. Unknown `/api/*` paths return JSON `404`; malformed JSON returns JSON `400`; unhandled runtime errors return JSON `500` with a request ID (no raw stack traces).

## 4. Enabling External Integrations (Required Before Production Traffic)

1. **Docker Sandbox (Task 5):**
   - Build the hardened non-root image on a Docker-enabled host:
     `docker build -f codesarthi/docker/Dockerfile.sandbox -t codesarthi-sandbox:latest codesarthi/`
   - Verify `GET /api/v3/sandbox/health` reports `sandbox_isolation_available: true` and `docker_security_audit.secure: true`.
2. **Qwen2.5-Coder-7B QLoRA Inference (Task 4):**
   - Train the adapter off-host using `codesarthi/training/kaggle_train_qlora.py`.
   - Mount the adapter directory containing `adapter_config.json` and `.safetensors` / `.bin` weights.
   - Set `MODEL_PROVIDER=local_transformers`, `CODESARTHI_ADAPTER_PATH=/path/to/adapter`, and optionally `CODESARTHI_ALLOW_AST_FALLBACK=false` in strict GPU deployments.
   - Confirm `GET /api/v3/model/health` reports `real_inference_verified` after a live smoke review.
3. **Live GitHub App / Webhook (Task 8):**
   - Set `GITHUB_TOKEN` and `GITHUB_WEBHOOK_SECRET` on the server.
   - Point GitHub's `pull_request` webhook (`opened`, `reopened`, `synchronize`) to `https://<host>/api/github/webhook` with `application/json`.
   - Confirm invalid signatures return `401` and a live PR delivery appears under `GET /api/github/webhook/deliveries`.

## 5. Rollback Procedure (Preserving V2)

The V2 engine (`engine/codesarthi_engine.py`) is fully preserved alongside V3 (`engine/codesarthi_v3.py`) and requires no destructive data migration to revert.

### Option A — Per-Request / API Rollback (Zero Downtime)
- Pass `"engineVersion": "v2"` to:
  - `POST /api/pull-requests/:id/review`
  - `POST /api/reviews/run`
  - `POST /api/findings/:id/patch`
- All existing repositories, chunks, call graphs, and `.codesarthi_data/faiss_indexes/` artifacts remain compatible with V2.

### Option B — Model Provider Rollback
- Set `MODEL_PROVIDER=ast_only` (or remove `CODESARTHI_ADAPTER_PATH` / `VLLM_BASE_URL`) and restart the service.
- Verify `GET /api/v3/model/health` reports `requested_provider: "ast_only"` and `ready: true`.

### Option C — Full Service Rollback & Backup
- Snapshot `.codesarthi_data/store.json` and `.codesarthi_data/faiss_indexes/` before deploying upgrades.
- To restore, stop the server (`SIGTERM` triggers graceful drain), restore the snapshot directory, check out the previous release tag, run `npm install && npm run build`, and start with `NODE_ENV=production npm start`.
- Do **not** overwrite frozen evaluation splits (`codesarthi/training/data/prepared/test.jsonl`, SHA-256 `368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a`).
