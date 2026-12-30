import crypto from 'crypto';
import fs from 'fs';
import path from 'path';
import {execFileSync} from 'child_process';
import {
  classifyRepositoryFile,
  fetchGitHubBranchHead,
  fetchGitHubCommitDiff,
  fetchGitHubFilesAtCommit,
  fetchGitHubRepoFiles,
  GitHubApiError,
  type FetchProgressEvent,
} from './github.ts';
import {isJsTsFile, parseJsTsSource, type PreparsedFile} from './jsParser.ts';
import {
  initTreeSitter,
  isTreeSitterSupportedFile,
  parseWithTreeSitter,
} from './treeSitterParser.ts';
import {runPythonEngine} from './pythonBridge.ts';
import type {
  CodeChunkRecord,
  GraphEdgeRecord,
  GraphNodeRecord,
  ImportBindingRecord,
  IncrementalSummaryRecord,
  IndexedFileRecord,
  RepositoryRecord,
  VectorIndexSummaryRecord,
} from './store.ts';
import {nowIso} from './store.ts';

export const FAISS_INDEX_DIR =
  process.env.FAISS_INDEX_DIR?.trim()
    ? path.resolve(process.cwd(), process.env.FAISS_INDEX_DIR.trim())
    : path.resolve(process.cwd(), '.codesarthi_data', 'faiss_indexes');

const SAFE_REPO_ID_RE = /^[A-Za-z0-9_-]{1,128}$/;

export function deleteVectorIndexFiles(repoId: string): void {
  if (!SAFE_REPO_ID_RE.test(repoId)) return;
  const baseDir = path.resolve(FAISS_INDEX_DIR);
  for (const ext of ['.index', '.vectors.f32', '.meta.json']) {
    const candidate = path.resolve(baseDir, `${repoId}${ext}`);
    if (!candidate.startsWith(baseDir + path.sep)) continue;
    try {
      if (fs.existsSync(candidate)) fs.unlinkSync(candidate);
    } catch {
      // Ignore cleanup errors on missing/locked files
    }
  }
}

export function detectPythonPackage(pkgName: string): boolean {
  if (!/^[A-Za-z0-9_]+$/.test(pkgName)) return false;
  try {
    const out = execFileSync(
      'python3',
      ['-c', `import importlib.util, sys; sys.exit(0 if importlib.util.find_spec(${JSON.stringify(pkgName)}) else 1)`],
      {stdio: 'ignore'}
    );
    void out;
    return true;
  } catch {
    return false;
  }
}

export interface EngineIndexResponse {
  commit_sha: string;
  duration_ms: number;
  updated_files: string[];
  unchanged_files: string[];
  skipped_files: string[];
  removed_files: string[];
  file_hashes: Record<string, string>;
  files: Array<{
    file_path: string;
    language: string;
    sha256: string;
    line_count: number;
    chunk_count: number;
    imported_modules?: string[];
    import_bindings?: ImportBindingRecord[];
    parse_error?: string | null;
    parser_backend?: string;
  }>;
  chunks: CodeChunkRecord[];
  graph: {nodes: GraphNodeRecord[]; edges: GraphEdgeRecord[]};
  languages: Record<string, number>;
  stats: {
    total_files: number;
    supported_files: number;
    parsed_files: number;
    failed_files: number;
    python_files: number;
    total_chunks: number;
    total_functions: number;
    total_classes: number;
    graph_nodes: number;
    graph_edges: number;
  };
  parse_errors: Array<{file_path: string; error: string}>;
  parser_backends: string[];
  parser_backend: string;
  graph_backend?: string;
  vector_index?: {
    repository_id: string;
    backend?: string;
    index_type?: string;
    faiss_available?: boolean;
    dimension?: number;
    vector_count: number;
    added_count?: number;
    updated_count?: number;
    reused_count?: number;
    removed_count?: number;
    index_path?: string;
    meta_path?: string;
    updated_at?: string;
    error?: string;
  } | null;
}

