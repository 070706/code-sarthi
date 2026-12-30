import fs from 'fs';
import path from 'path';
import crypto from 'crypto';

export type Severity = 'critical' | 'high' | 'medium' | 'low';
export type FindingStatus = 'new' | 'confirmed' | 'rejected' | 'fixed' | 'verified';
export type PatchStatus = 'pending' | 'approved' | 'rejected' | 'passed' | 'failed';

export interface UserRecord {
  id: string;
  email: string;
  fullName: string;
  passwordHash: string;
  role: 'developer' | 'admin';
  githubUsername: string | null;
  githubConnected: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface ImportBindingRecord {
  local_name: string;
  module: string;
  imported_name: string | null;
  level: number;
  is_wildcard: boolean;
  is_default: boolean;
  is_require: boolean;
}

export interface IndexedFileRecord {
  filePath: string;
  language: string;
  sha256: string;
  lineCount: number;
  chunkCount: number;
  importedModules?: string[];
  importBindings?: ImportBindingRecord[];
  parseError?: string | null;
  parserBackend?: string;
}

export interface SkippedFileRecord {
  filePath: string;
  reason: string;
  detail?: string;
  sizeBytes?: number;
}

export interface IncrementalSummaryRecord {
  mode: 'full' | 'incremental_commit' | 'incremental_hash' | 'up_to_date';
  baseCommitSha: string | null;
  headCommitSha: string;
  changedFiles: number;
  updatedFiles: number;
  unchangedFiles: number;
  removedFiles: number;
  durationMs: number;
  completedAt: string;
  note?: string;
}

export interface CodeChunkRecord {
  chunk_id: string;
  file_path: string;
  language: string;
  symbol_name: string;
  symbol_type: string;
  start_line: number;
  end_line: number;
  commit_sha: string;
  signature: string;
  docstring: string;
  imports: string[];
  calls: string[];
  params: Record<string, unknown>;
  code: string;
  parser_backend?: string;
  exported?: boolean;
}

export interface GraphNodeRecord {
  id: string;
  label: string;
  file_path: string;
  type: string;
  language?: string;
  line_count?: number;
  start_line?: number;
  end_line?: number;
  signature?: string;
  docstring?: string;
  commit_sha?: string;
  parser_backend?: string;
}

export interface GraphEdgeRecord {
  source: string;
  target: string;
  edge_type: 'calls' | 'imports';
  label?: string;
  resolution?: string;
}

export type IndexingStatus =
  | 'idle'
  | 'indexing'
  | 'discovering'
  | 'fetching'
  | 'parsing'
  | 'indexed'
  | 'partial'
  | 'error';

export interface VectorIndexSummaryRecord {
  repositoryId: string;
  backend: string;
  indexType: string;
  faissAvailable: boolean;
  dimension: number;
  vectorCount: number;
  addedCount: number;
  updatedCount: number;
  reusedCount: number;
  removedCount: number;
  indexPath: string;
  metaPath: string;
  updatedAt: string;
}

export interface RepositoryRecord {
  id: string;
  ownerId: string;
  fullName: string;
  description: string;
  defaultBranch: string;
  sourceType: 'workspace' | 'github' | 'custom';
  repoUrl: string | null;
  languages: Record<string, number>;
  lastCommitSha: string;
  indexingStatus: IndexingStatus;
  lastScannedAt: string | null;
  stats: {
    totalFiles: number;
    pythonFiles: number;
    totalChunks: number;
    totalFunctions: number;
    totalClasses: number;
    graphNodes: number;
    graphEdges: number;
    totalFilesDiscovered?: number;
    supportedFilesCount?: number;
    parsedFilesCount?: number;
    skippedFilesCount?: number;
    failedFilesCount?: number;
  };
  skippedBreakdown?: Record<string, number>;
  skippedFiles?: SkippedFileRecord[];
  parseErrors?: Array<{filePath: string; error: string}>;
  fetchErrors?: Array<{filePath: string; error: string}>;
  truncated?: boolean;
  parserBackends?: string[];
  fetchMethod?: 'tarball' | 'git_tree_fallback' | 'compare_api' | 'local' | 'custom';
  lastIncrementalSummary?: IncrementalSummaryRecord | null;
  vectorIndex?: VectorIndexSummaryRecord | null;
  lastError?: string | null;
  fileHashes: Record<string, string>;
  filesContent: Record<string, string>;
  indexedFiles: IndexedFileRecord[];
  chunks: CodeChunkRecord[];
  graph: {nodes: GraphNodeRecord[]; edges: GraphEdgeRecord[]};
  createdAt: string;
  updatedAt: string;
}

export interface PullRequestRecord {
  id: string;
  ownerId: string;
  repositoryId: string;
  repoFullName: string;
  prNumber: number;
  title: string;
  author: string;
  sourceBranch: string;
  targetBranch: string;
  status: 'open' | 'closed' | 'merged';
  reviewStatus: 'unreviewed' | 'reviewed';
  changedFiles: string[];
  additions: number;
  deletions: number;
  diffText: string;
  updatedFilesContent: Record<string, string>;
  headCommitSha?: string | null;
  baseCommitSha?: string | null;
  eventSource?: 'live_webhook' | 'signed_webhook_replay' | 'sync' | 'manual';
  lastDeliveryId?: string | null;
  lastAction?: string | null;
  lastPublicationStatus?: 'published' | 'dry_run_no_token' | 'no_new_comments' | 'rate_limited' | 'failed' | null;
  publishedCommentCount?: number;
  skippedDuplicateComments?: number;
  ignoredFilesCount?: number;
  lastReviewDurationMs?: number;
  patchApprovalRequired?: boolean;
  createdAt: string;
  updatedAt: string;
}

export interface WebhookDeliveryRecord {
  id: string;
  deliveryId: string;
  event: string;
  action: string | null;
  repositoryFullName: string;
  prNumber: number | null;
  headCommitSha: string | null;
  eventSource: 'live_webhook' | 'signed_webhook_replay';
  signatureVerified: boolean;
  status: 'processed' | 'duplicate_delivery' | 'ignored_event' | 'ignored_action' | 'repo_not_connected' | 'failed';
  reviewSessionId: string | null;
  filesReviewed: number;
  ignoredFilesCount: number;
  findingsCount: number;
  droppedNoiseCount: number;
  duplicateCommentsSkipped: number;
  publicationStatus: 'published' | 'dry_run_no_token' | 'no_new_comments' | 'rate_limited' | 'failed' | null;
  durationMs: number;
  detail: string;
  receivedAt: string;
}

export interface PublishedPrCommentRecord {
  id: string;
  ownerId: string | null;
  repositoryId: string;
  repoFullName: string;
  prNumber: number;
  pullRequestId: string;
  reviewSessionId: string;
  findingId: string | null;
  fingerprint: string;
  filePath: string;
  line: number;
  severity: Severity;
  issue: string;
  evidence: string;
  body: string;
  commitSha: string | null;
  publicationStatus: 'published' | 'dry_run_no_token' | 'rate_limited' | 'failed';
  githubReviewId: number | null;
  createdAt: string;
}

export interface RetrievedChunkInfo {
  chunk_id: string;
  file_path: string;
  symbol_name: string;
  symbol_type: string;
  start_line: number;
  end_line: number;
  reason: string;
  score: number;
  tokens: number;
}

export interface ReviewSessionRecord {
  id: string;
  ownerId: string;
  repositoryId: string;
  repoFullName: string;
  pullRequestId: string | null;
  prNumber: number | null;
  prTitle: string;
  strategy: 'diff' | 'similarity' | 'graph' | 'combined';
  engineLabel: string;
  status: 'completed' | 'failed';
  rawFindingsCount: number;
  keptFindingsCount: number;
  droppedFindingsCount: number;
  dropSummary: Record<string, number>;
  droppedFindings: Array<Record<string, unknown>>;
  diffTokens: number;
  retrievedTokens: number;
  totalTokens: number;
  maxTokens: number;
  retrievedChunks: RetrievedChunkInfo[];
  latencyMs: number;
  engineVersion?: 'v2' | 'v3';
  contextLayers?: string[];
  createdAt: string;
}

export interface FindingRecord {
  id: string;
  ownerId: string;
  reviewSessionId: string;
  repositoryId: string;
  repoFullName: string;
  pullRequestId: string | null;
  prNumber: number | null;
  filePath: string;
  line: number;
  title: string;
  description: string;
  reason: string;
  severity: Severity;
  confidence: number;
  evidence: string;
  defectType: string;
  suggestedFix: string;
  detectionSource: string;
  category?: 'security' | 'correctness' | 'performance' | 'reliability';
  statusTier?: 'confirmed' | 'potential';
  crossFileContext?: string[];
  status: FindingStatus;
  patchId: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface SandboxRunRecord {
  id: string;
  patchId: string;
  attemptNumber: number;
  backend: 'docker' | 'static_ast_validation_only' | 'isolated_temp_sandbox';
  status: 'passed' | 'failed';
  exitCode: number;
  durationMs: number;
  stdout: string;
  stderr: string;
  createdAt: string;
}

export interface PatchRecord {
  id: string;
  ownerId: string;
  findingId: string;
  repositoryId: string;
  repoFullName: string;
  filePath: string;
  findingTitle: string;
  originalCode: string;
  proposedCode: string;
  unifiedDiff: string;
  appliedRule: string;
  explanation: string;
  syntaxValid: boolean;
  syntaxError: string | null;
  status: PatchStatus;
  sandboxRuns: SandboxRunRecord[];
  createdAt: string;
  updatedAt: string;
}

export interface DatasetRecordItem {
  id: string;
  name: string;
  purpose: string;
  sourceUrl: string;
  status: 'not_downloaded' | 'uploaded' | 'validated' | 'prepared';
  recordCount: number;
  cleanedCount: number;
  trainCount: number;
  valCount: number;
  stats: Record<string, number> | null;
  rawRecords: Array<Record<string, unknown>>;
  cleanedSample: Array<Record<string, unknown>>;
  createdAt: string;
  updatedAt: string;
}

export interface ModelVersionRecord {
  id: string;
  baseModel: string;
  adapterName: string;
  version: string;
  quantization: string;
  contextLength: number;
  inferenceStatus: 'not_connected' | 'ready' | 'dev_fallback';
  isActive: boolean;
  notes: string;
  createdAt: string;
}

export interface TrainingJobRecord {
  id: string;
  ownerId: string;
  baseModel: string;
  datasetId: string | null;
  datasetName: string;
  gpuMode: '24gb' | '16gb';
  epochs: number;
  learningRate: number;
  loraRank: number;
  loraAlpha: number;
  batchSize: number;
  status: 'awaiting_gpu_worker' | 'cancelled';
  message: string;
  createdAt: string;
}

export interface EvaluationRunRecord {
  id: string;
  ownerId: string;
  name: string;
  repositoryId: string;
  repoFullName: string;
  strategies: Array<{
    strategy: string;
    totalTokens: number;
    retrievedChunks: number;
    rawFindings: number;
    keptFindings: number;
    droppedFindings: number;
    latencyMs: number;
  }>;
  note: string;
  createdAt: string;
}

export interface DeveloperRatingRecord {
  id: string;
  ownerId: string;
  findingId: string;
  findingTitle: string;
  correctness: number;
  relevance: number;
  clarity: number;
  actionability: number;
  overallUsefulness: number;
  notes: string;
  createdAt: string;
}

export interface ActivityLogRecord {
  id: string;
  ownerId: string | null;
  category: string;
  action: string;
  status: 'ok' | 'warning' | 'error';
  details: string;
  createdAt: string;
}

export interface UserSettingsRecord {
  userId: string;
  minConfidence: number;
  minSeverity: Severity;
  ignoredFolders: string[];
  autoReviewEnabled: boolean;
  defaultStrategy: 'diff' | 'similarity' | 'graph' | 'combined';
  maxTokens: number;
  sandboxTimeoutSeconds: number;
  sandboxMemoryMb: number;
  updatedAt: string;
}

export interface DataStore {
  users: UserRecord[];
  repositories: RepositoryRecord[];
  pullRequests: PullRequestRecord[];
  reviewSessions: ReviewSessionRecord[];
  findings: FindingRecord[];
  patches: PatchRecord[];
  datasets: DatasetRecordItem[];
  models: ModelVersionRecord[];
  trainingJobs: TrainingJobRecord[];
  evaluationRuns: EvaluationRunRecord[];
  developerRatings: DeveloperRatingRecord[];
  activityLogs: ActivityLogRecord[];
  settings: UserSettingsRecord[];
  webhookDeliveries?: WebhookDeliveryRecord[];
  publishedPrComments?: PublishedPrCommentRecord[];
}

const DATA_DIR = path.resolve(process.cwd(), '.codesarthi_data');
const STORE_PATH = path.join(DATA_DIR, 'store.json');

export function makeId(prefix: string): string {
  return `${prefix}_${crypto.randomBytes(6).toString('hex')}`;
}

export function nowIso(): string {
  return new Date().toISOString();
}

function defaultDatasets(): DatasetRecordItem[] {
  const ts = nowIso();
  return [
    {
      id: 'ds_codereviewer',
      name: 'CodeReviewer (Microsoft)',
      purpose: 'Code changes paired with review comments for fine-tuning.',
      sourceUrl: 'https://github.com/microsoft/CodeBERT/tree/master/CodeReviewer',
      status: 'not_downloaded',
      recordCount: 0,
      cleanedCount: 0,
      trainCount: 0,
      valCount: 0,
      stats: null,
      rawRecords: [],
      cleanedSample: [],
      createdAt: ts,
      updatedAt: ts,
    },
    {
      id: 'ds_commitpackft',
      name: 'CommitPackFT',
      purpose: 'Commit messages and code edits for instruction tuning.',
      sourceUrl: 'https://huggingface.co/datasets/bigcode/commitpackft',
      status: 'not_downloaded',
      recordCount: 0,
      cleanedCount: 0,
      trainCount: 0,
      valCount: 0,
      stats: null,
      rawRecords: [],
      cleanedSample: [],
      createdAt: ts,
      updatedAt: ts,
    },
    {
      id: 'ds_bugsinpy',
      name: 'BugsInPy',
      purpose: 'Real Python bugs paired with failing test cases.',
      sourceUrl: 'https://github.com/soarsmu/BugsInPy',
      status: 'not_downloaded',
      recordCount: 0,
      cleanedCount: 0,
      trainCount: 0,
      valCount: 0,
      stats: null,
      rawRecords: [],
      cleanedSample: [],
      createdAt: ts,
      updatedAt: ts,
    },
    {
      id: 'ds_humaneval_plus',
      name: 'HumanEval+',
      purpose: 'Regression check verifying coding ability is retained after QLoRA.',
      sourceUrl: 'https://github.com/evalplus/evalplus',
      status: 'not_downloaded',
      recordCount: 0,
      cleanedCount: 0,
      trainCount: 0,
      valCount: 0,
      stats: null,
      rawRecords: [],
      cleanedSample: [],
      createdAt: ts,
      updatedAt: ts,
    },
    {
      id: 'ds_mbpp_plus',
      name: 'MBPP+',
      purpose: 'Secondary coding regression benchmark for post-training verification.',
      sourceUrl: 'https://github.com/evalplus/evalplus',
      status: 'not_downloaded',
      recordCount: 0,
      cleanedCount: 0,
      trainCount: 0,
      valCount: 0,
      stats: null,
      rawRecords: [],
      cleanedSample: [],
      createdAt: ts,
      updatedAt: ts,
    },
  ];
}

function defaultModels(): ModelVersionRecord[] {
  const ts = nowIso();
  const provider = (process.env.MODEL_PROVIDER || 'ast_only').trim().toLowerCase();
  const hasVllm = Boolean(process.env.VLLM_BASE_URL?.trim());
  const adapterPath = (process.env.CODESARTHI_ADAPTER_PATH || '').trim();
  const hasLocalAdapter = Boolean(adapterPath) && fs.existsSync(path.resolve(process.cwd(), adapterPath));
  const baseModel = process.env.HF_BASE_MODEL || process.env.VLLM_MODEL_NAME || 'Qwen/Qwen2.5-Coder-7B-Instruct';

  const localReady = provider === 'local_transformers' && hasLocalAdapter;
  const vllmReady = provider === 'vllm' && hasVllm;
  const fallbackActive = !localReady && !vllmReady;

  return [
    {
      id: 'mod_qwen_local_peft',
      baseModel,
      adapterName: 'CodeSarthi QLoRA Adapter (Local Transformers + PEFT)',
      version: 'qlora-4bit-nf4',
      quantization: '4-bit NF4 (BitsAndBytes)',
      contextLength: 2048,
      inferenceStatus: hasLocalAdapter ? 'ready' : 'not_connected',
      isActive: localReady,
      notes: hasLocalAdapter
        ? `Adapter detected at ${adapterPath}. Set MODEL_PROVIDER=local_transformers on a GPU/local Python host to run inference.`
        : 'Not yet trained or attached. Train on Kaggle free T4 x2 GPUs, store in Kaggle outputs or a private Hugging Face repo, and set CODESARTHI_ADAPTER_PATH.',
      createdAt: ts,
    },
    {
      id: 'mod_qwen_base',
      baseModel,
      adapterName: 'Optional vLLM Endpoint (Future GPU Hosting)',
      version: 'vllm-optional',
      quantization: 'AWQ / 4-bit (optional)',
      contextLength: 4096,
      inferenceStatus: hasVllm ? 'ready' : 'not_connected',
      isActive: vllmReady,
      notes: hasVllm
        ? 'Connected to configured VLLM_BASE_URL endpoint.'
        : 'Optional only — not required for local development or free-tier operation. Set VLLM_BASE_URL if deploying a self-hosted GPU endpoint later.',
      createdAt: ts,
    },
    {
      id: 'mod_dev_ast',
      baseModel: 'Local Python 3.11 AST + Call-Graph Engine',
      adapterName: 'Zero-Cost Deterministic AST Engine (Active Default)',
      version: 'ast-only-1.0',
      quantization: 'N/A (No GPU or paid API)',
      contextLength: 8192,
      inferenceStatus: 'dev_fallback',
      isActive: fallbackActive,
      notes:
        'Runs real Python AST, JS/TS Babel AST, and cross-file call-graph checks with zero paid APIs. Never impersonates a fine-tuned Qwen2.5-Coder LLM.',
      createdAt: ts,
    },
  ];
}

function emptyStore(): DataStore {
  return {
    users: [],
    repositories: [],
    pullRequests: [],
    reviewSessions: [],
    findings: [],
    patches: [],
    datasets: defaultDatasets(),
    models: defaultModels(),
    trainingJobs: [],
    evaluationRuns: [],
    developerRatings: [],
    activityLogs: [],
    settings: [],
    webhookDeliveries: [],
    publishedPrComments: [],
  };
}

let cache: DataStore | null = null;
let persistenceHook: ((store: DataStore) => void) | null = null;

export function registerStorePersistenceHook(hook: ((store: DataStore) => void) | null): void {
  persistenceHook = hook;
}

export function replaceStoreCache(next: DataStore): void {
  cache = next;
  if (!fs.existsSync(DATA_DIR)) {
    fs.mkdirSync(DATA_DIR, {recursive: true});
  }
  const tmpPath = `${STORE_PATH}.tmp`;
  fs.writeFileSync(tmpPath, JSON.stringify(next, null, 2), 'utf-8');
  fs.renameSync(tmpPath, STORE_PATH);
}

export function loadStore(): DataStore {
  if (cache) return cache;
  if (!fs.existsSync(DATA_DIR)) {
    fs.mkdirSync(DATA_DIR, {recursive: true});
  }
  if (fs.existsSync(STORE_PATH)) {
    try {
      const parsed = JSON.parse(fs.readFileSync(STORE_PATH, 'utf-8')) as Partial<DataStore>;
      cache = {
        ...emptyStore(),
        ...parsed,
        datasets: parsed.datasets?.length ? parsed.datasets : defaultDatasets(),
        models: parsed.models?.length ? parsed.models : defaultModels(),
      };
      return cache;
    } catch {
      cache = emptyStore();
      saveStore(cache);
      return cache;
    }
  }
  cache = emptyStore();
  saveStore(cache);
  return cache;
}

export function saveStore(store: DataStore): void {
  if (!fs.existsSync(DATA_DIR)) {
    fs.mkdirSync(DATA_DIR, {recursive: true});
  }
  const tmpPath = `${STORE_PATH}.tmp`;
  fs.writeFileSync(tmpPath, JSON.stringify(store, null, 2), 'utf-8');
  fs.renameSync(tmpPath, STORE_PATH);
  cache = store;
  persistenceHook?.(store);
}

export function logActivity(
  store: DataStore,
  ownerId: string | null,
  category: string,
  action: string,
  status: 'ok' | 'warning' | 'error' = 'ok',
  details = ''
): void {
  store.activityLogs.unshift({
    id: makeId('log'),
    ownerId,
    category,
    action,
    status,
    details,
    createdAt: nowIso(),
  });
  if (store.activityLogs.length > 400) {
    store.activityLogs.length = 400;
  }
}

export function getOrCreateSettings(store: DataStore, userId: string): UserSettingsRecord {
  let existing = store.settings.find((s) => s.userId === userId);
  if (!existing) {
    existing = {
      userId,
      minConfidence: 0.65,
      minSeverity: 'low',
      ignoredFolders: ['.git', '.venv', 'venv', '__pycache__', 'node_modules', 'dist', 'build'],
      autoReviewEnabled: false,
      defaultStrategy: 'graph',
      maxTokens: 4096,
      sandboxTimeoutSeconds: 60,
      sandboxMemoryMb: 512,
      updatedAt: nowIso(),
    };
    store.settings.push(existing);
  }
  return existing;
}
