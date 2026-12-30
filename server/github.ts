import crypto from 'crypto';
import zlib from 'zlib';

const OWNER_REPO_RE = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
const ALLOWED_TARBALL_HOSTS = new Set(['api.github.com', 'codeload.github.com']);

const MAX_TARBALL_COMPRESSED_BYTES = 40 * 1024 * 1024; // 40 MB compressed download guard
const MAX_TARBALL_EXTRACTED_BYTES = 120 * 1024 * 1024; // 120 MB decompressed zip-bomb guard
const MAX_SINGLE_SOURCE_FILE_BYTES = 512 * 1024; // 512 KB per source file
const MAX_SOURCE_FILES_HARD_CAP = 5000; // generous safety cap; honestly reported as truncated if hit

export const DEFAULT_IGNORED_DIRS = new Set([
  '.git',
  '.hg',
  '.svn',
  'node_modules',
  'bower_components',
  'build',
  'dist',
  'out',
  '.next',
  '.nuxt',
  '.svelte-kit',
  '.output',
  '.venv',
  'venv',
  'env',
  'virtualenv',
  '__pycache__',
  '.mypy_cache',
  '.pytest_cache',
  '.ruff_cache',
  '.tox',
  '.eggs',
  'target',
  'vendor',
  'coverage',
  '.coverage',
  'htmlcov',
  '.gradle',
  '.idea',
  '.vscode',
  '.cache',
  '__MACOSX',
]);

const IGNORED_LOCKFILES = new Set([
  'package-lock.json',
  'yarn.lock',
  'pnpm-lock.yaml',
  'poetry.lock',
  'cargo.lock',
  'pipfile.lock',
  'composer.lock',
  'gemfile.lock',
  'bun.lockb',
  'shrinkwrap.json',
]);

const BINARY_EXTENSIONS = new Set([
  '.png', '.jpg', '.jpeg', '.gif', '.webp', '.ico', '.bmp', '.tiff', '.psd',
  '.pdf', '.doc', '.docx', '.xls', '.xlsx', '.ppt', '.pptx',
  '.zip', '.tar', '.gz', '.bz2', '.xz', '.7z', '.rar',
  '.woff', '.woff2', '.ttf', '.otf', '.eot',
  '.mp3', '.mp4', '.wav', '.ogg', '.webm', '.mov', '.avi',
  '.pyc', '.pyo', '.pyd', '.so', '.dll', '.dylib', '.exe', '.bin', '.o', '.a',
  '.class', '.jar', '.war', '.wasm', '.sqlite', '.db',
]);

export const SUPPORTED_SOURCE_EXTENSIONS: Record<string, string> = {
  '.py': 'python',
  '.js': 'javascript',
  '.jsx': 'javascript',
  '.mjs': 'javascript',
  '.cjs': 'javascript',
  '.ts': 'typescript',
  '.tsx': 'typescript',
  '.mts': 'typescript',
  '.cts': 'typescript',
  '.java': 'java',
  '.go': 'go',
  '.rs': 'rust',
  '.c': 'c',
  '.h': 'c',
  '.cpp': 'cpp',
  '.cc': 'cpp',
  '.cxx': 'cpp',
  '.hpp': 'cpp',
  '.hxx': 'cpp',
};

export type SkipReason =
  | 'ignored_dir'
  | 'unsupported_language'
  | 'binary_file'
  | 'ignored_lockfile'
  | 'ignored_minified'
  | 'sensitive_file'
  | 'too_large'
  | 'fetch_failed'
  | 'limit_exceeded';

export interface SkippedFileInfo {
  filePath: string;
  reason: SkipReason;
  detail?: string;
  sizeBytes?: number;
}

export interface FetchProgressEvent {
  stage: 'discovering' | 'fetching' | 'parsing' | 'completed' | 'error';
  message: string;
  discovered: number;
  fetched: number;
  parsed: number;
  skipped: number;
  failed: number;
  percent: number;
}

export type GitHubErrorCode =
  | 'rate_limited'
  | 'unauthorized'
  | 'not_found'
  | 'forbidden'
  | 'too_large'
  | 'network_error'
  | 'invalid_repo'
  | 'api_error';

export class GitHubApiError extends Error {
  status: number;
  code: GitHubErrorCode;
  rateLimitRemaining: number | null;
  rateLimitResetAt: string | null;
  retryAfterSeconds: number | null;

  constructor(
    message: string,
    opts: {
      status: number;
      code: GitHubErrorCode;
      rateLimitRemaining?: number | null;
      rateLimitResetAt?: string | null;
      retryAfterSeconds?: number | null;
    }
  ) {
    super(message);
    this.name = 'GitHubApiError';
    this.status = opts.status;
    this.code = opts.code;
    this.rateLimitRemaining = opts.rateLimitRemaining ?? null;
    this.rateLimitResetAt = opts.rateLimitResetAt ?? null;
    this.retryAfterSeconds = opts.retryAfterSeconds ?? null;
  }
}

export function parseGitHubOwnerRepo(input: string): string | null {
  const trimmed = input.trim().replace(/\.git$/, '');
  if (OWNER_REPO_RE.test(trimmed)) return trimmed;
  try {
    const parsed = new URL(trimmed);
    if (parsed.protocol !== 'https:' || parsed.hostname !== 'github.com') return null;
    const parts = parsed.pathname.split('/').filter(Boolean);
    if (parts.length < 2) return null;
    const fullName = `${parts[0]}/${parts[1]}`;
    return OWNER_REPO_RE.test(fullName) ? fullName : null;
  } catch {
    return null;
  }
}

export function verifyGitHubWebhookSignature(
  rawBody: Buffer,
  signatureHeader: string | undefined,
  secret: string
): boolean {
  if (!secret) return false;
  if (!signatureHeader || !signatureHeader.startsWith('sha256=')) return false;
  const expected = 'sha256=' + crypto.createHmac('sha256', secret).update(rawBody).digest('hex');
  const a = Buffer.from(expected);
  const b = Buffer.from(signatureHeader.trim());
  if (a.length !== b.length) return false;
  return crypto.timingSafeEqual(a, b);
}

function ghHeaders(token?: string): Record<string, string> {
  const headers: Record<string, string> = {
    Accept: 'application/vnd.github+json',
    'User-Agent': 'CodeSarthi-Platform/1.0',
    'X-GitHub-Api-Version': '2022-11-28',
  };
  if (token) headers.Authorization = `Bearer ${token}`;
  return headers;
}