export interface EngineReviewResponse {
  engine_version?: 'v2' | 'v3';
  engine_label: string;
  strategy: 'diff' | 'similarity' | 'graph' | 'combined';
  context: {
    strategy: string;
    max_tokens: number;
    diff_tokens: number;
    retrieved_tokens: number;
    total_tokens: number;
    context_layers?: string[];
    chunks: Array<{
      chunk_id: string;
      file_path: string;
      symbol_name: string;
      symbol_type: string;
      start_line: number;
      end_line: number;
      reason: string;
      score: number;
      tokens: number;
    }>;
  };
  raw_count: number;
  kept_findings: Array<{
    file: string;
    line: number;
    issue: string;
    description: string;
    reason: string;
    severity: 'critical' | 'high' | 'medium' | 'low';
    confidence: number;
    evidence: string;
    category?: 'security' | 'correctness' | 'performance' | 'reliability';
    status_tier?: 'confirmed' | 'potential';
    cross_file_context?: string[];
    defect_type: string;
    suggested_fix: string;
    source: string;
  }>;
  dropped_findings: Array<Record<string, unknown>>;
  drop_summary: Record<string, number>;
  tool_status: Array<{tool: string; available: boolean}>;
  latency_ms: number;
}

export interface EnginePatchResponse {
  engine_version?: 'v2' | 'v3';
  file: string;
  has_diff: boolean;
  unified_diff: string;
  proposed_code: string;
  applied_rule: string;
  explanation: string;
  syntax_valid: boolean;
  syntax_error: string | null;
  verified?: boolean;
  stdout?: string;
  stderr?: string;
  sandbox_mode: 'static_ast_validation_only' | 'isolated_temp_sandbox';
  docker_available: boolean;
  pytest_available?: boolean;
}

export interface EngineCleanDatasetResponse {
  stats: Record<string, number>;
  train_count: number;
  val_count: number;
  cleaned_records: Array<Record<string, unknown>>;
}

export interface IndexingProgressState extends FetchProgressEvent {
  repositoryId: string;
  active: boolean;
  updatedAt: string;
}

const progressMap = new Map<string, IndexingProgressState>();

export function setIndexingProgress(repoId: string, ev: FetchProgressEvent, active = true): void {
  progressMap.set(repoId, {
    ...ev,
    repositoryId: repoId,
    active,
    updatedAt: nowIso(),
  });
}

export function getIndexingProgress(repoId: string): IndexingProgressState | null {
  return progressMap.get(repoId) || null;
}

export function detectBinary(name: string): boolean {
  try {
    execFileSync('which', [name], {stdio: 'ignore'});
    return true;
  } catch {
    return false;
  }
}

function sha256Text(text: string): string {
  return crypto.createHash('sha256').update(text, 'utf8').digest('hex');
}

export interface IndexDiscoveryMeta {
  totalFilesDiscovered?: number;
  supportedFilesCount?: number;
  skippedFiles?: Array<{filePath: string; reason: string; detail?: string; sizeBytes?: number}>;
  skippedBreakdown?: Record<string, number>;
  fetchErrors?: Array<{filePath: string; error: string}>;
  truncated?: boolean;
  fetchMethod?: RepositoryRecord['fetchMethod'];
  removedFiles?: string[];
  baseCommitSha?: string | null;
  mode?: IncrementalSummaryRecord['mode'];
  note?: string;
}

