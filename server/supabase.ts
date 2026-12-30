import type {
  ActivityLogRecord,
  DataStore,
  DatasetRecordItem,
  DeveloperRatingRecord,
  EvaluationRunRecord,
  FindingRecord,
  ModelVersionRecord,
  PatchRecord,
  PublishedPrCommentRecord,
  PullRequestRecord,
  RepositoryRecord,
  ReviewSessionRecord,
  TrainingJobRecord,
  UserRecord,
  UserSettingsRecord,
  WebhookDeliveryRecord,
} from './store';

export interface SupabaseStatusSummary {
  urlConfigured: boolean;
  anonKeyConfigured: boolean;
  serviceKeyConfigured: boolean;
  storageBucket: string;
  mode: 'not_configured' | 'publishable_only' | 'service_configured';
  readyForServerSync: boolean;
  schemaStatus: 'unknown' | 'ready' | 'missing' | 'unreachable' | 'skipped';
}

interface SupabaseRuntimeConfig {
  url: string;
  anonKey: string;
  serviceKey: string;
  storageBucket: string;
}

const DEFAULT_BUCKET = 'codesarthi-artifacts';
const REQUEST_TIMEOUT_MS = 10_000;

let lastSchemaStatus: SupabaseStatusSummary['schemaStatus'] = 'unknown';
let syncTimer: ReturnType<typeof setTimeout> | null = null;
let syncInFlight: Promise<void> | null = null;
let pendingStore: DataStore | null = null;

function readConfig(): SupabaseRuntimeConfig {
  const rawUrl = (process.env.SUPABASE_URL || '').trim().replace(/\/+$/, '');
  const anonKey = (process.env.SUPABASE_ANON_KEY || process.env.SUPABASE_PUBLISHABLE_KEY || '').trim();
  const serviceKey = (process.env.SUPABASE_SERVICE_ROLE_KEY || process.env.SUPABASE_SECRET_KEY || '').trim();
  const storageBucket = (process.env.SUPABASE_STORAGE_BUCKET || DEFAULT_BUCKET).trim() || DEFAULT_BUCKET;
  return {url: rawUrl, anonKey, serviceKey, storageBucket};
}

function isValidSupabaseUrl(raw: string): boolean {
  try {
    const u = new URL(raw);
    return u.protocol === 'https:' || u.protocol === 'http:';
  } catch {
    return false;
  }
}

export function buildSupabaseHeaders(apiKey: string, extra?: Record<string, string>): Record<string, string> {
  const headers: Record<string, string> = {
    apikey: apiKey,
    ...extra,
  };
  // Legacy JWT keys (anon / service_role) also require Authorization: Bearer <jwt>.
  // New opaque keys (sb_publishable_... / sb_secret_...) should be sent via apikey header only.
  if (apiKey.startsWith('eyJ')) {
    headers.Authorization = `Bearer ${apiKey}`;
  }
  return headers;
}

export function getSupabaseStatus(): SupabaseStatusSummary {
  const cfg = readConfig();
  const urlConfigured = isValidSupabaseUrl(cfg.url);
  const anonKeyConfigured = Boolean(cfg.anonKey);
  const serviceKeyConfigured = Boolean(cfg.serviceKey);
  const readyForServerSync = urlConfigured && serviceKeyConfigured;

  let mode: SupabaseStatusSummary['mode'] = 'not_configured';
  if (readyForServerSync) {
    mode = 'service_configured';
  } else if (urlConfigured && anonKeyConfigured) {
    mode = 'publishable_only';
  }

  return {
    urlConfigured,
    anonKeyConfigured,
    serviceKeyConfigured,
    storageBucket: cfg.storageBucket,
    mode,
    readyForServerSync,
    schemaStatus: readyForServerSync ? lastSchemaStatus : 'skipped',
  };
}

function sanitizeObjectPath(objectPath: string): string {
  const clean = objectPath.replace(/\\/g, '/').replace(/^\/+/, '');
  if (!clean || clean.includes('..') || clean.includes('\0')) {
    throw new Error('Invalid Supabase Storage object path.');
  }
  return clean
    .split('/')
    .map((seg) => encodeURIComponent(seg))
    .join('/');
}

async function supabaseFetch(url: string, init: RequestInit): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    return await fetch(url, {...init, signal: controller.signal});
  } finally {
    clearTimeout(timer);
  }
}