function parseRateLimitHeaders(headers: Headers): {
  remaining: number | null;
  resetAt: string | null;
  retryAfter: number | null;
} {
  const remRaw = headers.get('x-ratelimit-remaining');
  const resetRaw = headers.get('x-ratelimit-reset');
  const retryRaw = headers.get('retry-after');
  const remaining = remRaw !== null ? Number.parseInt(remRaw, 10) : null;
  const resetAt =
    resetRaw !== null && Number.isFinite(Number(resetRaw))
      ? new Date(Number(resetRaw) * 1000).toISOString()
      : null;
  const retryAfter = retryRaw !== null ? Number.parseInt(retryRaw, 10) : null;
  return {
    remaining: Number.isFinite(remaining as number) ? remaining : null,
    resetAt,
    retryAfter: Number.isFinite(retryAfter as number) ? retryAfter : null,
  };
}

function buildGitHubApiError(resp: Response, context: string): GitHubApiError {
  const rl = parseRateLimitHeaders(resp.headers);
  if (resp.status === 429 || (resp.status === 403 && rl.remaining === 0)) {
    const resetHint = rl.resetAt ? ` Resets at ${rl.resetAt}.` : '';
    return new GitHubApiError(
      `GitHub API rate limit exceeded while ${context}.${resetHint} Configure GITHUB_TOKEN on the server for higher limits.`,
      {
        status: resp.status,
        code: 'rate_limited',
        rateLimitRemaining: rl.remaining,
        rateLimitResetAt: rl.resetAt,
        retryAfterSeconds: rl.retryAfter,
      }
    );
  }
  if (resp.status === 401) {
    return new GitHubApiError(
      `GitHub authentication failed (401) while ${context}. Verify GITHUB_TOKEN.`,
      {status: 401, code: 'unauthorized', rateLimitRemaining: rl.remaining, rateLimitResetAt: rl.resetAt}
    );
  }
  if (resp.status === 404) {
    return new GitHubApiError(
      `Repository or resource not found (404) while ${context}. It may be private, deleted, or inaccessible.`,
      {status: 404, code: 'not_found', rateLimitRemaining: rl.remaining, rateLimitResetAt: rl.resetAt}
    );
  }
  if (resp.status === 403) {
    return new GitHubApiError(
      `Access forbidden (403) while ${context}. Check repository permissions or token scopes.`,
      {status: 403, code: 'forbidden', rateLimitRemaining: rl.remaining, rateLimitResetAt: rl.resetAt}
    );
  }
  return new GitHubApiError(
    `GitHub API error (${resp.status}) while ${context}.`,
    {status: resp.status, code: 'api_error', rateLimitRemaining: rl.remaining, rateLimitResetAt: rl.resetAt}
  );
}

async function fetchWithTimeout(url: string, init: RequestInit, timeoutMs = 25_000): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetch(url, {...init, signal: controller.signal});
  } catch (err) {
    if (err instanceof Error && err.name === 'AbortError') {
      throw new GitHubApiError(`Request to GitHub timed out after ${Math.round(timeoutMs / 1000)}s.`, {
        status: 504,
        code: 'network_error',
      });
    }
    throw new GitHubApiError(
      `Network error communicating with GitHub: ${err instanceof Error ? err.message : String(err)}`,
      {status: 502, code: 'network_error'}
    );
  } finally {
    clearTimeout(timer);
  }
}

export function normalizeRepoRelativePath(raw: string): string | null {
  const slashNormalized = raw.replace(/\\/g, '/').replace(/^\/+/, '');
  if (!slashNormalized || slashNormalized.includes('\0')) return null;
  const parts = slashNormalized.split('/');
  const clean: string[] = [];
  for (const part of parts) {
    if (!part || part === '.') continue;
    if (part === '..') return null; // zip-slip / traversal guard
    clean.push(part);
  }
  return clean.length > 0 ? clean.join('/') : null;
}

export function getExtensionLower(filePath: string): string {
  const base = filePath.split('/').pop() || '';
  const dot = base.lastIndexOf('.');
  if (dot <= 0) return '';
  return base.slice(dot).toLowerCase();
}

export function detectSupportedLanguage(filePath: string): string | null {
  return SUPPORTED_SOURCE_EXTENSIONS[getExtensionLower(filePath)] || null;
}

export function classifyRepositoryFile(
  relPath: string,
  sizeBytes: number,
  extraIgnoredDirs?: Iterable<string>
): {include: boolean; language: string | null; reason?: SkipReason; detail?: string} {
  const ignored = extraIgnoredDirs
    ? new Set([...DEFAULT_IGNORED_DIRS, ...extraIgnoredDirs])
    : DEFAULT_IGNORED_DIRS;

  const segments = relPath.split('/');
  const dirSegments = segments.slice(0, -1);
  const fileName = segments[segments.length - 1] || '';
  const lowerName = fileName.toLowerCase();

  for (const seg of dirSegments) {
    if (ignored.has(seg) || seg.endsWith('.egg-info') || seg === '.venv' || seg === '__pycache__') {
      return {include: false, language: null, reason: 'ignored_dir', detail: `Excluded directory: ${seg}`};
    }
  }

  // Sensitive credential/environment files should never be indexed into the database
  if (
    lowerName === '.env' ||
    lowerName.startsWith('.env.') ||
    lowerName.endsWith('.pem') ||
    lowerName.endsWith('.key') ||
    lowerName === 'id_rsa' ||
    lowerName === 'id_ed25519'
  ) {
    return {include: false, language: null, reason: 'sensitive_file', detail: 'Skipped sensitive environment/key file'};
  }

  if (IGNORED_LOCKFILES.has(lowerName)) {
    return {include: false, language: null, reason: 'ignored_lockfile', detail: 'Dependency lockfile excluded'};
  }

  if (
    lowerName.endsWith('.min.js') ||
    lowerName.endsWith('.min.css') ||
    lowerName.endsWith('.bundle.js') ||
    lowerName.endsWith('.js.map') ||
    lowerName.endsWith('.d.ts.map')
  ) {
    return {include: false, language: null, reason: 'ignored_minified', detail: 'Minified or sourcemap bundle excluded'};
  }

  const ext = getExtensionLower(relPath);
  if (BINARY_EXTENSIONS.has(ext)) {
    return {include: false, language: null, reason: 'binary_file', detail: `Binary extension (${ext})`};
  }

  const lang = SUPPORTED_SOURCE_EXTENSIONS[ext] || null;
  if (!lang) {
    return {
      include: false,
      language: null,
      reason: 'unsupported_language',
      detail: ext ? `Non-AST file (${ext})` : 'No supported source extension',
    };
  }

  if (sizeBytes > MAX_SINGLE_SOURCE_FILE_BYTES) {
    return {
      include: false,
      language: lang,
      reason: 'too_large',
      detail: `File size ${(sizeBytes / 1024).toFixed(1)} KB exceeds ${MAX_SINGLE_SOURCE_FILE_BYTES / 1024} KB limit`,
    };
  }

  return {include: true, language: lang};
}