export async function indexRepositoryFiles(
  repo: RepositoryRecord,
  files: Record<string, string>,
  commitSha: string,
  ignoredFolders: string[],
  discovery?: IndexDiscoveryMeta
): Promise<EngineIndexResponse> {
  const tStart = Date.now();
  const baseCommitSha = discovery?.baseCommitSha ?? (repo.lastCommitSha || null);

  setIndexingProgress(repo.id, {
    stage: 'parsing',
    message: `Parsing ${Object.keys(files).length} source files and building call/dependency graph...`,
    discovered: discovery?.totalFilesDiscovered ?? Object.keys(files).length,
    fetched: Object.keys(files).length,
    parsed: 0,
    skipped: discovery?.skippedBreakdown
      ? Object.values(discovery.skippedBreakdown).reduce((a, b) => a + b, 0)
      : 0,
    failed: discovery?.fetchErrors?.length || 0,
    percent: 65,
  });

  // Ensure WebAssembly Tree-sitter runtime is ready (non-fatal fallback to @babel/parser / stdlib ast)
  const tsInit = await initTreeSitter();

  // Index existing metadata for true SHA-256 incremental reuse across all supported languages
  const existingMetaMap = new Map<string, IndexedFileRecord>();
  for (const im of repo.indexedFiles || []) {
    existingMetaMap.set(im.filePath, im);
  }
  const chunkFileSet = new Set<string>(repo.chunks.map((c) => c.file_path));

  const preparsedFiles: PreparsedFile[] = [];
  const pythonAndOtherFiles: Record<string, string> = {};
  const existingFilesMetaForEngine: Array<Record<string, unknown>> = [];

  for (const [relPath, content] of Object.entries(files)) {
    const existingMeta = existingMetaMap.get(relPath);
    const hash = sha256Text(content);
    const hasCachedEntry =
      existingMeta &&
      existingMeta.sha256 === hash &&
      Array.isArray(existingMeta.importBindings) &&
      (existingMeta.chunkCount === 0 || chunkFileSet.has(relPath));

    if (hasCachedEntry) {
      // Unchanged file — reuse cached AST chunks & import bindings without reparsing
      pythonAndOtherFiles[relPath] = content;
      existingFilesMetaForEngine.push({
        file_path: existingMeta.filePath,
        language: existingMeta.language,
        sha256: existingMeta.sha256,
        line_count: existingMeta.lineCount,
        chunk_count: existingMeta.chunkCount,
        imported_modules: existingMeta.importedModules || [],
        import_bindings: existingMeta.importBindings,
        parse_error: existingMeta.parseError || null,
        parser_backend: existingMeta.parserBackend || 'cached',
      });
      continue;
    }

    if (tsInit.available && isTreeSitterSupportedFile(relPath)) {
      try {
        preparsedFiles.push(await parseWithTreeSitter(relPath, content, commitSha));
        continue;
      } catch {
        // Fall through cleanly to language-specific fallback parser below
      }
    }

    if (isJsTsFile(relPath)) {
      preparsedFiles.push(parseJsTsSource(relPath, content, commitSha));
    } else {
      pythonAndOtherFiles[relPath] = content;
      if (existingMeta && Array.isArray(existingMeta.importBindings)) {
        existingFilesMetaForEngine.push({
          file_path: existingMeta.filePath,
          language: existingMeta.language,
          sha256: existingMeta.sha256,
          line_count: existingMeta.lineCount,
          chunk_count: existingMeta.chunkCount,
          imported_modules: existingMeta.importedModules || [],
          import_bindings: existingMeta.importBindings,
          parse_error: existingMeta.parseError || null,
          parser_backend: existingMeta.parserBackend || 'python-stdlib-ast',
        });
      }
    }
  }

  const result = await runPythonEngine<EngineIndexResponse>('index', {
    repository_id: repo.id,
    index_dir: FAISS_INDEX_DIR,
    commit_sha: commitSha,
    files: pythonAndOtherFiles,
    preparsed_files: preparsedFiles,
    existing_hashes: repo.fileHashes,
    existing_chunks: repo.chunks,
    existing_files_meta: existingFilesMetaForEngine,
    removed_files: discovery?.removedFiles || [],
    ignored_folders: ignoredFolders,
  });

  // Compute accurate, honest skipped & error totals
  const fetchErrors = discovery?.fetchErrors || [];
  const parseErrors = result.parse_errors.map((e) => ({filePath: e.file_path, error: e.error}));
  const skippedBreakdown: Record<string, number> = {...(discovery?.skippedBreakdown || {})};
  const skippedFiles: Array<{filePath: string; reason: string; detail?: string; sizeBytes?: number}> = [
    ...(discovery?.skippedFiles || []),
  ];

  // For local/custom snapshots without GitHub discovery metadata, record non-AST files in skippedBreakdown
  const supportedLangs = new Set(['python', 'javascript', 'typescript', 'java', 'go', 'rust', 'c', 'cpp']);
  if (!discovery?.skippedBreakdown) {
    for (const f of result.files) {
      if (!supportedLangs.has(f.language)) {
        skippedBreakdown.unsupported_language = (skippedBreakdown.unsupported_language || 0) + 1;
        if (skippedFiles.length < 250) {
          skippedFiles.push({
            filePath: f.file_path,
            reason: 'unsupported_language',
            detail: `Non-AST file (${f.language})`,
          });
        }
      }
    }
  }

  const totalSkippedCount = Object.values(skippedBreakdown).reduce((a, b) => a + b, 0);
  const totalDiscovered = discovery?.totalFilesDiscovered ?? result.stats.total_files;
  const supportedCount = discovery?.supportedFilesCount ?? result.stats.supported_files;
  const failedCount = parseErrors.length + fetchErrors.length;
  const hasSizeOrCapSkips =
    (skippedBreakdown.too_large || 0) > 0 ||
    (skippedBreakdown.limit_exceeded || 0) > 0 ||
    (skippedBreakdown.fetch_failed || 0) > 0;
  const isTruncated = Boolean(discovery?.truncated);

  // Store ALL indexed file contents (never silently drop)
  repo.filesContent = files;
  repo.fileHashes = result.file_hashes;
  repo.chunks = result.chunks;
  repo.graph = result.graph;
  repo.languages = result.languages;
  repo.lastCommitSha = result.commit_sha;
  repo.lastScannedAt = nowIso();
  repo.updatedAt = nowIso();
  repo.lastError = null;
  repo.fetchMethod = discovery?.fetchMethod || (repo.sourceType === 'workspace' ? 'local' : 'custom');
  repo.parserBackends = result.parser_backends;
  repo.parseErrors = parseErrors;
  repo.fetchErrors = fetchErrors;
  repo.skippedBreakdown = skippedBreakdown;
  repo.skippedFiles = skippedFiles;
  repo.truncated = isTruncated;

  if (result.vector_index && !result.vector_index.error) {
    const vi = result.vector_index;
    repo.vectorIndex = {
      repositoryId: vi.repository_id,
      backend: vi.backend || 'local-dense-cosine (faiss-cpu not installed in host)',
      indexType: vi.index_type || 'FlatIP-float32-binary',
      faissAvailable: Boolean(vi.faiss_available),
      dimension: Number(vi.dimension || 384),
      vectorCount: Number(vi.vector_count || 0),
      addedCount: Number(vi.added_count || 0),
      updatedCount: Number(vi.updated_count || 0),
      reusedCount: Number(vi.reused_count || 0),
      removedCount: Number(vi.removed_count || 0),
      indexPath: vi.index_path || '',
      metaPath: vi.meta_path || '',
      updatedAt: vi.updated_at || nowIso(),
    } satisfies VectorIndexSummaryRecord;
  }

  repo.indexedFiles = result.files.map<IndexedFileRecord>((f) => ({
    filePath: f.file_path,
    language: f.language,
    sha256: f.sha256,
    lineCount: f.line_count,
    chunkCount: f.chunk_count,
    importedModules: f.imported_modules || [],
    importBindings: f.import_bindings || [],
    parseError: f.parse_error || null,
    parserBackend: f.parser_backend || 'none',
  }));

  // Strict consistency invariant: stats match persisted graph arrays 1:1
  repo.stats = {
    totalFiles: result.stats.total_files,
    pythonFiles: result.stats.python_files,
    totalChunks: result.stats.total_chunks,
    totalFunctions: result.stats.total_functions,
    totalClasses: result.stats.total_classes,
    graphNodes: repo.graph.nodes.length,
    graphEdges: repo.graph.edges.length,
    totalFilesDiscovered: totalDiscovered,
    supportedFilesCount: supportedCount,
    parsedFilesCount: result.stats.parsed_files,
    skippedFilesCount: totalSkippedCount,
    failedFilesCount: failedCount,
  };

  // Honest completion status — never claim 'indexed' if files failed, truncated, or exceeded size limits
  repo.indexingStatus =
    failedCount > 0 || isTruncated || hasSizeOrCapSkips ? 'partial' : 'indexed';

  const durationMs = Date.now() - tStart;
  const unchangedCount = result.unchanged_files?.length || 0;
  repo.lastIncrementalSummary = {
    mode: discovery?.mode || (baseCommitSha ? 'incremental_hash' : 'full'),
    baseCommitSha,
    headCommitSha: result.commit_sha,
    changedFiles: result.updated_files.length + result.removed_files.length,
    updatedFiles: result.updated_files.length,
    unchangedFiles: unchangedCount,
    removedFiles: result.removed_files.length,
    durationMs,
    completedAt: nowIso(),
    note: discovery?.note,
  };

  setIndexingProgress(
    repo.id,
    {
      stage: 'completed',
      message:
        repo.indexingStatus === 'partial'
          ? `Partially indexed (${result.stats.parsed_files}/${supportedCount} supported files parsed, ${failedCount} errors${
              isTruncated ? ', truncated' : ''
            }).`
          : `Indexed ${result.stats.parsed_files} supported files · ${result.stats.total_functions} functions/methods · ${repo.graph.edges.length} verified edges.`,
      discovered: totalDiscovered,
      fetched: Object.keys(files).length,
      parsed: result.stats.parsed_files,
      skipped: totalSkippedCount,
      failed: failedCount,
      percent: 100,
    },
    false
  );

  return result;
}

