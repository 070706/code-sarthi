import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import {runV3Engine} from '../pythonBridge';

interface V3Finding {
  file: string;
  line: number;
  issue: string;
  reason: string;
  severity: string;
  confidence: number;
  evidence: string;
  category: string;
  defect_type: string;
  suggested_fix: string;
  status_tier: string;
  cross_file_context?: string[];
}

interface V3ReviewResult {
  engine_version: string;
  strategy: string;
  raw_count: number;
  kept_findings: V3Finding[];
  dropped_findings: Array<Record<string, unknown>>;
  context: {
    chunks: Array<{file_path: string; reason: string; chunk_id: string}>;
    context_layers: string[];
    total_tokens: number;
  };
}

interface V3PatchResult {
  engine_version: string;
  has_diff: boolean;
  unified_diff: string;
  proposed_code: string;
  applied_rule: string;
  syntax_valid: boolean;
  verified: boolean;
  sandbox_mode: string;
  stdout: string;
}

interface BenchmarkSystem {
  system: string;
  total_items: number;
  tp: number;
  tn: number;
  fp: number;
  fn: number;
  precision: number;
  recall: number;
  f1: number;
  false_alarm_rate: number;
  localization_accuracy: number;
  schema_compliance: number;
}

interface BenchmarkResult {
  frozen_v1_test: {count: number; is_synthetic: boolean; systems: BenchmarkSystem[]};
  v3_adversarial_benchmark: {count: number; is_synthetic: boolean; systems: BenchmarkSystem[]};
}

let passed = 0;
async function test(name: string, fn: () => Promise<void> | void) {
  await fn();
  passed += 1;
  console.log(`PASS ${passed}: ${name}`);
}

function makeDiff(file: string, lines: string[]): string {
  const body = lines.map((l) => `+${l}`).join('\n');
  return `diff --git a/${file} b/${file}\n--- /dev/null\n+++ b/${file}\n@@ -0,0 +1,${lines.length} @@\n${body}\n`;
}

