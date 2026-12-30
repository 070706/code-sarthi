# CodeSarthi Task 8: GitHub Pull Request Integration

## Overview
CodeSarthi Task 8 implements an end-to-end GitHub pull request webhook review workflow using HMAC-SHA256 signature verification, incremental Tree-sitter indexing, the full CodeSarthi V3 pipeline (Task 3 combined context retrieval + Task 6 calibrated noise reduction), deterministic comment deduplication, rate-limit-aware review publication, review history persistence, and strict manual patch approval enforcement.

## Setup & Scoped GitHub Integration
Configure the following environment variables on the server (never in frontend bundles):

- `GITHUB_WEBHOOK_SECRET` — Shared secret configured on the GitHub App / repository webhook for HMAC-SHA256 verification (`X-Hub-Signature-256`). When unset, `POST /api/github/webhook` fails closed with HTTP `503`.
- `GITHUB_TOKEN` — Scoped GitHub App installation token or fine-grained token. Minimum recommended permissions:
  - `Pull requests`: Read & Write (read diffs/comments, post inline review comments)
  - `Contents`: Read (fetch changed files at head commit SHA)
  - `Metadata`: Read
  When unset, CodeSarthi records comments locally and reports publication honestly as `dry_run_no_token` without fabricating live GitHub posts.
- Webhook URL: `POST /api/github/webhook`
- Subscribed events: `pull_request` (`opened`, `reopened`, `synchronize`)

## End-to-End Workflow
1. **Signature & auth verification** — Constant-time HMAC-SHA256 verification (`crypto.timingSafeEqual`) on raw request bytes (`401` on invalid signature, `503` if secret unset).
2. **Delivery deduplication** — Tracks `X-GitHub-Delivery` IDs in `webhookDeliveries` and returns `duplicate_delivery` without re-running reviews on repeated deliveries.
3. **Event & action filtering** — Reviews only `pull_request` `opened`, `reopened`, and `synchronize` actions. Other events (`push`, etc.) and PR actions (`labeled`, etc.) are logged cleanly and skipped.
4. **Diff retrieval & ignore policy** — Fetches the PR diff from GitHub (or reads an explicitly labeled `signed_webhook_replay` payload when `X-CodeSarthi-Replay: true` is sent with a valid HMAC signature). Strips ignored directories (`DEFAULT_IGNORED_DIRS` + user `ignoredFolders`), lockfiles, minified bundles, and sensitive files (`.env*`, `.pem`, `.key`, `id_rsa`, `id_ed25519`) via `filterDiffByIgnoredDirs`.
5. **Incremental Tree-sitter indexing** — Computes SHA-256 per kept file and calls `parseWithTreeSitter` only for new or changed PR files; unchanged cached files are reused.
6. **Full CodeSarthi V3 review pipeline** — Runs `engine/codesarthi_context_v3.py` (`combined` strategy with token budget) followed by `engine/v3_noise_reduction.py` using Task 6 validation-calibrated thresholds (`low=0.65`, `medium=0.58`, `high=0.50`, `critical=0.50`, `high_severity_verified_floor=0.45`, `issue_similarity_threshold=0.65`) and honoring user `minSeverity`.
7. **Comment deduplication** — Computes a deterministic SHA-256 fingerprint from `(repo, prNumber, filePath, line, normalizedIssue)` and checks stored records (plus remote PR review comments when live with a token).
8. **Publication & rate-limit handling** — Posts `event: 'COMMENT'` inline reviews via `postGitHubPullRequestReview` with bounded exponential backoff on `429` / `502` / `503` / `504` and structured error reporting for `403 remaining=0` (`rate_limited`) and `401` (`unauthorized`). Failed/rate-limited comments are not locked into dedup so retries can succeed later.
9. **Review history & dashboard** — Persists PR records, review sessions, findings, webhook deliveries, and comment fingerprints. `PullRequestsPage` displays webhook status, event source (`live` / `replayed`), publication status, duplicates skipped, ignored files, duration, and recent deliveries.
10. **Manual patch approval safety** — Unverified patches are never auto-published or auto-applied. PR records enforce `patchApprovalRequired: true`, findings start as `status: 'new'` with `patchId: null`, and `PATCH /api/patches/:id/status` requires explicit manual approval (`autoApplied: false`).

## API Endpoints
- `POST /api/github/webhook` — HMAC-SHA256 verified PR webhook handler.
- `GET /api/github/integration/status` — Authenticated non-secret integration configuration and safety status.
- `GET /api/github/webhook/deliveries` — Authenticated recent webhook delivery history scoped to the user's repositories.
- `POST /api/pull-requests/:id/review` — Runs PR review with ignored-directory filtering and Task 6 noise reduction.
- `PATCH /api/patches/:id/status` — Manual patch approval gate (`autoApplied: false`).

## Verification Against 3 Previously Unseen Pull Requests
**Execution note:** Live GitHub webhooks cannot reach this container host, and `GITHUB_TOKEN` is unset. Therefore, all 3 unseen PRs were verified via realistic **HMAC-SHA256 signed webhook replays** (`event_source: "signed_webhook_replay"`) against an isolated temporary store. No live GitHub comments were posted, and no live repository data was modified.

Machine-readable output: `codesarthi/evaluation/benchmarks/task8_github/pr_replay_results.json`.

| Repository & PR | Action | Event Source | Files Reviewed (Ignored) | Findings | False Positives | Noise Dropped | Exec Time | Publication Result |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `acme-unseen/billing-api#101` | `opened` | `signed_webhook_replay` | `src/billing/invoices.py`, `src/billing/helpers.py` (`node_modules/vendor-lib/index.js`, `.env.production` ignored) | 1 (`critical`: SQLi at `invoices.py:3`) | 0 | 0 | 233 ms | `dry_run_no_token` |
| `acme-unseen/web-portal#202` | `synchronize` | `signed_webhook_replay` | `src/components/CommentCard.tsx`, `src/components/SafeBadge.tsx`, `src/utils/format.ts` (0 ignored) | 1 (`high`: XSS at `CommentCard.tsx:2`) | 0 | 1 | 2225 ms | `dry_run_no_token` |
| `acme-unseen/ingest-worker#303` | `reopened` | `signed_webhook_replay` | `src/worker/jobs.py`, `src/worker/etag.py` (0 ignored) | 1 (`medium`: bare `except:` at `jobs.py:5`) | 0 | 0 | 217 ms | `dry_run_no_token` (repeat delivery rejected; 1 dup comment skipped on new delivery ID) |

### Key Findings During Testing
- Caught and fixed a cross-file sanitization leak in `engine/v3_noise_reduction.py`: the file-level XSS guard previously scanned the entire multi-file `diff_text`, allowing `DOMPurify.sanitize` in `SafeBadge.tsx` to suppress a genuine unsanitized `dangerouslySetInnerHTML` vulnerability in `CommentCard.tsx`. Scoped the check strictly to the finding's own file/hunk.
- Confirmed incremental Tree-sitter indexing re-parsed only changed files (`invoices.py`, `CommentCard.tsx`, `jobs.py`) and reused unchanged files (`helpers.py`, `SafeBadge.tsx`, `format.ts`, `etag.py`).
- Confirmed frozen `codesarthi/training/data/prepared/test.jsonl` (`368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a`), live `.codesarthi_data/store.json`, and `.codesarthi_data/faiss_indexes/` remained untouched.
- Verified automated regression suites: `task8GitHubPr.test.ts` (8/8), `task6NoiseReduction.test.ts` (11/11), `task7FullEvaluation.test.ts` (8/8), `task5Sandbox.test.ts` (12/12), `treeSitter.test.ts` (13/13).
