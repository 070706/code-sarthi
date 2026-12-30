import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

interface NoiseResponse {
  kept_findings: Array<Record<string, unknown>>;
  dropped_findings: Array<Record<string, unknown>>;
  summary: {
    input_count: number;
    kept_count: number;
    dropped_count: number;
    drop_summary: Record<string, number>;
    stage_summary: Record<string, number>;
    high_severity_preserved_overrides: number;
  };
}

function runFilter(
  findings: Array<Record<string, unknown>>,
  files: Record<string, string>,
  diff = '',
  config: Record<string, unknown> = {}
): NoiseResponse {
  const proc = spawnSync('python3', ['engine/v3_noise_reduction.py'], {
    input: JSON.stringify({findings, files, diff, config}),
    encoding: 'utf-8',
    timeout: 15_000,
  });
  assert.equal(proc.status, 0, `v3_noise_reduction.py failed: ${proc.stderr || proc.stdout}`);
  return JSON.parse(proc.stdout) as NoiseResponse;
}

function test(name: string, fn: () => void): boolean {
  try {
    fn();
    console.log(`  PASS  ${name}`);
    return true;
  } catch (err) {
    console.error(`  FAIL  ${name}`);
    console.error(`        ${err instanceof Error ? err.message : String(err)}`);
    return false;
  }
}

console.log('CodeSarthi Task 6 Noise Reduction Tests');

const results: boolean[] = [];

results.push(
  test('1. Validation-only calibration report exists, did not use frozen test.jsonl, and preserved V3 baseline', () => {
    const reportPath = path.resolve(process.cwd(), 'codesarthi/evaluation/benchmarks/task6_noise/noise_reduction_report.json');
    assert.ok(fs.existsSync(reportPath));
    const report = JSON.parse(fs.readFileSync(reportPath, 'utf-8')) as Record<string, unknown>;
    assert.equal(report.frozen_test_used_for_tuning, false);
    assert.equal(report.original_v3_engine_modified, false);
    assert.equal(
      report.frozen_test_sha256_verified,
      '368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a'
    );
    const cal = report.calibration as {calibration_split: string; selected_config: Record<string, number>};
    assert.equal(cal.calibration_split, 'codesarthi/training/data/prepared/validation.jsonl');
    assert.ok(cal.selected_config.min_confidence_high < cal.selected_config.min_confidence_low);
  })
);

results.push(
  test('2. Evidence validator rejects fabricated evidence, blank evidence, and wrong-line diff loophole', () => {
    const res = runFilter(
      [
        {file: 'a.py', line: 2, issue: 'SQL injection', reason: 'test', severity: 'high', confidence: 0.95, evidence: 'cursor.execute(f"SELECT {x}")'},
        {file: 'a.py', line: 1, issue: 'Empty ev', reason: 'test', severity: 'high', confidence: 0.92, evidence: '   '},
        {file: 'long.py', line: 2, issue: 'Unsafe eval()', reason: 'test', severity: 'high', confidence: 0.9, evidence: 'return eval(x)'},
      ],
      {
        'a.py': 'def greet(name):\n    return f"hi {name}"\n',
        'long.py': 'a=1\nb=2\nc=3\nd=4\ne=5\nf=6\ng=7\nh=8\ni=9\nj=10\ndef bad(x):\n    return eval(x)\n',
      },
      '+    return eval(x)\n'
    );
    assert.equal(res.kept_findings.length, 0);
    assert.equal(res.dropped_findings.length, 3);
    assert.equal(res.summary.drop_summary.evidence_line_mismatch, 2);
    assert.equal(res.summary.drop_summary.missing_code_evidence, 1);
  })
);

results.push(
  test('3. Duplicate and overlapping detector collapses paraphrased same-evidence and span overlaps', () => {
    const code = 'def load(conn, ids):\n    out = []\n    for oid in ids:\n        out.append(conn.execute("SELECT * FROM t WHERE id = ?", (oid,)).fetchall())\n    return out\n';
    const res = runFilter(
      [
        {file: 'svc.py', line: 4, issue: 'N+1 database query inside loop', reason: 'Loop query', severity: 'medium', confidence: 0.88, evidence: 'conn.execute("SELECT * FROM t WHERE id = ?", (oid,))', defect_type: 'n_plus_one_query'},
        {file: 'svc.py', line: 4, issue: 'Database call repeated per iteration', reason: 'Paraphrased dup', severity: 'medium', confidence: 0.81, evidence: 'conn.execute("SELECT * FROM t WHERE id = ?", (oid,))', defect_type: 'general'},
        {file: 'svc.py', line: 3, end_line: 4, issue: 'Repeated SQL lookup inside for loop', reason: 'Span overlap', severity: 'low', confidence: 0.78, evidence: 'for oid in ids:', defect_type: 'n_plus_one_query'},
      ],
      {'svc.py': code}
    );
    assert.equal(res.kept_findings.length, 1);
    assert.equal(res.dropped_findings.length, 2);
    assert.equal(res.summary.drop_summary.duplicate_finding, 2);
    assert.ok(res.dropped_findings.every((d) => Boolean(d.duplicate_of)));
  })
);

