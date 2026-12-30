import crypto from 'crypto';
import {
  computeReviewCommentFingerprint,
  fetchGitHubFilesAtCommit,
  fetchGitHubPullRequestComments,
  fetchGitHubPullRequestDiff,
  filterDiffByIgnoredDirs,
  normalizeRepoRelativePath,
  postGitHubPullRequestReview,
  type PublicationStatus,
  type PublishPrCommentInput,
  type PublishPrReviewResult,
} from './github.ts';
import {runNoiseReductionV3, runTask3Context} from './pythonBridge.ts';
import {FAISS_INDEX_DIR, parseDiffStats} from './repoService.ts';
import {
  type CodeChunkRecord,
  type DataStore,
  type FindingRecord,
  getOrCreateSettings,
  logActivity,
  makeId,
  nowIso,
  type PublishedPrCommentRecord,
  type PullRequestRecord,
  type RetrievedChunkInfo,
  type ReviewSessionRecord,
  type Severity,
  type WebhookDeliveryRecord,
} from './store.ts';
import {isTreeSitterSupportedFile, parseWithTreeSitter} from './treeSitterParser.ts';

export const HANDLED_PR_ACTIONS = new Set(['opened', 'reopened', 'synchronize']);

const TASK6_CALIBRATED_THRESHOLDS = {
  low_confidence_threshold: 0.65,
  medium_confidence_threshold: 0.58,
  high_confidence_threshold: 0.5,
  critical_confidence_threshold: 0.5,
  high_severity_verified_floor: 0.45,
  issue_similarity_threshold: 0.65,
  preserve_verified_high_severity: true,
  enable_semantic_guards: true,
  require_evidence: true,
  evidence_line_window: 2,
  max_comments_per_pr: 15,
};

interface Task3Finding {
  file: string;
  line: number;
  issue: string;
  description?: string;
  reason?: string;
  severity: Severity;
  confidence: number;
  evidence: string;
  defect_type?: string;
  defect_family?: string;
  suggested_fix?: string;
  source?: string;
  category?: 'security' | 'correctness' | 'performance' | 'reliability';
  status_tier?: 'confirmed' | 'potential';
  cross_file_context?: string[];
  drop_reason?: string;
}

interface Task3ReviewResponse {
  strategy: string;
  context: {
    diff_tokens: number;
    retrieved_tokens: number;
    total_tokens: number;
    max_tokens: number;
    context_layers: string[];
    chunks: RetrievedChunkInfo[];
  };
  raw_count: number;
  kept_findings: Task3Finding[];
  dropped_findings: Array<Record<string, unknown>>;
  total_latency_ms: number;
}

interface NoiseReductionResponse {
  kept_findings: Task3Finding[];
  dropped_findings: Array<Record<string, unknown>>;
  summary: {
    input_count: number;
    kept_count: number;
    dropped_count: number;
    drop_rate: number;
    drop_summary: Record<string, number>;
    stage_summary: Record<string, number>;
    high_severity_preserved_overrides: number;
  };
}

export interface HandleWebhookOptions {
  store: DataStore;
  saveStoreFn: (store: DataStore) => void;
  event: string;
  deliveryId: string;
  payload: Record<string, unknown>;
  isReplay?: boolean;
  githubToken?: string;
  indexDir?: string;
  fetchImpl?: typeof fetch;
  sleepImpl?: (ms: number) => Promise<void>;
  maxRetries?: number;
  baseDelayMs?: number;
}

export interface HandleWebhookResult {
  httpStatus: number;
  status: WebhookDeliveryRecord['status'];
  deliveryId: string;
  event: string;
  action: string | null;
  repository: string;
  prNumber: number | null;
  eventSource: 'live_webhook' | 'signed_webhook_replay';
  duplicateDelivery: boolean;
  reviewSessionId: string | null;
  filesReviewed: string[];
  ignoredFiles: Array<{filePath: string; reason: string; detail?: string}>;
  incrementalIndexing: {
    reparsedFiles: string[];
    reusedFiles: string[];
    unsupportedFiles: string[];
    parseErrors: Array<{filePath: string; error: string}>;
  };
  findings: FindingRecord[];
  rawFindingsCount: number;
  droppedNoiseCount: number;
  duplicateCommentsSkipped: number;
  publication: PublishPrReviewResult | null;
  durationMs: number;
  patchApprovalRequired: boolean;
  message: string;
}