export async function refreshGitHubRepository(
  repo: RepositoryRecord,
  token: string | undefined,
  ignoredFolders: string[],
  options?: {forceFull?: boolean}
): Promise<{
  mode: IncrementalSummaryRecord['mode'];
  updatedFiles: string[];
  skippedFiles: string[];
  removedFiles: string[];
  durationMs: number;
  note?: string;
}> {
  const tStart = Date.now();
  const forceFull = Boolean(options?.forceFull);

  setIndexingProgress(repo.id, {
    stage: 'discovering',
    message: `Checking remote HEAD for ${repo.fullName}@${repo.defaultBranch}...`,
    discovered: repo.stats.totalFilesDiscovered || 0,
    fetched: 0,
    parsed: repo.stats.parsedFilesCount || 0,
    skipped: repo.stats.skippedFilesCount || 0,
    failed: 0,
    percent: 10,
  });

  const head = await fetchGitHubBranchHead(repo.fullName, repo.defaultBranch, token);
  const headSha = head.commitSha;

  // Detect legacy snapshots from before multi-language / importBindings upgrade
  const isLegacySnapshot =
    repo.stats.totalFilesDiscovered === undefined ||
    repo.indexedFiles.some((f) => !Array.isArray(f.importBindings));

  // Case 1: Already at exact HEAD commit and snapshot is modern & complete
  if (
    !forceFull &&
    !isLegacySnapshot &&
    repo.lastCommitSha &&
    repo.lastCommitSha === headSha &&
    repo.indexingStatus === 'indexed'
  ) {
    const durationMs = Date.now() - tStart;
    repo.lastScannedAt = nowIso();
    repo.updatedAt = nowIso();
    repo.lastIncrementalSummary = {
      mode: 'up_to_date',
      baseCommitSha: repo.lastCommitSha,
      headCommitSha: headSha,
      changedFiles: 0,
      updatedFiles: 0,
      unchangedFiles: repo.stats.totalFiles,
      removedFiles: 0,
      durationMs,
      completedAt: nowIso(),
      note: `Already up to date at commit ${headSha.slice(0, 7)}.`,
    };
    setIndexingProgress(
      repo.id,
      {
        stage: 'completed',
        message: `Already up to date at ${headSha.slice(0, 7)} (0 files changed).`,
        discovered: repo.stats.totalFilesDiscovered || repo.stats.totalFiles,
        fetched: 0,
        parsed: repo.stats.parsedFilesCount || repo.stats.totalFiles,
        skipped: repo.stats.skippedFilesCount || 0,
        failed: repo.stats.failedFilesCount || 0,
        percent: 100,
      },
      false
    );
    return {
      mode: 'up_to_date',
      updatedFiles: [],
      skippedFiles: Object.keys(repo.filesContent),
      removedFiles: [],
      durationMs,
      note: repo.lastIncrementalSummary.note,
    };
  }

  // Case 2: True incremental Git commit-based refresh via GitHub Compare API
  if (!forceFull && !isLegacySnapshot && repo.lastCommitSha && repo.lastCommitSha !== headSha) {
    try {
      const diff = await fetchGitHubCommitDiff(repo.fullName, repo.lastCommitSha, headSha, token);
      if (!diff.truncated && diff.status !== 'diverged' && diff.status !== 'behind') {
        const nextFiles: Record<string, string> = {...repo.filesContent};
        const removedPaths = new Set<string>(diff.removedFiles);
        const pathsToFetch: string[] = [];

        for (const r of diff.renamedFiles) {
          removedPaths.add(r.from);
          const cls = classifyRepositoryFile(r.to, 0, ignoredFolders);
          if (cls.include) pathsToFetch.push(r.to);
        }
        for (const fp of [...diff.addedFiles, ...diff.modifiedFiles]) {
          const cls = classifyRepositoryFile(fp, 0, ignoredFolders);
          if (cls.include) pathsToFetch.push(fp);
        }
        for (const rem of removedPaths) {
          delete nextFiles[rem];
        }

        const uniqueFetch = Array.from(new Set(pathsToFetch));
        setIndexingProgress(repo.id, {
          stage: 'fetching',
          message: `Incremental diff ${repo.lastCommitSha.slice(0, 7)}..${headSha.slice(0, 7)}: fetching ${uniqueFetch.length} changed file(s)...`,
          discovered: repo.stats.totalFilesDiscovered || Object.keys(nextFiles).length,
          fetched: 0,
          parsed: 0,
          skipped: repo.stats.skippedFilesCount || 0,
          failed: 0,
          percent: 35,
        });

        const fetchedDelta = uniqueFetch.length
          ? await fetchGitHubFilesAtCommit(repo.fullName, headSha, uniqueFetch, token)
          : {files: {}, errors: [], rateLimitRemaining: null, rateLimitResetAt: null};

        for (const [fp, content] of Object.entries(fetchedDelta.files)) {
          nextFiles[fp] = content;
        }

        const engineRes = await indexRepositoryFiles(repo, nextFiles, headSha, ignoredFolders, {
          totalFilesDiscovered: repo.stats.totalFilesDiscovered,
          supportedFilesCount: Object.keys(nextFiles).length,
          skippedFiles: repo.skippedFiles,
          skippedBreakdown: repo.skippedBreakdown,
          fetchErrors: fetchedDelta.errors,
          truncated: false,
          fetchMethod: 'compare_api',
          removedFiles: Array.from(removedPaths),
          baseCommitSha: repo.lastCommitSha,
          mode: 'incremental_commit',
          note: `Compared ${repo.lastCommitSha.slice(0, 7)}...${headSha.slice(0, 7)} (${diff.totalCommits} commit(s)).`,
        });

        return {
          mode: 'incremental_commit',
          updatedFiles: engineRes.updated_files,
          skippedFiles: engineRes.unchanged_files,
          removedFiles: engineRes.removed_files,
          durationMs: Date.now() - tStart,
          note: repo.lastIncrementalSummary?.note,
        };
      }
    } catch (cmpErr) {
      // Fall through cleanly to full tarball refresh if compare API fails (unless rate-limited)
      if (cmpErr instanceof GitHubApiError && cmpErr.code === 'rate_limited') {
        throw cmpErr;
      }
    }
  }

  // Case 3: Full complete repository tarball fetch (with SHA-256 delta reuse where applicable)
  const previousSha = repo.lastCommitSha || null;
  const fetched = await fetchGitHubRepoFiles(repo.fullName, repo.defaultBranch, token, {
    ignoredFolders,
    knownCommitSha: headSha,
    onProgress: (ev) => setIndexingProgress(repo.id, ev, true),
  });

  const engineRes = await indexRepositoryFiles(repo, fetched.files, fetched.commitSha, ignoredFolders, {
    totalFilesDiscovered: fetched.totalFilesDiscovered,
    supportedFilesCount: fetched.supportedFilesCount,
    skippedFiles: fetched.skippedFiles,
    skippedBreakdown: fetched.skippedBreakdown,
    fetchErrors: fetched.fetchErrors,
    truncated: fetched.truncated,
    fetchMethod: fetched.fetchMethod,
    baseCommitSha: previousSha,
    mode: isLegacySnapshot || forceFull || !previousSha ? 'full' : 'incremental_hash',
    note: isLegacySnapshot
      ? 'Upgraded legacy snapshot with complete repository scan and multi-language AST.'
      : `Complete scan via ${fetched.fetchMethod === 'tarball' ? 'repository tarball' : 'Git tree API'}.`,
  });

  return {
    mode: repo.lastIncrementalSummary?.mode || 'full',
    updatedFiles: engineRes.updated_files,
    skippedFiles: engineRes.unchanged_files,
    removedFiles: engineRes.removed_files,
    durationMs: Date.now() - tStart,
    note: repo.lastIncrementalSummary?.note,
  };
}

