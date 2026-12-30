import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {
  computeReviewCommentFingerprint,
  filterDiffByIgnoredDirs,
  postGitHubPullRequestReview,
  verifyGitHubWebhookSignature,
} from '../github.ts';
import {handleGitHubPullRequestWebhook} from '../githubWebhookPipeline.ts';
import {type DataStore, getOrCreateSettings, makeId, nowIso} from '../store.ts';
import {initTreeSitter, parseWithTreeSitter} from '../treeSitterParser.ts';

function signWebhook(bodyObj: Record<string, unknown>, secret: string): {raw: Buffer; sig: string} {
  const raw = Buffer.from(JSON.stringify(bodyObj), 'utf-8');
  const sig = 'sha256=' + crypto.createHmac('sha256', secret).update(raw).digest('hex');
  return {raw, sig};
}

function sha256File(filePath: string): string {
  return crypto.createHash('sha256').update(fs.readFileSync(filePath)).digest('hex');
}

function sha256Text(text: string): string {
  return crypto.createHash('sha256').update(text, 'utf-8').digest('hex');
}

function makeTempStore(): {store: DataStore; saveStoreFn: (s: DataStore) => void; tmpDir: string; storeFile: string} {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'codesarthi-task8-'));
  const storeFile = path.join(tmpDir, 'store.json');
  const ts = nowIso();
  const userId = 'usr_task8_test';
  const store: DataStore = {
    users: [
      {
        id: userId,
        email: 'task8@example.com',
        fullName: 'Task 8 Tester',
        passwordHash: 'not-used',
        role: 'developer',
        githubUsername: 'task8-tester',
        githubConnected: true,
        createdAt: ts,
        updatedAt: ts,
      },
    ],
    repositories: [],
    pullRequests: [],
    reviewSessions: [],
    findings: [],
    patches: [],
    datasets: [],
    models: [],
    trainingJobs: [],
    evaluationRuns: [],
    developerRatings: [],
    activityLogs: [],
    settings: [],
    webhookDeliveries: [],
    publishedPrComments: [],
  };
  const settings = getOrCreateSettings(store, userId);
  settings.ignoredFolders = ['.git', '.venv', 'venv', '__pycache__', 'node_modules', 'dist', 'build', 'generated'];
  settings.minSeverity = 'low';
  settings.minConfidence = 0.5;
  settings.maxTokens = 4096;

  const saveStoreFn = (s: DataStore) => {
    fs.writeFileSync(storeFile, JSON.stringify(s, null, 2), 'utf-8');
  };
  return {store, saveStoreFn, tmpDir, storeFile};
}

async function seedRepo(store: DataStore, fullName: string, files: Record<string, string>) {
  const ts = nowIso();
  const ownerId = store.users[0].id;
  const fileHashes: Record<string, string> = {};
  const chunks = [];
  for (const [fp, content] of Object.entries(files)) {
    fileHashes[fp] = sha256Text(content);
    const parsed = await parseWithTreeSitter(fp, content, 'base001');
    for (const ch of parsed.chunks) {
      chunks.push({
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
      });
    }
  }
  const repo = {
    id: makeId('repo'),
    ownerId,
    fullName,
    description: 'Isolated Task 8 replay test repository',
    defaultBranch: 'main',
    sourceType: 'github' as const,
    repoUrl: `https://github.com/${fullName}`,
    languages: {python: 1},
    lastCommitSha: 'base001',
    indexingStatus: 'indexed' as const,
    lastScannedAt: ts,
    stats: {
      totalFiles: Object.keys(files).length,
      pythonFiles: Object.keys(files).filter((f) => f.endsWith('.py')).length,
      totalChunks: chunks.length,
      totalFunctions: chunks.length,
      totalClasses: 0,
      graphNodes: chunks.length,
      graphEdges: 0,
    },
    fileHashes,
    filesContent: {...files},
    indexedFiles: [],
    chunks,
    graph: {nodes: [], edges: []},
    createdAt: ts,
    updatedAt: ts,
  };
  store.repositories.push(repo);
  return repo;
}