function sha256Text(text: string): string {
  return crypto.createHash('sha256').update(text, 'utf-8').digest('hex');
}

function ensureArrays(store: DataStore): {
  deliveries: WebhookDeliveryRecord[];
  comments: PublishedPrCommentRecord[];
} {
  if (!store.webhookDeliveries) store.webhookDeliveries = [];
  if (!store.publishedPrComments) store.publishedPrComments = [];
  return {deliveries: store.webhookDeliveries, comments: store.publishedPrComments};
}

function recordDelivery(store: DataStore, rec: WebhookDeliveryRecord): void {
  const {deliveries} = ensureArrays(store);
  deliveries.unshift(rec);
  if (deliveries.length > 200) {
    deliveries.length = 200;
  }
}

function formatInlineComment(f: Task3Finding): string {
  const sev = (f.severity || 'medium').toUpperCase();
  const tier = f.status_tier ? ` · ${f.status_tier}` : '';
  const lines = [
    `**[${sev}${tier}] ${f.issue}**`,
    '',
    f.reason || f.description || 'Potential defect detected during repository-aware review.',
  ];
  if (f.evidence) {
    lines.push('', 'Evidence:', '```', f.evidence.trim(), '```');
  }
  if (f.suggested_fix) {
    lines.push('', `Suggested fix: ${f.suggested_fix}`);
  }
  lines.push('', '_CodeSarthi V3 automated review. Any proposed patches require manual approval before application._');
  return lines.join('\n');
}

function formatReviewSummary(opts: {
  prNumber: number;
  action: string;
  eventSource: 'live_webhook' | 'signed_webhook_replay';
  filesReviewed: number;
  ignoredFiles: number;
  keptCount: number;
  droppedNoiseCount: number;
  duplicateCommentsSkipped: number;
  durationMs: number;
}): string {
  const srcNote = opts.eventSource === 'signed_webhook_replay' ? ' (signed webhook replay)' : '';
  return [
    `### CodeSarthi V3 Pull Request Review — PR #${opts.prNumber}${srcNote}`,
    `- Trigger: \`pull_request.${opts.action}\``,
    `- Files reviewed: ${opts.filesReviewed} (${opts.ignoredFiles} ignored by policy)`,
    `- Actionable findings: ${opts.keptCount} (${opts.droppedNoiseCount} filtered as noise, ${opts.duplicateCommentsSkipped} duplicate comments skipped)`,
    `- Execution time: ${opts.durationMs} ms`,
    '- Patch safety: Unverified patches are never auto-published or auto-applied. Manual approval is required.',
  ].join('\n');
}