function isLikelyBinaryBuffer(buf: Buffer): boolean {
  const sample = buf.subarray(0, Math.min(buf.length, 4096));
  for (let i = 0; i < sample.length; i += 1) {
    if (sample[i] === 0) return true;
  }
  return false;
}

function readTarString(buf: Buffer, start: number, len: number): string {
  const slice = buf.subarray(start, start + len);
  const zero = slice.indexOf(0);
  return (zero >= 0 ? slice.subarray(0, zero) : slice).toString('utf-8').trim();
}

function readTarOctal(buf: Buffer, start: number, len: number): number {
  const str = readTarString(buf, start, len);
  if (!str) return 0;
  const parsed = Number.parseInt(str, 8);
  return Number.isFinite(parsed) && parsed >= 0 ? parsed : 0;
}

function parsePaxHeaders(paxText: string): Record<string, string> {
  const out: Record<string, string> = {};
  let idx = 0;
  while (idx < paxText.length) {
    const space = paxText.indexOf(' ', idx);
    if (space === -1) break;
    const lenStr = paxText.slice(idx, space);
    const len = Number.parseInt(lenStr, 10);
    if (!Number.isFinite(len) || len <= 0) break;
    const record = paxText.slice(space + 1, idx + len).replace(/\n$/, '');
    const eq = record.indexOf('=');
    if (eq > 0) {
      out[record.slice(0, eq)] = record.slice(eq + 1);
    }
    idx += len;
  }
  return out;
}

interface TarEntry {
  path: string;
  data: Buffer;
}

/**
 * Pure-JS POSIX ustar / GNU LongName / PAX extended header tar.gz reader.
 * Zero shell invocations, strict zip-slip checks, and bounded memory limits.
 */
function extractTarGzFiles(gzBuffer: Buffer): TarEntry[] {
  const tarBuf = zlib.gunzipSync(gzBuffer, {maxOutputLength: MAX_TARBALL_EXTRACTED_BYTES});
  const entries: TarEntry[] = [];
  let offset = 0;
  let nextLongName: string | null = null;
  let nextPaxPath: string | null = null;

  while (offset + 512 <= tarBuf.length) {
    const header = tarBuf.subarray(offset, offset + 512);
    // Two consecutive zero blocks mark end-of-archive
    let allZero = true;
    for (let i = 0; i < 512; i += 1) {
      if (header[i] !== 0) {
        allZero = false;
        break;
      }
    }
    if (allZero) break;

    const name = readTarString(header, 0, 100);
    const prefix = readTarString(header, 345, 155);
    const size = readTarOctal(header, 124, 12);
    const typeFlag = header[156] === 0 ? '0' : String.fromCharCode(header[156]);
    const dataStart = offset + 512;
    const dataEnd = dataStart + size;
    const paddedSize = Math.ceil(size / 512) * 512;

    if (dataEnd > tarBuf.length) {
      throw new GitHubApiError('Repository archive was truncated or corrupted during download.', {
        status: 502,
        code: 'network_error',
      });
    }

    if (typeFlag === 'L') {
      nextLongName = tarBuf.subarray(dataStart, dataEnd).toString('utf-8').replace(/\0.*$/, '');
    } else if (typeFlag === 'x') {
      const pax = parsePaxHeaders(tarBuf.subarray(dataStart, dataEnd).toString('utf-8'));
      if (pax.path) nextPaxPath = pax.path;
    } else if (typeFlag === '0') {
      const rawPath = nextPaxPath || nextLongName || (prefix ? `${prefix}/${name}` : name);
      nextLongName = null;
      nextPaxPath = null;

      // Strip GitHub's single top-level wrapper folder (owner-repo-sha/...)
      const firstSlash = rawPath.indexOf('/');
      const stripped = firstSlash >= 0 ? rawPath.slice(firstSlash + 1) : rawPath;
      const safeRel = normalizeRepoRelativePath(stripped);
      if (safeRel) {
        entries.push({path: safeRel, data: tarBuf.subarray(dataStart, dataEnd)});
      }
    } else {
      // Directory, symlink, global pax header, etc. — reset per-file overrides
      nextLongName = null;
      nextPaxPath = null;
    }

    offset = dataStart + paddedSize;
  }

  return entries;
}

async function fetchSafeTarball(url: string, token?: string): Promise<Buffer> {
  let currentUrl = url;
  for (let hop = 0; hop < 4; hop += 1) {
    const parsed = new URL(currentUrl);
    if (parsed.protocol !== 'https:' || !ALLOWED_TARBALL_HOSTS.has(parsed.hostname)) {
      throw new GitHubApiError(`Blocked disallowed redirect host: ${parsed.hostname}`, {
        status: 403,
        code: 'forbidden',
      });
    }
    const headers: Record<string, string> = {
      'User-Agent': 'CodeSarthi-Platform/1.0',
      Accept: 'application/vnd.github+json',
    };
    if (token && parsed.hostname === 'api.github.com') {
      headers.Authorization = `Bearer ${token}`;
    }
    const resp = await fetchWithTimeout(currentUrl, {headers, redirect: 'manual'}, 45_000);
    if (resp.status >= 300 && resp.status < 400) {
      const location = resp.headers.get('location');
      if (!location) {
        throw new GitHubApiError('GitHub tarball redirect missing Location header.', {
          status: 502,
          code: 'network_error',
        });
      }
      currentUrl = location;
      continue;
    }
    if (!resp.ok) {
      throw buildGitHubApiError(resp, 'downloading repository tarball');
    }
    const contentLen = Number(resp.headers.get('content-length') || '0');
    if (contentLen > MAX_TARBALL_COMPRESSED_BYTES) {
      throw new GitHubApiError(
        `Repository tarball (${(contentLen / (1024 * 1024)).toFixed(1)} MB) exceeds the ${
          MAX_TARBALL_COMPRESSED_BYTES / (1024 * 1024)
        } MB archive limit.`,
        {status: 413, code: 'too_large'}
      );
    }
    const buf = Buffer.from(await resp.arrayBuffer());
    if (buf.length > MAX_TARBALL_COMPRESSED_BYTES) {
      throw new GitHubApiError(
        `Repository archive exceeds the ${MAX_TARBALL_COMPRESSED_BYTES / (1024 * 1024)} MB safety limit.`,
        {status: 413, code: 'too_large'}
      );
    }
    return buf;
  }
  throw new GitHubApiError('Too many redirects while downloading GitHub tarball.', {
    status: 502,
    code: 'network_error',
  });
}

