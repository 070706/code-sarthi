import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';

const BASE = path.resolve(process.cwd(), 'codesarthi/evaluation/benchmarks/task7_full_eval');
const REPORT_PATH = path.join(BASE, 'full_evaluation_report.json');
const CSV_PATH = path.join(BASE, 'human_eval_50_comments.csv');
const JSON_PATH = path.join(BASE, 'human_eval_50_comments.json');
const INSTR_PATH = path.join(BASE, 'HUMAN_EVAL_INSTRUCTIONS.md');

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

console.log('CodeSarthi Task 7 Full Evaluation Tests');

const results: boolean[] = [];
const report = JSON.parse(fs.readFileSync(REPORT_PATH, 'utf-8')) as Record<string, any>;

results.push(
  test('1. All 3 labeled benchmarks executed with every required metric present', () => {
    const reqMetrics = [
      'precision',
      'recall',
      'bug_recall',
      'f1',
      'false_positive_rate',
      'json_validity',
      'schema_compliance',
      'localization_accuracy',
      'useful_comment_rate',
      'avg_latency_ms',
      'avg_tokens',
    ];
    for (const bench of ['frozen_v1_14', 'adversarial_18', 'task2_100']) {
      const full = report.executed_benchmarks[bench]?.v3_full_pipeline;
      assert.ok(full, `Missing ${bench}.v3_full_pipeline`);
      for (const m of reqMetrics) {
        assert.equal(typeof full[m], 'number', `Missing numeric metric ${bench}.${m}`);
      }
      assert.equal(full.json_validity, 1.0);
      assert.equal(full.schema_compliance, 1.0);
      assert.equal(full.localization_accuracy, 1.0);
    }
    assert.equal(report.executed_benchmarks.frozen_v1_14.v3_full_pipeline.f1, 0.6154);
    assert.equal(report.executed_benchmarks.adversarial_18.v3_full_pipeline.f1, 1.0);
    assert.equal(report.executed_benchmarks.task2_100.v3_full_pipeline.f1, 0.835);
  })
);

results.push(
  test('2. Unavailable host baselines (Ruff, Bandit, Base LLM, V2 QLoRA) explicitly marked not_run', () => {
    const unavail = report.unavailable_baselines as Array<{system: string; status: string; reason: string}>;
    assert.equal(unavail.length, 4);
    for (const b of unavail) {
      assert.equal(b.status, 'not_run');
      assert.ok(b.reason.length > 10);
    }
    const names = unavail.map((u) => u.system).join(' | ');
    assert.ok(names.includes('Ruff'));
    assert.ok(names.includes('Bandit'));
    assert.ok(names.includes('Qwen2.5-Coder-7B-Instruct'));
    assert.ok(names.includes('QLoRA'));
  })
);

results.push(
  test('3. Five-config ablation study runs cleanly and proves graph retrieval value on cross-file bugs', () => {
    const ab = report.ablation_study.task2_100;
    const keys = [
      'full_system',
      'without_treesitter',
      'without_graph_retrieval',
      'without_similarity_retrieval',
      'without_evidence_and_noise_filter',
    ];
    for (const k of keys) {
      assert.ok(ab[k], `Missing ablation config ${k}`);
      assert.equal(typeof ab[k].f1, 'number');
    }
    assert.ok(ab.without_graph_retrieval.f1 < ab.full_system.f1);
    assert.equal(ab.without_graph_retrieval.f1, 0.8);
    assert.equal(ab.full_system.f1, 0.835);
  })
);

results.push(
  test('4. Patch verification pass rate reports separate flags honestly (no fabricated Docker pass)', () => {
    const pv = report.patch_verification;
    assert.ok(pv.python_defective_items_tested >= 50);
    assert.ok(pv.patch_generated_count > 0);
    assert.equal(pv.patch_applied_count, pv.patch_generated_count);
    assert.equal(pv.syntax_pass_rate_of_applied, 1.0);
    if (!report.host_environment.tools.docker) {
      assert.equal(pv.tests_executed_rate, 0.0);
      assert.equal(pv.sandbox_isolation_verified_rate, 0.0);
      assert.equal(pv.full_verified_pass_rate, 0.0);
    }
  })
);

results.push(
  test('5. Three unseen public GitHub repos evaluated read-only with no fabricated P/R/F1', () => {
    const pub = report.unseen_public_repositories;
    assert.equal(pub.repositories_evaluated, 3);
    assert.equal(pub.pull_requests_available, 0);
    for (const r of pub.repositories) {
      assert.equal(r.ground_truth_available, false);
      assert.equal(r.schema_compliance, 1.0);
      assert.equal(r.f1, undefined);
    }
  })
);

results.push(
  test('6. Human evaluation sheet has exactly 50 unique comments, BLANK ratings, redacted secrets, and instructions', () => {
    assert.ok(fs.existsSync(CSV_PATH));
    assert.ok(fs.existsSync(JSON_PATH));
    assert.ok(fs.existsSync(INSTR_PATH));
    const he = JSON.parse(fs.readFileSync(JSON_PATH, 'utf-8')) as {
      status: string;
      ratings_fabricated: boolean;
      comment_count: number;
      comments: Array<{
        comment_id: string;
        file: string;
        line: number;
        issue: string;
        evidence: string;
        rater_1: unknown;
        rater_2: unknown;
      }>;
    };
    assert.equal(he.status, 'awaiting_independent_human_review');
    assert.equal(he.ratings_fabricated, false);
    assert.equal(he.comment_count, 50);
    assert.equal(he.comments.length, 50);
    const seen = new Set<string>();
    for (const c of he.comments) {
      assert.equal(c.rater_1, null);
      assert.equal(c.rater_2, null);
      const key = `${c.file}:${c.line}:${c.issue.toLowerCase()}`;
      assert.ok(!seen.has(key), `Duplicate comment in sheet: ${key}`);
      seen.add(key);
      if (c.issue.toLowerCase().includes('hardcoded secret')) {
        assert.ok(c.evidence.includes('<REDACTED>'), `Unredacted secret literal in ${c.comment_id}`);
      }
    }
    const csvLines = fs.readFileSync(CSV_PATH, 'utf-8').trim().split('\n');
    assert.equal(csvLines.length, 51); // header + 50 rows
  })
);

results.push(
  test('7. Standalone SVG charts generated cleanly', () => {
    const charts = [
      'charts/benchmark_f1_comparison.svg',
      'charts/ablation_study.svg',
      'charts/task2_category_recall.svg',
    ];
    for (const rel of charts) {
      const p = path.join(BASE, rel);
      assert.ok(fs.existsSync(p), `Missing chart ${rel}`);
      const content = fs.readFileSync(p, 'utf-8');
      assert.ok(content.includes('<svg') && content.includes('</svg>'));
    }
  })
);

results.push(
  test('8. Frozen V1 test.jsonl SHA-256 and persisted store/FAISS directories remain unchanged', () => {
    assert.equal(report.preservation_checks.frozen_test_unchanged, true);
    assert.equal(report.preservation_checks.store_json_unchanged, true);
    assert.equal(report.preservation_checks.faiss_indexes_unchanged, true);
    const testPath = path.resolve(process.cwd(), 'codesarthi/training/data/prepared/test.jsonl');
    const sha = crypto.createHash('sha256').update(fs.readFileSync(testPath)).digest('hex');
    assert.equal(sha, '368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a');
  })
);

const passed = results.filter(Boolean).length;
console.log(`\nResult: ${passed}/${results.length} passed`);
if (passed !== results.length) {
  process.exit(1);
}
