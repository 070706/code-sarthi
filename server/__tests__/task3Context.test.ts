import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

interface RetrievedChunk {
  chunk_id: string;
  file_path: string;
  symbol_name: string;
  symbol_type: string;
  start_line: number;
  end_line: number;
  layer: string;
  reason: string;
  score: number;
  tokens: number;
  commit_sha: string;
}

interface Task3ContextResult {
  strategy: string;
  max_tokens: number;
  diff_tokens: number;
  retrieved_tokens: number;
  total_tokens: number;
  budget_respected: boolean;
  duplicate_chunks_prevented: number;
  retrieval_latency_ms: number;
  context_layers: string[];
  chunks: RetrievedChunk[];
}

function callTask3(command: 'retrieve' | 'review', payload: Record<string, unknown>) {
  const proc = spawnSync('python3', ['engine/codesarthi_context_v3.py', command], {
    input: JSON.stringify(payload),
    encoding: 'utf-8',
    maxBuffer: 10 * 1024 * 1024,
  });
  assert.equal(proc.status, 0, proc.stderr || proc.stdout);
  return JSON.parse(proc.stdout);
}

function hashDir(dir: string): Record<string, string> {
  if (!fs.existsSync(dir)) return {};
  const out: Record<string, string> = {};
  for (const name of fs.readdirSync(dir).sort()) {
    const full = path.join(dir, name);
    if (fs.statSync(full).isFile()) {
      out[name] = crypto.createHash('sha256').update(fs.readFileSync(full)).digest('hex');
    }
  }
  return out;
}

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`PASS ${passed}: ${name}`);
}

const sampleDiff = [
  'diff --git a/billing/service.py b/billing/service.py',
  '--- a/billing/service.py',
  '+++ b/billing/service.py',
  '@@ -3,3 +3,3 @@',
  ' class BillingService:',
  '     def charge(self, amount: float):',
  '+        return compute_tax(amount)',
  '',
].join('\n');

const sampleFiles: Record<string, string> = {
  'billing/service.py': [
    'from billing.tax import compute_tax',
    '',
    'class BillingService:',
    '    def charge(self, amount: float):',
    '        return compute_tax(amount)',
    '',
  ].join('\n'),
  'billing/tax.py': 'def compute_tax(amount: float, rate: float) -> float:\n    return amount * rate\n',
  'billing/caller.py': 'from billing.service import BillingService\ndef run_checkout(svc):\n    return svc.charge(100.0)\n',
  'billing/constants.py': 'DEFAULT_CURRENCY = "USD"\n',
  'billing/billing_config.json': '{"tax_region": "US", "default_rate": 0.08}\n',
  'tests/test_billing.py': 'from billing.service import BillingService\ndef test_charge():\n    assert BillingService() is not None\n',
  'unrelated/weather.py': 'def forecast(city: str) -> str:\n    return f"sunny in {city}"\n',
  'unrelated/global_config.json': '{"cafeteria": "open", "floor": 3}\n',
};

const sampleChunks = [
  {
    chunk_id: 'billing/service.py::BillingService::3',
    file_path: 'billing/service.py',
    symbol_name: 'BillingService',
    symbol_type: 'class',
    start_line: 3,
    end_line: 5,
    code: 'class BillingService:\n    def charge(self, amount: float):\n        return compute_tax(amount)',
    commit_sha: 'abc123',
  },
  {
    chunk_id: 'billing/service.py::BillingService.charge::4',
    file_path: 'billing/service.py',
    symbol_name: 'BillingService.charge',
    symbol_type: 'method',
    start_line: 4,
    end_line: 5,
    code: 'def charge(self, amount: float):\n    return compute_tax(amount)',
    commit_sha: 'abc123',
  },
  {
    chunk_id: 'billing/tax.py::compute_tax::1',
    file_path: 'billing/tax.py',
    symbol_name: 'compute_tax',
    symbol_type: 'function',
    start_line: 1,
    end_line: 2,
    code: 'def compute_tax(amount: float, rate: float) -> float:\n    return amount * rate',
    params: {required_positional: 2, required_kwonly: [], has_vararg: false, has_kwarg: false},
    commit_sha: 'abc123',
  },
  {
    chunk_id: 'billing/caller.py::run_checkout::2',
    file_path: 'billing/caller.py',
    symbol_name: 'run_checkout',
    symbol_type: 'function',
    start_line: 2,
    end_line: 3,
    code: 'def run_checkout(svc):\n    return svc.charge(100.0)',
    commit_sha: 'abc123',
  },
  {
    chunk_id: 'billing/constants.py::constants::1',
    file_path: 'billing/constants.py',
    symbol_name: 'constants',
    symbol_type: 'module',
    start_line: 1,
    end_line: 1,
    code: 'DEFAULT_CURRENCY = "USD"',
    commit_sha: 'abc123',
  },
  {
    chunk_id: 'billing/billing_config.json::billing_config::1',
    file_path: 'billing/billing_config.json',
    symbol_name: 'billing_config',
    symbol_type: 'module',
    start_line: 1,
    end_line: 1,
    code: '{"tax_region": "US", "default_rate": 0.08}',
    commit_sha: 'abc123',
  },
  {
    chunk_id: 'tests/test_billing.py::test_charge::2',
    file_path: 'tests/test_billing.py',
    symbol_name: 'test_charge',
    symbol_type: 'function',
    start_line: 2,
    end_line: 3,
    code: 'def test_charge():\n    assert BillingService() is not None',
    commit_sha: 'abc123',
  },
  {
    chunk_id: 'unrelated/weather.py::forecast::1',
    file_path: 'unrelated/weather.py',
    symbol_name: 'forecast',
    symbol_type: 'function',
    start_line: 1,
    end_line: 2,
    code: 'def forecast(city: str) -> str:\n    return f"sunny in {city}"',
    commit_sha: 'abc123',
  },
  {
    chunk_id: 'unrelated/global_config.json::global_config::1',
    file_path: 'unrelated/global_config.json',
    symbol_name: 'global_config',
    symbol_type: 'module',
    start_line: 1,
    end_line: 1,
    code: '{"cafeteria": "open", "floor": 3}',
    commit_sha: 'abc123',
  },
];