export async function fetchGitHubRepoMetadata(fullName: string, token?: string) {
  if (!OWNER_REPO_RE.test(fullName)) {
    throw new GitHubApiError('Invalid GitHub repository format. Expected owner/repo.', {
      status: 400,
      code: 'invalid_repo',
    });
  }
  const resp = await fetchWithTimeout(`https://api.github.com/repos/${fullName}`, {
    headers: ghHeaders(token),
  });
  if (!resp.ok) {
    throw buildGitHubApiError(resp, `fetching metadata for ${fullName}`);
  }
  return (await resp.json()) as {
    full_name: string;
    description: string | null;
    default_branch: string;
    language: string | null;
    html_url: string;
    private: boolean;
    size?: number;
  };
}

export async function fetchGitHubBranchHead(
  fullName: string,
  branch: string,
  token?: string
): Promise<{commitSha: string; rateLimitRemaining: number | null; rateLimitResetAt: string | null}> {
  if (!OWNER_REPO_RE.test(fullName)) {
    throw new GitHubApiError('Invalid GitHub repository name.', {status: 400, code: 'invalid_repo'});
  }
  const resp = await fetchWithTimeout(
    `https://api.github.com/repos/${fullName}/branches/${encodeURIComponent(branch)}`,
    {headers: ghHeaders(token)}
  );
  if (!resp.ok) {
    throw buildGitHubApiError(resp, `reading branch ${branch} of ${fullName}`);
  }
  const rl = parseRateLimitHeaders(resp.headers);
  const data = (await resp.json()) as {commit: {sha: string}};
  return {commitSha: data.commit.sha, rateLimitRemaining: rl.remaining, rateLimitResetAt: rl.resetAt};
}

export interface RepoFetchResult {
  commitSha: string;
  fetchMethod: 'tarball' | 'git_tree_fallback';
  files: Record<string, string>;
  totalFilesDiscovered: number;
  supportedFilesCount: number;
  skippedFiles: SkippedFileInfo[];
  skippedBreakdown: Record<string, number>;
  fetchErrors: Array<{filePath: string; error: string}>;
  truncated: boolean;
  rateLimitRemaining: number | null;
  rateLimitResetAt: string | null;
}

const MAX_STORED_SKIP_DETAILS = 250;

