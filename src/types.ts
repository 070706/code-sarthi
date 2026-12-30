export type NavSection =
  | 'overview'
  | 'repositories'
  | 'reviews'
  | 'pull-requests'
  | 'findings'
  | 'patches'
  | 'models'
  | 'datasets'
  | 'evaluation'
  | 'activity'
  | 'settings';

export type Severity = 'critical' | 'high' | 'medium' | 'low';
export type FindingStatus = 'new' | 'confirmed' | 'rejected' | 'fixed' | 'verified';
export type PatchStatus = 'pending' | 'approved' | 'rejected' | 'passed' | 'failed';
export type RetrievalStrategy = 'diff' | 'similarity' | 'graph' | 'combined';

export interface AuthUser {
  id: string;
  email: string;
  fullName: string;
  role: 'developer' | 'admin';
  githubUsername: string | null;
  githubConnected: boolean;
  createdAt: string;
}

export interface InfraStatus {
  service: string;
  pythonEngineAvailable: boolean;
  ruffAvailable: boolean;
  banditAvailable: boolean;
  dockerAvailable: boolean;
  pytestAvailable: boolean;
  githubTokenConfigured: boolean;
  githubWebhookSecretConfigured: boolean;
  modelProvider: 'ast_only' | 'local_transformers' | 'vllm';
  hfBaseModel: string;
  adapterConfigured: boolean;
  hfTokenConfigured: boolean;
  vllmConfigured: boolean;
  vllmModel: string;
  faissConfigured: boolean;
  faissAvailable: boolean;
  faissIndexDir: string;
  networkxAvailable: boolean;
  treeSitterAvailable: boolean;
  postgresConfigured: boolean;
  databaseIsSupabase: boolean;
  redisConfigured: boolean;
  redisIsUpstash: boolean;
}

