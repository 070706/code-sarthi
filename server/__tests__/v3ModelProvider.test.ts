import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

interface ProviderHealth {
  requested_provider: string;
  ready: boolean;
  base_model: string;
  adapter_configured: boolean;
  adapter_exists_local: boolean;
  adapter_has_config: boolean;
  adapter_has_weights: boolean;
  hf_token_configured: boolean;
  model_loaded: boolean;
  model_load_count: number;
  quant_mode: string;
  real_inference_verified: boolean;
  dependencies: Record<string, boolean>;
  hardware: {device: string; cuda_available: boolean; nf4_supported: boolean};
  missing_requirements: string[];
}

interface ProviderReview {
  ok: boolean;
  error_code?: string;
  requested_provider: string;
  active_provider: string;
  analysis_mode: string;
  llm_invoked: boolean;
  fallback_active: boolean;
  fallback_reason: string | null;
  model_health: ProviderHealth;
  context: {context_layers: string[]; chunks: Array<{chunk_id: string}>};
  kept_findings: Array<{
    file: string;
    line: number;
    severity: string;
    source: string;
    category: string;
    evidence: string;
  }>;
  dropped_findings: Array<{drop_reason: string}>;
}

function callProvider(command: 'health' | 'review', payload: Record<string, unknown>) {
  const proc = spawnSync('python3', ['engine/v3_model_provider.py', command], {
    input: JSON.stringify(payload),
    encoding: 'utf-8',
    maxBuffer: 10 * 1024 * 1024,
  });
  assert.equal(proc.status, 0, proc.stderr || proc.stdout);
  return JSON.parse(proc.stdout);
}

let passed = 0;
function test(name: string, fn: () => void) {
  fn();
  passed += 1;
  console.log(`PASS ${passed}: ${name}`);
}

// 1. Honest health check on current CPU host
test('health reports honest ast_only status and never exposes secret values', () => {
  const h = callProvider('health', {}) as ProviderHealth;
  assert.equal(h.requested_provider, 'ast_only');
  assert.equal(h.ready, true);
  assert.equal(h.base_model, 'Qwen/Qwen2.5-Coder-7B-Instruct');
  assert.equal(h.model_loaded, false);
  assert.equal(h.real_inference_verified, false);
  assert.equal(h.hardware.nf4_supported, false);
  assert.equal(typeof h.hf_token_configured, 'boolean');
  assert.ok(!/"hf_[A-Za-z0-9]{10,}"/.test(JSON.stringify(h)));
});

// 2. local_transformers missing deps/adapter falls back honestly (never impersonates LLM)
test('local_transformers without adapter/GPU honestly falls back to ast_only_fallback', () => {
  const code = 'def bad(x):\n    return eval(x)\n';
  const res = callProvider('review', {
    files: {'sec.py': code},
    diff: 'diff --git a/sec.py b/sec.py\n+++ b/sec.py\n@@ -1,2 +1,2 @@\n def bad(x):\n+    return eval(x)\n',
    model_config: {provider: 'local_transformers', allow_ast_fallback: true},
  }) as ProviderReview;
  assert.equal(res.ok, true);
  assert.equal(res.requested_provider, 'local_transformers');
  assert.equal(res.active_provider, 'ast_only');
  assert.equal(res.analysis_mode, 'ast_only_fallback');
  assert.equal(res.llm_invoked, false);
  assert.equal(res.fallback_active, true);
  assert.ok(res.fallback_reason && res.fallback_reason.includes('not ready'));
  assert.equal(res.kept_findings.length, 1);
  assert.equal(res.kept_findings[0].source, 'codesarthi_v3_engine');
  assert.equal(res.model_health.real_inference_verified, false);
});

// 3. Disabling fallback returns structured model_not_ready error
test('local_transformers with allow_ast_fallback=false returns model_not_ready error', () => {
  const res = callProvider('review', {
    files: {'sec.py': 'def bad(x):\n    return eval(x)\n'},
    diff: '+++ b/sec.py\n+    return eval(x)\n',
    model_config: {provider: 'local_transformers', allow_ast_fallback: false},
  }) as ProviderReview;
  assert.equal(res.ok, false);
  assert.equal(res.error_code, 'model_not_ready');
  assert.equal(res.active_provider, 'none');
  assert.equal(res.llm_invoked, false);
  assert.equal(res.kept_findings.length, 0);
});