export async function fetchGitHubRepoFiles(
  fullName: string,
  branch: string,
  token?: string,
  options?: {
    ignoredFolders?: string[];
    knownCommitSha?: string;
    onProgress?: (ev: FetchProgressEvent) => void;
  }
): Promise<RepoFetchResult> {
  if (!OWNER_REPO_RE.test(fullName)) {
    throw new GitHubApiError('Invalid GitHub repository name.', {status: 400, code: 'invalid_repo'});
  }
  const onProgress = options?.onProgress;
  onProgress?.({
    stage: 'discovering',
    message: `Resolving HEAD commit for ${fullName}@${branch}...`,
    discovered: 0,
    fetched: 0,
    parsed: 0,
    skipped: 0,
    failed: 0,
    percent: 5,
  });

  let commitSha = options?.knownCommitSha || '';
  let rateLimitRemaining: number | null = null;
  let rateLimitResetAt: string | null = null;

  if (!commitSha) {
    const head = await fetchGitHubBranchHead(fullName, branch, token);
    commitSha = head.commitSha;
    rateLimitRemaining = head.rateLimitRemaining;
    rateLimitResetAt = head.rateLimitResetAt;
  }

  // Primary strategy: single-request tarball download (complete repo, avoids blob API rate limits)
  try {
    onProgress?.({
      stage: 'fetching',
      message: `Downloading complete repository archive for ${fullName}@${commitSha.slice(0, 7)}...`,
      discovered: 0,
      fetched: 0,
      parsed: 0,
      skipped: 0,
      failed: 0,
      percent: 18,
    });

    const tarGz = await fetchSafeTarball(
      `https://api.github.com/repos/${fullName}/tarball/${encodeURIComponent(commitSha)}`,
      token
    );

    const entries = extractTarGzFiles(tarGz);
    const totalFilesDiscovered = entries.length;
    const files: Record<string, string> = {};
    const skippedFiles: SkippedFileInfo[] = [];
    const skippedBreakdown: Record<string, number> = {};
    const fetchErrors: Array<{filePath: string; error: string}> = [];
    let supportedFilesCount = 0;
    let truncated = false;

    const recordSkip = (info: SkippedFileInfo) => {
      skippedBreakdown[info.reason] = (skippedBreakdown[info.reason] || 0) + 1;
      // Don't bloat stored records with hundreds of ignored_dir entries (e.g. node_modules)
      if (info.reason !== 'ignored_dir' && skippedFiles.length < MAX_STORED_SKIP_DETAILS) {
        skippedFiles.push(info);
      }
    };

    for (const entry of entries) {
      const cls = classifyRepositoryFile(entry.path, entry.data.length, options?.ignoredFolders);
      if (!cls.include) {
        recordSkip({
          filePath: entry.path,
          reason: cls.reason || 'unsupported_language',
          detail: cls.detail,
          sizeBytes: entry.data.length,
        });
        continue;
      }

      if (isLikelyBinaryBuffer(entry.data)) {
        recordSkip({
          filePath: entry.path,
          reason: 'binary_file',
          detail: 'Binary content detected (null byte)',
          sizeBytes: entry.data.length,
        });
        continue;
      }

      supportedFilesCount += 1;
      if (Object.keys(files).length >= MAX_SOURCE_FILES_HARD_CAP) {
        truncated = true;
        recordSkip({
          filePath: entry.path,
          reason: 'limit_exceeded',
          detail: `Exceeded maximum supported source file cap (${MAX_SOURCE_FILES_HARD_CAP})`,
          sizeBytes: entry.data.length,
        });
        continue;
      }

      files[entry.path] = entry.data.toString('utf-8');
    }

    const totalSkipped = Object.values(skippedBreakdown).reduce((a, b) => a + b, 0);
    onProgress?.({
      stage: 'parsing',
      message: `Discovered ${totalFilesDiscovered} files; extracted ${Object.keys(files).length} supported source files for AST parsing.`,
      discovered: totalFilesDiscovered,
      fetched: Object.keys(files).length,
      parsed: 0,
      skipped: totalSkipped,
      failed: 0,
      percent: 55,
    });

    return {
      commitSha,
      fetchMethod: 'tarball',
      files,
      totalFilesDiscovered,
      supportedFilesCount,
      skippedFiles,
      skippedBreakdown,
      fetchErrors,
      truncated,
      rateLimitRemaining,
      rateLimitResetAt,
    };
  } catch (tarErr) {
    // Re-throw fatal authorization/rate-limit/not-found errors directly
    if (
      tarErr instanceof GitHubApiError &&
      (tarErr.code === 'unauthorized' ||
        tarErr.code === 'rate_limited' ||
        tarErr.code === 'not_found' ||
        tarErr.code === 'forbidden')
    ) {
      throw tarErr;
    }

    // Fallback: recursive Git Trees API + bounded concurrency blob fetches
    onProgress?.({
      stage: 'discovering',
      message: `Archive download unavailable (${tarErr instanceof Error ? tarErr.message : 'fallback'}); reading Git tree...`,
      discovered: 0,
      fetched: 0,
      parsed: 0,
      skipped: 0,
      failed: 0,
      percent: 20,
    });

    const treeResp = await fetchWithTimeout(
      `https://api.github.com/repos/${fullName}/git/trees/${commitSha}?recursive=1`,
      {headers: ghHeaders(token)}
    );
    if (!treeResp.ok) {
      throw buildGitHubApiError(treeResp, `reading repository tree for ${fullName}`);
    }
    const treeRl = parseRateLimitHeaders(treeResp.headers);
    rateLimitRemaining = treeRl.remaining;
    rateLimitResetAt = treeRl.resetAt;

    const treeData = (await treeResp.json()) as {
      truncated?: boolean;
      tree: Array<{path: string; type: string; size?: number; sha: string}>;
    };

    const blobs = treeData.tree.filter((e) => e.type === 'blob');
    const totalFilesDiscovered = blobs.length;
    const files: Record<string, string> = {};
    const skippedFiles: SkippedFileInfo[] = [];
    const skippedBreakdown: Record<string, number> = {};
    const fetchErrors: Array<{filePath: string; error: string}> = [];
    let truncated = Boolean(treeData.truncated);
    let supportedFilesCount = 0;

    const recordSkip = (info: SkippedFileInfo) => {
      skippedBreakdown[info.reason] = (skippedBreakdown[info.reason] || 0) + 1;
      if (info.reason !== 'ignored_dir' && skippedFiles.length < MAX_STORED_SKIP_DETAILS) {
        skippedFiles.push(info);
      }
    };

    const toFetch: Array<{path: string; sha: string; size: number}> = [];
    for (const blob of blobs) {
      const safeRel = normalizeRepoRelativePath(blob.path);
      if (!safeRel) continue;
      const sz = blob.size ?? 0;
      const cls = classifyRepositoryFile(safeRel, sz, options?.ignoredFolders);
      if (!cls.include) {
        recordSkip({
          filePath: safeRel,
          reason: cls.reason || 'unsupported_language',
          detail: cls.detail,
          sizeBytes: sz,
        });
        continue;
      }
      supportedFilesCount += 1;
      if (toFetch.length >= MAX_SOURCE_FILES_HARD_CAP) {
        truncated = true;
        recordSkip({
          filePath: safeRel,
          reason: 'limit_exceeded',
          detail: `Exceeded maximum supported source file cap (${MAX_SOURCE_FILES_HARD_CAP})`,
          sizeBytes: sz,
        });
        continue;
      }
      toFetch.push({path: safeRel, sha: blob.sha, size: sz});
    }

    let rateLimitedStop = false;
    let cursor = 0;
    const CONCURRENCY = 6;
    const worker = async () => {
      while (cursor < toFetch.length && !rateLimitedStop) {
        const idx = cursor;
        cursor += 1;
        const item = toFetch[idx];
        try {
          const blobResp = await fetchWithTimeout(
            `https://api.github.com/repos/${fullName}/git/blobs/${item.sha}`,
            {headers: ghHeaders(token)}
          );
          const rl = parseRateLimitHeaders(blobResp.headers);
          rateLimitRemaining = rl.remaining;
          rateLimitResetAt = rl.resetAt;
          if (!blobResp.ok) {
            const apiErr = buildGitHubApiError(blobResp, `fetching ${item.path}`);
            if (apiErr.code === 'rate_limited') {
              rateLimitedStop = true;
              truncated = true;
            }
            fetchErrors.push({filePath: item.path, error: apiErr.message});
            recordSkip({
              filePath: item.path,
              reason: 'fetch_failed',
              detail: apiErr.message,
              sizeBytes: item.size,
            });
            continue;
          }
          const blobJson = (await blobResp.json()) as {content: string; encoding: string};
          if (blobJson.encoding === 'base64') {
            const rawBuf = Buffer.from(blobJson.content.replace(/\n/g, ''), 'base64');
            if (isLikelyBinaryBuffer(rawBuf)) {
              recordSkip({filePath: item.path, reason: 'binary_file', detail: 'Binary content detected'});
              continue;
            }
            files[item.path] = rawBuf.toString('utf-8');
          }
        } catch (err) {
          const msg = err instanceof Error ? err.message : String(err);
          fetchErrors.push({filePath: item.path, error: msg});
          recordSkip({filePath: item.path, reason: 'fetch_failed', detail: msg, sizeBytes: item.size});
        }
      }
    };

    await Promise.all(Array.from({length: Math.min(CONCURRENCY, Math.max(1, toFetch.length))}, () => worker()));

    if (rateLimitedStop && Object.keys(files).length === 0) {
      throw new GitHubApiError(
        `GitHub API rate limit exceeded while fetching blobs for ${fullName}.${
          rateLimitResetAt ? ` Resets at ${rateLimitResetAt}.` : ''
        }`,
        {status: 403, code: 'rate_limited', rateLimitRemaining, rateLimitResetAt}
      );
    }

    return {
      commitSha,
      fetchMethod: 'git_tree_fallback',
      files,
      totalFilesDiscovered,
      supportedFilesCount,
      skippedFiles,
      skippedBreakdown,
      fetchErrors,
      truncated,
      rateLimitRemaining,
      rateLimitResetAt,
    };
  }
}

export interface GitHubCommitDiffResult {
  status: 'ahead' | 'behind' | 'identical' | 'diverged';
  aheadBy: number;
  behindBy: number;
  totalCommits: number;
  addedFiles: string[];
  modifiedFiles: string[];
  removedFiles: string[];
  renamedFiles: Array<{from: string; to: string}>;
  truncated: boolean;
}