results.push(
  test('4. Rejects unsupported security claims without real sink (normalization, string msg, escaped JSX, generic)', () => {
    const res = runFilter(
      [
        {file: 'norm.py', line: 2, issue: 'SQL injection', reason: 'msg', severity: 'high', confidence: 0.91, evidence: "msg = f'SELECT normalized {raw.strip().lower()}'"},
        {file: 'msg.py', line: 2, issue: 'Command injection vulnerability', reason: 'msg', severity: 'high', confidence: 0.89, evidence: "return f'ping -c 1 {host}'"},
        {file: 'T.tsx', line: 2, issue: 'XSS vulnerability', reason: 'msg', severity: 'high', confidence: 0.85, evidence: 'return <h1>{text}</h1>;'},
        {file: 'm.py', line: 2, issue: 'Security vulnerability could be exploited', reason: 'msg', severity: 'medium', confidence: 0.83, evidence: 'return n * 2'},
      ],
      {
        'norm.py': "def n(raw):\n    msg = f'SELECT normalized {raw.strip().lower()}'\n    return raw.strip().lower()\n",
        'msg.py': "def fmt(host):\n    return f'ping -c 1 {host}'\n",
        'T.tsx': 'export function T({text}) {\n  return <h1>{text}</h1>;\n}\n',
        'm.py': 'def dbl(n):\n    return n * 2\n',
      }
    );
    assert.equal(res.kept_findings.length, 0);
    assert.equal(res.dropped_findings.length, 4);
  })
);

results.push(
  test('5. Allows safe parameterized SQL (including dynamic IN placeholders), DOMPurify, ast.literal_eval, and path guards', () => {
    const res = runFilter(
      [
        {file: 'db.py', line: 2, issue: 'SQL injection in lookup', reason: 'r', severity: 'high', confidence: 0.88, evidence: "cur.execute('SELECT id FROM u WHERE email = ?', (email,))"},
        {file: 'batch.py', line: 3, issue: 'SQL injection via formatted query string', reason: 'r', severity: 'high', confidence: 0.86, evidence: "conn.execute(f'SELECT id FROM o WHERE id IN ({marks})', tuple(ids))"},
        {file: 'Safe.tsx', line: 2, issue: 'XSS via dangerouslySetInnerHTML', reason: 'r', severity: 'high', confidence: 0.87, evidence: 'dangerouslySetInnerHTML={{__html: DOMPurify.sanitize(raw)}}'},
        {file: 'lit.py', line: 3, issue: 'Unsafe deserialization via eval()', reason: 'r', severity: 'high', confidence: 0.9, evidence: 'return ast.literal_eval(raw)'},
        {file: 'dl.py', line: 4, issue: 'Path traversal via BASE_DIR', reason: 'r', severity: 'high', confidence: 0.89, evidence: 'target = (BASE_DIR / name).resolve()'},
      ],
      {
        'db.py': "def find(cur, email):\n    return cur.execute('SELECT id FROM u WHERE email = ?', (email,)).fetchone()\n",
        'batch.py': "def b(conn, ids):\n    marks = ','.join('?' for _ in ids)\n    return conn.execute(f'SELECT id FROM o WHERE id IN ({marks})', tuple(ids)).fetchall()\n",
        'Safe.tsx': 'export function S({raw}) {\n  return <div dangerouslySetInnerHTML={{__html: DOMPurify.sanitize(raw)}} />;\n}\n',
        'lit.py': 'import ast\ndef parse(raw):\n    return ast.literal_eval(raw)\n',
        'dl.py': "from pathlib import Path\nBASE_DIR = Path('/x').resolve()\ndef rd(name):\n    target = (BASE_DIR / name).resolve()\n    if not target.is_relative_to(BASE_DIR):\n        raise ValueError('bad')\n    return target.read_bytes()\n",
      }
    );
    assert.equal(res.kept_findings.length, 0);
    assert.equal(res.dropped_findings.length, 5);
  })
);