export interface VectorIndexSummary {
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

export interface VectorSearchHit {
  embedding_id: number;
  repository_id: string;
  chunk_id: string;
  file_path: string;
  function_name: string;
  symbol_type: string;
  start_line: number;
  end_line: number;
  commit_sha: string;
  signature: string;
  language: string;
  vector_dim: number;
  score: number;
}

export interface VectorSearchGraphNeighbor {
  chunk_id: string;
  file_path: string;
  function_name: string;
  symbol_type: string;
  start_line: number;
  end_line: number;
  reason: string;
  score: number;
}

export interface VectorSearchResponse {
  repository_id: string;
  query: string;
  backend: string;
  index_type: string;
  graph_backend: string;
  faiss_available: boolean;
  networkx_available: boolean;
  tree_sitter_available: boolean;
  vector_count: number;
  dimension: number;
  latency_ms: number;
  results: VectorSearchHit[];
  graph_neighbors: VectorSearchGraphNeighbor[];
  error?: string;
}

export interface SkippedFileInfo {
  filePath: string;
  reason: string;
  detail?: string;
  sizeBytes?: number;
}

export interface IncrementalSummary {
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

export interface IndexingProgress {
  repositoryId: string;
  active: boolean;
  stage: 'discovering' | 'fetching' | 'parsing' | 'completed' | 'error';
  message: string;
  discovered: number;
  fetched: number;
  parsed: number;
  skipped: number;
  failed: number;
  percent: number;
  updatedAt: string;
}

export interface IndexedFileDetail {
  filePath: string;
  language: string;
  lineCount: number;
  chunkCount: number;
  parseError: string | null;
  parserBackend: string;
}

export interface RepositorySummary {
  id: string;
  fullName: string;
  description: string;
  defaultBranch: string;
  sourceType: 'workspace' | 'github' | 'custom';
  repoUrl: string | null;
  languages: Record<string, number>;
  lastCommitSha: string;
  indexingStatus:
    | 'idle'
    | 'indexing'
    | 'discovering'
    | 'fetching'
    | 'parsing'
    | 'indexed'
    | 'partial'
    | 'error';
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
  skippedFiles?: SkippedFileInfo[];
  parseErrors?: Array<{filePath: string; error: string}>;
  fetchErrors?: Array<{filePath: string; error: string}>;
  truncated?: boolean;
  parserBackends?: string[];
  fetchMethod?: 'tarball' | 'git_tree_fallback' | 'compare_api' | 'local' | 'custom';
  lastIncrementalSummary?: IncrementalSummary | null;
  vectorIndex?: VectorIndexSummary | null;
  lastError?: string | null;
  createdAt: string;
  updatedAt: string;
}

export interface GraphNode {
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

export interface GraphEdge {
  source: string;
  target: string;
  edge_type: 'calls' | 'imports';
  label?: string;
  resolution?: string;
}

export interface PullRequestItem {
  id: string;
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
}

export interface WebhookDeliveryItem {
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

export interface GitHubIntegrationStatus {
  githubTokenConfigured: boolean;
  githubWebhookSecretConfigured: boolean;
  webhookEndpoint: string;
  signatureAlgorithm: string;
  handledEvents: string[];
  handledActions: string[];
  requiredAppPermissions: Record<string, string>;
  manualPatchApprovalRequired: boolean;
  autoPublishUnverifiedPatches: boolean;
  connectedGitHubRepos: number;
  recentDeliveriesCount: number;
  trackedCommentFingerprints: number;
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

export interface ReviewSessionItem {
  id: string;
  repositoryId: string;
  repoFullName: string;
  pullRequestId: string | null;
  prNumber: number | null;
  prTitle: string;
  strategy: RetrievalStrategy;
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

export interface FindingItem {
  id: string;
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

export interface SandboxRunItem {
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

export interface PatchItem {
  id: string;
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
  sandboxRuns: SandboxRunItem[];
  createdAt: string;
  updatedAt: string;
}

export interface DatasetItem {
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
  cleanedSample: Array<Record<string, unknown>>;
  updatedAt: string;
}

export interface ModelVersionItem {
  id: string;
  baseModel: string;
  adapterName: string;
  version: string;
  quantization: string;
  contextLength: number;
  inferenceStatus: 'not_connected' | 'ready' | 'dev_fallback';
  isActive: boolean;
  notes: string;
}

export interface TrainingJobItem {
  id: string;
  baseModel: string;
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

export interface EvaluationRunItem {
  id: string;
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

export interface DeveloperRatingItem {
  id: string;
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

export interface ActivityLogItem {
  id: string;
  category: string;
  action: string;
  status: 'ok' | 'warning' | 'error';
  details: string;
  createdAt: string;
}

export interface UserSettings {
  userId: string;
  minConfidence: number;
  minSeverity: Severity;
  ignoredFolders: string[];
  autoReviewEnabled: boolean;
  defaultStrategy: RetrievalStrategy;
  maxTokens: number;
  sandboxTimeoutSeconds: number;
  sandboxMemoryMb: number;
  updatedAt: string;
}

export interface OverviewResponse {
  stats: {
    connectedRepos: number;
    totalPullRequests: number;
    totalReviews: number;
    totalFindings: number;
    confirmedBugs: number;
    bySeverity: Record<Severity, number>;
    patchesGenerated: number;
    patchesPassing: number;
    suppressedNoiseRate: number;
  };
  repoBreakdown: Array<{
    name: string;
    functions: number;
    classes: number;
    findings: number;
  }>;
  recentActivity: ActivityLogItem[];
}

export interface BenchmarkSystemMetrics {
  system: string;
  total_items: number;
  defective_total: number;
  clean_total: number;
  tp: number;
  tn: number;
  fp: number;
  fn: number;
  precision: number;
  recall: number;
  f1: number;
  false_alarm_rate: number;
  localization_accuracy: number;
  json_validity: number;
  schema_compliance: number;
  avg_latency_ms: number;
  avg_tokens: number;
  by_category: Record<string, {tp: number; tn: number; fp: number; fn: number}>;
  error_samples: Array<{id: string; type: string; category: string; file: string; issues?: string[]}>;
}

export interface V3BenchmarkResponse {
  note: string;
  frozen_v1_test: {
    count: number;
    source: string;
    is_synthetic: boolean;
    systems: BenchmarkSystemMetrics[];
  };
  v3_adversarial_benchmark: {
    count: number;
    source: string;
    is_synthetic: boolean;
    systems: BenchmarkSystemMetrics[];
  };
}
