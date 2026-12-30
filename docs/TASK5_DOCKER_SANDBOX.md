# CodeSarthi Task 5 — Hardened Docker Sandbox & Patch Verification

This document describes the additive Task 5 sandbox and patch verification implementation (`engine/v3_sandbox.py`, `codesarthi/docker/Dockerfile.sandbox`, and the `/api/v3/sandbox/*` routes) without modifying the V2/V3 review engines, datasets, or persisted FAISS indexes.

## 1. Ten Required Docker Sandbox Controls

Every container launched by `engine/v3_sandbox.py` is constructed with `shell=False` and audited by `verify_docker_command_security()` before execution:

| # | Control | Enforcement |
|---|---------|-------------|
| 1 | Network disabled | `--network none` (policy rejects any override) |
| 2 | Non-root execution | `--user 10001:10001` (UID/GID `10001` in `Dockerfile.sandbox`, `/usr/sbin/nologin`) |
| 3 | Read-only root filesystem | `--read-only` + `--tmpfs /tmp:rw,noexec,nosuid,size=64m` |
| 4 | CPU and memory limits | `--cpus 1.00 --memory 512m --memory-swap 512m` (no swap bypass) |
| 5 | Execution timeout | Wall-clock timeout with `docker rm -f <name>` (or process-group `SIGKILL` locally) |
| 6 | Process & file-size limits | `--pids-limit 64 --ulimit fsize=<bytes>:<bytes> --ulimit nofile=256:256` |
| 7 | Temporary isolated workdir | Fresh `tempfile.TemporaryDirectory` copy mounted at `/workspace:rw`; original repo untouched |
| 8 | No application secrets | Allowlisted minimal env only (`PATH`, `PYTHONDONTWRITEBYTECODE`, `PYTHONUNBUFFERED`, `HOME`, `TMPDIR`, `LANG`) |
| 9 | No host Docker socket | Mount auditor explicitly rejects `docker.sock`, `/var/run/docker`, `/etc/passwd`, `/etc/shadow` |
| 10 | Automatic cleanup | `--rm`, `finally` forced container removal, and `TemporaryDirectory` cleanup verified on disk |

Additional hardening: `--cap-drop ALL`, `--security-opt no-new-privileges:true`, `--ipc private`, and HTTP route `POST /api/v3/sandbox/verify` accepts only in-memory `files` (rejects direct host `repo_dir` paths).

## 2. Patch & Two-Repair-Attempt Workflow

1. **Generate minimal patch** — uses caller-supplied `proposed_diff`/`proposed_code`, deterministic V3 rules (`_apply_v3_patch_rule` imported read-only from `engine/codesarthi_v3.py`), or safe `repair_candidates` / missing-stdlib-import repair on retries.
2. **Validate applicability atomically** — `_split_diff_by_file` and `validate_and_apply_unified_diff` reject path traversal (`..`), absolute paths, symlinks, `/dev/null` deletions, `.git/`, `.env`, `docker.sock`, and context mismatches before writing any file.
3. **Apply only to isolated copy** — writes happen exclusively inside a fresh temporary directory; original repository files are hashed before and after in CLI mode to confirm `original_repo_modified: false`.
4. **Run tests & static analysis** — executes `pytest` (if installed), otherwise `python3 -m unittest` when tests exist, otherwise `ast` + `py_compile` (`tests_executed: false`). Runs `ruff` and `bandit` when installed.
5. **Bounded repair loop** — maximum of **2 repair attempts** (3 total runs: initial + 2 retries), feeding previous `stdout`/`stderr`/`exit_code` into subsequent attempts.
6. **Never auto-apply** — unapproved patches are never written back to the source repository.

## 3. Separate Five-Flag Reporting Contract

Every `verify` response reports five independent booleans:

- `patch_generated`
- `patch_applied`
- `tests_executed`
- `tests_passed`
- `sandbox_isolation_verified`

`verified` is set to `true` **only** when all five flags are `true` and `original_repo_modified` is `false`.

## 4. Current Host Environment Status (Honest Reporting)

On the current container host:
- **Installed**: `git`, `python3`, `node`
- **Not installed**: `docker`, `pytest`, `ruff`, `bandit`, `patch`

Therefore:
- `GET /api/v3/sandbox/health` reports `status: "degraded_no_docker"`, `active_backend: "isolated_temp_sandbox"`, `sandbox_isolation_available: false`.
- Test runs execute inside an isolated temporary directory using scrubbed env, POSIX `RLIMIT_FSIZE`/`RLIMIT_CPU`/`RLIMIT_NOFILE`, process-group timeout kill, `python3 -m unittest`, and verified temp-directory cleanup.
- `sandbox_isolation_verified` and `verified` are honestly returned as `false` until executed inside a real hardened Docker container.
- Note: `RLIMIT_NPROC` is intentionally enforced via Docker `--pids-limit 64` (per-container PID namespace) rather than host-shared UID `setrlimit` during local fallback so concurrent host processes are never disrupted.

## 5. Building & Running on a Docker Host

```bash
docker build -f codesarthi/docker/Dockerfile.sandbox -t codesarthi-sandbox:latest codesarthi
```

When the Docker daemon is reachable, `engine/v3_sandbox.py` automatically switches to `active_backend: "docker"`, runs `pytest`, `ruff`, and `bandit` inside the hardened container, and verifies all 10 isolation controls before setting `sandbox_isolation_verified: true`.

## 6. Verification Suite

- Unit & integration tests: `npx tsx server/__tests__/task5Sandbox.test.ts` (12 checks covering Docker policy auditing, weakened-flag rejection, successful isolated patch, max 2 repair exhaustion, repair success, traversal/mismatch rejection, timeout kill, `RLIMIT_FSIZE` violation, secret scrubbing, mocked Docker honesty contract, HTTP path restriction, and preserved artifact hashes).
- Endpoints:
  - `GET /api/v3/sandbox/health`
  - `POST /api/v3/sandbox/verify` (authenticated via `requireAuth`)