export async function checkSupabaseSchema(): Promise<SupabaseStatusSummary['schemaStatus']> {
  const cfg = readConfig();
  if (!isValidSupabaseUrl(cfg.url) || !cfg.serviceKey) {
    lastSchemaStatus = 'skipped';
    return lastSchemaStatus;
  }
  try {
    const res = await supabaseFetch(`${cfg.url}/rest/v1/users?select=id&limit=1`, {
      method: 'GET',
      headers: buildSupabaseHeaders(cfg.serviceKey),
    });
    if (res.ok) {
      lastSchemaStatus = 'ready';
    } else if (res.status === 404 || res.status === 400) {
      lastSchemaStatus = 'missing';
    } else {
      const body = await res.text().catch(() => '');
      lastSchemaStatus = /does not exist|schema cache/i.test(body) ? 'missing' : 'unreachable';
    }
  } catch {
    lastSchemaStatus = 'unreachable';
  }
  return lastSchemaStatus;
}

async function restSelectAll<T>(cfg: SupabaseRuntimeConfig, table: string, orderBy?: string): Promise<T[]> {
  const query = orderBy ? `?select=*&order=${encodeURIComponent(orderBy)}` : '?select=*';
  const res = await supabaseFetch(`${cfg.url}/rest/v1/${table}${query}`, {
    method: 'GET',
    headers: buildSupabaseHeaders(cfg.serviceKey),
  });
  if (!res.ok) {
    throw new Error(`Supabase select failed on ${table} (HTTP ${res.status})`);
  }
  return (await res.json()) as T[];
}

async function restUpsertBatch(
  cfg: SupabaseRuntimeConfig,
  table: string,
  rows: Array<Record<string, unknown>>,
  onConflict: string
): Promise<void> {
  if (rows.length === 0) return;
  const chunkSize = 100;
  for (let i = 0; i < rows.length; i += chunkSize) {
    const batch = rows.slice(i, i + chunkSize);
    const res = await supabaseFetch(
      `${cfg.url}/rest/v1/${table}?on_conflict=${encodeURIComponent(onConflict)}`,
      {
        method: 'POST',
        headers: buildSupabaseHeaders(cfg.serviceKey, {
          'Content-Type': 'application/json',
          Prefer: 'resolution=merge-duplicates,return=minimal',
        }),
        body: JSON.stringify(batch),
      }
    );
    if (!res.ok) {
      throw new Error(`Supabase upsert failed on ${table} (HTTP ${res.status})`);
    }
  }
}