async function run() {
  const tsInit = await initTreeSitter();
  assert.equal(tsInit.available, true, 'Tree-sitter WASM must be available');

  const frozenPath = path.resolve(process.cwd(), 'codesarthi/training/data/prepared/test.jsonl');
  const frozenBefore = sha256File(frozenPath);

  const liveStorePath = path.resolve(process.cwd(), '.codesarthi_data/store.json');
  const liveStoreBefore = fs.existsSync(liveStorePath) ? sha256File(liveStorePath) : null;

  const {store, saveStoreFn, tmpDir} = makeTempStore();
  const secret = 'task8_test_webhook_secret_do_not_use_in_prod';
  const indexDir = path.join(tmpDir, 'empty_faiss');
  fs.mkdirSync(indexDir, {recursive: true});

  const replaySummaries: Array<Record<string, unknown>> = [];

  try {
    // 1. HMAC-SHA256 signature verification
    const probePayload = {action: 'opened', repository: {full_name: 'acme-unseen/billing-api'}};
    const {raw: probeRaw, sig: probeSig} = signWebhook(probePayload, secret);
    assert.equal(verifyGitHubWebhookSignature(probeRaw, probeSig, secret), true);
    assert.equal(verifyGitHubWebhookSignature(probeRaw, 'sha256=deadbeef', secret), false);
    assert.equal(verifyGitHubWebhookSignature(probeRaw, undefined, secret), false);
    assert.equal(verifyGitHubWebhookSignature(probeRaw, probeSig, 'wrong_secret'), false);
    console.log('PASS 1/8: HMAC-SHA256 webhook signature verification');

    // 2. Ignored directory & sensitive file diff filter
    const noisyDiff = [
      'diff --git a/src/app.py b/src/app.py',
      '--- a/src/app.py',
      '+++ b/src/app.py',
      '@@ -1,2 +1,3 @@',
      ' def f():',
      '+    return 1',
      'diff --git a/node_modules/pkg/evil.js b/node_modules/pkg/evil.js',
      '--- a/node_modules/pkg/evil.js',
      '+++ b/node_modules/pkg/evil.js',
      '@@ -1,1 +1,1 @@',
      '+eval(userInput)',
      'diff --git a/.env.production b/.env.production',
      '--- a/.env.production',
      '+++ b/.env.production',
      '@@ -0,0 +1,1 @@',
      '+SECRET_KEY=placeholder',
    ].join('\n');
    const filteredCheck = filterDiffByIgnoredDirs(noisyDiff, ['generated']);
    assert.deepEqual(filteredCheck.keptFiles, ['src/app.py']);
    assert.equal(filteredCheck.ignoredFiles.length, 2);
    assert.equal(filteredCheck.ignoredFiles.some((f) => f.reason === 'ignored_dir'), true);
    assert.equal(filteredCheck.ignoredFiles.some((f) => f.reason === 'sensitive_file'), true);
    console.log('PASS 2/8: Ignored directory and sensitive file diff filtering');

    // 3. Unseen PR #1 (opened): Python SQL injection + clean parameterized helper + ignored node_modules/.env
    const pr1InvoicePy = [
      'def lookup_invoice(cursor, raw_email: str):',
      '    email = raw_email.strip().lower()',
      '    cursor.execute(f"SELECT id, total FROM invoices WHERE email = \'{email}\'")',
      '    return cursor.fetchall()',
      '',
    ].join('\n');
    const pr1HelperPy = [
      'def normalize_email(raw_email: str) -> str:',
      '    return raw_email.strip().lower()',
      '',
      'def lookup_account_safe(cursor, raw_email: str):',
      '    email = normalize_email(raw_email)',
      '    cursor.execute("SELECT id, email FROM accounts WHERE email = ?", (email,))',
      '    return cursor.fetchone()',
      '',
    ].join('\n');
    await seedRepo(store, 'acme-unseen/billing-api', {
      'src/billing/invoices.py': 'def lookup_invoice(cursor, raw_email: str):\n    return []\n',
      'src/billing/helpers.py': pr1HelperPy,
    });
    const pr1Diff = [
      'diff --git a/src/billing/invoices.py b/src/billing/invoices.py',
      '--- a/src/billing/invoices.py',
      '+++ b/src/billing/invoices.py',
      '@@ -1,2 +1,4 @@',
      ' def lookup_invoice(cursor, raw_email: str):',
      '+    email = raw_email.strip().lower()',
      '+    cursor.execute(f"SELECT id, total FROM invoices WHERE email = \'{email}\'")',
      '+    return cursor.fetchall()',
      'diff --git a/src/billing/helpers.py b/src/billing/helpers.py',
      '--- a/src/billing/helpers.py',
      '+++ b/src/billing/helpers.py',
      '@@ -1,7 +1,7 @@',
      ' def normalize_email(raw_email: str) -> str:',
      '     return raw_email.strip().lower()',
      ' def lookup_account_safe(cursor, raw_email: str):',
      '     email = normalize_email(raw_email)',
      '+    cursor.execute("SELECT id, email FROM accounts WHERE email = ?", (email,))',
      '     return cursor.fetchone()',
      'diff --git a/node_modules/vendor-lib/index.js b/node_modules/vendor-lib/index.js',
      '--- a/node_modules/vendor-lib/index.js',
      '+++ b/node_modules/vendor-lib/index.js',
      '@@ -0,0 +1,1 @@',
      '+export const run = (s) => eval(s);',
      'diff --git a/.env.production b/.env.production',
      '--- a/.env.production',
      '+++ b/.env.production',
      '@@ -0,0 +1,1 @@',
      '+API_KEY=redacted_placeholder',
    ].join('\n');
    const pr1Payload = {
      action: 'opened',
      repository: {full_name: 'acme-unseen/billing-api'},
      pull_request: {
        number: 101,
        title: 'Add invoice lookup endpoint',
        user: {login: 'dev-alice'},
        head: {ref: 'feat/invoice-lookup', sha: '1111111111111111111111111111111111111111'},
        base: {ref: 'main', sha: '0000000000000000000000000000000000000001'},
      },
      _replay: true,
      _replay_diff: pr1Diff,
      _replay_files: {
        'src/billing/invoices.py': pr1InvoicePy,
        'src/billing/helpers.py': pr1HelperPy,
        'node_modules/vendor-lib/index.js': 'export const run = (s) => eval(s);\n',
      },
    };
    const {raw: pr1Raw, sig: pr1Sig} = signWebhook(pr1Payload, secret);
    assert.equal(verifyGitHubWebhookSignature(pr1Raw, pr1Sig, secret), true);
    const pr1Res = await handleGitHubPullRequestWebhook({
      store,
      saveStoreFn,
      event: 'pull_request',
      deliveryId: 'dlv-task8-pr101-opened',
      payload: pr1Payload,
      isReplay: true,
      indexDir,
    });
    assert.equal(pr1Res.status, 'processed');
    assert.equal(pr1Res.eventSource, 'signed_webhook_replay');
    assert.equal(pr1Res.ignoredFiles.length, 2, 'node_modules and .env.production must be ignored');
    assert.equal(pr1Res.findings.some((f) => f.filePath === 'src/billing/invoices.py' && /sql/i.test(f.title + f.defectType)), true, 'PR #101 must catch SQL injection');
    const pr1Fp = pr1Res.findings.filter((f) => f.filePath === 'src/billing/helpers.py');
    assert.equal(pr1Fp.length, 0, 'Clean parameterized helper must have 0 false positives');
    assert.equal(pr1Res.publication?.status, 'dry_run_no_token');
    assert.equal(pr1Res.patchApprovalRequired, true);
    assert.equal(pr1Res.incrementalIndexing.reparsedFiles.includes('src/billing/invoices.py'), true);
    assert.equal(pr1Res.incrementalIndexing.reusedFiles.includes('src/billing/helpers.py'), true);
    replaySummaries.push({
      repository: 'acme-unseen/billing-api',
      pr_number: 101,
      action: 'opened',
      event_source: pr1Res.eventSource,
      files_reviewed: pr1Res.filesReviewed,
      ignored_files: pr1Res.ignoredFiles.map((f) => f.filePath),
      reparsed_files: pr1Res.incrementalIndexing.reparsedFiles,
      reused_files: pr1Res.incrementalIndexing.reusedFiles,
      findings_count: pr1Res.findings.length,
      findings: pr1Res.findings.map((f) => ({file: f.filePath, line: f.line, severity: f.severity, issue: f.title, evidence: f.evidence})),
      false_positives: pr1Fp.length,
      dropped_noise_count: pr1Res.droppedNoiseCount,
      duplicate_comments_skipped: pr1Res.duplicateCommentsSkipped,
      duration_ms: pr1Res.durationMs,
      publication_status: pr1Res.publication?.status,
      patch_approval_required: pr1Res.patchApprovalRequired,
    });
    console.log(`PASS 3/8: Unseen PR #101 (opened) — ${pr1Res.findings.length} finding(s), ${pr1Fp.length} FP, ${pr1Res.ignoredFiles.length} ignored, ${pr1Res.durationMs} ms`);

    // 4. Unseen PR #2 (synchronize): React/TSX XSS + safe DOMPurify control + unchanged file reused
    const pr2BadTsx = [
      'export function CommentCard({ html }: { html: string }) {',
      '  return <div dangerouslySetInnerHTML={{ __html: html }} />;',
      '}',
      '',
    ].join('\n');
    const pr2SafeTsx = [
      "import DOMPurify from 'dompurify';",
      'export function SafeBadge({ label }: { label: string }) {',
      '  return <span dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(label) }} />;',
      '}',
      '',
    ].join('\n');
    const pr2UnchangedTs = 'export function formatTitle(s: string) { return s.trim(); }\n';
    await seedRepo(store, 'acme-unseen/web-portal', {
      'src/components/CommentCard.tsx': 'export function CommentCard() { return null; }\n',
      'src/components/SafeBadge.tsx': pr2SafeTsx,
      'src/utils/format.ts': pr2UnchangedTs,
    });
    const pr2Diff = [
      'diff --git a/src/components/CommentCard.tsx b/src/components/CommentCard.tsx',
      '--- a/src/components/CommentCard.tsx',
      '+++ b/src/components/CommentCard.tsx',
      '@@ -1,1 +1,3 @@',
      '+export function CommentCard({ html }: { html: string }) {',
      '+  return <div dangerouslySetInnerHTML={{ __html: html }} />;',
      '+}',
      'diff --git a/src/components/SafeBadge.tsx b/src/components/SafeBadge.tsx',
      '--- a/src/components/SafeBadge.tsx',
      '+++ b/src/components/SafeBadge.tsx',
      '@@ -1,4 +1,4 @@',
      " import DOMPurify from 'dompurify';",
      ' export function SafeBadge({ label }: { label: string }) {',
      '+  return <span dangerouslySetInnerHTML={{ __html: DOMPurify.sanitize(label) }} />;',
      ' }',
      'diff --git a/src/utils/format.ts b/src/utils/format.ts',
      '--- a/src/utils/format.ts',
      '+++ b/src/utils/format.ts',
      '@@ -1,1 +1,1 @@',
      ' export function formatTitle(s: string) { return s.trim(); }',
    ].join('\n');
    const pr2Payload = {
      action: 'synchronize',
      repository: {full_name: 'acme-unseen/web-portal'},
      pull_request: {
        number: 202,
        title: 'Render comment body HTML',
        user: {login: 'dev-bob'},
        head: {ref: 'feat/comment-html', sha: '2222222222222222222222222222222222222222'},
        base: {ref: 'main', sha: '0000000000000000000000000000000000000002'},
      },
      _replay: true,
      _replay_diff: pr2Diff,
      _replay_files: {
        'src/components/CommentCard.tsx': pr2BadTsx,
        'src/components/SafeBadge.tsx': pr2SafeTsx,
        'src/utils/format.ts': pr2UnchangedTs,
      },
    };
    const {raw: pr2Raw, sig: pr2Sig} = signWebhook(pr2Payload, secret);
    assert.equal(verifyGitHubWebhookSignature(pr2Raw, pr2Sig, secret), true);
    const pr2Res = await handleGitHubPullRequestWebhook({
      store,
      saveStoreFn,
      event: 'pull_request',
      deliveryId: 'dlv-task8-pr202-sync',
      payload: pr2Payload,
      isReplay: true,
      indexDir,
    });
    assert.equal(pr2Res.status, 'processed');
    assert.equal(pr2Res.findings.some((f) => f.filePath === 'src/components/CommentCard.tsx' && /xss|dangerously/i.test(f.title + f.defectType + f.evidence)), true, 'PR #202 must catch XSS');
    const pr2Fp = pr2Res.findings.filter((f) => f.filePath !== 'src/components/CommentCard.tsx');
    assert.equal(pr2Fp.length, 0, 'DOMPurify-sanitized component and unchanged helper must have 0 FP');
    assert.equal(pr2Res.incrementalIndexing.reparsedFiles.includes('src/components/CommentCard.tsx'), true);
    assert.equal(pr2Res.incrementalIndexing.reusedFiles.includes('src/utils/format.ts'), true);
    replaySummaries.push({
      repository: 'acme-unseen/web-portal',
      pr_number: 202,
      action: 'synchronize',
      event_source: pr2Res.eventSource,
      files_reviewed: pr2Res.filesReviewed,
      ignored_files: pr2Res.ignoredFiles.map((f) => f.filePath),
      reparsed_files: pr2Res.incrementalIndexing.reparsedFiles,
      reused_files: pr2Res.incrementalIndexing.reusedFiles,
      findings_count: pr2Res.findings.length,
      findings: pr2Res.findings.map((f) => ({file: f.filePath, line: f.line, severity: f.severity, issue: f.title, evidence: f.evidence})),
      false_positives: pr2Fp.length,
      dropped_noise_count: pr2Res.droppedNoiseCount,
      duplicate_comments_skipped: pr2Res.duplicateCommentsSkipped,
      duration_ms: pr2Res.durationMs,
      publication_status: pr2Res.publication?.status,
      patch_approval_required: pr2Res.patchApprovalRequired,
    });
    console.log(`PASS 4/8: Unseen PR #202 (synchronize) — ${pr2Res.findings.length} finding(s), ${pr2Fp.length} FP, incremental reused ${pr2Res.incrementalIndexing.reusedFiles.length}, ${pr2Res.durationMs} ms`);

    // 5. Unseen PR #3 (reopened): bare except: + clean SHA-256 ETag helper + duplicate delivery + duplicate comment fingerprint dedup
    const pr3JobsPy = [
      'def run_sync_job(client, job_id: str) -> bool:',
      '    try:',
      '        client.dispatch(job_id)',
      '        return True',
      '    except:',
      '        pass',
      '    return False',
      '',
    ].join('\n');
    const pr3EtagPy = [
      'import hashlib',
      '',
      'def build_etag(body: bytes) -> str:',
      '    return hashlib.sha256(body).hexdigest()',
      '',
    ].join('\n');
    await seedRepo(store, 'acme-unseen/ingest-worker', {
      'src/worker/jobs.py': 'def run_sync_job(client, job_id: str) -> bool:\n    return True\n',
      'src/worker/etag.py': pr3EtagPy,
    });
    const pr3Diff = [
      'diff --git a/src/worker/jobs.py b/src/worker/jobs.py',
      '--- a/src/worker/jobs.py',
      '+++ b/src/worker/jobs.py',
      '@@ -1,2 +1,7 @@',
      ' def run_sync_job(client, job_id: str) -> bool:',
      '+    try:',
      '+        client.dispatch(job_id)',
      '+        return True',
      '+    except:',
      '+        pass',
      '+    return False',
      'diff --git a/src/worker/etag.py b/src/worker/etag.py',
      '--- a/src/worker/etag.py',
      '+++ b/src/worker/etag.py',
      '@@ -1,4 +1,4 @@',
      ' import hashlib',
      ' def build_etag(body: bytes) -> str:',
      '+    return hashlib.sha256(body).hexdigest()',
    ].join('\n');
    const pr3Payload = {
      action: 'reopened',
      repository: {full_name: 'acme-unseen/ingest-worker'},
      pull_request: {
        number: 303,
        title: 'Retry sync job dispatch',
        user: {login: 'dev-carol'},
        head: {ref: 'fix/sync-job', sha: '3333333333333333333333333333333333333333'},
        base: {ref: 'main', sha: '0000000000000000000000000000000000000003'},
      },
      _replay: true,
      _replay_diff: pr3Diff,
      _replay_files: {
        'src/worker/jobs.py': pr3JobsPy,
        'src/worker/etag.py': pr3EtagPy,
      },
    };
    const pr3Res1 = await handleGitHubPullRequestWebhook({
      store,
      saveStoreFn,
      event: 'pull_request',
      deliveryId: 'dlv-task8-pr303-reopened',
      payload: pr3Payload,
      isReplay: true,
      indexDir,
    });
    assert.equal(pr3Res1.status, 'processed');
    assert.equal(pr3Res1.findings.some((f) => f.filePath === 'src/worker/jobs.py' && /except|swallow/i.test(f.title + f.defectType + f.reason)), true, 'PR #303 must catch bare except');
    const pr3Fp = pr3Res1.findings.filter((f) => f.filePath === 'src/worker/etag.py');
    assert.equal(pr3Fp.length, 0, 'SHA-256 ETag helper must have 0 FP');

    // Exact same delivery ID replayed -> skipped immediately as duplicate_delivery
    const pr3DupDelivery = await handleGitHubPullRequestWebhook({
      store,
      saveStoreFn,
      event: 'pull_request',
      deliveryId: 'dlv-task8-pr303-reopened',
      payload: pr3Payload,
      isReplay: true,
      indexDir,
    });
    assert.equal(pr3DupDelivery.status, 'duplicate_delivery');
    assert.equal(pr3DupDelivery.duplicateDelivery, true);

    // Different delivery ID with identical diff/lines -> comment fingerprint prevents duplicate comments
    const pr3NewDeliverySameDiff = await handleGitHubPullRequestWebhook({
      store,
      saveStoreFn,
      event: 'pull_request',
      deliveryId: 'dlv-task8-pr303-sync-repeat',
      payload: {...pr3Payload, action: 'synchronize'},
      isReplay: true,
      indexDir,
    });
    assert.equal(pr3NewDeliverySameDiff.status, 'processed');
    assert.equal(pr3NewDeliverySameDiff.duplicateCommentsSkipped >= 1, true, 'Duplicate comment must be skipped via SHA-256 fingerprint');
    assert.equal(pr3NewDeliverySameDiff.publication?.status, 'no_new_comments');

    replaySummaries.push({
      repository: 'acme-unseen/ingest-worker',
      pr_number: 303,
      action: 'reopened',
      event_source: pr3Res1.eventSource,
      files_reviewed: pr3Res1.filesReviewed,
      ignored_files: pr3Res1.ignoredFiles.map((f) => f.filePath),
      reparsed_files: pr3Res1.incrementalIndexing.reparsedFiles,
      reused_files: pr3Res1.incrementalIndexing.reusedFiles,
      findings_count: pr3Res1.findings.length,
      findings: pr3Res1.findings.map((f) => ({file: f.filePath, line: f.line, severity: f.severity, issue: f.title, evidence: f.evidence})),
      false_positives: pr3Fp.length,
      dropped_noise_count: pr3Res1.droppedNoiseCount,
      duplicate_delivery_rejected: pr3DupDelivery.duplicateDelivery,
      duplicate_comments_skipped_on_repeat: pr3NewDeliverySameDiff.duplicateCommentsSkipped,
      duration_ms: pr3Res1.durationMs,
      publication_status: pr3Res1.publication?.status,
      patch_approval_required: pr3Res1.patchApprovalRequired,
    });
    console.log(`PASS 5/8: Unseen PR #303 (reopened) — ${pr3Res1.findings.length} finding(s), ${pr3Fp.length} FP, dup delivery rejected, ${pr3NewDeliverySameDiff.duplicateCommentsSkipped} dup comment(s) skipped, ${pr3Res1.durationMs} ms`);

    // 6. Ignored event & ignored action handling
    const pushIgnored = await handleGitHubPullRequestWebhook({
      store,
      saveStoreFn,
      event: 'push',
      deliveryId: 'dlv-task8-push',
      payload: {repository: {full_name: 'acme-unseen/billing-api'}, ref: 'refs/heads/main'},
      isReplay: true,
      indexDir,
    });
    assert.equal(pushIgnored.status, 'ignored_event');
    const labeledIgnored = await handleGitHubPullRequestWebhook({
      store,
      saveStoreFn,
      event: 'pull_request',
      deliveryId: 'dlv-task8-labeled',
      payload: {action: 'labeled', repository: {full_name: 'acme-unseen/billing-api'}, pull_request: {number: 101}},
      isReplay: true,
      indexDir,
    });
    assert.equal(labeledIgnored.status, 'ignored_action');
    console.log('PASS 6/8: Non-PR events and unhandled PR actions ignored cleanly');

    // 7. GitHub API rate-limit retry, 403 rate_limited, 401 unauthorized, and dry-run honesty
    const sampleComment = [
      {
        path: 'src/billing/invoices.py',
        line: 3,
        body: 'SQL injection risk',
        fingerprint: computeReviewCommentFingerprint('acme-unseen/billing-api', 101, 'src/billing/invoices.py', 3, 'SQL injection'),
      },
    ];
    const dryRunRes = await postGitHubPullRequestReview({
      fullName: 'acme-unseen/billing-api',
      prNumber: 101,
      summary: 'Test summary',
      comments: sampleComment,
      token: undefined,
    });
    assert.equal(dryRunRes.status, 'dry_run_no_token');
    assert.equal(dryRunRes.attempts, 0);

    let callCount429 = 0;
    const retryOkRes = await postGitHubPullRequestReview({
      fullName: 'acme-unseen/billing-api',
      prNumber: 101,
      summary: 'Test summary',
      comments: sampleComment,
      token: 'fake-test-token',
      maxRetries: 2,
      baseDelayMs: 1,
      sleepImpl: async () => {},
      fetchImpl: (async () => {
        callCount429 += 1;
        if (callCount429 === 1) {
          return new Response('rate limit', {status: 429, headers: {'retry-after': '0', 'x-ratelimit-remaining': '0'}});
        }
        return new Response(JSON.stringify({id: 99901, html_url: 'https://github.com/acme-unseen/billing-api/pull/101#pullrequestreview-99901'}), {
          status: 200,
          headers: {'content-type': 'application/json', 'x-ratelimit-remaining': '4999'},
        });
      }) as typeof fetch,
    });
    assert.equal(retryOkRes.status, 'published');
    assert.equal(retryOkRes.attempts, 2);
    assert.equal(retryOkRes.reviewId, 99901);

    const rateLimitedRes = await postGitHubPullRequestReview({
      fullName: 'acme-unseen/billing-api',
      prNumber: 101,
      summary: 'Test summary',
      comments: sampleComment,
      token: 'fake-test-token',
      maxRetries: 1,
      baseDelayMs: 1,
      sleepImpl: async () => {},
      fetchImpl: (async () =>
        new Response('forbidden', {
          status: 403,
          headers: {'x-ratelimit-remaining': '0', 'x-ratelimit-reset': String(Math.floor(Date.now() / 1000) + 60)},
        })) as typeof fetch,
    });
    assert.equal(rateLimitedRes.status, 'rate_limited');
    assert.equal(rateLimitedRes.errorCode, 'rate_limited');
    assert.equal(rateLimitedRes.attempts, 2);

    const unauthRes = await postGitHubPullRequestReview({
      fullName: 'acme-unseen/billing-api',
      prNumber: 101,
      summary: 'Test summary',
      comments: sampleComment,
      token: 'bad-token',
      maxRetries: 1,
      sleepImpl: async () => {},
      fetchImpl: (async () => new Response('unauthorized', {status: 401})) as typeof fetch,
    });
    assert.equal(unauthRes.status, 'failed');
    assert.equal(unauthRes.errorCode, 'unauthorized');
    assert.equal(unauthRes.attempts, 1);
    console.log('PASS 7/8: GitHub API rate-limit retry, 403 rate_limited, 401 auth error, and dry-run fallback');

    // 8. Verify manual patch approval invariant & preserved files untouched
    assert.equal(store.patches.length, 0, 'No patches may be auto-generated/published by webhook review');
    for (const pr of store.pullRequests) {
      assert.equal(pr.patchApprovalRequired, true, 'All PRs must require manual patch approval');
    }
    const frozenAfter = sha256File(frozenPath);
    assert.equal(frozenAfter, frozenBefore, 'Frozen V1 test.jsonl must remain unchanged');
    assert.equal(frozenAfter, '368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a');
    if (liveStoreBefore !== null) {
      assert.equal(sha256File(liveStorePath), liveStoreBefore, 'Live .codesarthi_data/store.json must remain untouched');
    }
    console.log('PASS 8/8: Manual patch approval enforced & frozen test.jsonl / live store.json untouched');

    // Persist honest replay report
    const outDir = path.resolve(process.cwd(), 'codesarthi/evaluation/benchmarks/task8_github');
    fs.mkdirSync(outDir, {recursive: true});
    const reportPath = path.join(outDir, 'pr_replay_results.json');
    fs.writeFileSync(
      reportPath,
      JSON.stringify(
        {
          generated_at: new Date().toISOString(),
          execution_mode: 'signed_webhook_replay',
          live_github_webhook_reachable: false,
          github_token_configured: Boolean(process.env.GITHUB_TOKEN?.trim()),
          note: 'Realistic HMAC-SHA256 signed webhook replays executed against an isolated temporary store. No live GitHub comments were posted.',
          frozen_v1_test_sha256: frozenAfter,
          pull_requests: replaySummaries,
        },
        null,
        2
      ),
      'utf-8'
    );
    console.log(`Saved Task 8 replay report to ${reportPath}`);
    console.log('ALL 8/8 TASK 8 TESTS PASSED.');
  } finally {
    fs.rmSync(tmpDir, {recursive: true, force: true});
  }
}

run().catch((err) => {
  console.error('TASK 8 TEST FAILED:', err);
  process.exit(1);
});
