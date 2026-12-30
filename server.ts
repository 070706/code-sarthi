import 'dotenv/config';
import crypto from 'crypto';
import express, {type Request, type Response} from 'express';
import fs from 'fs';
import path from 'path';
import JSZip from 'jszip';
import {createServer as createViteServer} from 'vite';
import {
  type AuthedRequest,
  hashPassword,
  requireAuth,
  sanitizeUser,
  signJwt,
  verifyPassword,
} from './server/auth.ts';
import {
  fetchGitHubPullRequestDiff,
  fetchGitHubPullRequests,
  fetchGitHubRepoFiles,
  fetchGitHubRepoMetadata,
  filterDiffByIgnoredDirs,
  GitHubApiError,
  listAccessibleGitHubRepos,
  parseGitHubOwnerRepo,
  type RepoFetchResult,
  verifyGitHubWebhookSignature,
} from './server/github.ts';
import {handleGitHubPullRequestWebhook} from './server/githubWebhookPipeline.ts';
import {
  collectWorkspaceFiles,
  runNoiseReductionV3,
  runPythonEngine,
  runV3Engine,
  runV3ModelProvider,
  runV3Sandbox,
} from './server/pythonBridge.ts';
import {
  getLoadedTreeSitterLanguages,
  initTreeSitter,
  isTreeSitterAvailable,
} from './server/treeSitterParser.ts';
import {getEnvConfig} from './server/envConfig.ts';
import {
  deleteVectorIndexFiles,
  detectBinary,
  detectPythonPackage,
  type EngineCleanDatasetResponse,
  type EnginePatchResponse,
  type EngineReviewResponse,
  FAISS_INDEX_DIR,
  getIndexingProgress,
  indexRepositoryFiles,
  parseDiffStats,
  refreshGitHubRepository,
  setIndexingProgress,
  summarizeRepository,
} from './server/repoService.ts';
import {
  type FindingRecord,
  type FindingStatus,
  getOrCreateSettings,
  loadStore,
  logActivity,
  makeId,
  nowIso,
  type PatchRecord,
  type PullRequestRecord,
  registerStorePersistenceHook,
  replaceStoreCache,
  type RepositoryRecord,
  type ReviewSessionRecord,
  saveStore,
  type Severity,
} from './server/store.ts';
import {
  getSupabaseStatus,
  hydrateStoreFromSupabase,
  scheduleSupabaseSync,
} from './server/supabase.ts';

const PORT = Number(process.env.PORT || 3000);
const REPO_ROOT = path.resolve(process.cwd(), 'codesarthi');
const DIST_DIR = path.resolve(process.cwd(), 'dist');

const FILE_META: Record<string, {task: string; description: string; language: string}> = {
  'README.md': {task: 'Overview', description: 'Architecture guide, laptop dry-run quickstart, and GPU training commands', language: 'markdown'},
  'requirements.txt': {task: 'Overview', description: 'Python 3.11+ dependencies across parsing, QLoRA, LangGraph, and FastAPI', language: 'text'},
  'config.yaml': {task: 'Overview', description: 'Repo paths, ignored folders, GPU mode (24gb/16gb), thresholds, and dry_run flag', language: 'yaml'},
  'docker/Dockerfile.sandbox': {task: 'Task 5', description: 'Minimal non-root isolated pytest sandbox image', language: 'dockerfile'},
  'backend/app/main.py': {task: 'Backend', description: 'Production FastAPI entrypoint mounting modular routers and OpenAPI docs', language: 'python'},
  'backend/app/models/schema.py': {task: 'Backend', description: 'All 21 relational PostgreSQL SQLAlchemy tables', language: 'python'},
  'backend/app/workers/tasks.py': {task: 'Backend', description: 'Celery background worker task definitions', language: 'python'},
  'infrastructure/docker-compose.yml': {task: 'DevOps', description: 'PostgreSQL, Redis, FastAPI backend, and Celery worker stack with persistent FAISS volume', language: 'yaml'},
  'infrastructure/docker/Dockerfile.backend': {task: 'DevOps', description: 'Backend container image definition', language: 'dockerfile'},
  'src/indexer/parser.py': {task: 'Task 1', description: 'Tree-sitter Python AST parser (with stdlib ast fallback)', language: 'python'},
  'src/indexer/graph_store.py': {task: 'Task 1', description: 'NetworkX call graph with incremental commit-based refresh', language: 'python'},
  'src/indexer/vector_store.py': {task: 'Task 1', description: 'FAISS CPU local vector index with disk persistence and incremental sync', language: 'python'},
  'src/retrieval/context_builder.py': {task: 'Task 3', description: 'Unified build_context(diff, strategy, max_tokens)', language: 'python'},
  'src/training/data_cleaner.py': {task: 'Task 4', description: 'Filters vague, rude, short, and duplicate comments', language: 'python'},
  'src/training/train_qlora.py': {task: 'Task 4', description: '4-bit QLoRA fine-tuning for Qwen2.5-Coder-7B', language: 'python'},
  'src/training/eval_coding.py': {task: 'Task 4', description: 'HumanEval+ and MBPP+ coding regression wrapper', language: 'python'},
  'src/review/schemas.py': {task: 'All Tasks', description: 'Shared Pydantic models for findings, patches, and benchmarks', language: 'python'},
  'src/review/baselines.py': {task: 'Task 2', description: 'Ruff, Bandit, and untuned LLM baselines', language: 'python'},
  'src/review/reviewer.py': {task: 'Task 4', description: 'Local Transformers + PEFT QLoRA inference with optional vLLM provider', language: 'python'},
  'src/sandbox/patcher.py': {task: 'Task 5', description: 'Unified diff patch generator and hunk applier', language: 'python'},
  'src/sandbox/runner.py': {task: 'Task 5', description: 'Isolated Docker pytest runner (max 2 repair loops)', language: 'python'},
  'src/filtering/noise_filter.py': {task: 'Task 6', description: 'Deduplication, exact code-evidence verification, and confidence gating', language: 'python'},
  'src/orchestration/workflow.py': {task: 'Orchestration', description: 'LangGraph state machine retrieve -> review -> patch -> test -> filter', language: 'python'},
  'src/evaluation/benchmark.py': {task: 'Task 2', description: '60 defective + 40 clean PR benchmark loader and scorer', language: 'python'},
  'src/evaluation/evaluate_all.py': {task: 'Task 7', description: 'Full ablation report and 50-comment human rating CSV export', language: 'python'},
  'src/api/webhook.py': {task: 'Task 8', description: 'FastAPI GitHub webhook, HMAC check, and HTML dashboard', language: 'python'},
  'tests/test_pipeline.py': {task: 'Verification', description: 'Unit and smoke tests covering the core pipeline', language: 'python'},
};

function inferLanguage(relPath: string): string {
  if (relPath.endsWith('.py')) return 'python';
  if (relPath.endsWith('.yaml') || relPath.endsWith('.yml')) return 'yaml';
  if (relPath.endsWith('.md')) return 'markdown';
  if (relPath.includes('Dockerfile')) return 'dockerfile';
  return 'text';
}

function collectFiles(dir: string, base: string): string[] {
  const results: string[] = [];
  if (!fs.existsSync(dir)) return results;
  for (const entry of fs.readdirSync(dir, {withFileTypes: true})) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      results.push(...collectFiles(full, base));
    } else if (entry.isFile()) {
      results.push(path.relative(base, full).split(path.sep).join('/'));
    }
  }
  return results.sort();
}

function resolveSafeRepoFile(rawPath: unknown): string | null {
  if (typeof rawPath !== 'string' || !rawPath.trim()) return null;
  const normalized = path.posix.normalize(rawPath).replace(/^\/+/, '');
  if (normalized.startsWith('..') || normalized.includes('../')) return null;
  const resolved = path.resolve(REPO_ROOT, normalized);
  if (!resolved.startsWith(REPO_ROOT + path.sep)) return null;
  if (!fs.existsSync(resolved)) return null;
  const realRoot = fs.realpathSync(REPO_ROOT);
  const realTarget = fs.realpathSync(resolved);
  if (!realTarget.startsWith(realRoot + path.sep)) return null;
  if (!fs.statSync(realTarget).isFile()) return null;
  return realTarget;
}

function parseCorsAllowlist(): Set<string> {
  const raw = (process.env.CORS_ALLOWED_ORIGINS || '').trim();
  if (!raw) return new Set();
  return new Set(
    raw
      .split(',')
      .map((s) => s.trim().replace(/\/+$/, ''))
      .filter((s) => s && s !== '*')
  );
}

function logEvent(level: 'info' | 'warn' | 'error', event: string, meta: Record<string, unknown> = {}): void {
  const line = JSON.stringify({
    ts: new Date().toISOString(),
    level,
    service: 'codesarthi',
    event,
    ...meta,
  });
  if (level === 'error') {
    console.error(line);
  } else if (level === 'warn') {
    console.warn(line);
  } else {
    console.log(line);
  }
}

const VALID_FINDING_STATUSES = new Set<FindingStatus>(['new', 'confirmed', 'rejected', 'fixed', 'verified']);
const VALID_SEVERITIES = new Set<Severity>(['critical', 'high', 'medium', 'low']);