results.push(
  test('6. Distinguishes narrow/re-raised exceptions from bare except and skipped-rollback bugs', () => {
    const res = runFilter(
      [
        {file: 'narrow.py', line: 4, issue: 'Overbroad exception handling catches all errors', reason: 'fp', severity: 'medium', confidence: 0.84, evidence: 'except ValueError:'},
        {file: 'reraise.py', line: 4, issue: 'Swallowed broad exception hides failure', reason: 'fp', severity: 'medium', confidence: 0.88, evidence: 'except Exception:'},
        {file: 'bare.py', line: 4, issue: 'Bare except swallows system exits', reason: 'real', severity: 'high', confidence: 0.86, evidence: 'except:'},
        {file: 'tx.py', line: 6, issue: 'Rollback skipped if unexpected exception escapes try block', reason: 'real', severity: 'high', confidence: 0.89, evidence: 'except ValueError:'},
      ],
      {
        'narrow.py': 'def p(s):\n    try:\n        return int(s)\n    except ValueError:\n        return 0\n',
        'reraise.py': 'def r(fn):\n    try:\n        return fn()\n    except Exception:\n        logger.exception("err")\n        raise\n',
        'bare.py': 'def b(fn):\n    try:\n        return fn()\n    except:\n        return None\n',
        'tx.py': 'def t(conn, a, b):\n    try:\n        conn.execute(a)\n        conn.execute(b)\n        conn.commit()\n    except ValueError:\n        conn.rollback()\n',
      }
    );
    assert.equal(res.kept_findings.length, 2);
    assert.deepEqual(
      res.kept_findings.map((f) => f.file).sort(),
      ['bare.py', 'tx.py']
    );
    assert.equal(res.dropped_findings.length, 2);
  })
);

results.push(
  test('7. Distinguishes legitimate named constants and normal returns from unexplained magic numbers', () => {
    const res = runFilter(
      [
        {file: 'c.py', line: 1, issue: 'Magic number literal', reason: 'fp', severity: 'low', confidence: 0.82, evidence: 'MAX_RETRIES = 3'},
        {file: 'u.py', line: 3, issue: 'Unexplained magic number', reason: 'fp', severity: 'low', confidence: 0.78, evidence: 'return attempt >= MAX_RETRIES'},
        {file: 'r.py', line: 2, issue: 'Normal return statement', reason: 'fp', severity: 'low', confidence: 0.76, evidence: 'return x + 1'},
        {file: 'm.py', line: 2, issue: 'Unexplained magic number 73.418', reason: 'real', severity: 'low', confidence: 0.76, evidence: 'return score > 73.418'},
      ],
      {
        'c.py': 'MAX_RETRIES = 3\n',
        'u.py': 'MAX_RETRIES = 3\ndef stop(attempt):\n    return attempt >= MAX_RETRIES\n',
        'r.py': 'def inc(x):\n    return x + 1\n',
        'm.py': 'def hi(score):\n    return score > 73.418\n',
      }
    );
    assert.equal(res.kept_findings.length, 1);
    assert.equal(res.kept_findings[0].file, 'm.py');
    assert.equal(res.dropped_findings.length, 3);
  })
);

results.push(
  test('8. Distinguishes SHA-256 ETag/checksum from insecure SHA-256 password hashing', () => {
    const res = runFilter(
      [
        {file: 'etag.py', line: 3, issue: 'Weak crypto SHA-256 without salt', reason: 'fp', severity: 'high', confidence: 0.93, evidence: 'hashlib.sha256(body).hexdigest()'},
        {file: 'chk.py', line: 3, issue: 'Insecure fast hash SHA-256', reason: 'fp', severity: 'medium', confidence: 0.88, evidence: 'hashlib.sha256(data).hexdigest()'},
        {file: 'pw.py', line: 3, issue: 'Weak crypto: unsalted SHA-256 used for password hashing', reason: 'real', severity: 'high', confidence: 0.9, evidence: 'hashlib.sha256(password.encode()).hexdigest()'},
      ],
      {
        'etag.py': 'import hashlib\ndef make_etag(body):\n    return hashlib.sha256(body).hexdigest()\n',
        'chk.py': 'import hashlib\ndef file_checksum(data):\n    return hashlib.sha256(data).hexdigest()\n',
        'pw.py': 'import hashlib\ndef hash_password(password):\n    return hashlib.sha256(password.encode()).hexdigest()\n',
      }
    );
    assert.equal(res.kept_findings.length, 1);
    assert.equal(res.kept_findings[0].file, 'pw.py');
    assert.equal(res.dropped_findings.length, 2);
  })
);