// 4. Local adapter directory validation detects missing weights vs valid structure
test('adapter path inspector checks adapter_config.json and weight files accurately', () => {
  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), 'cs_adapter_check_'));
  try {
    fs.writeFileSync(path.join(tmpDir, 'adapter_config.json'), '{}');
    const incomplete = callProvider('health', {
      model_config: {provider: 'local_transformers', adapter_path: tmpDir},
    }) as ProviderHealth;
    assert.equal(incomplete.adapter_exists_local, true);
    assert.equal(incomplete.adapter_has_config, true);
    assert.equal(incomplete.adapter_has_weights, false);
    assert.ok(incomplete.missing_requirements.includes('file:adapter_weights(.safetensors/.bin)'));

    fs.writeFileSync(path.join(tmpDir, 'adapter_model.safetensors'), 'dummy-test-bytes');
    const complete = callProvider('health', {
      model_config: {provider: 'local_transformers', adapter_path: tmpDir},
    }) as ProviderHealth;
    assert.equal(complete.adapter_has_config, true);
    assert.equal(complete.adapter_has_weights, true);
    assert.ok(!complete.missing_requirements.includes('file:adapter_weights(.safetensors/.bin)'));
  } finally {
    fs.rmSync(tmpDir, {recursive: true, force: true});
  }
});

// 5. Singleton reuse, timeout handling, malformed JSON rejection, critical severity preservation & AST vs adapter comparison
test('Python unit check: singleton reuse, timeout, schema validation, critical severity, AST vs mocked adapter', () => {
  const py = spawnSync(
    'python3',
    [
      '-c',
      `
import json, sys, time
sys.path.insert(0, "engine")
import v3_model_provider as mp

# Test-only mocked backend (NOT real QLoRA inference)
class MockModel:
    def __init__(self, output, delay=0.0):
        self.output = output
        self.delay = delay
    def generate_text(self, prompt, max_new_tokens=1024, temperature=0.1):
        if self.delay:
            time.sleep(self.delay)
        return self.output

sample_code = "def apply_coupon(price: float, min_spend: float, discount: float) -> float:\\n    if price <= min_spend:\\n        return max(0.0, price - discount)\\n    return price\\n"
sample_diff = "diff --git a/commerce/coupon_rules.py b/commerce/coupon_rules.py\\n--- a/commerce/coupon_rules.py\\n+++ b/commerce/coupon_rules.py\\n@@ -1,4 +1,4 @@\\n def apply_coupon(price: float, min_spend: float, discount: float) -> float:\\n+    if price <= min_spend:\\n         return max(0.0, price - discount)\\n     return price\\n"
sample_chunks = [{"chunk_id": "commerce/coupon_rules.py::apply_coupon::1", "file_path": "commerce/coupon_rules.py", "symbol_name": "apply_coupon", "symbol_type": "function", "start_line": 1, "end_line": 4, "code": sample_code, "commit_sha": "HEAD"}]

# 1. AST-only misses semantic inverted comparison
ast_res = mp.review_with_model_provider({
    "files": {"commerce/coupon_rules.py": sample_code},
    "diff": sample_diff,
    "chunks": sample_chunks,
    "graph": {"nodes": [], "edges": []},
    "model_config": {"provider": "ast_only"},
})
assert ast_res["analysis_mode"] == "ast_only"
assert ast_res["llm_invoked"] is False
assert len(ast_res["kept_findings"]) == 0

# 2. Singleton loader loads ONCE across 2 calls, preserves critical severity, drops fabricated evidence
mock_json = json.dumps([
    {"file": "commerce/coupon_rules.py", "line": 2, "issue": "Inverted minimum-spend comparison", "reason": "Uses <= instead of >=", "severity": "critical", "confidence": 0.91, "evidence": "if price <= min_spend:", "category": "correctness", "suggested_fix": "Use >="},
    {"file": "commerce/coupon_rules.py", "line": 2, "issue": "Hallucinated issue", "reason": "Not in file", "severity": "high", "confidence": 0.90, "evidence": "nonexistent_call()", "category": "security", "suggested_fix": "none"}
])
load_calls = []
def fake_loader(cfg, hw):
    load_calls.append(1)
    return MockModel(mock_json), object(), "mock_nf4_test"

singleton = mp.LocalTransformersSingleton(loader_fn=fake_loader)
r1 = mp.review_with_model_provider({
    "files": {"commerce/coupon_rules.py": sample_code},
    "diff": sample_diff,
    "chunks": sample_chunks,
    "graph": {"nodes": [], "edges": []},
    "model_config": {"provider": "local_transformers", "adapter_path": "mock/v2-adapter"},
}, singleton=singleton)
r2 = mp.review_with_model_provider({
    "files": {"commerce/coupon_rules.py": sample_code},
    "diff": sample_diff,
    "chunks": sample_chunks,
    "graph": {"nodes": [], "edges": []},
    "model_config": {"provider": "local_transformers", "adapter_path": "mock/v2-adapter"},
}, singleton=singleton)

assert len(load_calls) == 1, f"expected 1 load, got {len(load_calls)}"
assert r1["llm_invoked"] is True
assert r1["analysis_mode"] == "llm_adapter_mock_test"
assert r1["model_health"]["real_inference_verified"] is False
assert len(r1["kept_findings"]) == 1
assert r1["kept_findings"][0]["severity"] == "critical"
assert r1["kept_findings"][0]["source"] == "v2_qlora_adapter_llm"
assert any(d["drop_reason"] == "evidence_line_mismatch" for d in r1["dropped_findings"])
assert "enclosing_function" in r1["context"]["context_layers"]
assert r2["model_health"]["model_load_count"] == 1

# 3. Unload clears cached instance
singleton.unload()
assert singleton.is_loaded is False

# 4. Timeout triggers honest fallback (when allowed) and structured error (when disallowed)
slow_singleton = mp.LocalTransformersSingleton(loader_fn=lambda cfg, hw: (MockModel("[]", delay=0.5), object(), "mock_slow"))
timeout_fb = mp.review_with_model_provider({
    "files": {"commerce/coupon_rules.py": sample_code},
    "diff": sample_diff,
    "model_config": {"provider": "local_transformers", "timeout_s": 0.08, "allow_ast_fallback": True},
}, singleton=slow_singleton)
assert timeout_fb["fallback_active"] is True
assert "timed out" in (timeout_fb["fallback_reason"] or "")
assert timeout_fb["llm_invoked"] is False

timeout_err = mp.review_with_model_provider({
    "files": {"commerce/coupon_rules.py": sample_code},
    "diff": sample_diff,
    "model_config": {"provider": "local_transformers", "timeout_s": 0.08, "allow_ast_fallback": False},
}, singleton=slow_singleton)
assert timeout_err["ok"] is False
assert timeout_err["error_code"] == "inference_failed"

# 5. Malformed non-JSON output triggers honest fallback instead of silent crash
bad_json_singleton = mp.LocalTransformersSingleton(loader_fn=lambda cfg, hw: (MockModel("not valid json"), object(), "mock_bad"))
bad_res = mp.review_with_model_provider({
    "files": {"commerce/coupon_rules.py": sample_code},
    "diff": sample_diff,
    "model_config": {"provider": "local_transformers", "allow_ast_fallback": True},
}, singleton=bad_json_singleton)
assert bad_res["fallback_active"] is True
assert bad_res["llm_invoked"] is False
print("PY_PROVIDER_CHECKS_OK")
`,
    ],
    {encoding: 'utf-8'}
  );
  assert.equal(py.status, 0, py.stderr || py.stdout);
  assert.ok(py.stdout.includes('PY_PROVIDER_CHECKS_OK'));
});