export async function handleGitHubPullRequestWebhook(
  opts: HandleWebhookOptions
): Promise<HandleWebhookResult> {
  const t0 = Date.now();
  const {
    store,
    saveStoreFn,
    event,
    deliveryId,
    payload,
    isReplay = false,
    githubToken,
    indexDir = FAISS_INDEX_DIR,
    fetchImpl,
    sleepImpl,
    maxRetries,
    baseDelayMs,
  } = opts;

  const eventSource: 'live_webhook' | 'signed_webhook_replay' =
    isReplay || payload._replay === true ? 'signed_webhook_replay' : 'live_webhook';

  const repoObj = (payload.repository || {}) as Record<string, unknown>;
  const prObj = (payload.pull_request || {}) as Record<string, unknown>;
  const repoFullName = String(repoObj.full_name || 'unknown/repo').trim();
  const action = typeof payload.action === 'string' && payload.action.trim() ? payload.action.trim() : null;
  const prNumber = typeof prObj.number === 'number' && Number.isFinite(prObj.number) ? prObj.number : null;
  const headObj = (prObj.head || {}) as Record<string, unknown>;
  const baseObj = (prObj.base || {}) as Record<string, unknown>;
  const headCommitSha = typeof headObj.sha === 'string' ? headObj.sha.trim() : null;
  const baseCommitSha = typeof baseObj.sha === 'string' ? baseObj.sha.trim() : null;
  const effectiveDeliveryId = deliveryId.trim() || `delivery_${crypto.randomBytes(6).toString('hex')}`;

  const {deliveries, comments: storedComments} = ensureArrays(store);

  const emptyIncremental = {
    reparsedFiles: [] as string[],
    reusedFiles: [] as string[],
    unsupportedFiles: [] as string[],
    parseErrors: [] as Array<{filePath: string; error: string}>,
  };

  // 1. Deduplicate repeated webhook delivery IDs
  const alreadyDelivered = deliveries.some((d) => d.deliveryId === effectiveDeliveryId);
  if (alreadyDelivered) {
    const durationMs = Date.now() - t0;
    logActivity(
      store,
      null,
      'webhook',
      `Skipped duplicate GitHub delivery ${effectiveDeliveryId}`,
      'ok',
      `repo=${repoFullName} pr=${prNumber ?? 'n/a'} action=${action ?? 'n/a'}`
    );
    saveStoreFn(store);
    return {
      httpStatus: 200,
      status: 'duplicate_delivery',
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repository: repoFullName,
      prNumber,
      eventSource,
      duplicateDelivery: true,
      reviewSessionId: null,
      filesReviewed: [],
      ignoredFiles: [],
      incrementalIndexing: emptyIncremental,
      findings: [],
      rawFindingsCount: 0,
      droppedNoiseCount: 0,
      duplicateCommentsSkipped: 0,
      publication: null,
      durationMs,
      patchApprovalRequired: true,
      message: `Duplicate delivery ${effectiveDeliveryId} ignored to prevent redundant reviews and comments.`,
    };
  }

  // 2. Ignore non-pull_request events cleanly
  if (event !== 'pull_request' || !prNumber) {
    const durationMs = Date.now() - t0;
    const status: WebhookDeliveryRecord['status'] = event === 'pull_request' ? 'failed' : 'ignored_event';
    const message =
      event === 'pull_request'
        ? 'Missing pull_request.number in webhook payload.'
        : `Event '${event || 'unknown'}' accepted and logged without PR review.`;
    recordDelivery(store, {
      id: makeId('dlv'),
      deliveryId: effectiveDeliveryId,
      event: event || 'unknown',
      action,
      repositoryFullName: repoFullName,
      prNumber,
      headCommitSha,
      eventSource,
      signatureVerified: true,
      status,
      reviewSessionId: null,
      filesReviewed: 0,
      ignoredFilesCount: 0,
      findingsCount: 0,
      droppedNoiseCount: 0,
      duplicateCommentsSkipped: 0,
      publicationStatus: null,
      durationMs,
      detail: message,
      receivedAt: nowIso(),
    });
    logActivity(store, null, 'webhook', `Verified GitHub ${event || 'unknown'} event`, 'ok', message);
    saveStoreFn(store);
    return {
      httpStatus: status === 'failed' ? 400 : 200,
      status,
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repository: repoFullName,
      prNumber,
      eventSource,
      duplicateDelivery: false,
      reviewSessionId: null,
      filesReviewed: [],
      ignoredFiles: [],
      incrementalIndexing: emptyIncremental,
      findings: [],
      rawFindingsCount: 0,
      droppedNoiseCount: 0,
      duplicateCommentsSkipped: 0,
      publication: null,
      durationMs,
      patchApprovalRequired: true,
      message,
    };
  }

  // 3. Only review opened, reopened, and synchronize actions
  if (!action || !HANDLED_PR_ACTIONS.has(action)) {
    const durationMs = Date.now() - t0;
    const message = `pull_request action '${action || 'none'}' does not trigger automated review (handled: opened, reopened, synchronize).`;
    recordDelivery(store, {
      id: makeId('dlv'),
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repositoryFullName: repoFullName,
      prNumber,
      headCommitSha,
      eventSource,
      signatureVerified: true,
      status: 'ignored_action',
      reviewSessionId: null,
      filesReviewed: 0,
      ignoredFilesCount: 0,
      findingsCount: 0,
      droppedNoiseCount: 0,
      duplicateCommentsSkipped: 0,
      publicationStatus: null,
      durationMs,
      detail: message,
      receivedAt: nowIso(),
    });
    saveStoreFn(store);
    return {
      httpStatus: 200,
      status: 'ignored_action',
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repository: repoFullName,
      prNumber,
      eventSource,
      duplicateDelivery: false,
      reviewSessionId: null,
      filesReviewed: [],
      ignoredFiles: [],
      incrementalIndexing: emptyIncremental,
      findings: [],
      rawFindingsCount: 0,
      droppedNoiseCount: 0,
      duplicateCommentsSkipped: 0,
      publication: null,
      durationMs,
      patchApprovalRequired: true,
      message,
    };
  }

  // 4. Match connected repository in store
  const repo = store.repositories.find((r) => r.fullName.toLowerCase() === repoFullName.toLowerCase());
  if (!repo) {
    const durationMs = Date.now() - t0;
    const message = `Repository '${repoFullName}' is not connected in CodeSarthi. Connect it first to enable PR reviews.`;
    recordDelivery(store, {
      id: makeId('dlv'),
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repositoryFullName: repoFullName,
      prNumber,
      headCommitSha,
      eventSource,
      signatureVerified: true,
      status: 'repo_not_connected',
      reviewSessionId: null,
      filesReviewed: 0,
      ignoredFilesCount: 0,
      findingsCount: 0,
      droppedNoiseCount: 0,
      duplicateCommentsSkipped: 0,
      publicationStatus: null,
      durationMs,
      detail: message,
      receivedAt: nowIso(),
    });
    logActivity(store, null, 'webhook', `Webhook for unconnected repo ${repoFullName}`, 'warning', `pr=#${prNumber} action=${action}`);
    saveStoreFn(store);
    return {
      httpStatus: 202,
      status: 'repo_not_connected',
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repository: repoFullName,
      prNumber,
      eventSource,
      duplicateDelivery: false,
      reviewSessionId: null,
      filesReviewed: [],
      ignoredFiles: [],
      incrementalIndexing: emptyIncremental,
      findings: [],
      rawFindingsCount: 0,
      droppedNoiseCount: 0,
      duplicateCommentsSkipped: 0,
      publication: null,
      durationMs,
      patchApprovalRequired: true,
      message,
    };
  }

  const settings = getOrCreateSettings(store, repo.ownerId);

  try {
    // 5. Retrieve PR diff and changed files (live GitHub API or explicitly labeled signed replay payload)
    let rawDiff = '';
    const replayFilesInput: Record<string, string> = {};
    if (eventSource === 'signed_webhook_replay' && typeof payload._replay_diff === 'string') {
      rawDiff = payload._replay_diff;
      if (payload._replay_files && typeof payload._replay_files === 'object') {
        for (const [k, v] of Object.entries(payload._replay_files as Record<string, unknown>)) {
          const safe = normalizeRepoRelativePath(k);
          if (safe && typeof v === 'string') replayFilesInput[safe] = v;
        }
      }
    } else {
      rawDiff = await fetchGitHubPullRequestDiff(repoFullName, prNumber, githubToken);
    }

    // 6. Filter out ignored directories, lockfiles, minified bundles, and sensitive credential files
    const filtered = filterDiffByIgnoredDirs(rawDiff, settings.ignoredFolders);
    const diffStats = parseDiffStats(filtered.filteredDiff || rawDiff);

    // Fetch updated file contents at head commit when running live with commit SHA and files not supplied
    const updatedFilesContent: Record<string, string> = {...replayFilesInput};
    if (
      eventSource === 'live_webhook' &&
      headCommitSha &&
      filtered.keptFiles.length > 0 &&
      Object.keys(updatedFilesContent).length === 0
    ) {
      const missingPaths = filtered.keptFiles.filter((fp) => isTreeSitterSupportedFile(fp));
      if (missingPaths.length > 0) {
        try {
          const fetched = await fetchGitHubFilesAtCommit(repoFullName, headCommitSha, missingPaths, githubToken);
          Object.assign(updatedFilesContent, fetched.files);
        } catch {
          // Proceed with cached repository content + diff if individual commit blobs fail
        }
      }
    }

    // Remove ignored files from updatedFilesContent so they are never indexed or reviewed
    for (const ign of filtered.ignoredFiles) {
      delete updatedFilesContent[ign.filePath];
    }

    // 7. Incremental Tree-sitter indexing — re-parse ONLY changed PR files whose SHA-256 changed
    const reparsedFiles: string[] = [];
    const reusedFiles: string[] = [];
    const unsupportedFiles: string[] = [];
    const parseErrors: Array<{filePath: string; error: string}> = [];
    const commitTag = headCommitSha || repo.lastCommitSha || 'pr-head';
    const nextChunksByFile = new Map<string, CodeChunkRecord[]>();
    for (const existingChunk of repo.chunks) {
      const list = nextChunksByFile.get(existingChunk.file_path) || [];
      list.push(existingChunk);
      nextChunksByFile.set(existingChunk.file_path, list);
    }

    const mergedFiles: Record<string, string> = {...repo.filesContent};
    for (const fp of filtered.keptFiles) {
      const newSource = updatedFilesContent[fp];
      if (newSource === undefined) {
        if (repo.filesContent[fp] !== undefined) reusedFiles.push(fp);
        continue;
      }
      mergedFiles[fp] = newSource;
      const newHash = sha256Text(newSource);
      if (repo.fileHashes[fp] === newHash && nextChunksByFile.has(fp)) {
        reusedFiles.push(fp);
        continue;
      }
      if (!isTreeSitterSupportedFile(fp)) {
        unsupportedFiles.push(fp);
        continue;
      }
      const parsed = await parseWithTreeSitter(fp, newSource, commitTag);
      reparsedFiles.push(fp);
      if (parsed.parse_error) {
        parseErrors.push({filePath: fp, error: parsed.parse_error});
      }
      const converted: CodeChunkRecord[] = parsed.chunks.map((ch) => ({
        chunk_id: ch.chunk_id,
        file_path: ch.file_path,
        language: ch.language,
        symbol_name: ch.symbol_name,
        symbol_type: ch.symbol_type,
        start_line: ch.start_line,
        end_line: ch.end_line,
        commit_sha: ch.commit_sha,
        signature: ch.signature,
        docstring: ch.docstring,
        imports: ch.imports,
        calls: ch.calls,
        params: ch.params,
        code: ch.code,
        parser_backend: ch.parser_backend,
        exported: ch.exported,
      }));
      nextChunksByFile.set(fp, converted);
    }

    const activeChunks: CodeChunkRecord[] = [];
    for (const list of nextChunksByFile.values()) {
      activeChunks.push(...list);
    }

    // 8. Run full CodeSarthi V3 pipeline: Task 3 context retrieval + V3 review engine + Task 6 noise reduction
    let rawFindingsCount = 0;
    let contextMeta: Task3ReviewResponse['context'] = {
      diff_tokens: 0,
      retrieved_tokens: 0,
      total_tokens: 0,
      max_tokens: settings.maxTokens || 4096,
      context_layers: [],
      chunks: [],
    };
    let finalFindings: Task3Finding[] = [];
    let droppedFindings: Array<Record<string, unknown>> = [];
    let dropSummary: Record<string, number> = {};

    if (filtered.filteredDiff.trim() && filtered.keptFiles.length > 0) {
      const task3Res = await runTask3Context<Task3ReviewResponse>('review', {
        repository_id: repo.id,
        index_dir: indexDir,
        files: mergedFiles,
        diff: filtered.filteredDiff,
        chunks: activeChunks,
        graph: repo.graph,
        strategy: 'combined',
        max_tokens: settings.maxTokens || 4096,
        min_confidence: 0.4,
        min_severity: settings.minSeverity || 'low',
      });

      rawFindingsCount = task3Res.raw_count;
      contextMeta = task3Res.context;

      const noiseRes = await runNoiseReductionV3<NoiseReductionResponse>({
        findings: task3Res.kept_findings,
        files: mergedFiles,
        diff: filtered.filteredDiff,
        config: {
          ...TASK6_CALIBRATED_THRESHOLDS,
          min_severity: settings.minSeverity || 'low',
        },
      });

      finalFindings = noiseRes.kept_findings;
      droppedFindings = [...task3Res.dropped_findings, ...noiseRes.dropped_findings];
      dropSummary = noiseRes.summary.drop_summary;
    }

    const ts = nowIso();
    const durationMs = Date.now() - t0;

    // 9. Upsert PullRequestRecord in store (patches ALWAYS require manual approval)
    let pr = store.pullRequests.find((p) => p.repositoryId === repo.id && p.prNumber === prNumber);
    const prAuthor = String((prObj.user as Record<string, unknown> | undefined)?.login || 'github-user');
    const prTitle = String(prObj.title || `Pull Request #${prNumber}`);
    const sourceBranch = String(headObj.ref || 'pr-branch');
    const targetBranch = String(baseObj.ref || repo.defaultBranch);

    if (!pr) {
      pr = {
        id: makeId('pr'),
        ownerId: repo.ownerId,
        repositoryId: repo.id,
        repoFullName: repo.fullName,
        prNumber,
        title: prTitle,
        author: prAuthor,
        sourceBranch,
        targetBranch,
        status: 'open',
        reviewStatus: 'reviewed',
        changedFiles: filtered.keptFiles,
        additions: diffStats.additions,
        deletions: diffStats.deletions,
        diffText: filtered.filteredDiff,
        updatedFilesContent,
        headCommitSha,
        baseCommitSha,
        eventSource,
        lastDeliveryId: effectiveDeliveryId,
        lastAction: action,
        patchApprovalRequired: true,
        createdAt: ts,
        updatedAt: ts,
      };
      store.pullRequests.unshift(pr);
    } else {
      pr.title = prTitle;
      pr.author = prAuthor;
      pr.sourceBranch = sourceBranch;
      pr.targetBranch = targetBranch;
      pr.status = 'open';
      pr.reviewStatus = 'reviewed';
      pr.changedFiles = filtered.keptFiles;
      pr.additions = diffStats.additions;
      pr.deletions = diffStats.deletions;
      pr.diffText = filtered.filteredDiff;
      pr.updatedFilesContent = updatedFilesContent;
      pr.headCommitSha = headCommitSha;
      pr.baseCommitSha = baseCommitSha;
      pr.eventSource = eventSource;
      pr.lastDeliveryId = effectiveDeliveryId;
      pr.lastAction = action;
      pr.patchApprovalRequired = true;
      pr.updatedAt = ts;
    }

    // 10. Create ReviewSessionRecord and FindingRecords
    const reviewId = makeId('rev');
    const reviewSession: ReviewSessionRecord = {
      id: reviewId,
      ownerId: repo.ownerId,
      repositoryId: repo.id,
      repoFullName: repo.fullName,
      pullRequestId: pr.id,
      prNumber,
      prTitle: pr.title,
      strategy: 'combined',
      engineLabel:
        eventSource === 'signed_webhook_replay'
          ? 'codesarthi-v3+task3+task6 (signed_webhook_replay)'
          : 'codesarthi-v3+task3+task6 (live_webhook)',
      engineVersion: 'v3',
      contextLayers: contextMeta.context_layers,
      status: 'completed',
      rawFindingsCount,
      keptFindingsCount: finalFindings.length,
      droppedFindingsCount: droppedFindings.length,
      dropSummary,
      droppedFindings,
      diffTokens: contextMeta.diff_tokens,
      retrievedTokens: contextMeta.retrieved_tokens,
      totalTokens: contextMeta.total_tokens,
      maxTokens: contextMeta.max_tokens,
      retrievedChunks: contextMeta.chunks,
      latencyMs: durationMs,
      createdAt: ts,
    };
    store.reviewSessions.unshift(reviewSession);

    const createdFindings: FindingRecord[] = finalFindings.map((f) => ({
      id: makeId('fnd'),
      ownerId: repo.ownerId,
      reviewSessionId: reviewId,
      repositoryId: repo.id,
      repoFullName: repo.fullName,
      pullRequestId: pr!.id,
      prNumber,
      filePath: f.file,
      line: f.line,
      title: f.issue,
      description: f.description || '',
      reason: f.reason || '',
      severity: f.severity,
      confidence: f.confidence,
      evidence: f.evidence,
      category: f.category,
      statusTier: f.status_tier,
      crossFileContext: f.cross_file_context,
      defectType: f.defect_type || f.defect_family || 'defect',
      suggestedFix: f.suggested_fix || '',
      detectionSource: f.source || 'codesarthi-v3',
      status: 'new',
      patchId: null,
      createdAt: ts,
      updatedAt: ts,
    }));
    store.findings.unshift(...createdFindings);

    // 11. Deduplicate review comments across deliveries & remote GitHub PR comments
    const knownFingerprints = new Set<string>(
      storedComments
        .filter(
          (c) =>
            c.repoFullName.toLowerCase() === repo.fullName.toLowerCase() &&
            c.prNumber === prNumber &&
            (c.publicationStatus === 'published' || c.publicationStatus === 'dry_run_no_token')
        )
        .map((c) => c.fingerprint)
    );

    if (githubToken && eventSource === 'live_webhook') {
      try {
        const remoteComments = await fetchGitHubPullRequestComments(repo.fullName, prNumber, githubToken);
        for (const rc of remoteComments) {
          const line = rc.line ?? rc.original_line ?? 0;
          const firstLine = (rc.body.split('\n')[0] || '').replace(/\*\*/g, '').replace(/^\[[^\]]+\]\s*/, '');
          if (firstLine) {
            knownFingerprints.add(computeReviewCommentFingerprint(repo.fullName, prNumber, rc.path, line, firstLine));
          }
        }
      } catch {
        // Non-fatal: continue with local fingerprint deduplication
      }
    }

    const toPublish: Array<{
      comment: PublishPrCommentInput;
      finding: FindingRecord;
      raw: Task3Finding;
    }> = [];
    let duplicateCommentsSkipped = 0;

    for (let i = 0; i < finalFindings.length; i++) {
      const raw = finalFindings[i];
      const fnd = createdFindings[i];
      const fp = computeReviewCommentFingerprint(repo.fullName, prNumber, raw.file, raw.line, raw.issue);
      if (knownFingerprints.has(fp)) {
        duplicateCommentsSkipped += 1;
        continue;
      }
      knownFingerprints.add(fp);
      toPublish.push({
        comment: {
          path: raw.file,
          line: raw.line,
          body: formatInlineComment(raw),
          fingerprint: fp,
        },
        finding: fnd,
        raw,
      });
    }

    // 12. Publish review comments honestly (NEVER auto-publish or auto-apply unverified patches)
    const publication = await postGitHubPullRequestReview({
      fullName: repo.fullName,
      prNumber,
      commitSha: headCommitSha || undefined,
      summary: formatReviewSummary({
        prNumber,
        action,
        eventSource,
        filesReviewed: filtered.keptFiles.length,
        ignoredFiles: filtered.ignoredFiles.length,
        keptCount: finalFindings.length,
        droppedNoiseCount: droppedFindings.length,
        duplicateCommentsSkipped,
        durationMs,
      }),
      comments: toPublish.map((x) => x.comment),
      token: eventSource === 'signed_webhook_replay' && !fetchImpl ? undefined : githubToken,
      fetchImpl,
      sleepImpl,
      maxRetries,
      baseDelayMs,
    });

    // Record comment audit entries (only published/dry_run_no_token lock future dedup; failed/rate_limited stay retryable)
    const recordStatus: PublishedPrCommentRecord['publicationStatus'] =
      publication.status === 'published'
        ? 'published'
        : publication.status === 'rate_limited'
        ? 'rate_limited'
        : publication.status === 'failed'
        ? 'failed'
        : 'dry_run_no_token';

    for (const item of toPublish) {
      storedComments.unshift({
        id: makeId('cmt'),
        ownerId: repo.ownerId,
        repositoryId: repo.id,
        repoFullName: repo.fullName,
        prNumber,
        pullRequestId: pr.id,
        reviewSessionId: reviewId,
        findingId: item.finding.id,
        fingerprint: item.comment.fingerprint,
        filePath: item.comment.path,
        line: item.comment.line,
        severity: item.raw.severity,
        issue: item.raw.issue,
        evidence: item.raw.evidence,
        body: item.comment.body,
        commitSha: headCommitSha,
        publicationStatus: recordStatus,
        githubReviewId: publication.reviewId,
        createdAt: ts,
      });
    }
    if (storedComments.length > 1000) {
      storedComments.length = 1000;
    }

    const totalMs = Date.now() - t0;
    pr.lastPublicationStatus = publication.status;
    pr.publishedCommentCount = (pr.publishedCommentCount || 0) + publication.publishedCount;
    pr.skippedDuplicateComments = (pr.skippedDuplicateComments || 0) + duplicateCommentsSkipped;
    pr.ignoredFilesCount = filtered.ignoredFiles.length;
    pr.lastReviewDurationMs = totalMs;
    reviewSession.latencyMs = totalMs;

    const deliverySummary = `repo=${repo.fullName} pr=#${prNumber} action=${action} source=${eventSource} files=${filtered.keptFiles.length} ignored=${filtered.ignoredFiles.length} findings=${finalFindings.length} noise_dropped=${droppedFindings.length} dup_skipped=${duplicateCommentsSkipped} pub=${publication.status}`;

    recordDelivery(store, {
      id: makeId('dlv'),
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repositoryFullName: repo.fullName,
      prNumber,
      headCommitSha,
      eventSource,
      signatureVerified: true,
      status: 'processed',
      reviewSessionId: reviewId,
      filesReviewed: filtered.keptFiles.length,
      ignoredFilesCount: filtered.ignoredFiles.length,
      findingsCount: finalFindings.length,
      droppedNoiseCount: droppedFindings.length,
      duplicateCommentsSkipped,
      publicationStatus: publication.status as PublicationStatus,
      durationMs: totalMs,
      detail: deliverySummary,
      receivedAt: ts,
    });

    logActivity(
      store,
      repo.ownerId,
      'webhook',
      `Reviewed PR #${prNumber} via ${eventSource === 'signed_webhook_replay' ? 'signed replay' : 'GitHub webhook'} (${action})`,
      publication.status === 'failed' || publication.status === 'rate_limited' ? 'warning' : 'ok',
      deliverySummary
    );
    saveStoreFn(store);

    return {
      httpStatus: 200,
      status: 'processed',
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repository: repo.fullName,
      prNumber,
      eventSource,
      duplicateDelivery: false,
      reviewSessionId: reviewId,
      filesReviewed: filtered.keptFiles,
      ignoredFiles: filtered.ignoredFiles,
      incrementalIndexing: {
        reparsedFiles,
        reusedFiles,
        unsupportedFiles,
        parseErrors,
      },
      findings: createdFindings,
      rawFindingsCount,
      droppedNoiseCount: droppedFindings.length,
      duplicateCommentsSkipped,
      publication,
      durationMs: totalMs,
      patchApprovalRequired: true,
      message: `Reviewed ${filtered.keptFiles.length} file(s): ${finalFindings.length} finding(s), ${droppedFindings.length} filtered as noise, ${duplicateCommentsSkipped} duplicate comment(s) skipped. Publication: ${publication.status}.`,
    };
  } catch (err) {
    const durationMs = Date.now() - t0;
    const msg = err instanceof Error ? err.message : String(err);
    recordDelivery(store, {
      id: makeId('dlv'),
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repositoryFullName: repoFullName,
      prNumber,
      headCommitSha,
      eventSource,
      signatureVerified: true,
      status: 'failed',
      reviewSessionId: null,
      filesReviewed: 0,
      ignoredFilesCount: 0,
      findingsCount: 0,
      droppedNoiseCount: 0,
      duplicateCommentsSkipped: 0,
      publicationStatus: 'failed',
      durationMs,
      detail: msg,
      receivedAt: nowIso(),
    });
    logActivity(store, repo.ownerId, 'webhook', `Webhook review failed for PR #${prNumber}`, 'error', msg);
    saveStoreFn(store);
    return {
      httpStatus: 500,
      status: 'failed',
      deliveryId: effectiveDeliveryId,
      event,
      action,
      repository: repoFullName,
      prNumber,
      eventSource,
      duplicateDelivery: false,
      reviewSessionId: null,
      filesReviewed: [],
      ignoredFiles: [],
      incrementalIndexing: emptyIncremental,
      findings: [],
      rawFindingsCount: 0,
      droppedNoiseCount: 0,
      duplicateCommentsSkipped: 0,
      publication: null,
      durationMs,
      patchApprovalRequired: true,
      message: msg,
    };
  }
}