results.push(
  test('9. Preserves valid verified high/critical findings even below default cutoff (never suppresses blindly)', () => {
    const res = runFilter(
      [
        {file: 'ops.py', line: 3, issue: 'OS command injection via os.system()', reason: 'real', severity: 'critical', confidence: 0.48, evidence: "os.system(f'ping {host}')"},
        {file: 'js.js', line: 2, issue: 'Code injection via new Function()', reason: 'real', severity: 'critical', confidence: 0.52, evidence: "return new Function('return ' + txt)();"},
        {file: 'style.py', line: 2, issue: 'Minor style preference', reason: 'nit', severity: 'low', confidence: 0.48, evidence: 'return x'},
      ],
      {
        'ops.py': "import os\ndef p(host):\n    return os.system(f'ping {host}')\n",
        'js.js': "export function f(txt) {\n  return new Function('return ' + txt)();\n}\n",
        'style.py': 'def g(x):\n    return x\n',
      },
      '',
      {min_confidence_high: 0.6, min_confidence_low: 0.72, high_severity_verified_floor: 0.45}
    );
    assert.equal(res.kept_findings.length, 2);
    assert.equal(res.summary.high_severity_preserved_overrides, 2);
    assert.equal(res.dropped_findings.length, 1);
    assert.equal(res.dropped_findings[0].drop_reason, 'below_confidence_threshold');
  })
);

results.push(
  test('10. Measured report shows precision/F1 gain, FAR reduction, and superiority over naive 0.85 threshold', () => {
    const reportPath = path.resolve(process.cwd(), 'codesarthi/evaluation/benchmarks/task6_noise/noise_reduction_report.json');
    const report = JSON.parse(fs.readFileSync(reportPath, 'utf-8')) as {
      noise_stress_benchmark: {
        before_unfiltered: {precision: number; f1: number; false_alarm_rate: number; high_severity_recall: number};
        naive_flat_085_threshold: {f1: number; high_severity_recall: number};
        after_task6_noise_reduction: {precision: number; recall: number; f1: number; false_alarm_rate: number; high_severity_recall: number};
      };
      task2_benchmark_100: {
        v2_graph_before: {false_alarm_rate: number; precision: number};
        v2_graph_after_task6: {false_alarm_rate: number; precision: number};
        v3_default_before_task6: {f1: number; precision: number; recall: number; false_alarm_rate: number};
        v3_default_after_task6: {f1: number; precision: number; recall: number; false_alarm_rate: number};
      };
    };
    const nb = report.noise_stress_benchmark;
    assert.ok(nb.after_task6_noise_reduction.f1 > nb.before_unfiltered.f1);
    assert.ok(nb.after_task6_noise_reduction.false_alarm_rate < nb.before_unfiltered.false_alarm_rate);
    assert.ok(nb.after_task6_noise_reduction.f1 > nb.naive_flat_085_threshold.f1);
    assert.ok(nb.after_task6_noise_reduction.high_severity_recall > nb.naive_flat_085_threshold.high_severity_recall);
    assert.equal(nb.after_task6_noise_reduction.high_severity_recall, 1.0);

    const t2 = report.task2_benchmark_100;
    assert.ok(t2.v2_graph_after_task6.false_alarm_rate < t2.v2_graph_before.false_alarm_rate);
    assert.ok(t2.v2_graph_after_task6.precision > t2.v2_graph_before.precision);
    assert.equal(t2.v3_default_after_task6.f1, t2.v3_default_before_task6.f1);
    assert.equal(t2.v3_default_after_task6.false_alarm_rate, 0.0);
  })
);

results.push(
  test('11. Frozen V1 test.jsonl, Task 2 baseline_results.json, and FAISS indexes remain intact', () => {
    const testPath = path.resolve(process.cwd(), 'codesarthi/training/data/prepared/test.jsonl');
    const sha = crypto.createHash('sha256').update(fs.readFileSync(testPath)).digest('hex');
    assert.equal(sha, '368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a');
    assert.ok(fs.existsSync(path.resolve(process.cwd(), 'codesarthi/evaluation/benchmarks/task2_v1/baseline_results.json')));
    assert.ok(fs.existsSync(path.resolve(process.cwd(), '.codesarthi_data/faiss_indexes')));
  })
);

const passed = results.filter(Boolean).length;
console.log(`\nResult: ${passed}/${results.length} passed`);
if (passed !== results.length) {
  process.exit(1);
}