// 6. Frontend bundle security boundary check
test('no HF_TOKEN values, VITE_ secret vars, env reads, or model weights exist in src/ bundle', () => {
  const srcRoot = path.resolve(process.cwd(), 'src');
  const forbiddenPatterns = [
    /VITE_HF_TOKEN/,
    /VITE_CODESARTHI_ADAPTER/,
    /process\.env\.HF_TOKEN/,
    /import\.meta\.env\.VITE_.*TOKEN/,
    /hf_[A-Za-z0-9]{12,}/,
    /\.safetensors/,
    /adapter_model\.bin/,
  ];
  const walk = (dir: string) => {
    for (const entry of fs.readdirSync(dir, {withFileTypes: true})) {
      const full = path.join(dir, entry.name);
      if (entry.isDirectory()) walk(full);
      else if (/\.(ts|tsx|js|jsx|css|html)$/.test(entry.name)) {
        const text = fs.readFileSync(full, 'utf-8');
        for (const pat of forbiddenPatterns) {
          assert.ok(!pat.test(text), `Found forbidden secret/weight pattern ${pat} in ${full}`);
        }
      }
    }
  };
  walk(srcRoot);
});

// 7. Original V2 dataset and persisted indexes untouched
test('frozen V1 test.jsonl and persisted FAISS/vector indexes remain intact', () => {
  const testJsonl = path.resolve(process.cwd(), 'codesarthi/training/data/prepared/test.jsonl');
  const hash = crypto.createHash('sha256').update(fs.readFileSync(testJsonl)).digest('hex');
  assert.equal(hash, '368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a');
  const faissFiles = fs.readdirSync(path.resolve(process.cwd(), '.codesarthi_data/faiss_indexes'));
  assert.ok(faissFiles.length >= 6);
});

console.log(`\nAll ${passed} V3 model provider regression tests passed.`);