export async function hydrateStoreFromSupabase(): Promise<DataStore | null> {
  const cfg = readConfig();
  if (!isValidSupabaseUrl(cfg.url) || !cfg.serviceKey) {
    lastSchemaStatus = 'skipped';
    return null;
  }
  const schema = await checkSupabaseSchema();
  if (schema !== 'ready') {
    return null;
  }

  const [
    users,
    settings,
    repositories,
    pullRequests,
    reviewSessions,
    findings,
    patches,
    datasets,
    models,
    trainingJobs,
    evaluationRuns,
    developerRatings,
    activityLogs,
    webhookDeliveries,
    publishedPrComments,
  ] = await Promise.all([
    restSelectAll<Record<string, unknown>>(cfg, 'users'),
    restSelectAll<Record<string, unknown>>(cfg, 'user_settings'),
    restSelectAll<Record<string, unknown>>(cfg, 'repositories'),
    restSelectAll<Record<string, unknown>>(cfg, 'pull_requests'),
    restSelectAll<Record<string, unknown>>(cfg, 'review_sessions', 'created_at.desc'),
    restSelectAll<Record<string, unknown>>(cfg, 'findings', 'created_at.desc'),
    restSelectAll<Record<string, unknown>>(cfg, 'patches', 'created_at.desc'),
    restSelectAll<Record<string, unknown>>(cfg, 'datasets'),
    restSelectAll<Record<string, unknown>>(cfg, 'model_versions'),
    restSelectAll<Record<string, unknown>>(cfg, 'training_jobs', 'created_at.desc'),
    restSelectAll<Record<string, unknown>>(cfg, 'evaluation_runs', 'created_at.desc'),
    restSelectAll<Record<string, unknown>>(cfg, 'developer_ratings', 'created_at.desc'),
    restSelectAll<Record<string, unknown>>(cfg, 'activity_logs', 'created_at.desc'),
    restSelectAll<Record<string, unknown>>(cfg, 'webhook_deliveries', 'received_at.desc'),
    restSelectAll<Record<string, unknown>>(cfg, 'published_pr_comments', 'created_at.desc'),
  ]);

  if (
    users.length === 0 &&
    repositories.length === 0 &&
    datasets.length === 0 &&
    models.length === 0
  ) {
    // Database schema is ready and empty — keep local seed data and let next sync populate it.
    return null;
  }

  return {
    users: users.map((r): UserRecord => ({
      id: String(r.id),
      email: String(r.email),
      fullName: String(r.full_name),
      passwordHash: String(r.password_hash),
      role: (r.role === 'admin' ? 'admin' : 'developer'),
      githubUsername: (r.github_username as string | null) ?? null,
      githubConnected: Boolean(r.github_connected),
      createdAt: String(r.created_at),
      updatedAt: String(r.updated_at),
    })),
    settings: settings.map((r): UserSettingsRecord => ({
      userId: String(r.user_id),
      minConfidence: Number(r.min_confidence ?? 0.65),
      minSeverity: (r.min_severity as UserSettingsRecord['minSeverity']) || 'low',
      ignoredFolders: Array.isArray(r.ignored_folders) ? (r.ignored_folders as string[]) : [],
      autoReviewEnabled: Boolean(r.auto_review_enabled),
      defaultStrategy: (r.default_strategy as UserSettingsRecord['defaultStrategy']) || 'graph',
      maxTokens: Number(r.max_tokens ?? 4096),
      sandboxTimeoutSeconds: Number(r.sandbox_timeout_seconds ?? 60),
      sandboxMemoryMb: Number(r.sandbox_memory_mb ?? 512),
      updatedAt: String(r.updated_at),
    })),
    repositories: repositories.map((r): RepositoryRecord => ({
      id: String(r.id),
      ownerId: String(r.owner_id),
      fullName: String(r.full_name),
      description: String(r.description || ''),
      defaultBranch: String(r.default_branch || 'main'),
      sourceType: (r.source_type as RepositoryRecord['sourceType']) || 'github',
      repoUrl: (r.repo_url as string | null) ?? null,
      languages: (r.languages as Record<string, number>) || {},
      lastCommitSha: String(r.last_commit_sha || ''),
      indexingStatus: (r.indexing_status as RepositoryRecord['indexingStatus']) || 'idle',
      lastScannedAt: (r.last_scanned_at as string | null) ?? null,
      stats: (r.stats as RepositoryRecord['stats']) || {
        totalFiles: 0,
        pythonFiles: 0,
        totalChunks: 0,
        totalFunctions: 0,
        totalClasses: 0,
        graphNodes: 0,
        graphEdges: 0,
      },
      skippedBreakdown: r.skipped_breakdown as RepositoryRecord['skippedBreakdown'],
      skippedFiles: r.skipped_files as RepositoryRecord['skippedFiles'],
      parseErrors: r.parse_errors as RepositoryRecord['parseErrors'],
      fetchErrors: r.fetch_errors as RepositoryRecord['fetchErrors'],
      truncated: Boolean(r.truncated),
      parserBackends: r.parser_backends as string[] | undefined,
      fetchMethod: r.fetch_method as RepositoryRecord['fetchMethod'],
      lastIncrementalSummary: r.last_incremental_summary as RepositoryRecord['lastIncrementalSummary'],
      vectorIndex: r.vector_index as RepositoryRecord['vectorIndex'],
      lastError: (r.last_error as string | null) ?? null,
      fileHashes: (r.file_hashes as Record<string, string>) || {},
      filesContent: (r.files_content as Record<string, string>) || {},
      indexedFiles: (r.indexed_files as RepositoryRecord['indexedFiles']) || [],
      chunks: (r.chunks as RepositoryRecord['chunks']) || [],
      graph: (r.graph as RepositoryRecord['graph']) || {nodes: [], edges: []},
      createdAt: String(r.created_at),
      updatedAt: String(r.updated_at),
    })),
    pullRequests: pullRequests.map((r): PullRequestRecord => ({
      id: String(r.id),
      ownerId: String(r.owner_id),
      repositoryId: String(r.repository_id),
      repoFullName: String(r.repo_full_name),
      prNumber: Number(r.pr_number),
      title: String(r.title),
      author: String(r.author || ''),
      sourceBranch: String(r.source_branch || ''),
      targetBranch: String(r.target_branch || 'main'),
      status: (r.status as PullRequestRecord['status']) || 'open',
      reviewStatus: (r.review_status as PullRequestRecord['reviewStatus']) || 'unreviewed',
      changedFiles: Array.isArray(r.changed_files) ? (r.changed_files as string[]) : [],
      additions: Number(r.additions ?? 0),
      deletions: Number(r.deletions ?? 0),
      diffText: String(r.diff_text || ''),
      updatedFilesContent: (r.updated_files_content as Record<string, string>) || {},
      headCommitSha: (r.head_commit_sha as string | null) ?? null,
      baseCommitSha: (r.base_commit_sha as string | null) ?? null,
      eventSource: r.event_source as PullRequestRecord['eventSource'],
      lastDeliveryId: (r.last_delivery_id as string | null) ?? null,
      lastAction: (r.last_action as string | null) ?? null,
      lastPublicationStatus: (r.last_publication_status as PullRequestRecord['lastPublicationStatus']) ?? null,
      publishedCommentCount: Number(r.published_comment_count ?? 0),
      skippedDuplicateComments: Number(r.skipped_duplicate_comments ?? 0),
      ignoredFilesCount: Number(r.ignored_files_count ?? 0),
      lastReviewDurationMs: r.last_review_duration_ms !== null && r.last_review_duration_ms !== undefined ? Number(r.last_review_duration_ms) : undefined,
      patchApprovalRequired: r.patch_approval_required !== false,
      createdAt: String(r.created_at),
      updatedAt: String(r.updated_at),
    })),
    reviewSessions: reviewSessions.map((r): ReviewSessionRecord => ({
      id: String(r.id),
      ownerId: String(r.owner_id),
      repositoryId: String(r.repository_id),
      repoFullName: String(r.repo_full_name),
      pullRequestId: (r.pull_request_id as string | null) ?? null,
      prNumber: r.pr_number !== null && r.pr_number !== undefined ? Number(r.pr_number) : null,
      prTitle: String(r.pr_title),
      strategy: (r.strategy as ReviewSessionRecord['strategy']) || 'graph',
      engineLabel: String(r.engine_label || ''),
      engineVersion: (r.engine_version as ReviewSessionRecord['engineVersion']) || 'v3',
      contextLayers: r.context_layers as string[] | undefined,
      status: (r.status as ReviewSessionRecord['status']) || 'completed',
      rawFindingsCount: Number(r.raw_findings_count ?? 0),
      keptFindingsCount: Number(r.kept_findings_count ?? 0),
      droppedFindingsCount: Number(r.dropped_findings_count ?? 0),
      dropSummary: (r.drop_summary as Record<string, number>) || {},
      droppedFindings: (r.dropped_findings as Array<Record<string, unknown>>) || [],
      diffTokens: Number(r.diff_tokens ?? 0),
      retrievedTokens: Number(r.retrieved_tokens ?? 0),
      totalTokens: Number(r.total_tokens ?? 0),
      maxTokens: Number(r.max_tokens ?? 4096),
      retrievedChunks: (r.retrieved_chunks as ReviewSessionRecord['retrievedChunks']) || [],
      latencyMs: Number(r.latency_ms ?? 0),
      createdAt: String(r.created_at),
    })),
    findings: findings.map((r): FindingRecord => ({
      id: String(r.id),
      ownerId: String(r.owner_id),
      reviewSessionId: String(r.review_session_id),
      repositoryId: String(r.repository_id),
      repoFullName: String(r.repo_full_name),
      pullRequestId: (r.pull_request_id as string | null) ?? null,
      prNumber: r.pr_number !== null && r.pr_number !== undefined ? Number(r.pr_number) : null,
      filePath: String(r.file_path),
      line: Number(r.line),
      title: String(r.title),
      description: String(r.description || ''),
      reason: String(r.reason || ''),
      severity: (r.severity as FindingRecord['severity']) || 'low',
      confidence: Number(r.confidence ?? 0),
      evidence: String(r.evidence || ''),
      defectType: String(r.defect_type || 'general'),
      suggestedFix: String(r.suggested_fix || ''),
      detectionSource: String(r.detection_source || ''),
      category: r.category as FindingRecord['category'],
      statusTier: r.status_tier as FindingRecord['statusTier'],
      crossFileContext: r.cross_file_context as string[] | undefined,
      status: (r.status as FindingRecord['status']) || 'new',
      patchId: (r.patch_id as string | null) ?? null,
      createdAt: String(r.created_at),
      updatedAt: String(r.updated_at),
    })),
    patches: patches.map((r): PatchRecord => ({
      id: String(r.id),
      ownerId: String(r.owner_id),
      findingId: String(r.finding_id),
      repositoryId: String(r.repository_id),
      repoFullName: String(r.repo_full_name),
      filePath: String(r.file_path),
      findingTitle: String(r.finding_title),
      originalCode: String(r.original_code),
      proposedCode: String(r.proposed_code),
      unifiedDiff: String(r.unified_diff || ''),
      appliedRule: String(r.applied_rule || ''),
      explanation: String(r.explanation || ''),
      syntaxValid: Boolean(r.syntax_valid),
      syntaxError: (r.syntax_error as string | null) ?? null,
      status: (r.status as PatchRecord['status']) || 'pending',
      sandboxRuns: (r.sandbox_runs as PatchRecord['sandboxRuns']) || [],
      createdAt: String(r.created_at),
      updatedAt: String(r.updated_at),
    })),
    datasets: datasets.map((r): DatasetRecordItem => ({
      id: String(r.id),
      name: String(r.name),
      purpose: String(r.purpose || ''),
      sourceUrl: String(r.source_url || ''),
      status: (r.status as DatasetRecordItem['status']) || 'not_downloaded',
      recordCount: Number(r.record_count ?? 0),
      cleanedCount: Number(r.cleaned_count ?? 0),
      trainCount: Number(r.train_count ?? 0),
      valCount: Number(r.val_count ?? 0),
      stats: (r.stats as Record<string, number> | null) ?? null,
      rawRecords: (r.raw_records as Array<Record<string, unknown>>) || [],
      cleanedSample: (r.cleaned_sample as Array<Record<string, unknown>>) || [],
      createdAt: String(r.created_at),
      updatedAt: String(r.updated_at),
    })),
    models: models.map((r): ModelVersionRecord => ({
      id: String(r.id),
      baseModel: String(r.base_model),
      adapterName: String(r.adapter_name),
      version: String(r.version),
      quantization: String(r.quantization || ''),
      contextLength: Number(r.context_length ?? 4096),
      inferenceStatus: (r.inference_status as ModelVersionRecord['inferenceStatus']) || 'not_connected',
      isActive: Boolean(r.is_active),
      notes: String(r.notes || ''),
      createdAt: String(r.created_at),
    })),
    trainingJobs: trainingJobs.map((r): TrainingJobRecord => ({
      id: String(r.id),
      ownerId: String(r.owner_id),
      baseModel: String(r.base_model),
      datasetId: (r.dataset_id as string | null) ?? null,
      datasetName: String(r.dataset_name || ''),
      gpuMode: (r.gpu_mode === '16gb' ? '16gb' : '24gb'),
      epochs: Number(r.epochs ?? 1),
      learningRate: Number(r.learning_rate ?? 0.0002),
      loraRank: Number(r.lora_rank ?? 16),
      loraAlpha: Number(r.lora_alpha ?? 32),
      batchSize: Number(r.batch_size ?? 4),
      status: (r.status === 'cancelled' ? 'cancelled' : 'awaiting_gpu_worker'),
      message: String(r.message || ''),
      createdAt: String(r.created_at),
    })),
    evaluationRuns: evaluationRuns.map((r): EvaluationRunRecord => ({
      id: String(r.id),
      ownerId: String(r.owner_id),
      name: String(r.name),
      repositoryId: String(r.repository_id),
      repoFullName: String(r.repo_full_name),
      strategies: (r.strategies as EvaluationRunRecord['strategies']) || [],
      note: String(r.note || ''),
      createdAt: String(r.created_at),
    })),
    developerRatings: developerRatings.map((r): DeveloperRatingRecord => ({
      id: String(r.id),
      ownerId: String(r.owner_id),
      findingId: String(r.finding_id),
      findingTitle: String(r.finding_title || ''),
      correctness: Number(r.correctness ?? 0),
      relevance: Number(r.relevance ?? 0),
      clarity: Number(r.clarity ?? 0),
      actionability: Number(r.actionability ?? 0),
      overallUsefulness: Number(r.overall_usefulness ?? 0),
      notes: String(r.notes || ''),
      createdAt: String(r.created_at),
    })),
    activityLogs: activityLogs.map((r): ActivityLogRecord => ({
      id: String(r.id),
      ownerId: (r.owner_id as string | null) ?? null,
      category: String(r.category),
      action: String(r.action),
      status: (r.status as ActivityLogRecord['status']) || 'ok',
      details: String(r.details || ''),
      createdAt: String(r.created_at),
    })),
    webhookDeliveries: webhookDeliveries.map((r): WebhookDeliveryRecord => ({
      id: String(r.id),
      deliveryId: String(r.delivery_id),
      event: String(r.event),
      action: (r.action as string | null) ?? null,
      repositoryFullName: String(r.repository_full_name),
      prNumber: r.pr_number !== null && r.pr_number !== undefined ? Number(r.pr_number) : null,
      headCommitSha: (r.head_commit_sha as string | null) ?? null,
      eventSource: (r.event_source as WebhookDeliveryRecord['eventSource']) || 'live_webhook',
      signatureVerified: Boolean(r.signature_verified),
      status: (r.status as WebhookDeliveryRecord['status']) || 'processed',
      reviewSessionId: (r.review_session_id as string | null) ?? null,
      filesReviewed: Number(r.files_reviewed ?? 0),
      ignoredFilesCount: Number(r.ignored_files_count ?? 0),
      findingsCount: Number(r.findings_count ?? 0),
      droppedNoiseCount: Number(r.dropped_noise_count ?? 0),
      duplicateCommentsSkipped: Number(r.duplicate_comments_skipped ?? 0),
      publicationStatus: (r.publication_status as WebhookDeliveryRecord['publicationStatus']) ?? null,
      durationMs: Number(r.duration_ms ?? 0),
      detail: String(r.detail || ''),
      receivedAt: String(r.received_at),
    })),
    publishedPrComments: publishedPrComments.map((r): PublishedPrCommentRecord => ({
      id: String(r.id),
      ownerId: (r.owner_id as string | null) ?? null,
      repositoryId: String(r.repository_id),
      repoFullName: String(r.repo_full_name),
      prNumber: Number(r.pr_number),
      pullRequestId: String(r.pull_request_id),
      reviewSessionId: String(r.review_session_id),
      findingId: (r.finding_id as string | null) ?? null,
      fingerprint: String(r.fingerprint),
      filePath: String(r.file_path),
      line: Number(r.line),
      severity: (r.severity as PublishedPrCommentRecord['severity']) || 'low',
      issue: String(r.issue),
      evidence: String(r.evidence || ''),
      body: String(r.body || ''),
      commitSha: (r.commit_sha as string | null) ?? null,
      publicationStatus: (r.publication_status as PublishedPrCommentRecord['publicationStatus']) || 'dry_run_no_token',
      githubReviewId: r.github_review_id !== null && r.github_review_id !== undefined ? Number(r.github_review_id) : null,
      createdAt: String(r.created_at),
    })),
  };
}