export async function fetchGitHubCommitDiff(
  fullName: string,
  baseSha: string,
  headSha: string,
  token?: string
): Promise<GitHubCommitDiffResult> {
  if (!OWNER_REPO_RE.test(fullName)) {
    throw new GitHubApiError('Invalid GitHub repository name.', {status: 400, code: 'invalid_repo'});
  }
  const resp = await fetchWithTimeout(
    `https://api.github.com/repos/${fullName}/compare/${encodeURIComponent(baseSha)}...${encodeURIComponent(headSha)}`,
    {headers: ghHeaders(token)}
  );
  if (!resp.ok) {
    throw buildGitHubApiError(resp, `comparing commits ${baseSha.slice(0, 7)}...${headSha.slice(0, 7)}`);
  }
  const data = (await resp.json()) as {
    status: 'ahead' | 'behind' | 'identical' | 'diverged';
    ahead_by: number;
    behind_by: number;
    total_commits: number;
    files?: Array<{
      filename: string;
      status: 'added' | 'removed' | 'modified' | 'renamed' | 'copied' | 'changed' | 'unchanged';
      previous_filename?: string;
    }>;
  };

  const addedFiles: string[] = [];
  const modifiedFiles: string[] = [];
  const removedFiles: string[] = [];
  const renamedFiles: Array<{from: string; to: string}> = [];

  for (const f of data.files || []) {
    const safeTo = normalizeRepoRelativePath(f.filename);
    if (!safeTo) continue;
    if (f.status === 'added' || f.status === 'copied') {
      addedFiles.push(safeTo);
    } else if (f.status === 'removed') {
      removedFiles.push(safeTo);
    } else if (f.status === 'renamed') {
      const safeFrom = f.previous_filename ? normalizeRepoRelativePath(f.previous_filename) : null;
      if (safeFrom) renamedFiles.push({from: safeFrom, to: safeTo});
      else modifiedFiles.push(safeTo);
    } else if (f.status === 'modified' || f.status === 'changed') {
      modifiedFiles.push(safeTo);
    }
  }

  return {
    status: data.status,
    aheadBy: data.ahead_by,
    behindBy: data.behind_by,
    totalCommits: data.total_commits,
    addedFiles,
    modifiedFiles,
    removedFiles,
    renamedFiles,
    // GitHub compare API caps returned file entries at 300
    truncated: (data.files?.length || 0) >= 300,
  };
}

export async function fetchGitHubFilesAtCommit(
  fullName: string,
  commitSha: string,
  paths: string[],
  token?: string
): Promise<{
  files: Record<string, string>;
  errors: Array<{filePath: string; error: string}>;
  rateLimitRemaining: number | null;
  rateLimitResetAt: string | null;
}> {
  const files: Record<string, string> = {};
  const errors: Array<{filePath: string; error: string}> = [];
  let rateLimitRemaining: number | null = null;
  let rateLimitResetAt: string | null = null;
  let cursor = 0;
  const CONCURRENCY = 6;

  const worker = async () => {
    while (cursor < paths.length) {
      const idx = cursor;
      cursor += 1;
      const relPath = paths[idx];
      const encoded = relPath.split('/').map(encodeURIComponent).join('/');
      try {
        const resp = await fetchWithTimeout(
          `https://api.github.com/repos/${fullName}/contents/${encoded}?ref=${encodeURIComponent(commitSha)}`,
          {headers: ghHeaders(token)}
        );
        const rl = parseRateLimitHeaders(resp.headers);
        rateLimitRemaining = rl.remaining;
        rateLimitResetAt = rl.resetAt;
        if (!resp.ok) {
          errors.push({filePath: relPath, error: buildGitHubApiError(resp, `fetching ${relPath}`).message});
          continue;
        }
        const json = (await resp.json()) as {content?: string; encoding?: string; size?: number};
        if ((json.size ?? 0) > MAX_SINGLE_SOURCE_FILE_BYTES) {
          errors.push({
            filePath: relPath,
            error: `File exceeds ${MAX_SINGLE_SOURCE_FILE_BYTES / 1024} KB limit`,
          });
          continue;
        }
        if (json.encoding === 'base64' && json.content) {
          const buf = Buffer.from(json.content.replace(/\n/g, ''), 'base64');
          if (!isLikelyBinaryBuffer(buf)) {
            files[relPath] = buf.toString('utf-8');
          }
        }
      } catch (err) {
        errors.push({filePath: relPath, error: err instanceof Error ? err.message : String(err)});
      }
    }
  };

  await Promise.all(Array.from({length: Math.min(CONCURRENCY, Math.max(1, paths.length))}, () => worker()));
  return {files, errors, rateLimitRemaining, rateLimitResetAt};
}

export async function fetchGitHubPullRequests(fullName: string, token?: string) {
  if (!OWNER_REPO_RE.test(fullName)) {
    throw new GitHubApiError('Invalid GitHub repository name.', {status: 400, code: 'invalid_repo'});
  }
  const resp = await fetchWithTimeout(`https://api.github.com/repos/${fullName}/pulls?state=open&per_page=15`, {
    headers: ghHeaders(token),
  });
  if (!resp.ok) {
    throw buildGitHubApiError(resp, `listing pull requests for ${fullName}`);
  }
  return (await resp.json()) as Array<{
    number: number;
    title: string;
    user: {login: string} | null;
    head: {ref: string};
    base: {ref: string};
    state: string;
  }>;
}

export async function fetchGitHubPullRequestDiff(fullName: string, prNumber: number, token?: string) {
  if (!OWNER_REPO_RE.test(fullName)) {
    throw new GitHubApiError('Invalid GitHub repository name.', {status: 400, code: 'invalid_repo'});
  }
  const resp = await fetchWithTimeout(`https://api.github.com/repos/${fullName}/pulls/${prNumber}`, {
    headers: {
      ...ghHeaders(token),
      Accept: 'application/vnd.github.v3.diff',
    },
  });
  if (!resp.ok) {
    throw buildGitHubApiError(resp, `fetching PR #${prNumber} diff for ${fullName}`);
  }
  return await resp.text();
}

export async function listAccessibleGitHubRepos(token: string) {
  const resp = await fetchWithTimeout('https://api.github.com/user/repos?sort=updated&per_page=30', {
    headers: ghHeaders(token),
  });
  if (!resp.ok) {
    throw buildGitHubApiError(resp, 'fetching user repositories');
  }
  return (await resp.json()) as Array<{
    full_name: string;
    description: string | null;
    default_branch: string;
    language: string | null;
    private: boolean;
    html_url: string;
  }>;
}

export interface ParsedDiffFileInfo {
  filePath: string;
  status: 'added' | 'modified' | 'deleted' | 'renamed';
  addedLines: number[];
  additions: number;
  deletions: number;
  rawSection: string;
}

export interface FilteredDiffResult {
  filteredDiff: string;
  keptFiles: string[];
  ignoredFiles: Array<{filePath: string; reason: SkipReason; detail?: string}>;
  parsedFiles: ParsedDiffFileInfo[];
}