const sampleGraph = {
  nodes: sampleChunks.map((c) => ({id: c.chunk_id})),
  edges: [
    {source: 'billing/service.py::BillingService.charge::4', target: 'billing/tax.py::compute_tax::1', edge_type: 'calls', label: 'compute_tax', resolution: 'imported_symbol'},
    {source: 'billing/caller.py::run_checkout::2', target: 'billing/service.py::BillingService.charge::4', edge_type: 'calls', label: 'svc.charge', resolution: 'imported_symbol'},
    {source: 'file:billing/service.py', target: 'file:billing/constants.py', edge_type: 'imports', label: 'billing.constants', resolution: 'imported_module'},
    {source: 'file:tests/test_billing.py', target: 'file:billing/service.py', edge_type: 'imports', label: 'billing.service', resolution: 'imported_module'},
  ],
};

// 1. Diff-only retrieves zero extra chunks
test('diff strategy returns zero external chunks and preserves diff_tokens', () => {
  const ctx = callTask3('retrieve', {
    diff: sampleDiff,
    files: sampleFiles,
    chunks: sampleChunks,
    graph: sampleGraph,
    strategy: 'diff',
    max_tokens: 2048,
  }) as Task3ContextResult;
  assert.equal(ctx.chunks.length, 0);
  assert.equal(ctx.retrieved_tokens, 0);
  assert.deepEqual(ctx.context_layers, ['changed_diff']);
});

// 2. Retrieves enclosing function, parent class, callers/callees, related imports, covering tests, scoped config
test('graph and combined strategies retrieve all required context layers and reject unrelated files', () => {
  for (const strategy of ['graph', 'combined'] as const) {
    const ctx = callTask3('retrieve', {
      diff: sampleDiff,
      files: sampleFiles,
      chunks: sampleChunks,
      graph: sampleGraph,
      strategy,
      max_tokens: 4096,
    }) as Task3ContextResult;

    const layers = new Set(ctx.context_layers);
    assert.ok(layers.has('enclosing_function'), `${strategy}: missing enclosing_function`);
    assert.ok(layers.has('related_class'), `${strategy}: missing related_class`);
    assert.ok(layers.has('call_graph'), `${strategy}: missing call_graph`);
    assert.ok(layers.has('related_import'), `${strategy}: missing related_import`);
    assert.ok(layers.has('covering_tests'), `${strategy}: missing covering_tests`);
    assert.ok(layers.has('related_config'), `${strategy}: missing related_config`);

    const paths = ctx.chunks.map((c) => c.file_path);
    assert.ok(paths.includes('billing/tax.py'), 'expected callee');
    assert.ok(paths.includes('billing/caller.py'), 'expected caller');
    assert.ok(paths.includes('billing/constants.py'), 'expected imported module');
    assert.ok(paths.includes('tests/test_billing.py'), 'expected covering test');
    assert.ok(paths.includes('billing/billing_config.json'), 'expected scoped config');
    assert.ok(!paths.includes('unrelated/weather.py'), 'must reject unrelated code file');
    assert.ok(!paths.includes('unrelated/global_config.json'), 'must reject unrelated global config');
  }
});

// 3. Deduplicates duplicate chunks (by ID and by file+line span)
test('strictly deduplicates identical chunk IDs and overlapping file/line spans', () => {
  const dupChunks = [
    ...sampleChunks,
    {...sampleChunks[2]}, // exact duplicate ID
    {...sampleChunks[2], chunk_id: 'dup_span_alias'}, // same file + line span
  ];
  const ctx = callTask3('retrieve', {
    diff: sampleDiff,
    files: sampleFiles,
    chunks: dupChunks,
    graph: sampleGraph,
    strategy: 'combined',
    max_tokens: 4096,
  }) as Task3ContextResult;

  const ids = new Set(ctx.chunks.map((c) => c.chunk_id));
  const spans = new Set(ctx.chunks.map((c) => `${c.file_path}:${c.start_line}-${c.end_line}`));
  assert.equal(ids.size, ctx.chunks.length);
  assert.equal(spans.size, ctx.chunks.length);
  assert.ok(ctx.duplicate_chunks_prevented >= 1);
});