export async function syncStoreToSupabase(store: DataStore): Promise<void> {
  const cfg = readConfig();
  if (!isValidSupabaseUrl(cfg.url) || !cfg.serviceKey) return;
  if (lastSchemaStatus === 'missing') return;

  await restUpsertBatch(
    cfg,
    'users',
    store.users.map((u) => ({
      id: u.id,
      email: u.email,
      full_name: u.fullName,
      password_hash: u.passwordHash,
      role: u.role,
      github_username: u.githubUsername,
      github_connected: u.githubConnected,
      created_at: u.createdAt,
      updated_at: u.updatedAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'user_settings',
    store.settings.map((s) => ({
      user_id: s.userId,
      min_confidence: s.minConfidence,
      min_severity: s.minSeverity,
      ignored_folders: s.ignoredFolders,
      auto_review_enabled: s.autoReviewEnabled,
      default_strategy: s.defaultStrategy,
      max_tokens: s.maxTokens,
      sandbox_timeout_seconds: s.sandboxTimeoutSeconds,
      sandbox_memory_mb: s.sandboxMemoryMb,
      updated_at: s.updatedAt,
    })),
    'user_id'
  );
  await restUpsertBatch(
    cfg,
    'datasets',
    store.datasets.map((d) => ({
      id: d.id,
      name: d.name,
      purpose: d.purpose,
      source_url: d.sourceUrl,
      status: d.status,
      record_count: d.recordCount,
      cleaned_count: d.cleanedCount,
      train_count: d.trainCount,
      val_count: d.valCount,
      stats: d.stats,
      raw_records: d.rawRecords,
      cleaned_sample: d.cleanedSample,
      created_at: d.createdAt,
      updated_at: d.updatedAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'model_versions',
    store.models.map((m) => ({
      id: m.id,
      base_model: m.baseModel,
      adapter_name: m.adapterName,
      version: m.version,
      quantization: m.quantization,
      context_length: m.contextLength,
      inference_status: m.inferenceStatus,
      is_active: m.isActive,
      notes: m.notes,
      created_at: m.createdAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'repositories',
    store.repositories.map((r) => ({
      id: r.id,
      owner_id: r.ownerId,
      full_name: r.fullName,
      description: r.description,
      default_branch: r.defaultBranch,
      source_type: r.sourceType,
      repo_url: r.repoUrl,
      languages: r.languages,
      last_commit_sha: r.lastCommitSha,
      indexing_status: r.indexingStatus,
      last_scanned_at: r.lastScannedAt,
      stats: r.stats,
      skipped_breakdown: r.skippedBreakdown ?? null,
      skipped_files: r.skippedFiles ?? null,
      parse_errors: r.parseErrors ?? null,
      fetch_errors: r.fetchErrors ?? null,
      truncated: Boolean(r.truncated),
      parser_backends: r.parserBackends ?? null,
      fetch_method: r.fetchMethod ?? null,
      last_incremental_summary: r.lastIncrementalSummary ?? null,
      vector_index: r.vectorIndex ?? null,
      last_error: r.lastError ?? null,
      file_hashes: r.fileHashes,
      files_content: r.filesContent,
      indexed_files: r.indexedFiles,
      chunks: r.chunks,
      graph: r.graph,
      created_at: r.createdAt,
      updated_at: r.updatedAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'pull_requests',
    store.pullRequests.map((p) => ({
      id: p.id,
      owner_id: p.ownerId,
      repository_id: p.repositoryId,
      repo_full_name: p.repoFullName,
      pr_number: p.prNumber,
      title: p.title,
      author: p.author,
      source_branch: p.sourceBranch,
      target_branch: p.targetBranch,
      status: p.status,
      review_status: p.reviewStatus,
      changed_files: p.changedFiles,
      additions: p.additions,
      deletions: p.deletions,
      diff_text: p.diffText,
      updated_files_content: p.updatedFilesContent,
      head_commit_sha: p.headCommitSha ?? null,
      base_commit_sha: p.baseCommitSha ?? null,
      event_source: p.eventSource ?? null,
      last_delivery_id: p.lastDeliveryId ?? null,
      last_action: p.lastAction ?? null,
      last_publication_status: p.lastPublicationStatus ?? null,
      published_comment_count: p.publishedCommentCount ?? 0,
      skipped_duplicate_comments: p.skippedDuplicateComments ?? 0,
      ignored_files_count: p.ignoredFilesCount ?? 0,
      last_review_duration_ms: p.lastReviewDurationMs ?? null,
      patch_approval_required: p.patchApprovalRequired !== false,
      created_at: p.createdAt,
      updated_at: p.updatedAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'review_sessions',
    store.reviewSessions.map((r) => ({
      id: r.id,
      owner_id: r.ownerId,
      repository_id: r.repositoryId,
      repo_full_name: r.repoFullName,
      pull_request_id: r.pullRequestId,
      pr_number: r.prNumber,
      pr_title: r.prTitle,
      strategy: r.strategy,
      engine_label: r.engineLabel,
      engine_version: r.engineVersion ?? 'v3',
      context_layers: r.contextLayers ?? null,
      status: r.status,
      raw_findings_count: r.rawFindingsCount,
      kept_findings_count: r.keptFindingsCount,
      dropped_findings_count: r.droppedFindingsCount,
      drop_summary: r.dropSummary,
      dropped_findings: r.droppedFindings,
      diff_tokens: r.diffTokens,
      retrieved_tokens: r.retrievedTokens,
      total_tokens: r.totalTokens,
      max_tokens: r.maxTokens,
      retrieved_chunks: r.retrievedChunks,
      latency_ms: r.latencyMs,
      created_at: r.createdAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'findings',
    store.findings.map((f) => ({
      id: f.id,
      owner_id: f.ownerId,
      review_session_id: f.reviewSessionId,
      repository_id: f.repositoryId,
      repo_full_name: f.repoFullName,
      pull_request_id: f.pullRequestId,
      pr_number: f.prNumber,
      file_path: f.filePath,
      line: f.line,
      title: f.title,
      description: f.description,
      reason: f.reason,
      severity: f.severity,
      confidence: f.confidence,
      evidence: f.evidence,
      defect_type: f.defectType,
      suggested_fix: f.suggestedFix,
      detection_source: f.detectionSource,
      category: f.category ?? null,
      status_tier: f.statusTier ?? null,
      cross_file_context: f.crossFileContext ?? null,
      status: f.status,
      patch_id: f.patchId,
      created_at: f.createdAt,
      updated_at: f.updatedAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'patches',
    store.patches.map((p) => ({
      id: p.id,
      owner_id: p.ownerId,
      finding_id: p.findingId,
      repository_id: p.repositoryId,
      repo_full_name: p.repoFullName,
      file_path: p.filePath,
      finding_title: p.findingTitle,
      original_code: p.originalCode,
      proposed_code: p.proposedCode,
      unified_diff: p.unifiedDiff,
      applied_rule: p.appliedRule,
      explanation: p.explanation,
      syntax_valid: p.syntaxValid,
      syntax_error: p.syntaxError,
      status: p.status,
      sandbox_runs: p.sandboxRuns,
      created_at: p.createdAt,
      updated_at: p.updatedAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'training_jobs',
    store.trainingJobs.map((j) => ({
      id: j.id,
      owner_id: j.ownerId,
      base_model: j.baseModel,
      dataset_id: j.datasetId,
      dataset_name: j.datasetName,
      gpu_mode: j.gpuMode,
      epochs: j.epochs,
      learning_rate: j.learningRate,
      lora_rank: j.loraRank,
      lora_alpha: j.loraAlpha,
      batch_size: j.batchSize,
      status: j.status,
      message: j.message,
      created_at: j.createdAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'evaluation_runs',
    store.evaluationRuns.map((e) => ({
      id: e.id,
      owner_id: e.ownerId,
      name: e.name,
      repository_id: e.repositoryId,
      repo_full_name: e.repoFullName,
      strategies: e.strategies,
      note: e.note,
      created_at: e.createdAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'developer_ratings',
    store.developerRatings.map((r) => ({
      id: r.id,
      owner_id: r.ownerId,
      finding_id: r.findingId,
      finding_title: r.findingTitle,
      correctness: r.correctness,
      relevance: r.relevance,
      clarity: r.clarity,
      actionability: r.actionability,
      overall_usefulness: r.overallUsefulness,
      notes: r.notes,
      created_at: r.createdAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'activity_logs',
    store.activityLogs.map((l) => ({
      id: l.id,
      owner_id: l.ownerId,
      category: l.category,
      action: l.action,
      status: l.status,
      details: l.details,
      created_at: l.createdAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'webhook_deliveries',
    (store.webhookDeliveries || []).map((d) => ({
      id: d.id,
      delivery_id: d.deliveryId,
      event: d.event,
      action: d.action,
      repository_full_name: d.repositoryFullName,
      pr_number: d.prNumber,
      head_commit_sha: d.headCommitSha,
      event_source: d.eventSource,
      signature_verified: d.signatureVerified,
      status: d.status,
      review_session_id: d.reviewSessionId,
      files_reviewed: d.filesReviewed,
      ignored_files_count: d.ignoredFilesCount,
      findings_count: d.findingsCount,
      dropped_noise_count: d.droppedNoiseCount,
      duplicate_comments_skipped: d.duplicateCommentsSkipped,
      publication_status: d.publicationStatus,
      duration_ms: d.durationMs,
      detail: d.detail,
      received_at: d.receivedAt,
    })),
    'id'
  );
  await restUpsertBatch(
    cfg,
    'published_pr_comments',
    (store.publishedPrComments || []).map((c) => ({
      id: c.id,
      owner_id: c.ownerId,
      repository_id: c.repositoryId,
      repo_full_name: c.repoFullName,
      pr_number: c.prNumber,
      pull_request_id: c.pullRequestId,
      review_session_id: c.reviewSessionId,
      finding_id: c.findingId,
      fingerprint: c.fingerprint,
      file_path: c.filePath,
      line: c.line,
      severity: c.severity,
      issue: c.issue,
      evidence: c.evidence,
      body: c.body,
      commit_sha: c.commitSha,
      publication_status: c.publicationStatus,
      github_review_id: c.githubReviewId,
      created_at: c.createdAt,
    })),
    'id'
  );
  lastSchemaStatus = 'ready';
}

export function scheduleSupabaseSync(store: DataStore): void {
  const cfg = readConfig();
  if (!isValidSupabaseUrl(cfg.url) || !cfg.serviceKey) return;
  pendingStore = store;
  if (syncTimer) return;
  syncTimer = setTimeout(() => {
    syncTimer = null;
    if (syncInFlight || !pendingStore) return;
    const snapshot = pendingStore;
    pendingStore = null;
    syncInFlight = syncStoreToSupabase(snapshot)
      .catch((err) => {
        console.warn(
          JSON.stringify({
            level: 'warn',
            event: 'supabase_sync_failed',
            message: err instanceof Error ? err.message : 'Unknown Supabase sync error',
            ts: new Date().toISOString(),
          })
        );
      })
      .finally(() => {
        syncInFlight = null;
        if (pendingStore) scheduleSupabaseSync(pendingStore);
      });
  }, 400);
}

// ---------------- Supabase Storage Helpers ----------------
export async function uploadArtifactToSupabase(
  objectPath: string,
  body: Buffer | Uint8Array | string,
  contentType = 'application/octet-stream'
): Promise<{bucket: string; path: string}> {
  const cfg = readConfig();
  if (!isValidSupabaseUrl(cfg.url) || !cfg.serviceKey) {
    throw new Error('SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for Storage uploads.');
  }
  const encodedPath = sanitizeObjectPath(objectPath);
  const encodedBucket = encodeURIComponent(cfg.storageBucket);
  const res = await supabaseFetch(`${cfg.url}/storage/v1/object/${encodedBucket}/${encodedPath}`, {
    method: 'POST',
    headers: buildSupabaseHeaders(cfg.serviceKey, {
      'Content-Type': contentType,
      'x-upsert': 'true',
    }),
    body: body as BodyInit,
  });
  if (!res.ok) {
    throw new Error(`Supabase Storage upload failed (HTTP ${res.status}).`);
  }
  return {bucket: cfg.storageBucket, path: objectPath.replace(/^\/+/, '')};
}

export async function downloadArtifactFromSupabase(objectPath: string): Promise<Buffer> {
  const cfg = readConfig();
  if (!isValidSupabaseUrl(cfg.url) || !cfg.serviceKey) {
    throw new Error('SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY are required for Storage downloads.');
  }
  const encodedPath = sanitizeObjectPath(objectPath);
  const encodedBucket = encodeURIComponent(cfg.storageBucket);
  const res = await supabaseFetch(`${cfg.url}/storage/v1/object/${encodedBucket}/${encodedPath}`, {
    method: 'GET',
    headers: buildSupabaseHeaders(cfg.serviceKey),
  });
  if (!res.ok) {
    throw new Error(`Supabase Storage download failed (HTTP ${res.status}).`);
  }
  return Buffer.from(await res.arrayBuffer());
}