async function run() {
  // 1. N+1 query detection vs batch IN query clean
  await test('Detects N+1 DB query in loop and skips batch IN query', async () => {
    const badCode = [
      'def load_orders(cursor, user_ids):',
      '    out = []',
      '    for uid in user_ids:',
      '        cursor.execute("SELECT * FROM orders WHERE user_id = ?", (uid,))',
      '        out.append(cursor.fetchall())',
      '    return out',
      '',
    ].join('\n');
    const badRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'services/orders.py': badCode},
      diff: makeDiff('services/orders.py', badCode.trimEnd().split('\n')),
      strategy: 'combined',
    });
    assert.equal(badRes.engine_version, 'v3');
    assert.ok(badRes.kept_findings.some((f) => f.defect_type === 'n_plus_one_query' && f.category === 'performance'));

    const goodCode = [
      'def load_orders_batch(cursor, user_ids):',
      '    placeholders = ",".join("?" for _ in user_ids)',
      '    cursor.execute(f"SELECT * FROM orders WHERE user_id IN ({placeholders})", tuple(user_ids))',
      '    return cursor.fetchall()',
      '',
    ].join('\n');
    const goodRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'services/orders_batch.py': goodCode},
      diff: makeDiff('services/orders_batch.py', goodCode.trimEnd().split('\n')),
      strategy: 'combined',
    });
    assert.equal(goodRes.kept_findings.filter((f) => f.defect_type === 'n_plus_one_query').length, 0);
  });

  // 2. SQL f-string without sink is clean; SQL f-string inside execute() is flagged
  await test('SQL f-string without executable sink is clean; execute() sink is flagged', async () => {
    const safeStr = [
      'def format_sql_preview(table):',
      '    preview = f"SELECT id FROM {table}"',
      '    return preview',
      '',
    ].join('\n');
    const safeRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'utils/preview.py': safeStr},
      diff: makeDiff('utils/preview.py', safeStr.trimEnd().split('\n')),
      strategy: 'combined',
    });
    assert.equal(safeRes.kept_findings.filter((f) => f.defect_type === 'sql_injection').length, 0);

    const badSink = [
      'def find_user(cursor, username):',
      '    cursor.execute(f"SELECT * FROM users WHERE name = \'{username}\'")',
      '    return cursor.fetchone()',
      '',
    ].join('\n');
    const badRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'repo/users.py': badSink},
      diff: makeDiff('repo/users.py', badSink.trimEnd().split('\n')),
      strategy: 'combined',
    });
    const sqli = badRes.kept_findings.find((f) => f.defect_type === 'sql_injection');
    assert.ok(sqli, 'expected sql_injection finding');
    assert.equal(sqli.severity, 'critical');
    assert.equal(sqli.status_tier, 'confirmed');
  });

  // 3. SHA-256 ETag clean vs SHA-256 password flagged
  await test('Allows SHA-256 ETag/checksum and flags SHA-256 password hashing', async () => {
    const etagCode = [
      'import hashlib',
      'def build_etag(payload: bytes) -> str:',
      '    return hashlib.sha256(payload).hexdigest()',
      '',
    ].join('\n');
    const etagRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'http/etag.py': etagCode},
      diff: makeDiff('http/etag.py', etagCode.trimEnd().split('\n')),
      strategy: 'combined',
    });
    assert.equal(etagRes.kept_findings.length, 0);

    const pwdCode = [
      'import hashlib',
      'def hash_password(password: str) -> str:',
      '    return hashlib.sha256(password.encode()).hexdigest()',
      '',
    ].join('\n');
    const pwdRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'auth/passwords.py': pwdCode},
      diff: makeDiff('auth/passwords.py', pwdCode.trimEnd().split('\n')),
      strategy: 'combined',
    });
    assert.ok(pwdRes.kept_findings.some((f) => f.defect_type === 'weak_crypto' && f.severity === 'critical'));
  });

  // 4. Narrow except ValueError & explicit re-raise clean; bare/swallowed except flagged
  await test('Distinguishes narrow/re-raised exceptions from bare or swallowed handlers', async () => {
    const cleanCode = [
      'def parse_port(raw: str) -> int:',
      '    try:',
      '        return int(raw)',
      '    except ValueError:',
      '        return 8080',
      '',
      'def rethrow_example(fn):',
      '    try:',
      '        return fn()',
      '    except Exception:',
      '        raise',
      '',
    ].join('\n');
    const cleanRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'config/parse.py': cleanCode},
      diff: makeDiff('config/parse.py', cleanCode.trimEnd().split('\n')),
      strategy: 'combined',
    });
    assert.equal(cleanRes.kept_findings.length, 0);

    const badCode = [
      'def swallow(fn):',
      '    try:',
      '        return fn()',
      '    except Exception:',
      '        pass',
      '',
      'def bare(fn):',
      '    try:',
      '        return fn()',
      '    except:',
      '        return None',
      '',
    ].join('\n');
    const badRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'config/bad.py': badCode},
      diff: makeDiff('config/bad.py', badCode.trimEnd().split('\n')),
      strategy: 'combined',
    });
    assert.equal(badRes.kept_findings.filter((f) => f.defect_type === 'exception_handling').length, 2);
  });

  // 5. Named constants and normal returns produce zero findings
  await test('Named constants and normal return statements produce zero false positives', async () => {
    const code = [
      'DEFAULT_RETRY_LIMIT = 3',
      'DEFAULT_TIMEOUT_SECONDS = 15',
      '',
      'def get_retry_limit() -> int:',
      '    return DEFAULT_RETRY_LIMIT',
      '',
    ].join('\n');
    const res = await runV3Engine<V3ReviewResult>('review', {
      files: {'constants.py': code},
      diff: makeDiff('constants.py', code.trimEnd().split('\n')),
      strategy: 'combined',
    });
    assert.equal(res.kept_findings.length, 0);
  });

  // 6. Multi-language JS/TS, Java, Go, C checks
  await test('Detects defects in JS/TS, Java, Go, and C files', async () => {
    const tsCode = [
      'export function render(el: HTMLElement, userHtml: string) {',
      '  el.innerHTML = userHtml;',
      '}',
      'export async function find(db: any, id: string) {',
      '  return db.query(`SELECT * FROM items WHERE id = ${id}`);',
      '}',
      '',
    ].join('\n');
    const tsRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'web/render.ts': tsCode},
      diff: makeDiff('web/render.ts', tsCode.trimEnd().split('\n')),
      strategy: 'combined',
    });
    assert.ok(tsRes.kept_findings.some((f) => f.defect_type === 'xss_vulnerability'));
    assert.ok(tsRes.kept_findings.some((f) => f.defect_type === 'sql_injection'));

    const javaCode = 'stmt.executeQuery("SELECT * FROM users WHERE id=" + id);\n';
    const goCode = 'db.Query(fmt.Sprintf("SELECT * FROM users WHERE id=%s", id))\n';
    const cCode = 'strcpy(dst, src);\n';
    const multiRes = await runV3Engine<V3ReviewResult>('review', {
      files: {'Dao.java': javaCode, 'repo.go': goCode, 'buf.c': cCode},
      diff: [
        makeDiff('Dao.java', [javaCode.trim()]),
        makeDiff('repo.go', [goCode.trim()]),
        makeDiff('buf.c', [cCode.trim()]),
      ].join(''),
      strategy: 'combined',
    });
    assert.ok(multiRes.kept_findings.some((f) => f.file === 'Dao.java' && f.defect_type === 'sql_injection'));
    assert.ok(multiRes.kept_findings.some((f) => f.file === 'repo.go' && f.defect_type === 'sql_injection'));
    assert.ok(multiRes.kept_findings.some((f) => f.file === 'buf.c' && f.defect_type === 'memory_safety'));
  });

  // 7. Graph-verified cross-file contract detection (no bare-name collision)
  await test('Cross-file contract check flags verified broken import call without colliding on unrelated same-name fn', async () => {
    const targetPy = 'def compute_tax(amount, rate):\n    return amount * rate\n';
    const brokenCallerPy = 'from tax import compute_tax\ndef bill(total):\n    return compute_tax(total)\n';
    const unrelatedPy = 'def process(value):\n    return value\n';
    const unrelatedCallerPy = 'def run_local():\n    return process(1)\n';

    const res = await runV3Engine<V3ReviewResult>('review', {
      files: {
        'tax.py': targetPy,
        'billing.py': brokenCallerPy,
        'other.py': unrelatedPy,
        'local.py': unrelatedCallerPy,
      },
      diff: makeDiff('tax.py', targetPy.trimEnd().split('\n')),
      chunks: [
        {
          chunk_id: 'c_tax',
          file_path: 'tax.py',
          symbol_name: 'compute_tax',
          symbol_type: 'function',
          start_line: 1,
          end_line: 2,
          code: targetPy,
          signature: 'compute_tax(amount, rate)',
          params: {required_positional: 2, required_kwonly: [], has_vararg: false, has_kwarg: false},
        },
        {
          chunk_id: 'c_bill',
          file_path: 'billing.py',
          symbol_name: 'bill',
          symbol_type: 'function',
          start_line: 2,
          end_line: 3,
          code: brokenCallerPy,
        },
        {
          chunk_id: 'c_other',
          file_path: 'other.py',
          symbol_name: 'process',
          symbol_type: 'function',
          start_line: 1,
          end_line: 2,
          code: unrelatedPy,
          params: {required_positional: 3, required_kwonly: [], has_vararg: false, has_kwarg: false},
        },
        {
          chunk_id: 'c_local',
          file_path: 'local.py',
          symbol_name: 'run_local',
          symbol_type: 'function',
          start_line: 1,
          end_line: 2,
          code: unrelatedCallerPy,
        },
      ],
      graph: {
        nodes: [],
        edges: [
          {source: 'c_bill', target: 'c_tax', edge_type: 'calls', resolution: 'imported_symbol', label: 'compute_tax'},
          // Intentionally unresolved edge should NOT trigger cross-file error
          {source: 'c_local', target: 'c_other', edge_type: 'calls', resolution: 'unresolved', label: 'process'},
        ],
      },
      strategy: 'combined',
    });

    const depFindings = res.kept_findings.filter((f) => f.defect_type === 'broken_dependency');
    assert.equal(depFindings.length, 1);
    assert.equal(depFindings[0].file, 'billing.py');
    assert.ok((depFindings[0].cross_file_context || []).length > 0);
  });

  // 8. validate_findings_v3 drops fabricated/line-mismatched evidence and deduplicates
  await test('validate_findings_v3 drops mismatched evidence and deduplicates overlapping findings', () => {
    const pyCheck = spawnSync(
      'python3',
      [
        '-c',
        `
import json, sys
sys.path.insert(0, "engine")
import codesarthi_v3 as v3
files = {"app.py": "a = 1\\nb = 2\\nc = 3\\nd = 4\\ne = 5\\nf = 6\\ng = eval(x)\\n"}
raw = [
    {"file": "app.py", "line": 7, "issue": "Unsafe eval", "reason": "r", "severity": "critical", "confidence": 0.95, "evidence": "g = eval(x)", "defect_type": "code_injection", "status_tier": "confirmed"},
    {"file": "app.py", "line": 7, "issue": "Unsafe eval() call", "reason": "r", "severity": "high", "confidence": 0.85, "evidence": "g = eval(x)", "defect_type": "code_injection", "status_tier": "potential"},
    {"file": "app.py", "line": 1, "issue": "Wrong line evidence", "reason": "r", "severity": "high", "confidence": 0.9, "evidence": "g = eval(x)", "defect_type": "other", "status_tier": "confirmed"},
    {"file": "app.py", "line": 2, "issue": "Fabricated", "reason": "r", "severity": "high", "confidence": 0.9, "evidence": "not_in_file()", "defect_type": "fake", "status_tier": "confirmed"},
]
kept, dropped = v3.validate_findings_v3(raw, files, "", min_confidence=0.65)
print(json.dumps({"kept": kept, "dropped_reasons": [d["drop_reason"] for d in dropped]}))
`,
      ],
      {encoding: 'utf-8'}
    );
    assert.equal(pyCheck.status, 0, pyCheck.stderr);
    const out = JSON.parse(pyCheck.stdout) as {kept: V3Finding[]; dropped_reasons: string[]};
    assert.equal(out.kept.length, 1);
    assert.equal(out.kept[0].severity, 'critical');
    assert.ok(out.dropped_reasons.includes('duplicate_finding'));
    assert.ok(out.dropped_reasons.includes('evidence_line_mismatch'));
  });

  // 9. Enhanced context retrieval includes covering tests and related config within budget
  await test('retrieve_context_v3 pulls covering_tests and related_config within token budget', async () => {
    const src = 'def calculate_fee(x):\n    return x * 0.1\n';
    const testSrc = 'def test_calculate_fee():\n    assert calculate_fee(10) == 1.0\n';
    const cfgSrc = '{"fee_rate": 0.1}\n';
    const res = await runV3Engine<V3ReviewResult>('review', {
      files: {'billing.py': src, 'test_billing.py': testSrc, 'config.json': cfgSrc},
      diff: makeDiff('billing.py', src.trimEnd().split('\n')),
      chunks: [
        {chunk_id: 'c_src', file_path: 'billing.py', symbol_name: 'calculate_fee', symbol_type: 'function', start_line: 1, end_line: 2, code: src},
        {chunk_id: 'c_tst', file_path: 'test_billing.py', symbol_name: 'test_calculate_fee', symbol_type: 'function', start_line: 1, end_line: 2, code: testSrc},
        {chunk_id: 'c_cfg', file_path: 'config.json', symbol_name: 'config', symbol_type: 'module', start_line: 1, end_line: 1, code: cfgSrc},
      ],
      graph: {nodes: [], edges: []},
      strategy: 'combined',
      max_tokens: 2048,
    });
    assert.ok(res.context.context_layers.includes('covering_tests'));
    assert.ok(res.context.context_layers.includes('related_config'));
    assert.ok(res.context.total_tokens <= 2048);
  });

  // 10. Isolated temp-copy patch verification honestly reports sandbox_mode & verified=false
  await test('handle_patch_v3 runs in isolated temp copy and honestly returns verified=false', async () => {
    const orig = 'def load_cfg(raw):\n    return yaml.load(raw)\n';
    const res = await runV3Engine<V3PatchResult>('patch', {
      file: 'cfg.py',
      original_code: orig,
      finding: {line: 2, defect_type: 'unsafe_deserialization'},
    });
    assert.equal(res.engine_version, 'v3');
    assert.equal(res.sandbox_mode, 'isolated_temp_sandbox');
    assert.equal(res.verified, false);
    assert.equal(res.syntax_valid, true);
    assert.equal(res.has_diff, true);
    assert.ok(res.proposed_code.includes('yaml.safe_load('));
  });

  // 11. Reproducible V2-vs-V3 benchmark harness
  await test('evaluate_benchmark scores frozen V1 test (14) and V3 adversarial suite (18)', async () => {
    const bench = await runV3Engine<BenchmarkResult>('evaluate_benchmark', {});
    assert.equal(bench.frozen_v1_test.count, 14);
    assert.equal(bench.frozen_v1_test.is_synthetic, true);
    const frozenV3 = bench.frozen_v1_test.systems.find((s) => s.system.startsWith('V3 Engine'));
    assert.ok(frozenV3);
    assert.equal(frozenV3.fp, 0);
    assert.equal(frozenV3.tn, 5);
    assert.equal(frozenV3.schema_compliance, 1);

    assert.equal(bench.v3_adversarial_benchmark.count, 18);
    assert.equal(bench.v3_adversarial_benchmark.is_synthetic, true);
    const advV3 = bench.v3_adversarial_benchmark.systems.find((s) => s.system.startsWith('V3 Engine'));
    assert.ok(advV3);
    assert.ok(advV3.f1 >= 0.9, `expected adv V3 f1 >= 0.9, got ${advV3.f1}`);
    assert.equal(advV3.fp, 0);
    assert.equal(advV3.schema_compliance, 1);
  });

  // 12. Preserved artifacts & live store integrity
  await test('Frozen V1 test.jsonl SHA-256 and persisted store/FAISS directories remain intact', () => {
    const testJsonl = path.resolve(process.cwd(), 'codesarthi/training/data/prepared/test.jsonl');
    const hash = crypto.createHash('sha256').update(fs.readFileSync(testJsonl)).digest('hex');
    assert.equal(hash, '368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a');

    const storePath = path.resolve(process.cwd(), '.codesarthi_data/store.json');
    assert.ok(fs.existsSync(storePath));
    const store = JSON.parse(fs.readFileSync(storePath, 'utf-8')) as {repositories: unknown[]; users: unknown[]};
    assert.ok(store.users.length >= 1);
    assert.ok(store.repositories.length >= 3);

    const faissDir = path.resolve(process.cwd(), '.codesarthi_data/faiss_indexes');
    const files = fs.readdirSync(faissDir);
    assert.ok(files.filter((f) => f.endsWith('.meta.json')).length >= 3);
    assert.ok(files.filter((f) => f.endsWith('.vectors.f32')).length >= 3);
  });

  console.log(`\nAll ${passed} V3 tests passed.`);
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