export function summarizeRepository(repo: RepositoryRecord) {
  return {
    id: repo.id,
    fullName: repo.fullName,
    description: repo.description,
    defaultBranch: repo.defaultBranch,
    sourceType: repo.sourceType,
    repoUrl: repo.repoUrl,
    languages: repo.languages,
    lastCommitSha: repo.lastCommitSha,
    indexingStatus: repo.indexingStatus,
    lastScannedAt: repo.lastScannedAt,
    stats: {
      ...repo.stats,
      graphNodes: repo.graph?.nodes?.length ?? repo.stats.graphNodes,
      graphEdges: repo.graph?.edges?.length ?? repo.stats.graphEdges,
    },
    skippedBreakdown: repo.skippedBreakdown || {},
    skippedFiles: repo.skippedFiles || [],
    parseErrors: repo.parseErrors || [],
    fetchErrors: repo.fetchErrors || [],
    truncated: Boolean(repo.truncated),
    parserBackends: repo.parserBackends || [],
    fetchMethod: repo.fetchMethod || (repo.sourceType === 'workspace' ? 'local' : undefined),
    lastIncrementalSummary: repo.lastIncrementalSummary || null,
    vectorIndex: repo.vectorIndex || null,
    lastError: repo.lastError || null,
    createdAt: repo.createdAt,
    updatedAt: repo.updatedAt,
  };
}

export function parseDiffStats(diffText: string): {
  changedFiles: string[];
  additions: number;
  deletions: number;
} {
  const files = new Set<string>();
  let additions = 0;
  let deletions = 0;
  for (const line of diffText.split('\n')) {
    if (line.startsWith('+++ b/')) {
      files.add(line.slice(6).trim());
    } else if (line.startsWith('+') && !line.startsWith('+++')) {
      additions += 1;
    } else if (line.startsWith('-') && !line.startsWith('---')) {
      deletions += 1;
    }
  }
  return {changedFiles: Array.from(files), additions, deletions};
}