async function startServer() {
  registerStorePersistenceHook(scheduleSupabaseSync);
  if (getSupabaseStatus().readyForServerSync) {
    try {
      const remoteStore = await hydrateStoreFromSupabase();
      if (remoteStore) {
        replaceStoreCache(remoteStore);
        logEvent('info', 'supabase_hydrated', {
          users: remoteStore.users.length,
          repositories: remoteStore.repositories.length,
        });
      }
    } catch (err) {
      logEvent('warn', 'supabase_hydration_failed', {
        error: err instanceof Error ? err.message : String(err),
      });
    }
  }

  const app = express();
  app.set('trust proxy', 1);
  app.disable('x-powered-by');

  const corsAllowlist = parseCorsAllowlist();

  // Baseline security headers (omitting X-Frame-Options to remain iframe-compatible)
  app.use((_req, res, next) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'strict-origin-when-cross-origin');
    res.setHeader('Permissions-Policy', 'camera=(), microphone=(), geolocation=()');
    next();
  });

  // Explicit CORS allowlist only (never emits wildcard * on authenticated routes)
  app.use((req, res, next) => {
    const origin = typeof req.headers.origin === 'string' ? req.headers.origin.trim() : '';
    if (origin && corsAllowlist.has(origin)) {
      res.setHeader('Access-Control-Allow-Origin', origin);
      res.setHeader('Vary', 'Origin');
      res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization');
      res.setHeader('Access-Control-Allow-Methods', 'GET, POST, PUT, PATCH, DELETE, OPTIONS');
      if (req.method === 'OPTIONS') {
        res.status(204).end();
        return;
      }
    }
    next();
  });

  // Structured API request logging (excludes auth headers, cookies, tokens, and bodies)
  app.use((req: Request & {requestId?: string}, res: Response, next) => {
    if (!req.path.startsWith('/api/')) {
      next();
      return;
    }
    const requestId = crypto.randomBytes(6).toString('hex');
    req.requestId = requestId;
    res.setHeader('X-Request-Id', requestId);
    const startedAt = Date.now();
    res.on('finish', () => {
      if (req.path === '/api/health' && res.statusCode < 400) return;
      logEvent(res.statusCode >= 500 ? 'error' : res.statusCode >= 400 ? 'warn' : 'info', 'http_request', {
        requestId,
        method: req.method,
        path: req.path,
        status: res.statusCode,
        durationMs: Date.now() - startedAt,
      });
    });
    next();
  });

  // Capture rawBody specifically for HMAC GitHub webhook verification
  app.use(
    express.json({
      limit: '4mb',
      verify: (req: Request & {rawBody?: Buffer}, _res, buf) => {
        req.rawBody = buf;
      },
    })
  );

  // Runtime environment capability check (never exposes secret values)
  const infraCapabilities = {
    python: detectBinary('python3'),
    git: detectBinary('git'),
    ruff: detectBinary('ruff'),
    bandit: detectBinary('bandit'),
    docker: detectBinary('docker'),
    pytest: detectBinary('pytest'),
    faiss: detectPythonPackage('faiss'),
    networkx: detectPythonPackage('networkx'),
    treeSitter: detectPythonPackage('tree_sitter'),
  };

  // Pre-initialize WebAssembly Tree-sitter runtime (non-fatal if unavailable)
  const treeSitterStatus = await initTreeSitter();
  if (!treeSitterStatus.available) {
    console.warn('[CodeSarthi parser] Tree-sitter WASM runtime unavailable; falling back to @babel/parser and Python stdlib ast.');
  }

  // Optional-by-default environment validation (never blocks startup on unset optional services)
  const envCfg = getEnvConfig();
  for (const warn of envCfg.warnings) {
    console.warn(`[CodeSarthi config] ${warn}`);
  }

  // ---------------- Public Health & Status ----------------
  app.get('/api/health', (_req: Request, res: Response) => {
    res.json({
      status: 'ok',
      service: 'codesarthi',
      uptimeSeconds: Math.floor(process.uptime()),
      timestamp: nowIso(),
    });
  });

  app.get('/api/status', (_req: Request, res: Response) => {
    const cfg = getEnvConfig();
    res.json({
      service: 'codesarthi',
      pythonEngineAvailable: infraCapabilities.python,
      ruffAvailable: infraCapabilities.ruff,
      banditAvailable: infraCapabilities.bandit,
      dockerAvailable: infraCapabilities.docker,
      pytestAvailable: infraCapabilities.pytest,
      githubTokenConfigured: cfg.githubTokenConfigured,
      githubWebhookSecretConfigured: cfg.githubWebhookSecretConfigured,
      modelProvider: cfg.modelProvider,
      hfBaseModel: cfg.hfBaseModel,
      adapterConfigured: cfg.adapterExistsOnDisk,
      hfTokenConfigured: cfg.hfTokenConfigured,
      vllmConfigured: cfg.vllmConfigured,
      vllmModel: cfg.vllmModel,
      faissConfigured: true,
      faissAvailable: infraCapabilities.faiss,
      faissIndexDir: path.relative(process.cwd(), FAISS_INDEX_DIR) || '.codesarthi_data/faiss_indexes',
      networkxAvailable: infraCapabilities.networkx,
      treeSitterAvailable: infraCapabilities.treeSitter || isTreeSitterAvailable(),
      treeSitterLanguages: isTreeSitterAvailable() ? getLoadedTreeSitterLanguages() : [],
      postgresConfigured: cfg.databaseConfigured,
      databaseIsSupabase: cfg.databaseIsSupabase,
      supabase: getSupabaseStatus(),
      redisConfigured: cfg.redisConfigured,
      redisIsUpstash: cfg.redisIsUpstash,
    });
  });

  // ---------------- Auth Routes ----------------
  app.post('/api/auth/register', (req: Request, res: Response) => {
    const email = String(req.body?.email || '').trim().toLowerCase();
    const password = String(req.body?.password || '');
    const fullName = String(req.body?.fullName || '').trim();

    if (!email || !email.includes('@') || email.length > 180) {
      res.status(400).json({error: 'Enter a valid email address.'});
      return;
    }
    if (password.length < 8) {
      res.status(400).json({error: 'Password must be at least 8 characters long.'});
      return;
    }
    if (!fullName || fullName.length > 100) {
      res.status(400).json({error: 'Enter your name.'});
      return;
    }

    const store = loadStore();
    if (store.users.some((u) => u.email === email)) {
      res.status(409).json({error: 'An account with this email already exists.'});
      return;
    }

    const ts = nowIso();
    const user = {
      id: makeId('usr'),
      email,
      fullName,
      passwordHash: hashPassword(password),
      role: (store.users.length === 0 ? 'admin' : 'developer') as 'admin' | 'developer',
      githubUsername: null,
      githubConnected: false,
      createdAt: ts,
      updatedAt: ts,
    };
    store.users.push(user);
    getOrCreateSettings(store, user.id);
    logActivity(store, user.id, 'auth', `Registered account ${email}`, 'ok');
    saveStore(store);

    const token = signJwt({sub: user.id, email: user.email});
    res.status(201).json({token, user: sanitizeUser(user)});
  });

  app.post('/api/auth/login', (req: Request, res: Response) => {
    const email = String(req.body?.email || '').trim().toLowerCase();
    const password = String(req.body?.password || '');
    const store = loadStore();
    const user = store.users.find((u) => u.email === email);

    if (!user || !verifyPassword(password, user.passwordHash)) {
      res.status(401).json({error: 'Invalid email or password.'});
      return;
    }

    logActivity(store, user.id, 'auth', `Signed in as ${user.email}`, 'ok');
    saveStore(store);
    const token = signJwt({sub: user.id, email: user.email});
    res.json({token, user: sanitizeUser(user)});
  });

  app.post('/api/auth/logout', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    logActivity(store, req.user!.id, 'auth', `Signed out`, 'ok');
    saveStore(store);
    res.json({status: 'signed_out'});
  });

  app.get('/api/auth/me', requireAuth, (req: AuthedRequest, res: Response) => {
    res.json({user: sanitizeUser(req.user!)});
  });

  app.patch('/api/auth/profile', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const user = store.users.find((u) => u.id === req.user!.id);
    if (!user) {
      res.status(404).json({error: 'User not found.'});
      return;
    }
    const fullName = typeof req.body?.fullName === 'string' ? req.body.fullName.trim() : user.fullName;
    if (!fullName || fullName.length > 100) {
      res.status(400).json({error: 'Name must be between 1 and 100 characters.'});
      return;
    }
    user.fullName = fullName;
    if (typeof req.body?.currentPassword === 'string' && typeof req.body?.newPassword === 'string') {
      if (!verifyPassword(req.body.currentPassword, user.passwordHash)) {
        res.status(400).json({error: 'Current password is incorrect.'});
        return;
      }
      if (req.body.newPassword.length < 8) {
        res.status(400).json({error: 'New password must be at least 8 characters.'});
        return;
      }
      user.passwordHash = hashPassword(req.body.newPassword);
    }
    user.updatedAt = nowIso();
    logActivity(store, user.id, 'account', 'Updated profile settings', 'ok');
    saveStore(store);
    res.json({user: sanitizeUser(user)});
  });

  // ---------------- GitHub Integration ----------------
  app.get('/api/github/repositories', requireAuth, async (_req: AuthedRequest, res: Response) => {
    const token = process.env.GITHUB_TOKEN?.trim();
    if (!token) {
      res.status(400).json({
        error: 'GITHUB_TOKEN is not configured on the server. Add it to Secrets or connect any public GitHub repository by owner/name.',
      });
      return;
    }
    try {
      const repos = await listAccessibleGitHubRepos(token);
      res.json({repositories: repos});
    } catch (err) {
      res.status(502).json({error: err instanceof Error ? err.message : 'GitHub API error.'});
    }
  });

  app.get('/api/github/integration/status', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const userRepos = store.repositories.filter((r) => r.ownerId === req.user!.id);
    const repoNames = new Set(userRepos.map((r) => r.fullName.toLowerCase()));
    const userDeliveries = (store.webhookDeliveries || []).filter((d) =>
      repoNames.has(d.repositoryFullName.toLowerCase())
    );
    const userComments = (store.publishedPrComments || []).filter((c) => c.ownerId === req.user!.id);
    res.json({
      githubTokenConfigured: Boolean(process.env.GITHUB_TOKEN?.trim()),
      githubWebhookSecretConfigured: Boolean(process.env.GITHUB_WEBHOOK_SECRET?.trim()),
      webhookEndpoint: '/api/github/webhook',
      signatureAlgorithm: 'HMAC-SHA256 (X-Hub-Signature-256)',
      handledEvents: ['pull_request'],
      handledActions: ['opened', 'reopened', 'synchronize'],
      requiredAppPermissions: {
        pull_requests: 'write',
        contents: 'read',
        metadata: 'read',
      },
      manualPatchApprovalRequired: true,
      autoPublishUnverifiedPatches: false,
      connectedGitHubRepos: userRepos.filter((r) => r.sourceType === 'github').length,
      recentDeliveriesCount: userDeliveries.length,
      trackedCommentFingerprints: userComments.length,
    });
  });

  app.get('/api/github/webhook/deliveries', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const userRepoNames = new Set(
      store.repositories.filter((r) => r.ownerId === req.user!.id).map((r) => r.fullName.toLowerCase())
    );
    const limitRaw = Number.parseInt(String(req.query.limit || '25'), 10);
    const limit = Number.isFinite(limitRaw) ? Math.min(Math.max(limitRaw, 1), 100) : 25;
    const deliveries = (store.webhookDeliveries || [])
      .filter((d) => userRepoNames.has(d.repositoryFullName.toLowerCase()))
      .slice(0, limit);
    res.json({deliveries});
  });

  app.post('/api/github/webhook', async (req: Request & {rawBody?: Buffer}, res: Response) => {
    const secret = process.env.GITHUB_WEBHOOK_SECRET?.trim() || '';
    const sig = req.headers['x-hub-signature-256'] as string | undefined;
    const event = String(req.headers['x-github-event'] || '');
    const deliveryId = String(req.headers['x-github-delivery'] || '').trim();
    const isReplay = String(req.headers['x-codesarthi-replay'] || '').toLowerCase() === 'true';
    const rawBody = req.rawBody || Buffer.from(JSON.stringify(req.body || {}));

    if (!secret) {
      res.status(503).json({error: 'GITHUB_WEBHOOK_SECRET is not configured on the server.'});
      return;
    }
    if (!verifyGitHubWebhookSignature(rawBody, sig, secret)) {
      res.status(401).json({error: 'Invalid X-Hub-Signature-256 HMAC digest.'});
      return;
    }

    const payload = (req.body || {}) as Record<string, unknown>;
    const store = loadStore();
    const result = await handleGitHubPullRequestWebhook({
      store,
      saveStoreFn: saveStore,
      event,
      deliveryId,
      payload,
      isReplay,
      githubToken: process.env.GITHUB_TOKEN?.trim() || undefined,
      indexDir: FAISS_INDEX_DIR,
    });
    res.status(result.httpStatus).json(result);
  });

  // ---------------- CodeSarthi V3 Status & Benchmark ----------------
  app.get('/api/v3/status', (_req: Request, res: Response) => {
    const cfg = getEnvConfig();
    res.json({
      service: 'codesarthi-v3',
      enginesAvailable: ['v2', 'v3'],
      defaultRollbackEngine: 'v2',
      v3Capabilities: {
        multiLanguageReview: ['python', 'javascript', 'typescript', 'java', 'go', 'rust', 'c', 'cpp'],
        graphVerifiedContracts: true,
        lineLevelEvidenceValidation: true,
        nPlusOneDetection: true,
        safePatternSuppression: true,
        contextLayers: ['changed_diff', 'call_graph', 'vector_similarity', 'covering_tests', 'related_config'],
        sandboxMode: infraCapabilities.docker ? 'docker' : 'isolated_temp_sandbox',
      },
      modelProvider: cfg.modelProvider,
      adapterConfigured: Boolean(cfg.adapterPath),
      adapterReady: cfg.adapterExistsOnDisk && cfg.adapterHasConfig && cfg.adapterHasWeights,
      loadIn4Bit: cfg.loadIn4Bit,
      allowAstFallback: cfg.allowAstFallback,
      dockerAvailable: infraCapabilities.docker,
      pytestAvailable: infraCapabilities.pytest,
      ruffAvailable: infraCapabilities.ruff,
      banditAvailable: infraCapabilities.bandit,
      treeSitterAvailable: infraCapabilities.treeSitter || isTreeSitterAvailable(),
    });
  });

  app.get('/api/v3/model/health', async (_req: Request, res: Response) => {
    try {
      const health = await runV3ModelProvider('health', {}, 20_000);
      res.json(health);
    } catch (err) {
      res.status(500).json({
        error: err instanceof Error ? err.message : 'Failed to inspect model provider health.',
      });
    }
  });

  app.post('/api/v3/model/review', requireAuth, async (req: AuthedRequest, res: Response) => {
    try {
      const body = (req.body || {}) as Record<string, unknown>;
      const result = await runV3ModelProvider('review', {
        files: body.files || {},
        diff: String(body.diff || ''),
        chunks: body.chunks || [],
        graph: body.graph || {nodes: [], edges: []},
        strategy: String(body.strategy || 'combined'),
        max_tokens: Number(body.maxTokens || body.max_tokens || 4096),
        min_confidence: body.minConfidence ?? body.min_confidence ?? 0.65,
        min_severity: String(body.minSeverity || body.min_severity || 'low'),
        require_evidence: body.requireEvidence ?? body.require_evidence ?? true,
        model_config: body.modelConfig || body.model_config || {},
      });
      res.json(result);
    } catch (err) {
      res.status(500).json({
        error: err instanceof Error ? err.message : 'Model provider review failed.',
      });
    }
  });

  app.get('/api/v3/sandbox/health', async (_req: Request, res: Response) => {
    try {
      const health = await runV3Sandbox('health', {}, 20_000);
      res.json(health);
    } catch (err) {
      res.status(500).json({
        error: err instanceof Error ? err.message : 'Failed to inspect sandbox readiness.',
      });
    }
  });

  app.post('/api/v3/sandbox/verify', requireAuth, async (req: AuthedRequest, res: Response) => {
    try {
      const body = (req.body || {}) as Record<string, unknown>;
      if (body.repo_dir || body.repoDir) {
        res.status(400).json({
          error: 'Direct host repository paths are not permitted; supply in-memory files instead.',
          patch_generated: false,
          patch_applied: false,
          tests_executed: false,
          tests_passed: false,
          sandbox_isolation_verified: false,
          verified: false,
        });
        return;
      }
      const result = await runV3Sandbox(
        'verify',
        {
          files: body.files || {},
          file: body.file || '',
          finding: body.finding || {},
          proposed_diff: body.proposedDiff ?? body.proposed_diff ?? '',
          proposed_code: body.proposedCode ?? body.proposed_code ?? '',
          repair_candidates: body.repairCandidates ?? body.repair_candidates ?? [],
          test_files: body.testFiles ?? body.test_files ?? [],
          test_command: body.testCommand ?? body.test_command ?? undefined,
          verify_only: Boolean(body.verifyOnly ?? body.verify_only ?? false),
          policy: body.policy || {},
          _allow_host_repo_path: false,
        },
        130_000
      );
      res.json(result);
    } catch (err) {
      res.status(500).json({
        error: err instanceof Error ? err.message : 'Sandbox patch verification failed.',
      });
    }
  });

  app.post('/api/v3/evaluate/benchmark', requireAuth, async (req: AuthedRequest, res: Response) => {
    try {
      const benchmark = await runV3Engine('evaluate_benchmark', {});
      const store = loadStore();
      logActivity(
        store,
        req.user!.id,
        'evaluation',
        'Ran V2 vs V3 benchmark suite (frozen V1 test + V3 adversarial)',
        'ok'
      );
      saveStore(store);
      res.json(benchmark);
    } catch (err) {
      res.status(500).json({error: err instanceof Error ? err.message : 'V3 benchmark failed.'});
    }
  });

  // ---------------- Repositories ----------------
  app.get('/api/repositories', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repos = store.repositories
      .filter((r) => r.ownerId === req.user!.id)
      .map(summarizeRepository);
    res.json({repositories: repos});
  });

  app.post('/api/repositories', requireAuth, async (req: AuthedRequest, res: Response) => {
    const sourceType = String(req.body?.sourceType || 'github');
    const store = loadStore();
    const settings = getOrCreateSettings(store, req.user!.id);
    const repoId = makeId('repo');

    try {
      let fullName = '';
      let description = '';
      let defaultBranch = 'main';
      let repoUrl: string | null = null;
      let files: Record<string, string> = {};
      let commitSha = crypto.randomBytes(6).toString('hex');
      let fetchedMeta: RepoFetchResult | null = null;

      if (sourceType === 'workspace') {
        fullName = 'local/codesarthi';
        description = 'Local CodeSarthi repository (AST parser, call graph, QLoRA, LangGraph, FastAPI).';
        defaultBranch = 'main';
        files = collectWorkspaceFiles(REPO_ROOT, REPO_ROOT);
      } else if (sourceType === 'github') {
        const parsedName = parseGitHubOwnerRepo(String(req.body?.repoInput || ''));
        if (!parsedName) {
          res.status(400).json({error: 'Enter a valid GitHub repository (owner/repo or https://github.com/owner/repo).'});
          return;
        }
        const token = process.env.GITHUB_TOKEN?.trim() || undefined;
        setIndexingProgress(repoId, {
          stage: 'discovering',
          message: `Reading metadata for ${parsedName}...`,
          discovered: 0,
          fetched: 0,
          parsed: 0,
          skipped: 0,
          failed: 0,
          percent: 5,
        });
        const meta = await fetchGitHubRepoMetadata(parsedName, token);
        fullName = meta.full_name;
        description = meta.description || '';
        defaultBranch = meta.default_branch;
        repoUrl = meta.html_url;
        fetchedMeta = await fetchGitHubRepoFiles(fullName, defaultBranch, token, {
          ignoredFolders: settings.ignoredFolders,
          onProgress: (ev) => setIndexingProgress(repoId, ev, true),
        });
        commitSha = fetchedMeta.commitSha;
        files = fetchedMeta.files;
      } else if (sourceType === 'custom') {
        fullName = String(req.body?.fullName || '').trim() || 'custom/project';
        description = String(req.body?.description || '').trim() || 'Uploaded source snapshot';
        const rawFiles = req.body?.files as Record<string, unknown> | undefined;
        if (!rawFiles || typeof rawFiles !== 'object' || Object.keys(rawFiles).length === 0) {
          res.status(400).json({error: 'Provide at least one source file.'});
          return;
        }
        for (const [fp, content] of Object.entries(rawFiles)) {
          if (typeof content === 'string' && !fp.includes('..')) {
            files[fp.replace(/^\/+/, '')] = content;
          }
        }
      } else {
        res.status(400).json({error: 'Unsupported repository source type.'});
        return;
      }

      const ts = nowIso();
      const repo: RepositoryRecord = {
        id: repoId,
        ownerId: req.user!.id,
        fullName,
        description,
        defaultBranch,
        sourceType: sourceType as RepositoryRecord['sourceType'],
        repoUrl,
        languages: {},
        lastCommitSha: '',
        indexingStatus: 'indexing',
        lastScannedAt: null,
        stats: {
          totalFiles: 0,
          pythonFiles: 0,
          totalChunks: 0,
          totalFunctions: 0,
          totalClasses: 0,
          graphNodes: 0,
          graphEdges: 0,
          totalFilesDiscovered: 0,
          supportedFilesCount: 0,
          parsedFilesCount: 0,
          skippedFilesCount: 0,
          failedFilesCount: 0,
        },
        skippedBreakdown: {},
        skippedFiles: [],
        parseErrors: [],
        fetchErrors: [],
        truncated: false,
        parserBackends: [],
        lastIncrementalSummary: null,
        lastError: null,
        fileHashes: {},
        filesContent: {},
        indexedFiles: [],
        chunks: [],
        graph: {nodes: [], edges: []},
        createdAt: ts,
        updatedAt: ts,
      };

      const indexResult = await indexRepositoryFiles(
        repo,
        files,
        commitSha,
        settings.ignoredFolders,
        fetchedMeta
          ? {
              totalFilesDiscovered: fetchedMeta.totalFilesDiscovered,
              supportedFilesCount: fetchedMeta.supportedFilesCount,
              skippedFiles: fetchedMeta.skippedFiles,
              skippedBreakdown: fetchedMeta.skippedBreakdown,
              fetchErrors: fetchedMeta.fetchErrors,
              truncated: fetchedMeta.truncated,
              fetchMethod: fetchedMeta.fetchMethod,
              baseCommitSha: null,
              mode: 'full',
              note: `Complete scan via ${fetchedMeta.fetchMethod === 'tarball' ? 'repository tarball' : 'Git tree API'}.`,
            }
          : {
              fetchMethod: sourceType === 'workspace' ? 'local' : 'custom',
              baseCommitSha: null,
              mode: 'full',
            }
      );

      store.repositories.unshift(repo);
      logActivity(
        store,
        req.user!.id,
        'repository',
        `${repo.indexingStatus === 'partial' ? 'Partially indexed' : 'Indexed'} ${repo.fullName}`,
        repo.indexingStatus === 'partial' ? 'warning' : 'ok',
        `${repo.stats.parsedFilesCount}/${repo.stats.supportedFilesCount} supported parsed (${repo.stats.totalFilesDiscovered} discovered), ${repo.stats.totalFunctions} funcs, ${repo.stats.graphEdges} edges (${indexResult.duration_ms}ms)`
      );
      saveStore(store);

      res.status(201).json({
        repository: summarizeRepository(repo),
        indexSummary: {
          updatedFiles: indexResult.updated_files.length,
          skippedFiles: repo.stats.skippedFilesCount || 0,
          failedFiles: repo.stats.failedFilesCount || 0,
          durationMs: indexResult.duration_ms,
          parserBackend: indexResult.parser_backend,
          parserBackends: indexResult.parser_backends,
          parseErrors: repo.parseErrors || [],
          fetchErrors: repo.fetchErrors || [],
          truncated: Boolean(repo.truncated),
          status: repo.indexingStatus,
        },
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Repository indexing failed.';
      setIndexingProgress(
        repoId,
        {
          stage: 'error',
          message: msg,
          discovered: 0,
          fetched: 0,
          parsed: 0,
          skipped: 0,
          failed: 1,
          percent: 0,
        },
        false
      );
      const status =
        err instanceof GitHubApiError
          ? err.status === 404
            ? 404
            : err.status === 401
            ? 401
            : err.status === 403 || err.status === 429
            ? err.status
            : err.status === 413
            ? 413
            : err.status === 400
            ? 400
            : 502
          : 500;
      res.status(status).json({
        error: msg,
        code: err instanceof GitHubApiError ? err.code : 'indexing_error',
        rateLimitResetAt: err instanceof GitHubApiError ? err.rateLimitResetAt : null,
      });
    }
  });

  app.get('/api/repositories/:id', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find((r) => r.id === req.params.id && r.ownerId === req.user!.id);
    if (!repo) {
      res.status(404).json({error: 'Repository not found.'});
      return;
    }
    res.json({
      repository: summarizeRepository(repo),
      indexedFiles: repo.indexedFiles.map((f) => ({
        filePath: f.filePath,
        language: f.language,
        sha256: f.sha256,
        lineCount: f.lineCount,
        chunkCount: f.chunkCount,
        parseError: f.parseError || null,
        parserBackend: f.parserBackend || 'unknown',
      })),
      chunks: repo.chunks.slice(0, 500),
      totalChunks: repo.chunks.length,
    });
  });

  app.get('/api/repositories/:id/progress', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find((r) => r.id === req.params.id && r.ownerId === req.user!.id);
    if (!repo) {
      res.status(404).json({error: 'Repository not found.'});
      return;
    }
    const progress = getIndexingProgress(repo.id);
    res.json({
      repositoryId: repo.id,
      indexingStatus: repo.indexingStatus,
      progress: progress || {
        repositoryId: repo.id,
        active: false,
        stage: repo.indexingStatus === 'error' ? 'error' : 'completed',
        message: repo.lastError || `Status: ${repo.indexingStatus}`,
        discovered: repo.stats.totalFilesDiscovered ?? repo.stats.totalFiles,
        fetched: repo.stats.totalFiles,
        parsed: repo.stats.parsedFilesCount ?? repo.stats.totalFiles,
        skipped: repo.stats.skippedFilesCount ?? 0,
        failed: repo.stats.failedFilesCount ?? 0,
        percent: repo.indexingStatus === 'error' ? 0 : 100,
        updatedAt: repo.updatedAt,
      },
    });
  });

  app.get('/api/repositories/:id/graph', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find((r) => r.id === req.params.id && r.ownerId === req.user!.id);
    if (!repo) {
      res.status(404).json({error: 'Repository not found.'});
      return;
    }
    res.json({
      repositoryId: repo.id,
      fullName: repo.fullName,
      nodes: repo.graph.nodes,
      edges: repo.graph.edges,
      stats: {
        totalNodes: repo.graph.nodes.length,
        totalEdges: repo.graph.edges.length,
        callEdges: repo.graph.edges.filter((e) => e.edge_type === 'calls').length,
        importEdges: repo.graph.edges.filter((e) => e.edge_type === 'imports').length,
        fileNodes: repo.graph.nodes.filter((n) => n.type === 'file').length,
        symbolNodes: repo.graph.nodes.filter((n) => n.type !== 'file').length,
      },
    });
  });

  app.get('/api/repositories/:id/files', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find((r) => r.id === req.params.id && r.ownerId === req.user!.id);
    if (!repo) {
      res.status(404).json({error: 'Repository not found.'});
      return;
    }
    const requested = typeof req.query.path === 'string' ? req.query.path : '';
    if (requested) {
      const content = repo.filesContent[requested];
      if (content === undefined) {
        res.status(404).json({error: 'File not found in repository snapshot.'});
        return;
      }
      const meta = repo.indexedFiles.find((f) => f.filePath === requested);
      res.json({
        path: requested,
        content,
        language: meta?.language || (requested.endsWith('.py') ? 'python' : 'text'),
        lineCount: content === '' ? 0 : content.split(/\r?\n/).length,
        chunkCount: meta?.chunkCount ?? 0,
        parseError: meta?.parseError || null,
        parserBackend: meta?.parserBackend || 'unknown',
        commitSha: repo.lastCommitSha,
      });
      return;
    }
    const fileMetaMap = new Map(repo.indexedFiles.map((f) => [f.filePath, f]));
    const sorted = Object.keys(repo.filesContent).sort();
    res.json({
      files: sorted,
      fileDetails: sorted.map((fp) => {
        const m = fileMetaMap.get(fp);
        return {
          filePath: fp,
          language: m?.language || 'text',
          lineCount: m?.lineCount ?? 0,
          chunkCount: m?.chunkCount ?? 0,
          parseError: m?.parseError || null,
          parserBackend: m?.parserBackend || 'unknown',
        };
      }),
    });
  });

  app.post('/api/repositories/:id/index', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find((r) => r.id === req.params.id && r.ownerId === req.user!.id);
    if (!repo) {
      res.status(404).json({error: 'Repository not found.'});
      return;
    }
    const settings = getOrCreateSettings(store, req.user!.id);
    const forceFull = Boolean(req.body?.forceFull);

    try {
      let mode: string = 'incremental_hash';
      let updatedFiles: string[] = [];
      let skippedFiles: string[] = [];
      let removedFiles: string[] = [];
      let durationMs = 0;
      let note: string | undefined;

      if (repo.sourceType === 'github') {
        const token = process.env.GITHUB_TOKEN?.trim() || undefined;
        const ghRes = await refreshGitHubRepository(repo, token, settings.ignoredFolders, {forceFull});
        mode = ghRes.mode;
        updatedFiles = ghRes.updatedFiles;
        skippedFiles = ghRes.skippedFiles;
        removedFiles = ghRes.removedFiles;
        durationMs = ghRes.durationMs;
        note = ghRes.note;
      } else {
        const files =
          repo.sourceType === 'workspace' ? collectWorkspaceFiles(REPO_ROOT, REPO_ROOT) : repo.filesContent;
        const commitSha = repo.lastCommitSha || 'HEAD';
        const result = await indexRepositoryFiles(repo, files, commitSha, settings.ignoredFolders, {
          fetchMethod: repo.sourceType === 'workspace' ? 'local' : 'custom',
          baseCommitSha: repo.lastCommitSha || null,
          mode: forceFull ? 'full' : 'incremental_hash',
        });
        mode = forceFull ? 'full' : 'incremental_hash';
        updatedFiles = result.updated_files;
        skippedFiles = result.unchanged_files;
        removedFiles = result.removed_files;
        durationMs = result.duration_ms;
      }

      logActivity(
        store,
        req.user!.id,
        'indexing',
        `${mode === 'up_to_date' ? 'Checked' : 'Refreshed'} ${repo.fullName} (${mode})`,
        repo.indexingStatus === 'partial' ? 'warning' : 'ok',
        `updated=${updatedFiles.length}, unchanged=${skippedFiles.length}, removed=${removedFiles.length}, edges=${repo.stats.graphEdges}`
      );
      saveStore(store);

      res.json({
        repository: summarizeRepository(repo),
        mode,
        updatedFiles,
        skippedFiles,
        removedFiles,
        durationMs,
        note,
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Re-index failed.';
      repo.lastError = msg;
      repo.updatedAt = nowIso();
      setIndexingProgress(
        repo.id,
        {
          stage: 'error',
          message: msg,
          discovered: repo.stats.totalFilesDiscovered || 0,
          fetched: 0,
          parsed: repo.stats.parsedFilesCount || 0,
          skipped: repo.stats.skippedFilesCount || 0,
          failed: 1,
          percent: 0,
        },
        false
      );
      logActivity(store, req.user!.id, 'indexing', `Refresh failed for ${repo.fullName}`, 'error', msg);
      saveStore(store);
      const status =
        err instanceof GitHubApiError
          ? err.status === 404 || err.status === 401 || err.status === 403 || err.status === 429 || err.status === 413
            ? err.status
            : 502
          : 500;
      res.status(status).json({
        error: msg,
        code: err instanceof GitHubApiError ? err.code : 'indexing_error',
        rateLimitResetAt: err instanceof GitHubApiError ? err.rateLimitResetAt : null,
      });
    }
  });

  app.post('/api/repositories/:id/search', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find((r) => r.id === req.params.id && r.ownerId === req.user!.id);
    if (!repo) {
      res.status(404).json({error: 'Repository not found.'});
      return;
    }
    const query = String(req.body?.query || '').trim();
    if (!query) {
      res.status(400).json({error: 'Enter a search query.'});
      return;
    }
    const topK = Math.max(1, Math.min(Number(req.body?.topK || 8), 25));
    const includeGraphNeighbors = req.body?.includeGraphNeighbors !== false;

    try {
      const searchRes = await runPythonEngine<Record<string, unknown>>('vector_search', {
        repository_id: repo.id,
        index_dir: FAISS_INDEX_DIR,
        query,
        top_k: topK,
        include_graph_neighbors: includeGraphNeighbors,
        graph: repo.graph,
      });
      if (searchRes.error && (!Array.isArray(searchRes.results) || searchRes.results.length === 0)) {
        res.status(404).json(searchRes);
        return;
      }
      res.json(searchRes);
    } catch (err) {
      res.status(500).json({error: err instanceof Error ? err.message : 'Vector search failed.'});
    }
  });

  app.delete('/api/repositories/:id', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const idx = store.repositories.findIndex((r) => r.id === req.params.id && r.ownerId === req.user!.id);
    if (idx === -1) {
      res.status(404).json({error: 'Repository not found.'});
      return;
    }
    const [removed] = store.repositories.splice(idx, 1);
    deleteVectorIndexFiles(removed.id);
    store.pullRequests = store.pullRequests.filter((p) => p.repositoryId !== removed.id);
    store.reviewSessions = store.reviewSessions.filter((r) => r.repositoryId !== removed.id);
    store.findings = store.findings.filter((f) => f.repositoryId !== removed.id);
    store.patches = store.patches.filter((p) => p.repositoryId !== removed.id);
    logActivity(store, req.user!.id, 'repository', `Removed repository ${removed.fullName}`, 'ok');
    saveStore(store);
    res.json({status: 'deleted', id: removed.id});
  });

  // ---------------- Pull Requests ----------------
  app.get('/api/pull-requests', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repoId = typeof req.query.repositoryId === 'string' ? req.query.repositoryId : '';
    const prs = store.pullRequests.filter(
      (p) => p.ownerId === req.user!.id && (!repoId || p.repositoryId === repoId)
    );
    res.json({pullRequests: prs});
  });

  app.post('/api/pull-requests/sync', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find(
      (r) => r.id === req.body?.repositoryId && r.ownerId === req.user!.id
    );
    if (!repo || repo.sourceType !== 'github') {
      res.status(400).json({error: 'Select a connected GitHub repository to sync pull requests.'});
      return;
    }
    try {
      const token = process.env.GITHUB_TOKEN?.trim() || undefined;
      const ghPrs = await fetchGitHubPullRequests(repo.fullName, token);
      let added = 0;
      for (const ghPr of ghPrs) {
        const exists = store.pullRequests.some(
          (p) => p.repositoryId === repo.id && p.prNumber === ghPr.number
        );
        if (exists) continue;
        const diffText = await fetchGitHubPullRequestDiff(repo.fullName, ghPr.number, token);
        const stats = parseDiffStats(diffText);
        const ts = nowIso();
        store.pullRequests.unshift({
          id: makeId('pr'),
          ownerId: req.user!.id,
          repositoryId: repo.id,
          repoFullName: repo.fullName,
          prNumber: ghPr.number,
          title: ghPr.title,
          author: ghPr.user?.login || 'unknown',
          sourceBranch: ghPr.head.ref,
          targetBranch: ghPr.base.ref,
          status: 'open',
          reviewStatus: 'unreviewed',
          changedFiles: stats.changedFiles,
          additions: stats.additions,
          deletions: stats.deletions,
          diffText,
          updatedFilesContent: {},
          createdAt: ts,
          updatedAt: ts,
        });
        added += 1;
      }
      logActivity(store, req.user!.id, 'pull_request', `Synced ${added} open PR(s) from ${repo.fullName}`, 'ok');
      saveStore(store);
      res.json({added, total: ghPrs.length});
    } catch (err) {
      res.status(502).json({error: err instanceof Error ? err.message : 'GitHub PR sync failed.'});
    }
  });

  app.post('/api/pull-requests', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find(
      (r) => r.id === req.body?.repositoryId && r.ownerId === req.user!.id
    );
    if (!repo) {
      res.status(404).json({error: 'Repository not found.'});
      return;
    }
    const title = String(req.body?.title || '').trim();
    const diffText = String(req.body?.diffText || '').trim();
    if (!title || !diffText) {
      res.status(400).json({error: 'Pull request title and unified diff are required.'});
      return;
    }
    const updatedFilesContent: Record<string, string> = {};
    if (req.body?.updatedFilesContent && typeof req.body.updatedFilesContent === 'object') {
      for (const [k, v] of Object.entries(req.body.updatedFilesContent)) {
        if (typeof v === 'string' && !k.includes('..')) updatedFilesContent[k] = v;
      }
    }
    const existingNums = store.pullRequests
      .filter((p) => p.repositoryId === repo.id)
      .map((p) => p.prNumber);
    const nextNum = existingNums.length ? Math.max(...existingNums) + 1 : 1;
    const stats = parseDiffStats(diffText);
    const ts = nowIso();
    const pr: PullRequestRecord = {
      id: makeId('pr'),
      ownerId: req.user!.id,
      repositoryId: repo.id,
      repoFullName: repo.fullName,
      prNumber: nextNum,
      title,
      author: req.user!.fullName,
      sourceBranch: String(req.body?.sourceBranch || 'feature/change'),
      targetBranch: repo.defaultBranch,
      status: 'open',
      reviewStatus: 'unreviewed',
      changedFiles: stats.changedFiles,
      additions: stats.additions,
      deletions: stats.deletions,
      diffText,
      updatedFilesContent,
      createdAt: ts,
      updatedAt: ts,
    };
    store.pullRequests.unshift(pr);
    logActivity(store, req.user!.id, 'pull_request', `Created PR #${pr.prNumber} on ${repo.fullName}`, 'ok', pr.title);
    saveStore(store);
    res.status(201).json({pullRequest: pr});
  });

  app.post('/api/pull-requests/:id/review', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const pr = store.pullRequests.find((p) => p.id === req.params.id && p.ownerId === req.user!.id);
    if (!pr) {
      res.status(404).json({error: 'Pull request not found.'});
      return;
    }
    const repo = store.repositories.find((r) => r.id === pr.repositoryId && r.ownerId === req.user!.id);
    if (!repo) {
      res.status(404).json({error: 'Repository not found.'});
      return;
    }
    const settings = getOrCreateSettings(store, req.user!.id);
    const strategy = (['diff', 'similarity', 'graph', 'combined'].includes(req.body?.strategy)
      ? req.body.strategy
      : settings.defaultStrategy) as 'diff' | 'similarity' | 'graph' | 'combined';
    const maxTokens = Number(req.body?.maxTokens || settings.maxTokens || 4096);
    const minConfidence =
      req.body?.minConfidence !== undefined ? Number(req.body.minConfidence) : settings.minConfidence;
    const minSeverity = VALID_SEVERITIES.has(req.body?.minSeverity)
      ? (req.body.minSeverity as Severity)
      : settings.minSeverity;

    const engineVersion = req.body?.engineVersion === 'v2' ? 'v2' : 'v3';
    try {
      const t0 = Date.now();
      const filtered = filterDiffByIgnoredDirs(pr.diffText, settings.ignoredFolders);
      const mergedFiles = {...repo.filesContent, ...pr.updatedFilesContent};
      for (const ign of filtered.ignoredFiles) {
        delete mergedFiles[ign.filePath];
      }
      const effectiveDiff = filtered.filteredDiff || '';
      const enginePayload = {
        repository_id: repo.id,
        index_dir: FAISS_INDEX_DIR,
        files: mergedFiles,
        diff: effectiveDiff,
        chunks: repo.chunks,
        graph: repo.graph,
        strategy,
        max_tokens: maxTokens,
        min_confidence: engineVersion === 'v3' ? Math.min(minConfidence, 0.45) : minConfidence,
        min_severity: minSeverity,
        require_evidence: true,
      };
      const engineRes =
        engineVersion === 'v3'
          ? await runV3Engine<EngineReviewResponse>('review', enginePayload)
          : await runPythonEngine<EngineReviewResponse>('review', enginePayload);

      let finalKept = engineRes.kept_findings;
      let finalDropped = engineRes.dropped_findings;
      let finalDropSummary = engineRes.drop_summary;

      if (engineVersion === 'v3' && engineRes.kept_findings.length > 0) {
        const noiseRes = await runNoiseReductionV3<{
          kept_findings: EngineReviewResponse['kept_findings'];
          dropped_findings: Array<Record<string, unknown>>;
          summary: {drop_summary: Record<string, number>};
        }>({
          findings: engineRes.kept_findings,
          files: mergedFiles,
          diff: effectiveDiff,
          config: {
            min_severity: minSeverity,
            low_confidence_threshold: 0.65,
            medium_confidence_threshold: 0.58,
            high_confidence_threshold: 0.5,
            critical_confidence_threshold: 0.5,
            high_severity_verified_floor: 0.45,
            issue_similarity_threshold: 0.65,
          },
        });
        finalKept = noiseRes.kept_findings;
        finalDropped = [...engineRes.dropped_findings, ...noiseRes.dropped_findings];
        finalDropSummary = {...engineRes.drop_summary, ...noiseRes.summary.drop_summary};
      }

      const ts = nowIso();
      const totalLatencyMs = Date.now() - t0;
      const review: ReviewSessionRecord = {
        id: makeId('rev'),
        ownerId: req.user!.id,
        repositoryId: repo.id,
        repoFullName: repo.fullName,
        pullRequestId: pr.id,
        prNumber: pr.prNumber,
        prTitle: pr.title,
        strategy,
        engineLabel: engineVersion === 'v3' ? `${engineRes.engine_label} + task6-noise` : engineRes.engine_label,
        engineVersion,
        contextLayers: engineRes.context.context_layers,
        status: 'completed',
        rawFindingsCount: engineRes.raw_count,
        keptFindingsCount: finalKept.length,
        droppedFindingsCount: finalDropped.length,
        dropSummary: finalDropSummary,
        droppedFindings: finalDropped,
        diffTokens: engineRes.context.diff_tokens,
        retrievedTokens: engineRes.context.retrieved_tokens,
        totalTokens: engineRes.context.total_tokens,
        maxTokens,
        retrievedChunks: engineRes.context.chunks,
        latencyMs: totalLatencyMs,
        createdAt: ts,
      };
      store.reviewSessions.unshift(review);

      const createdFindings: FindingRecord[] = finalKept.map((f) => ({
        id: makeId('fnd'),
        ownerId: req.user!.id,
        reviewSessionId: review.id,
        repositoryId: repo.id,
        repoFullName: repo.fullName,
        pullRequestId: pr.id,
        prNumber: pr.prNumber,
        filePath: f.file,
        line: f.line,
        title: f.issue,
        description: f.description,
        reason: f.reason,
        severity: f.severity,
        confidence: f.confidence,
        evidence: f.evidence,
        category: f.category,
        statusTier: f.status_tier,
        crossFileContext: f.cross_file_context,
        defectType: f.defect_type,
        suggestedFix: f.suggested_fix,
        detectionSource: f.source,
        status: 'new',
        patchId: null,
        createdAt: ts,
        updatedAt: ts,
      }));
      store.findings.unshift(...createdFindings);
      pr.reviewStatus = 'reviewed';
      pr.ignoredFilesCount = filtered.ignoredFiles.length;
      pr.lastReviewDurationMs = totalLatencyMs;
      pr.patchApprovalRequired = true;
      pr.updatedAt = ts;

      logActivity(
        store,
        req.user!.id,
        'review',
        `Reviewed PR #${pr.prNumber} (${engineVersion}/${strategy})`,
        'ok',
        `${createdFindings.length} kept, ${finalDropped.length} suppressed, ${filtered.ignoredFiles.length} ignored, ${engineRes.context.total_tokens} tokens`
      );
      saveStore(store);

      res.json({
        review,
        findings: createdFindings,
        ignoredFilesCount: filtered.ignoredFiles.length,
        ignoredFiles: filtered.ignoredFiles,
        patchApprovalRequired: true,
        toolStatus: engineRes.tool_status,
      });
    } catch (err) {
      res.status(500).json({error: err instanceof Error ? err.message : 'PR review execution failed.'});
    }
  });

  // ---------------- Ad-hoc Code Reviews ----------------
  app.get('/api/reviews', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const reviews = store.reviewSessions.filter((r) => r.ownerId === req.user!.id);
    res.json({reviews});
  });

  app.get('/api/reviews/:id', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const review = store.reviewSessions.find((r) => r.id === req.params.id && r.ownerId === req.user!.id);
    if (!review) {
      res.status(404).json({error: 'Review session not found.'});
      return;
    }
    const findings = store.findings.filter((f) => f.reviewSessionId === review.id);
    res.json({review, findings});
  });

  app.post('/api/reviews/run', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find(
      (r) => r.id === req.body?.repositoryId && r.ownerId === req.user!.id
    );
    if (!repo) {
      res.status(404).json({error: 'Select an indexed repository first.'});
      return;
    }
    const diffText = String(req.body?.diffText || '').trim();
    if (!diffText) {
      res.status(400).json({error: 'Paste a unified diff or select a file to review.'});
      return;
    }
    const settings = getOrCreateSettings(store, req.user!.id);
    const strategy = (['diff', 'similarity', 'graph', 'combined'].includes(req.body?.strategy)
      ? req.body.strategy
      : settings.defaultStrategy) as 'diff' | 'similarity' | 'graph' | 'combined';
    const maxTokens = Number(req.body?.maxTokens || settings.maxTokens || 4096);
    const minConfidence =
      req.body?.minConfidence !== undefined ? Number(req.body.minConfidence) : settings.minConfidence;
    const minSeverity = VALID_SEVERITIES.has(req.body?.minSeverity)
      ? (req.body.minSeverity as Severity)
      : settings.minSeverity;

    const engineVersion = req.body?.engineVersion === 'v2' ? 'v2' : 'v3';
    try {
      const mergedFiles = {...repo.filesContent};
      if (req.body?.updatedFilePath && typeof req.body?.updatedFileContent === 'string') {
        const cleanFp = String(req.body.updatedFilePath).replace(/^\/+/, '');
        if (!cleanFp.includes('..')) {
          mergedFiles[cleanFp] = req.body.updatedFileContent;
        }
      }
      const enginePayload = {
        repository_id: repo.id,
        index_dir: FAISS_INDEX_DIR,
        files: mergedFiles,
        diff: diffText,
        chunks: repo.chunks,
        graph: repo.graph,
        strategy,
        max_tokens: maxTokens,
        min_confidence: minConfidence,
        min_severity: minSeverity,
        require_evidence: true,
      };
      const engineRes =
        engineVersion === 'v3'
          ? await runV3Engine<EngineReviewResponse>('review', enginePayload)
          : await runPythonEngine<EngineReviewResponse>('review', enginePayload);

      const ts = nowIso();
      const review: ReviewSessionRecord = {
        id: makeId('rev'),
        ownerId: req.user!.id,
        repositoryId: repo.id,
        repoFullName: repo.fullName,
        pullRequestId: null,
        prNumber: null,
        prTitle: String(req.body?.title || 'Manual diff review'),
        strategy,
        engineLabel: engineRes.engine_label,
        engineVersion,
        contextLayers: engineRes.context.context_layers,
        status: 'completed',
        rawFindingsCount: engineRes.raw_count,
        keptFindingsCount: engineRes.kept_findings.length,
        droppedFindingsCount: engineRes.dropped_findings.length,
        dropSummary: engineRes.drop_summary,
        droppedFindings: engineRes.dropped_findings,
        diffTokens: engineRes.context.diff_tokens,
        retrievedTokens: engineRes.context.retrieved_tokens,
        totalTokens: engineRes.context.total_tokens,
        maxTokens,
        retrievedChunks: engineRes.context.chunks,
        latencyMs: engineRes.latency_ms,
        createdAt: ts,
      };
      store.reviewSessions.unshift(review);

      const createdFindings: FindingRecord[] = engineRes.kept_findings.map((f) => ({
        id: makeId('fnd'),
        ownerId: req.user!.id,
        reviewSessionId: review.id,
        repositoryId: repo.id,
        repoFullName: repo.fullName,
        pullRequestId: null,
        prNumber: null,
        filePath: f.file,
        line: f.line,
        title: f.issue,
        description: f.description,
        reason: f.reason,
        severity: f.severity,
        confidence: f.confidence,
        evidence: f.evidence,
        category: f.category,
        statusTier: f.status_tier,
        crossFileContext: f.cross_file_context,
        defectType: f.defect_type,
        suggestedFix: f.suggested_fix,
        detectionSource: f.source,
        status: 'new',
        patchId: null,
        createdAt: ts,
        updatedAt: ts,
      }));
      store.findings.unshift(...createdFindings);
      logActivity(
        store,
        req.user!.id,
        'review',
        `Ran ${engineVersion}/${strategy} review on ${repo.fullName}`,
        'ok',
        `${createdFindings.length} verified findings, ${engineRes.dropped_findings.length} suppressed`
      );
      saveStore(store);

      res.json({review, findings: createdFindings});
    } catch (err) {
      res.status(500).json({error: err instanceof Error ? err.message : 'Review failed.'});
    }
  });

  // ---------------- Findings ----------------
  app.get('/api/findings', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const sev = String(req.query.severity || '');
    const status = String(req.query.status || '');
    const repoId = String(req.query.repositoryId || '');
    const source = String(req.query.source || '');
    const q = String(req.query.q || '').trim().toLowerCase();

    const filtered = store.findings.filter((f) => {
      if (f.ownerId !== req.user!.id) return false;
      if (sev && f.severity !== sev) return false;
      if (status && f.status !== status) return false;
      if (repoId && f.repositoryId !== repoId) return false;
      if (source && f.detectionSource !== source) return false;
      if (q && !f.title.toLowerCase().includes(q) && !f.filePath.toLowerCase().includes(q)) return false;
      return true;
    });
    res.json({findings: filtered});
  });

  app.patch('/api/findings/:id/status', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const finding = store.findings.find((f) => f.id === req.params.id && f.ownerId === req.user!.id);
    if (!finding) {
      res.status(404).json({error: 'Finding not found.'});
      return;
    }
    const status = String(req.body?.status || '') as FindingStatus;
    if (!VALID_FINDING_STATUSES.has(status)) {
      res.status(400).json({error: 'Invalid finding status.'});
      return;
    }
    finding.status = status;
    finding.updatedAt = nowIso();
    logActivity(store, req.user!.id, 'finding', `Marked finding ${finding.id} as ${status}`, 'ok', finding.title);
    saveStore(store);
    res.json({finding});
  });

  const normalizeDiffPath = (p: string): string =>
    p.trim().replace(/\\/g, '/').replace(/^b\//, '').replace(/^\.\//, '').replace(/^\/+/, '');

  const reconstructFileFromDiff = (diffText: string, filePath: string): string => {
    const target = normalizeDiffPath(filePath);
    if (!diffText || !target) return '';

    const lines = diffText.split(/\r?\n/);
    let currentFile = '';
    let inTarget = false;
    let inHunk = false;
    let newLineNo = 0;
    const outLines: string[] = [];

    for (const line of lines) {
      const gitMatch = /^diff --git a\/.+ b\/(.+)$/.exec(line);
      if (gitMatch) {
        currentFile = normalizeDiffPath(gitMatch[1]);
        inTarget = currentFile === target;
        inHunk = false;
        continue;
      }
      if (line.startsWith('+++ ')) {
        const raw = line.slice(4).trim();
        if (raw === '/dev/null') {
          inTarget = false;
        } else {
          currentFile = normalizeDiffPath(raw);
          inTarget = currentFile === target;
        }
        inHunk = false;
        continue;
      }
      if (line.startsWith('--- ')) {
        inHunk = false;
        continue;
      }
      const hunkMatch = /^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line);
      if (hunkMatch) {
        inHunk = inTarget;
        if (inHunk) {
          newLineNo = Number(hunkMatch[1]);
          while (outLines.length < newLineNo - 1) {
            outLines.push('');
          }
        }
        continue;
      }
      if (!inTarget || !inHunk) continue;
      if (line.startsWith('\\ No newline')) continue;
      if (line.startsWith('+')) {
        if (newLineNo > 0) {
          outLines[newLineNo - 1] = line.slice(1);
          newLineNo += 1;
        }
      } else if (line.startsWith(' ')) {
        if (newLineNo > 0) {
          outLines[newLineNo - 1] = line.slice(1);
          newLineNo += 1;
        }
      } else if (line.startsWith('-')) {
        // Deleted line does not appear in post-change file
        continue;
      } else if (line === '') {
        if (newLineNo > 0) {
          outLines[newLineNo - 1] = '';
          newLineNo += 1;
        }
      }
    }

    return outLines.length > 0 ? outLines.join('\n') : '';
  };

  // ---------------- Patches & Sandbox Validation ----------------
  app.post('/api/findings/:id/patch', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const finding = store.findings.find((f) => f.id === req.params.id && f.ownerId === req.user!.id);
    if (!finding) {
      res.status(404).json({error: 'Finding not found.'});
      return;
    }
    const repo = store.repositories.find(
      (r) => r.id === finding.repositoryId && r.ownerId === req.user!.id
    );
    const pr = finding.pullRequestId
      ? store.pullRequests.find((p) => p.id === finding.pullRequestId && p.ownerId === req.user!.id)
      : undefined;
    const storedCode =
      pr?.updatedFilesContent[finding.filePath] ?? repo?.filesContent[finding.filePath] ?? '';
    const originalCode =
      storedCode || (pr?.diffText ? reconstructFileFromDiff(pr.diffText, finding.filePath) : '');

    if (!originalCode) {
      res.status(400).json({error: `Original source for ${finding.filePath} is not stored in this repository snapshot.`});
      return;
    }

    try {
      const t0 = Date.now();
      const useV3Patch = req.body?.engineVersion !== 'v2';
      const patchPayload = {
        file: finding.filePath,
        original_code: originalCode,
        finding: {
          line: finding.line,
          issue: finding.title,
          defect_type: finding.defectType,
          evidence: finding.evidence,
        },
      };
      const patchRes = useV3Patch
        ? await runV3Engine<EnginePatchResponse>('patch', patchPayload)
        : await runPythonEngine<EnginePatchResponse>('patch', patchPayload);

      const ts = nowIso();
      const durationMs = Date.now() - t0;
      const runRecord = {
        id: makeId('sbx'),
        patchId: '',
        attemptNumber: 1,
        backend: (useV3Patch ? 'isolated_temp_sandbox' : 'static_ast_validation_only') as
          | 'isolated_temp_sandbox'
          | 'static_ast_validation_only',
        status: (patchRes.has_diff && patchRes.syntax_valid ? 'passed' : 'failed') as 'passed' | 'failed',
        exitCode: patchRes.has_diff && patchRes.syntax_valid ? 0 : 1,
        durationMs,
        stdout: patchRes.has_diff && patchRes.syntax_valid
          ? patchRes.stdout || `AST syntax check passed (${patchRes.applied_rule}). Docker/pytest unavailable in host environment.`
          : '',
        stderr: patchRes.syntax_error || patchRes.stderr || (!patchRes.has_diff ? 'No safe automated rewrite matched this defect.' : ''),
        createdAt: ts,
      };

      const patch: PatchRecord = {
        id: makeId('pat'),
        ownerId: req.user!.id,
        findingId: finding.id,
        repositoryId: finding.repositoryId,
        repoFullName: finding.repoFullName,
        filePath: finding.filePath,
        findingTitle: finding.title,
        originalCode,
        proposedCode: patchRes.proposed_code,
        unifiedDiff: patchRes.unified_diff,
        appliedRule: patchRes.applied_rule,
        explanation: patchRes.explanation,
        syntaxValid: patchRes.syntax_valid,
        syntaxError: patchRes.syntax_error,
        status: patchRes.has_diff && patchRes.syntax_valid ? 'pending' : 'failed',
        sandboxRuns: [{...runRecord, patchId: ''}],
        createdAt: ts,
        updatedAt: ts,
      };
      patch.sandboxRuns[0].patchId = patch.id;

      store.patches.unshift(patch);
      finding.patchId = patch.id;
      finding.updatedAt = ts;
      logActivity(
        store,
        req.user!.id,
        'patch',
        `Generated patch for ${finding.filePath}:${finding.line}`,
        patchRes.syntax_valid ? 'ok' : 'warning',
        `rule=${patchRes.applied_rule}, syntax_valid=${patchRes.syntax_valid}`
      );
      saveStore(store);
      res.status(201).json({patch});
    } catch (err) {
      res.status(500).json({error: err instanceof Error ? err.message : 'Patch generation failed.'});
    }
  });

  app.get('/api/patches', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    res.json({patches: store.patches.filter((p) => p.ownerId === req.user!.id)});
  });

  app.patch('/api/patches/:id/status', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const patch = store.patches.find((p) => p.id === req.params.id && p.ownerId === req.user!.id);
    if (!patch) {
      res.status(404).json({error: 'Patch not found.'});
      return;
    }
    const status = String(req.body?.status || '') as PatchRecord['status'];
    if (!['approved', 'rejected', 'pending'].includes(status)) {
      res.status(400).json({error: 'Invalid patch status.'});
      return;
    }
    patch.status = status;
    patch.updatedAt = nowIso();
    if (status === 'approved') {
      const finding = store.findings.find((f) => f.id === patch.findingId);
      if (finding) {
        finding.status = 'fixed';
        finding.updatedAt = nowIso();
      }
    }
    logActivity(store, req.user!.id, 'patch', `Updated patch ${patch.id} status to ${status}`, 'ok');
    saveStore(store);
    res.json({
      patch,
      manualApprovalVerified: status === 'approved',
      autoApplied: false,
      note:
        status === 'approved'
          ? 'Patch marked approved manually. Original repository files are not modified automatically.'
          : 'Patch requires explicit manual approval before application.',
    });
  });

  app.post('/api/patches/:id/test', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const patch = store.patches.find((p) => p.id === req.params.id && p.ownerId === req.user!.id);
    if (!patch) {
      res.status(404).json({error: 'Patch not found.'});
      return;
    }
    const t0 = Date.now();
    const check = await runV3Engine<EnginePatchResponse>('patch', {
      file: patch.filePath,
      original_code: patch.proposedCode,
      verify_only: true,
      finding: {line: 1, defect_type: ''},
    });
    const run = {
      id: makeId('sbx'),
      patchId: patch.id,
      attemptNumber: patch.sandboxRuns.length + 1,
      backend: 'isolated_temp_sandbox' as const,
      status: (check.syntax_valid ? 'passed' : 'failed') as 'passed' | 'failed',
      exitCode: check.syntax_valid ? 0 : 1,
      durationMs: Date.now() - t0,
      stdout: check.syntax_valid
        ? check.stdout || 'Isolated temp-copy AST + py_compile passed. Full test suite execution requires Docker/pytest.'
        : '',
      stderr: check.syntax_error || check.stderr || '',
      createdAt: nowIso(),
    };
    patch.sandboxRuns.unshift(run);
    patch.updatedAt = nowIso();
    logActivity(store, req.user!.id, 'sandbox', `Re-ran isolated validation for patch ${patch.id}`, check.syntax_valid ? 'ok' : 'error');
    saveStore(store);
    res.json({patch, run});
  });

  // ---------------- Datasets ----------------
  app.get('/api/datasets', requireAuth, (_req: AuthedRequest, res: Response) => {
    const store = loadStore();
    res.json({
      datasets: store.datasets.map(({rawRecords: _r, ...rest}) => ({
        ...rest,
        hasUploadedRecords: _r.length > 0,
      })),
    });
  });

  app.post('/api/datasets/:id/upload', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const ds = store.datasets.find((d) => d.id === req.params.id);
    if (!ds) {
      res.status(404).json({error: 'Dataset not found.'});
      return;
    }
    const jsonl = String(req.body?.jsonl || '').trim();
    if (!jsonl) {
      res.status(400).json({error: 'Provide JSONL lines to register records.'});
      return;
    }
    const records: Array<Record<string, unknown>> = [];
    for (const line of jsonl.split('\n')) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        records.push(JSON.parse(trimmed) as Record<string, unknown>);
      } catch {
        res.status(400).json({error: `Invalid JSON line: ${trimmed.slice(0, 80)}`});
        return;
      }
    }
    ds.rawRecords = records;
    ds.recordCount = records.length;
    ds.status = 'uploaded';
    ds.updatedAt = nowIso();
    logActivity(store, req.user!.id, 'dataset', `Uploaded ${records.length} records to ${ds.name}`, 'ok');
    saveStore(store);
    res.json({dataset: {...ds, rawRecords: undefined}});
  });

  app.post('/api/datasets/:id/prepare', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const ds = store.datasets.find((d) => d.id === req.params.id);
    if (!ds) {
      res.status(404).json({error: 'Dataset not found.'});
      return;
    }
    if (!ds.rawRecords.length) {
      res.status(400).json({error: 'Upload JSONL records before preparing this dataset.'});
      return;
    }
    try {
      const cleaned = await runPythonEngine<EngineCleanDatasetResponse>('clean_dataset', {
        records: ds.rawRecords,
        min_comment_chars: 20,
      });
      ds.stats = cleaned.stats;
      ds.cleanedCount = cleaned.stats.kept || 0;
      ds.trainCount = cleaned.train_count;
      ds.valCount = cleaned.val_count;
      ds.cleanedSample = cleaned.cleaned_records.slice(0, 10);
      ds.status = 'prepared';
      ds.updatedAt = nowIso();
      logActivity(
        store,
        req.user!.id,
        'dataset',
        `Cleaned and split ${ds.name}`,
        'ok',
        `kept=${ds.cleanedCount}/${ds.recordCount}, train=${ds.trainCount}, val=${ds.valCount}`
      );
      saveStore(store);
      res.json({dataset: {...ds, rawRecords: undefined}});
    } catch (err) {
      res.status(500).json({error: err instanceof Error ? err.message : 'Dataset cleaning failed.'});
    }
  });

  // ---------------- Models & Training ----------------
  app.get('/api/models', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const cfg = getEnvConfig();
    res.json({
      models: store.models,
      trainingJobs: store.trainingJobs.filter((j) => j.ownerId === req.user!.id),
      modelProvider: cfg.modelProvider,
      adapterConfigured: cfg.adapterExistsOnDisk,
      hfBaseModel: cfg.hfBaseModel,
      hfTokenConfigured: cfg.hfTokenConfigured,
      vllmConfigured: cfg.vllmConfigured,
    });
  });

  app.post('/api/models/:id/activate', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const target = store.models.find((m) => m.id === req.params.id);
    if (!target) {
      res.status(404).json({error: 'Model version not found.'});
      return;
    }
    if (target.inferenceStatus === 'not_connected') {
      res.status(400).json({
        error:
          target.id === 'mod_qwen_local_peft'
            ? 'Fine-tuned QLoRA adapter is not yet attached. Train on Kaggle free T4 GPUs and set CODESARTHI_ADAPTER_PATH with MODEL_PROVIDER=local_transformers.'
            : 'Optional vLLM endpoint is not configured. Set VLLM_BASE_URL and MODEL_PROVIDER=vllm only if running your own GPU server.',
      });
      return;
    }
    for (const m of store.models) m.isActive = m.id === target.id;
    logActivity(store, req.user!.id, 'model', `Activated ${target.adapterName}`, 'ok');
    saveStore(store);
    res.json({models: store.models});
  });

  app.post('/api/models/train', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const dataset = req.body?.datasetId
      ? store.datasets.find((d) => d.id === req.body.datasetId)
      : undefined;
    const job = {
      id: makeId('job'),
      ownerId: req.user!.id,
      baseModel: process.env.HF_BASE_MODEL || 'Qwen/Qwen2.5-Coder-7B-Instruct',
      datasetId: dataset?.id || null,
      datasetName: dataset?.name || 'Not selected',
      gpuMode: (req.body?.gpuMode === '16gb' ? '16gb' : '24gb') as '24gb' | '16gb',
      epochs: Math.max(1, Math.min(10, Number(req.body?.epochs || 3))),
      learningRate: Number(req.body?.learningRate || 0.0002),
      loraRank: Number(req.body?.loraRank || 32),
      loraAlpha: Number(req.body?.loraAlpha || 64),
      batchSize: Number(req.body?.batchSize || 2),
      status: 'awaiting_gpu_worker' as const,
      message:
        'Training configuration saved separately from the app backend. Run `codesarthi/training/kaggle_train_qlora.py` on a free Kaggle T4 x2 GPU notebook (~30 hrs/week quota), save the adapter to Kaggle outputs or a private Hugging Face repo (100 GB free private storage), and attach via CODESARTHI_ADAPTER_PATH.',
      createdAt: nowIso(),
    };
    store.trainingJobs.unshift(job);
    logActivity(store, req.user!.id, 'training', 'Saved Kaggle QLoRA training config (decoupled from backend)', 'warning', job.gpuMode);
    saveStore(store);
    res.status(202).json({job});
  });

  app.post('/api/models/training-jobs/:id/cancel', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const job = store.trainingJobs.find((j) => j.id === req.params.id && j.ownerId === req.user!.id);
    if (!job) {
      res.status(404).json({error: 'Training job not found.'});
      return;
    }
    job.status = 'cancelled';
    logActivity(store, req.user!.id, 'training', `Cancelled training job ${job.id}`, 'ok');
    saveStore(store);
    res.json({job});
  });

  // ---------------- Evaluation & Developer Ratings ----------------
  app.get('/api/evaluation', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    res.json({
      runs: store.evaluationRuns.filter((e) => e.ownerId === req.user!.id),
      ratings: store.developerRatings.filter((r) => r.ownerId === req.user!.id),
    });
  });

  app.post('/api/evaluation/run', requireAuth, async (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const repo = store.repositories.find(
      (r) => r.id === req.body?.repositoryId && r.ownerId === req.user!.id
    );
    const pr = req.body?.pullRequestId
      ? store.pullRequests.find((p) => p.id === req.body.pullRequestId && p.ownerId === req.user!.id)
      : undefined;

    if (!repo) {
      res.status(400).json({error: 'Select an indexed repository to compare retrieval strategies.'});
      return;
    }
    const diffText = pr?.diffText || String(req.body?.diffText || '').trim();
    if (!diffText) {
      res.status(400).json({error: 'Select a pull request or provide a unified diff to evaluate.'});
      return;
    }

    const mergedFiles = {...repo.filesContent, ...(pr?.updatedFilesContent || {})};
    const settings = getOrCreateSettings(store, req.user!.id);
    const strategies: Array<'diff' | 'similarity' | 'graph' | 'combined'> = [
      'diff',
      'similarity',
      'graph',
      'combined',
    ];

    try {
      const results = [];
      for (const strategy of strategies) {
        const out = await runPythonEngine<EngineReviewResponse>('review', {
          repository_id: repo.id,
          index_dir: FAISS_INDEX_DIR,
          files: mergedFiles,
          diff: diffText,
          chunks: repo.chunks,
          graph: repo.graph,
          strategy,
          max_tokens: settings.maxTokens,
          min_confidence: settings.minConfidence,
          min_severity: settings.minSeverity,
          require_evidence: true,
        });
        results.push({
          strategy,
          totalTokens: out.context.total_tokens,
          retrievedChunks: out.context.chunks.length,
          rawFindings: out.raw_count,
          keptFindings: out.kept_findings.length,
          droppedFindings: out.dropped_findings.length,
          latencyMs: out.latency_ms,
        });
      }

      const evalRun = {
        id: makeId('eval'),
        ownerId: req.user!.id,
        name: pr ? `PR #${pr.prNumber} Retrieval Comparison` : `Manual Diff Comparison (${repo.fullName})`,
        repositoryId: repo.id,
        repoFullName: repo.fullName,
        strategies: results,
        note: 'Measured live with the persistent local FAISS/dense-vector index + call-graph engine (non-LLM development evaluator).',
        createdAt: nowIso(),
      };
      store.evaluationRuns.unshift(evalRun);
      logActivity(store, req.user!.id, 'evaluation', `Completed retrieval ablation on ${repo.fullName}`, 'ok');
      saveStore(store);
      res.status(201).json({evaluationRun: evalRun});
    } catch (err) {
      res.status(500).json({error: err instanceof Error ? err.message : 'Evaluation run failed.'});
    }
  });

  app.post('/api/evaluation/ratings', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const finding = store.findings.find((f) => f.id === req.body?.findingId && f.ownerId === req.user!.id);
    if (!finding) {
      res.status(404).json({error: 'Finding not found.'});
      return;
    }
    const clamp = (v: unknown) => Math.max(1, Math.min(5, Math.round(Number(v || 3))));
    const rating = {
      id: makeId('rat'),
      ownerId: req.user!.id,
      findingId: finding.id,
      findingTitle: finding.title,
      correctness: clamp(req.body?.correctness),
      relevance: clamp(req.body?.relevance),
      clarity: clamp(req.body?.clarity),
      actionability: clamp(req.body?.actionability),
      overallUsefulness: clamp(req.body?.overallUsefulness),
      notes: String(req.body?.notes || '').slice(0, 500),
      createdAt: nowIso(),
    };
    store.developerRatings.unshift(rating);
    logActivity(store, req.user!.id, 'evaluation', `Rated finding ${finding.id}`, 'ok', `usefulness=${rating.overallUsefulness}/5`);
    saveStore(store);
    res.status(201).json({rating});
  });

  // ---------------- Dashboard Overview / Analytics / Activity ----------------
  app.get('/api/dashboard/overview', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const uid = req.user!.id;
    const repos = store.repositories.filter((r) => r.ownerId === uid);
    const prs = store.pullRequests.filter((p) => p.ownerId === uid);
    const reviews = store.reviewSessions.filter((r) => r.ownerId === uid);
    const findings = store.findings.filter((f) => f.ownerId === uid);
    const patches = store.patches.filter((p) => p.ownerId === uid);

    const bySeverity = {
      critical: findings.filter((f) => f.severity === 'critical').length,
      high: findings.filter((f) => f.severity === 'high').length,
      medium: findings.filter((f) => f.severity === 'medium').length,
      low: findings.filter((f) => f.severity === 'low').length,
    };

    const patchesPassed = patches.filter((p) => p.sandboxRuns[0]?.status === 'passed').length;
    const totalRaw = reviews.reduce((acc, r) => acc + r.rawFindingsCount, 0);
    const totalDropped = reviews.reduce((acc, r) => acc + r.droppedFindingsCount, 0);

    res.json({
      stats: {
        connectedRepos: repos.length,
        totalPullRequests: prs.length,
        totalReviews: reviews.length,
        totalFindings: findings.length,
        confirmedBugs: findings.filter((f) => f.status === 'confirmed' || f.status === 'fixed' || f.status === 'verified').length,
        bySeverity,
        patchesGenerated: patches.length,
        patchesPassing: patchesPassed,
        suppressedNoiseRate: totalRaw > 0 ? Number(((totalDropped / totalRaw) * 100).toFixed(1)) : 0,
      },
      repoBreakdown: repos.map((r) => ({
        name: r.fullName,
        functions: r.stats.totalFunctions,
        classes: r.stats.totalClasses,
        findings: findings.filter((f) => f.repositoryId === r.id).length,
      })),
      recentActivity: store.activityLogs
        .filter((l) => l.ownerId === uid || l.ownerId === null)
        .slice(0, 12),
    });
  });

  app.get('/api/dashboard/activity', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const uid = req.user!.id;
    const logs = store.activityLogs.filter((l) => l.ownerId === uid || l.ownerId === null);
    res.json({logs});
  });

  // ---------------- Settings ----------------
  app.get('/api/settings', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const settings = getOrCreateSettings(store, req.user!.id);
    saveStore(store);
    res.json({settings});
  });

  app.patch('/api/settings', requireAuth, (req: AuthedRequest, res: Response) => {
    const store = loadStore();
    const settings = getOrCreateSettings(store, req.user!.id);
    if (typeof req.body?.minConfidence === 'number') {
      settings.minConfidence = Math.max(0.1, Math.min(0.99, req.body.minConfidence));
    }
    if (VALID_SEVERITIES.has(req.body?.minSeverity)) {
      settings.minSeverity = req.body.minSeverity;
    }
    if (Array.isArray(req.body?.ignoredFolders)) {
      settings.ignoredFolders = req.body.ignoredFolders.map((f: unknown) => String(f).trim()).filter(Boolean);
    }
    if (typeof req.body?.autoReviewEnabled === 'boolean') {
      settings.autoReviewEnabled = req.body.autoReviewEnabled;
    }
    if (['diff', 'similarity', 'graph', 'combined'].includes(req.body?.defaultStrategy)) {
      settings.defaultStrategy = req.body.defaultStrategy;
    }
    if (typeof req.body?.maxTokens === 'number') {
      settings.maxTokens = Math.max(512, Math.min(16384, req.body.maxTokens));
    }
    if (typeof req.body?.sandboxTimeoutSeconds === 'number') {
      settings.sandboxTimeoutSeconds = Math.max(5, Math.min(300, req.body.sandboxTimeoutSeconds));
    }
    if (typeof req.body?.sandboxMemoryMb === 'number') {
      settings.sandboxMemoryMb = Math.max(128, Math.min(4096, req.body.sandboxMemoryMb));
    }
    settings.updatedAt = nowIso();
    logActivity(store, req.user!.id, 'settings', 'Updated review and sandbox settings', 'ok');
    saveStore(store);
    res.json({settings});
  });

  // ---------------- Existing Repository Source Export (preserved!) ----------------
  app.get('/api/repo/tree', (_req: Request, res: Response) => {
    const relPaths = collectFiles(REPO_ROOT, REPO_ROOT);
    const files = relPaths.map((relPath) => {
      const abs = path.join(REPO_ROOT, relPath);
      const content = fs.readFileSync(abs, 'utf-8');
      const meta = FILE_META[relPath] || {
        task: 'Module',
        description: 'CodeSarthi repository source file',
        language: inferLanguage(relPath),
      };
      return {
        path: relPath,
        name: path.posix.basename(relPath),
        folder: path.posix.dirname(relPath) === '.' ? '' : path.posix.dirname(relPath),
        lines: content.split('\n').length,
        bytes: Buffer.byteLength(content, 'utf-8'),
        task: meta.task,
        description: meta.description,
        language: meta.language,
      };
    });
    res.json({
      root: 'codesarthi',
      fileCount: files.length,
      totalLines: files.reduce((a, f) => a + f.lines, 0),
      totalBytes: files.reduce((a, f) => a + f.bytes, 0),
      files,
    });
  });

  app.get('/api/repo/file', (req: Request, res: Response) => {
    const resolved = resolveSafeRepoFile(req.query.path);
    if (!resolved) {
      res.status(404).json({error: 'Requested repository file not found.'});
      return;
    }
    const relPath = path.relative(REPO_ROOT, resolved).split(path.sep).join('/');
    const content = fs.readFileSync(resolved, 'utf-8');
    res.json({path: relPath, name: path.posix.basename(relPath), content, language: inferLanguage(relPath)});
  });

  app.get('/api/repo/download', async (_req: Request, res: Response) => {
    const zip = new JSZip();
    const folder = zip.folder('codesarthi');
    if (!folder) {
      res.status(500).json({error: 'Failed to create archive.'});
      return;
    }
    for (const relPath of collectFiles(REPO_ROOT, REPO_ROOT)) {
      folder.file(relPath, fs.readFileSync(path.join(REPO_ROOT, relPath)));
    }
    const buffer = await zip.generateAsync({type: 'nodebuffer', compression: 'DEFLATE'});
    res.setHeader('Content-Type', 'application/zip');
    res.setHeader('Content-Disposition', 'attachment; filename="codesarthi-platform.zip"');
    res.send(buffer);
  });

  const KAGGLE_BUNDLE_FILES: Record<string, string> = {
    'codesarthi-training.zip': path.join(REPO_ROOT, 'training', 'kaggle_bundles', 'codesarthi-training.zip'),
    'codesarthi-dataset.zip': path.join(REPO_ROOT, 'training', 'kaggle_bundles', 'codesarthi-dataset.zip'),
  };

  app.get('/api/training/download/:archive', (req: Request, res: Response) => {
    const archiveName = String(req.params.archive || '');
    const filePath = Object.prototype.hasOwnProperty.call(KAGGLE_BUNDLE_FILES, archiveName)
      ? KAGGLE_BUNDLE_FILES[archiveName]
      : '';
    if (!filePath || !fs.existsSync(filePath)) {
      res.status(404).json({error: 'Requested archive not found.'});
      return;
    }
    res.setHeader('Content-Type', 'application/zip');
    res.setHeader('Content-Disposition', `attachment; filename="${archiveName}"`);
    res.sendFile(filePath);
  });

  // Return structured JSON 404 for unknown API endpoints instead of SPA HTML fallback
  app.use('/api', (req: Request, res: Response) => {
    res.status(404).json({error: `API route not found: ${req.method} ${req.originalUrl}`});
  });

  // Global Express error handler (prevents raw HTML/stack trace leaks on malformed JSON or runtime faults)
  app.use((err: Error & {status?: number; type?: string}, req: Request & {requestId?: string}, res: Response, _next: express.NextFunction) => {
    const isSyntaxError = err.type === 'entity.parse.failed' || (err instanceof SyntaxError && err.status === 400);
    const statusCode = isSyntaxError ? 400 : err.status && err.status >= 400 && err.status < 600 ? err.status : 500;
    logEvent(statusCode >= 500 ? 'error' : 'warn', 'unhandled_route_error', {
      requestId: req.requestId || null,
      method: req.method,
      path: req.path,
      status: statusCode,
      error: isSyntaxError ? 'Invalid JSON request body' : err.message,
    });
    if (res.headersSent) return;
    res.status(statusCode).json({
      error: isSyntaxError
        ? 'Malformed JSON request body.'
        : statusCode >= 500
        ? 'Internal server error.'
        : err.message,
      requestId: req.requestId || null,
    });
  });

  if (process.env.NODE_ENV !== 'production') {
    const vite = await createViteServer({
      server: {middlewareMode: true},
      appType: 'spa',
    });
    app.use(vite.middlewares);
  } else {
    app.use(express.static(DIST_DIR));
    app.get('*', (_req: Request, res: Response) => {
      res.sendFile(path.join(DIST_DIR, 'index.html'));
    });
  }

  const server = app.listen(PORT, '0.0.0.0', () => {
    logEvent('info', 'server_started', {
      port: PORT,
      host: '0.0.0.0',
      nodeEnv: process.env.NODE_ENV || 'development',
      modelProvider: envCfg.modelProvider,
      dockerAvailable: infraCapabilities.docker,
      githubTokenConfigured: envCfg.githubTokenConfigured,
      githubWebhookSecretConfigured: envCfg.githubWebhookSecretConfigured,
      supabaseMode: getSupabaseStatus().mode,
    });
  });

  const shutdown = (signal: string) => {
    logEvent('info', 'server_shutting_down', {signal});
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 5000).unref();
  };
  process.on('SIGTERM', () => shutdown('SIGTERM'));
  process.on('SIGINT', () => shutdown('SIGINT'));
}

process.on('unhandledRejection', (reason) => {
  logEvent('error', 'unhandled_rejection', {
    error: reason instanceof Error ? reason.message : String(reason),
  });
});

process.on('uncaughtException', (err) => {
  logEvent('error', 'uncaught_exception', {error: err.message});
  process.exit(1);
});

startServer().catch((err) => {
  logEvent('error', 'server_boot_failed', {error: err instanceof Error ? err.message : String(err)});
  process.exit(1);
});