export function parseDiffChangedFiles(diffText: string): ParsedDiffFileInfo[] {
  if (!diffText || !diffText.trim()) return [];
  const sections: string[] = [];
  const lines = diffText.split(/\r?\n/);
  let current: string[] = [];

  for (const line of lines) {
    if (line.startsWith('diff --git ') && current.length > 0) {
      sections.push(current.join('\n'));
      current = [line];
    } else {
      current.push(line);
    }
  }
  if (current.length > 0) sections.push(current.join('\n'));

  const results: ParsedDiffFileInfo[] = [];
  for (const sec of sections) {
    const secLines = sec.split('\n');
    let filePath = '';
    let oldPath = '';
    let status: ParsedDiffFileInfo['status'] = 'modified';
    let additions = 0;
    let deletions = 0;
    const addedLines: number[] = [];
    let currentNewLine = 0;
    let inHunk = false;

    for (const ln of secLines) {
      if (ln.startsWith('new file mode')) {
        status = 'added';
      } else if (ln.startsWith('deleted file mode')) {
        status = 'deleted';
      } else if (ln.startsWith('rename from ')) {
        status = 'renamed';
        oldPath = ln.slice('rename from '.length).trim();
      } else if (ln.startsWith('rename to ')) {
        filePath = ln.slice('rename to '.length).trim();
      } else if (ln.startsWith('--- ')) {
        const raw = ln.slice(4).trim();
        if (raw !== '/dev/null') oldPath = raw.replace(/^a\//, '');
      } else if (ln.startsWith('+++ ')) {
        const raw = ln.slice(4).trim();
        if (raw !== '/dev/null') {
          filePath = raw.replace(/^b\//, '');
        } else {
          status = 'deleted';
          if (!filePath && oldPath) filePath = oldPath;
        }
      } else if (ln.startsWith('@@ ')) {
        inHunk = true;
        const m = /\+(\d+)(?:,\d+)?/.exec(ln);
        currentNewLine = m ? Number.parseInt(m[1], 10) : 1;
      } else if (inHunk) {
        if (ln.startsWith('+') && !ln.startsWith('+++')) {
          additions += 1;
          addedLines.push(currentNewLine);
          currentNewLine += 1;
        } else if (ln.startsWith('-') && !ln.startsWith('---')) {
          deletions += 1;
        } else if (ln.startsWith(' ')) {
          currentNewLine += 1;
        }
      }
    }

    if (!filePath && secLines[0]?.startsWith('diff --git ')) {
      const m = /^diff --git a\/(.+?) b\/(.+)$/.exec(secLines[0]);
      if (m) filePath = m[2];
    }

    const safePath = filePath ? normalizeRepoRelativePath(filePath) : null;
    if (!safePath) continue;
    results.push({
      filePath: safePath,
      status,
      addedLines,
      additions,
      deletions,
      rawSection: sec,
    });
  }
  return results;
}

export function shouldIgnorePrFile(
  relPath: string,
  extraIgnoredDirs?: Iterable<string>
): {ignore: boolean; reason?: SkipReason; detail?: string} {
  const safePath = normalizeRepoRelativePath(relPath);
  if (!safePath) {
    return {ignore: true, reason: 'ignored_dir', detail: 'Invalid or traversal file path rejected'};
  }
  const ignored = new Set<string>(DEFAULT_IGNORED_DIRS);
  if (extraIgnoredDirs) {
    for (const raw of extraIgnoredDirs) {
      const cleaned = raw.trim().replace(/^\/+|\/+$/g, '');
      if (cleaned) ignored.add(cleaned);
    }
  }

  const segments = safePath.split('/');
  const dirSegments = segments.slice(0, -1);
  const fileName = segments[segments.length - 1] || '';
  const lowerName = fileName.toLowerCase();

  for (const seg of dirSegments) {
    if (ignored.has(seg) || seg.endsWith('.egg-info')) {
      return {ignore: true, reason: 'ignored_dir', detail: `Excluded directory: ${seg}`};
    }
  }

  for (const entry of ignored) {
    if (entry.includes('/') && (safePath === entry || safePath.startsWith(`${entry}/`))) {
      return {ignore: true, reason: 'ignored_dir', detail: `Excluded path prefix: ${entry}`};
    }
  }

  if (
    lowerName === '.env' ||
    lowerName.startsWith('.env.') ||
    lowerName.endsWith('.pem') ||
    lowerName.endsWith('.key') ||
    lowerName === 'id_rsa' ||
    lowerName === 'id_ed25519'
  ) {
    return {ignore: true, reason: 'sensitive_file', detail: 'Skipped sensitive environment/key file'};
  }

  if (IGNORED_LOCKFILES.has(lowerName)) {
    return {ignore: true, reason: 'ignored_lockfile', detail: 'Dependency lockfile excluded'};
  }

  if (
    lowerName.endsWith('.min.js') ||
    lowerName.endsWith('.min.css') ||
    lowerName.endsWith('.bundle.js') ||
    lowerName.endsWith('.js.map') ||
    lowerName.endsWith('.d.ts.map')
  ) {
    return {ignore: true, reason: 'ignored_minified', detail: 'Minified or sourcemap bundle excluded'};
  }

  return {ignore: false};
}

export function filterDiffByIgnoredDirs(
  diffText: string,
  extraIgnoredDirs?: Iterable<string>
): FilteredDiffResult {
  const parsed = parseDiffChangedFiles(diffText);
  const keptSections: string[] = [];
  const keptFiles: string[] = [];
  const ignoredFiles: FilteredDiffResult['ignoredFiles'] = [];
  const keptParsed: ParsedDiffFileInfo[] = [];

  for (const info of parsed) {
    const check = shouldIgnorePrFile(info.filePath, extraIgnoredDirs);
    if (check.ignore) {
      ignoredFiles.push({
        filePath: info.filePath,
        reason: check.reason || 'ignored_dir',
        detail: check.detail,
      });
    } else {
      keptSections.push(info.rawSection);
      keptFiles.push(info.filePath);
      keptParsed.push(info);
    }
  }

  return {
    filteredDiff: keptSections.join('\n'),
    keptFiles,
    ignoredFiles,
    parsedFiles: keptParsed,
  };
}

export function computeReviewCommentFingerprint(
  repoFullName: string,
  prNumber: number,
  filePath: string,
  line: number,
  issue: string
): string {
  const normalizedIssue = issue
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, ' ')
    .trim()
    .slice(0, 160);
  const safePath = normalizeRepoRelativePath(filePath) || filePath.trim();
  const payload = `${repoFullName.toLowerCase()}|#${prNumber}|${safePath}|L${Math.max(0, Number(line) || 0)}|${normalizedIssue}`;
  return crypto.createHash('sha256').update(payload, 'utf-8').digest('hex');
}

export interface GitHubPrReviewComment {
  id: number;
  path: string;
  line: number | null;
  original_line?: number | null;
  body: string;
  commit_id?: string;
}

export async function fetchGitHubPullRequestComments(
  fullName: string,
  prNumber: number,
  token?: string
): Promise<GitHubPrReviewComment[]> {
  if (!OWNER_REPO_RE.test(fullName)) {
    throw new GitHubApiError('Invalid GitHub repository name.', {status: 400, code: 'invalid_repo'});
  }
  const resp = await fetchWithTimeout(
    `https://api.github.com/repos/${fullName}/pulls/${prNumber}/comments?per_page=100`,
    {headers: ghHeaders(token)}
  );
  if (!resp.ok) {
    throw buildGitHubApiError(resp, `fetching review comments for PR #${prNumber} on ${fullName}`);
  }
  return (await resp.json()) as GitHubPrReviewComment[];
}

export interface PublishPrCommentInput {
  path: string;
  line: number;
  body: string;
  fingerprint: string;
}

export type PublicationStatus =
  | 'published'
  | 'dry_run_no_token'
  | 'no_new_comments'
  | 'rate_limited'
  | 'failed';

export interface PublishPrReviewResult {
  status: PublicationStatus;
  publishedCount: number;
  attempts: number;
  reviewId: number | null;
  htmlUrl: string | null;
  error: string | null;
  errorCode: GitHubErrorCode | null;
  httpStatus: number | null;
  rateLimitRemaining: number | null;
  rateLimitResetAt: string | null;
  retryAfterSeconds: number | null;
}

export async function postGitHubPullRequestReview(opts: {
  fullName: string;
  prNumber: number;
  commitSha?: string;
  summary: string;
  comments: PublishPrCommentInput[];
  token?: string;
  maxRetries?: number;
  baseDelayMs?: number;
  fetchImpl?: typeof fetch;
  sleepImpl?: (ms: number) => Promise<void>;
}): Promise<PublishPrReviewResult> {
  const {
    fullName,
    prNumber,
    commitSha,
    summary,
    comments,
    token,
    maxRetries = 2,
    baseDelayMs = 250,
    fetchImpl = fetch,
    sleepImpl = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms)),
  } = opts;

  if (!OWNER_REPO_RE.test(fullName)) {
    return {
      status: 'failed',
      publishedCount: 0,
      attempts: 0,
      reviewId: null,
      htmlUrl: null,
      error: 'Invalid GitHub repository name.',
      errorCode: 'invalid_repo',
      httpStatus: 400,
      rateLimitRemaining: null,
      rateLimitResetAt: null,
      retryAfterSeconds: null,
    };
  }

  if (comments.length === 0) {
    return {
      status: 'no_new_comments',
      publishedCount: 0,
      attempts: 0,
      reviewId: null,
      htmlUrl: null,
      error: null,
      errorCode: null,
      httpStatus: null,
      rateLimitRemaining: null,
      rateLimitResetAt: null,
      retryAfterSeconds: null,
    };
  }

  if (!token || !token.trim()) {
    return {
      status: 'dry_run_no_token',
      publishedCount: 0,
      attempts: 0,
      reviewId: null,
      htmlUrl: null,
      error: 'GITHUB_TOKEN is not configured on the server; review comments recorded locally without calling GitHub API.',
      errorCode: null,
      httpStatus: null,
      rateLimitRemaining: null,
      rateLimitResetAt: null,
      retryAfterSeconds: null,
    };
  }

  const bodyPayload: Record<string, unknown> = {
    event: 'COMMENT',
    body: summary,
    comments: comments.map((c) => ({
      path: c.path,
      line: Math.max(1, c.line),
      side: 'RIGHT',
      body: c.body,
    })),
  };
  if (commitSha && /^[0-9a-f]{7,40}$/i.test(commitSha)) {
    bodyPayload.commit_id = commitSha;
  }

  const url = `https://api.github.com/repos/${fullName}/pulls/${prNumber}/reviews`;
  let lastErr: GitHubApiError | null = null;
  let attempts = 0;

  for (let attempt = 0; attempt <= maxRetries; attempt++) {
    attempts = attempt + 1;
    try {
      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), 20_000);
      let resp: Response;
      try {
        resp = await fetchImpl(url, {
          method: 'POST',
          headers: {
            ...ghHeaders(token),
            'Content-Type': 'application/json',
          },
          body: JSON.stringify(bodyPayload),
          signal: controller.signal,
        });
      } finally {
        clearTimeout(timer);
      }

      const rl = parseRateLimitHeaders(resp.headers);
      if (resp.ok) {
        let data: {id?: number; html_url?: string} = {};
        try {
          data = (await resp.json()) as {id?: number; html_url?: string};
        } catch {
          data = {};
        }
        return {
          status: 'published',
          publishedCount: comments.length,
          attempts,
          reviewId: typeof data.id === 'number' ? data.id : null,
          htmlUrl: typeof data.html_url === 'string' ? data.html_url : null,
          error: null,
          errorCode: null,
          httpStatus: resp.status,
          rateLimitRemaining: rl.remaining,
          rateLimitResetAt: rl.resetAt,
          retryAfterSeconds: rl.retryAfter,
        };
      }

      const apiErr = buildGitHubApiError(resp, `publishing review on PR #${prNumber} for ${fullName}`);
      lastErr = apiErr;
      const retryable =
        apiErr.code === 'rate_limited' || resp.status === 502 || resp.status === 503 || resp.status === 504;

      if (retryable && attempt < maxRetries) {
        const retryMs =
          apiErr.retryAfterSeconds !== null && apiErr.retryAfterSeconds >= 0
            ? Math.min(apiErr.retryAfterSeconds * 1000, 10_000)
            : baseDelayMs * 2 ** attempt;
        await sleepImpl(retryMs);
        continue;
      }

      return {
        status: apiErr.code === 'rate_limited' ? 'rate_limited' : 'failed',
        publishedCount: 0,
        attempts,
        reviewId: null,
        htmlUrl: null,
        error: apiErr.message,
        errorCode: apiErr.code,
        httpStatus: apiErr.status,
        rateLimitRemaining: apiErr.rateLimitRemaining,
        rateLimitResetAt: apiErr.rateLimitResetAt,
        retryAfterSeconds: apiErr.retryAfterSeconds,
      };
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      lastErr = new GitHubApiError(`Network error publishing review: ${msg}`, {
        status: 502,
        code: 'network_error',
      });
      if (attempt < maxRetries) {
        await sleepImpl(baseDelayMs * 2 ** attempt);
        continue;
      }
    }
  }

  return {
    status: lastErr?.code === 'rate_limited' ? 'rate_limited' : 'failed',
    publishedCount: 0,
    attempts,
    reviewId: null,
    htmlUrl: null,
    error: lastErr?.message || 'Unknown error publishing GitHub review.',
    errorCode: lastErr?.code || 'api_error',
    httpStatus: lastErr?.status ?? null,
    rateLimitRemaining: lastErr?.rateLimitRemaining ?? null,
    rateLimitResetAt: lastErr?.rateLimitResetAt ?? null,
    retryAfterSeconds: lastErr?.retryAfterSeconds ?? null,
  };
}