// 4. Preserves source file, line range, symbol name, and commit_sha metadata
test('preserves accurate source file, line range, symbol, and commit metadata', () => {
  const ctx = callTask3('retrieve', {
    diff: sampleDiff,
    files: sampleFiles,
    chunks: sampleChunks,
    graph: sampleGraph,
    strategy: 'combined',
    max_tokens: 4096,
  }) as Task3ContextResult;

  assert.ok(ctx.chunks.length > 0);
  for (const c of ctx.chunks) {
    assert.ok(c.file_path.length > 0);
    assert.ok(c.symbol_name.length > 0);
    assert.ok(c.start_line >= 1);
    assert.ok(c.end_line >= c.start_line);
    assert.equal(c.commit_sha, 'abc123');
    assert.ok(c.tokens > 0);
  }
});

// 5. Enforces strict configurable token budget
test('respects configurable max_tokens budget across small and large limits', () => {
  const tight = callTask3('retrieve', {
    diff: sampleDiff,
    files: sampleFiles,
    chunks: sampleChunks,
    graph: sampleGraph,
    strategy: 'combined',
    max_tokens: 240,
  }) as Task3ContextResult;
  assert.equal(tight.budget_respected, true);
  assert.ok(tight.total_tokens <= 240);

  const wide = callTask3('retrieve', {
    diff: sampleDiff,
    files: sampleFiles,
    chunks: sampleChunks,
    graph: sampleGraph,
    strategy: 'combined',
    max_tokens: 4096,
  }) as Task3ContextResult;
  assert.equal(wide.budget_respected, true);
  assert.ok(wide.chunks.length >= tight.chunks.length);
});

// 6. Combined strategy catches cross-file signature defect via V3 review
test('combined strategy detects cross-file broken contract while diff-only misses it', () => {
  const diffRes = callTask3('review', {
    diff: sampleDiff,
    files: sampleFiles,
    chunks: sampleChunks,
    graph: sampleGraph,
    strategy: 'diff',
    max_tokens: 4096,
  }) as {kept_findings: Array<{defect_type: string}>};
  assert.equal(diffRes.kept_findings.filter((f) => f.defect_type === 'broken_dependency').length, 0);

  const combRes = callTask3('review', {
    diff: sampleDiff,
    files: sampleFiles,
    chunks: sampleChunks,
    graph: sampleGraph,
    strategy: 'combined',
    max_tokens: 4096,
  }) as {kept_findings: Array<{defect_type: string}>};
  assert.equal(combRes.kept_findings.filter((f) => f.defect_type === 'broken_dependency').length, 1);
});

// 7. Read-only query on existing persisted indexes does NOT modify any index file
test('persisted FAISS/vector indexes remain byte-identical after read-only retrieval', () => {
  const faissDir = path.resolve(process.cwd(), '.codesarthi_data/faiss_indexes');
  const before = hashDir(faissDir);
  assert.ok(Object.keys(before).length >= 6);

  const ctx = callTask3('retrieve', {
    diff: 'diff --git a/src/lib/utils.ts b/src/lib/utils.ts\n+++ b/src/lib/utils.ts\n+export function cn(x: string) { return x; }\n',
    files: {},
    chunks: [],
    graph: {nodes: [], edges: []},
    strategy: 'similarity',
    max_tokens: 2048,
    repository_id: 'repo_5058e3a221e3',
    index_dir: faissDir,
  }) as Task3ContextResult;
  assert.ok(ctx.retrieval_latency_ms >= 0);

  const after = hashDir(faissDir);
  assert.deepEqual(after, before);
});

// 8. Reproducible Task 3 comparison JSON matches required metrics
test('retrieval_comparison.json records all 4 strategies with zero duplicates and zero distractors', () => {
  const cmpPath = path.resolve(process.cwd(), 'codesarthi/evaluation/benchmarks/task3_context/retrieval_comparison.json');
  assert.ok(fs.existsSync(cmpPath));
  const report = JSON.parse(fs.readFileSync(cmpPath, 'utf-8')) as {
    benchmark_items: number;
    persisted_indexes_unchanged: boolean;
    strategy_comparison: Array<{
      strategy: string;
      f1: number;
      duplicate_chunks_found: number;
      unrelated_distractor_chunks: number;
      budget_compliance_rate: number;
      metadata_completeness_rate: number;
    }>;
  };
  assert.equal(report.benchmark_items, 100);
  assert.equal(report.persisted_indexes_unchanged, true);
  assert.deepEqual(
    report.strategy_comparison.map((s) => s.strategy),
    ['diff', 'similarity', 'graph', 'combined']
  );
  for (const s of report.strategy_comparison) {
    assert.equal(s.duplicate_chunks_found, 0);
    assert.equal(s.unrelated_distractor_chunks, 0);
    assert.equal(s.budget_compliance_rate, 1);
    assert.equal(s.metadata_completeness_rate, 1);
  }
});

console.log(`\nAll ${passed} Task 3 context retrieval tests passed.`);
