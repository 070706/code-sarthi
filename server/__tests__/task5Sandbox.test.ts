import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';

interface SandboxAttempt {
  attempt_number: number;
  rule: string;
  patch_generated: boolean;
  patch_applied: boolean;
  tests_executed: boolean;
  tests_passed: boolean;
  sandbox_isolation_verified: boolean;
  exit_code: number;
  stdout: string;
  stderr: string;
  timed_out: boolean;
  resource_limited: boolean;
  temp_dir_cleaned: boolean;
}

interface SandboxResult {
  patch_generated: boolean;
  patch_applied: boolean;
  tests_executed: boolean;
  tests_passed: boolean;
  sandbox_isolation_verified: boolean;
  verified: boolean;
  sandbox_mode: string;
  test_runner: string;
  original_repo_modified: boolean;
  max_repair_attempts: number;
  repair_attempts_used: number;
  attempts: SandboxAttempt[];
  final_diff: string;
  stdout: string;
  stderr: string;
  exit_code: number;
  timed_out: boolean;
  resource_limited: boolean;
  temp_dir_cleaned: boolean;
  temp_dir_path: string;
  docker_available: boolean;
  docker_command_preview: string[];
  docker_security_audit: {secure: boolean; checks: Record<string, boolean>; violations: string[]};
  error?: string;
}

function runSandboxCli<T = SandboxResult>(
  command: 'health' | 'verify',
  payload: Record<string, unknown> = {},
  extraEnv: Record<string, string> = {}
): T {
  const proc = spawnSync('python3', ['engine/v3_sandbox.py', command], {
    input: JSON.stringify(payload),
    encoding: 'utf-8',
    env: {...process.env, ...extraEnv},
    timeout: 30_000,
  });
  assert.equal(proc.status, 0, `v3_sandbox.py failed: ${proc.stderr || proc.stdout}`);
  return JSON.parse(proc.stdout) as T;
}

function runInlinePythonJson<T = Record<string, unknown>>(code: string): T {
  const proc = spawnSync('python3', ['-c', code], {
    encoding: 'utf-8',
    timeout: 20_000,
  });
  assert.equal(proc.status, 0, `python3 check failed: ${proc.stderr || proc.stdout}`);
  return JSON.parse(proc.stdout) as T;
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

console.log('CodeSarthi Task 5 Docker Sandbox & Patch Verification Tests');

const results: boolean[] = [];

results.push(
  test('1. Health check exposes all 10 hardened Docker controls and honest no-Docker status', () => {
    const health = runSandboxCli<{
      status: string;
      active_backend: string;
      sandbox_isolation_available: boolean;
      tools: {docker_daemon_reachable: boolean};
      docker_command_preview: string[];
      docker_security_audit: {secure: boolean; checks: Record<string, boolean>; violations: string[]};
    }>('health');

    assert.equal(health.docker_security_audit.secure, true);
    assert.deepEqual(health.docker_security_audit.violations, []);
    const cmd = health.docker_command_preview;
    assert.ok(cmd.includes('--rm'));
    assert.ok(cmd.includes('--network') && cmd[cmd.indexOf('--network') + 1] === 'none');
    assert.ok(cmd.includes('--user') && cmd[cmd.indexOf('--user') + 1] === '10001:10001');
    assert.ok(cmd.includes('--read-only'));
    assert.ok(cmd.includes('--tmpfs'));
    assert.ok(cmd.includes('--cpus'));
    assert.ok(cmd.includes('--memory'));
    assert.ok(cmd.includes('--memory-swap'));
    assert.ok(cmd.includes('--pids-limit'));
    assert.ok(cmd.includes('--cap-drop') && cmd[cmd.indexOf('--cap-drop') + 1] === 'ALL');
    assert.ok(cmd.includes('--security-opt') && cmd[cmd.indexOf('--security-opt') + 1] === 'no-new-privileges:true');
    assert.ok(!cmd.join(' ').includes('docker.sock'));
    if (!health.tools.docker_daemon_reachable) {
      assert.equal(health.sandbox_isolation_available, false);
      assert.equal(health.active_backend, 'isolated_temp_sandbox');
    }
  })
);

results.push(
  test('2. Security auditor rejects weakened Docker commands (docker.sock, root, network host, secret env)', () => {
    const audit = runInlinePythonJson<{
      bad_socket: {secure: boolean};
      bad_root: {secure: boolean};
      bad_network: {secure: boolean};
      bad_secret: {secure: boolean};
      clamped_policy: {network_mode: string; user: string; max_repair_attempts: number};
    }>(`
import json
from engine.v3_sandbox import SandboxPolicy, verify_docker_command_security
base = [
    "docker", "run", "--rm", "--network", "none", "--user", "10001:10001",
    "--read-only", "--tmpfs", "/tmp:rw,noexec,nosuid,size=64m",
    "--cpus", "1.00", "--memory", "512m", "--memory-swap", "512m",
    "--pids-limit", "64", "--ulimit", "fsize=16777216:16777216",
    "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
    "-v", "/tmp/ws:/workspace:rw", "codesarthi-sandbox:latest", "pytest"
]
bad_socket = verify_docker_command_security(base + ["-v", "/var/run/docker.sock:/var/run/docker.sock"])
bad_root = verify_docker_command_security([x if x != "10001:10001" else "0:0" for x in base])
bad_network = verify_docker_command_security([x if x != "none" else "host" for x in base])
bad_secret = verify_docker_command_security(base[:-1] + ["-e", "HF_TOKEN=abc", "pytest"])
p = SandboxPolicy.from_dict({"network_mode": "bridge", "user": "root", "max_repair_attempts": 99})
print(json.dumps({
    "bad_socket": bad_socket,
    "bad_root": bad_root,
    "bad_network": bad_network,
    "bad_secret": bad_secret,
    "clamped_policy": {"network_mode": p.network_mode, "user": p.user, "max_repair_attempts": p.max_repair_attempts},
}))
`);
    assert.equal(audit.bad_socket.secure, false);
    assert.equal(audit.bad_root.secure, false);
    assert.equal(audit.bad_network.secure, false);
    assert.equal(audit.bad_secret.secure, false);
    assert.equal(audit.clamped_policy.network_mode, 'none');
    assert.equal(audit.clamped_policy.user, '10001:10001');
    assert.equal(audit.clamped_policy.max_repair_attempts, 2);
  })
);

results.push(
  test('3. Successful minimal patch applies only to isolated copy, passes tests, cleans up, and reports honest 5 flags', () => {
    const tmpRepo = fs.mkdtempSync(path.join(os.tmpdir(), 'cs_t5_repo_'));
    try {
      const origApp = `def parse_int(val):\n    try:\n        return int(val)\n    except:\n        return None\n`;
      const testPy = `import unittest\nfrom app import parse_int\nclass TestApp(unittest.TestCase):\n    def test_valid(self):\n        self.assertEqual(parse_int("7"), 7)\n    def test_invalid(self):\n        self.assertIsNone(parse_int("x"))\n    def test_keyboard_interrupt_propagates(self):\n        class Bad:\n            def __int__(self):\n                raise KeyboardInterrupt()\n        with self.assertRaises(KeyboardInterrupt):\n            parse_int(Bad())\nif __name__ == "__main__":\n    unittest.main()\n`;
      fs.writeFileSync(path.join(tmpRepo, 'app.py'), origApp, 'utf-8');
      fs.writeFileSync(path.join(tmpRepo, 'test_app.py'), testPy, 'utf-8');

      const res = runSandboxCli('verify', {
        repo_dir: tmpRepo,
        _allow_host_repo_path: true,
        file: 'app.py',
        finding: {file: 'app.py', line: 4, defect_type: 'exception_handling'},
      });

      assert.equal(res.patch_generated, true);
      assert.equal(res.patch_applied, true);
      assert.equal(res.tests_executed, true);
      assert.equal(res.tests_passed, true);
      assert.equal(res.original_repo_modified, false);
      assert.equal(res.temp_dir_cleaned, true);
      assert.ok(res.temp_dir_path && !fs.existsSync(res.temp_dir_path));
      assert.equal(res.repair_attempts_used, 0);
      assert.ok(res.final_diff.includes('except Exception:'));
      // Original repo must remain strictly unmodified!
      assert.equal(fs.readFileSync(path.join(tmpRepo, 'app.py'), 'utf-8'), origApp);
      // Honesty rule on no-Docker hosts:
      if (!res.docker_available) {
        assert.equal(res.sandbox_isolation_verified, false);
        assert.equal(res.verified, false);
      }
    } finally {
      fs.rmSync(tmpRepo, {recursive: true, force: true});
    }
  })
);

results.push(
  test('4. Failed patch exhausts exactly max 2 repair attempts (3 total) and captures stdout/stderr/exit_code', () => {
    const res = runSandboxCli('verify', {
      file: 'calc.py',
      files: {
        'calc.py': 'def add(a, b):\n    return a - b\n',
        'test_calc.py':
          'import unittest\nfrom calc import add\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n',
      },
      proposed_code: 'def add(a, b):\n    return a - b - 1\n',
      repair_candidates: [
        {code: 'def add(a, b):\n    return a * b\n'},
        {code: 'def add(a, b):\n    return a - b + 1\n'},
        {code: 'def add(a, b):\n    return a + b\n'}, // 4th candidate MUST never execute!
      ],
      policy: {max_repair_attempts: 2},
    });

    assert.equal(res.patch_generated, true);
    assert.equal(res.patch_applied, true);
    assert.equal(res.tests_executed, true);
    assert.equal(res.tests_passed, false);
    assert.equal(res.verified, false);
    assert.equal(res.max_repair_attempts, 2);
    assert.equal(res.attempts.length, 3);
    assert.equal(res.repair_attempts_used, 2);
    assert.notEqual(res.exit_code, 0);
    assert.ok((res.stderr + res.stdout).includes('FAIL'));
    assert.equal(res.temp_dir_cleaned, true);
    assert.ok(!fs.existsSync(res.temp_dir_path));
  })
);

results.push(
  test('5. Repair loop succeeds on repair attempt #2 and stops immediately', () => {
    const res = runSandboxCli('verify', {
      file: 'calc.py',
      files: {
        'calc.py': 'def add(a, b):\n    return a - b\n',
        'test_calc.py':
          'import unittest\nfrom calc import add\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n',
      },
      proposed_code: 'def add(a, b):\n    return a - b - 1\n',
      repair_candidates: [
        {code: 'def add(a, b):\n    return a * b\n'},
        {code: 'def add(a, b):\n    return a + b\n'},
      ],
      policy: {max_repair_attempts: 2},
    });

    assert.equal(res.patch_generated, true);
    assert.equal(res.patch_applied, true);
    assert.equal(res.tests_executed, true);
    assert.equal(res.tests_passed, true);
    assert.equal(res.attempts.length, 3);
    assert.equal(res.repair_attempts_used, 2);
    assert.equal(res.temp_dir_cleaned, true);
    if (!res.docker_available) {
      assert.equal(res.sandbox_isolation_verified, false);
      assert.equal(res.verified, false);
    }
  })
);

results.push(
  test('6. Path traversal and unapplicable unified diffs are rejected atomically', () => {
    const traversal = runSandboxCli('verify', {
      file: 'app.py',
      files: {'app.py': 'x = 1\n'},
      proposed_diff: '--- a/../../etc/passwd\n+++ b/../../etc/passwd\n@@ -1 +1 @@\n-root\n+hacked\n',
      policy: {max_repair_attempts: 0},
    });
    assert.equal(traversal.patch_generated, true);
    assert.equal(traversal.patch_applied, false);
    assert.equal(traversal.tests_executed, false);
    assert.equal(traversal.tests_passed, false);
    assert.equal(traversal.verified, false);
    assert.ok(traversal.stderr.toLowerCase().includes('traversal'));

    const dockerSock = runSandboxCli('verify', {
      file: 'app.py',
      files: {'app.py': 'x = 1\n'},
      proposed_diff: '--- a/var/run/docker.sock\n+++ b/var/run/docker.sock\n@@ -1 +1 @@\n-a\n+b\n',
      policy: {max_repair_attempts: 0},
    });
    assert.equal(dockerSock.patch_applied, false);
    assert.equal(dockerSock.verified, false);

    const mismatch = runSandboxCli('verify', {
      file: 'app.py',
      files: {'app.py': 'x = 1\n'},
      proposed_diff: '--- a/app.py\n+++ b/app.py\n@@ -1 +1 @@\n-nonexistent = 99\n+x = 2\n',
      policy: {max_repair_attempts: 0},
    });
    assert.equal(mismatch.patch_applied, false);
    assert.equal(mismatch.verified, false);
    assert.ok(mismatch.stderr.toLowerCase().includes('mismatch'));
  })
);

results.push(
  test('7. Timeout kills runaway test process and cleans up temp directory', () => {
    const res = runSandboxCli('verify', {
      file: 'app.py',
      files: {
        'app.py': 'x = 1\n',
        'test_hang.py': 'import time, unittest\nclass H(unittest.TestCase):\n    def test_hang(self):\n        time.sleep(10)\n',
      },
      proposed_code: 'x = 2\n',
      policy: {timeout_s: 1, max_repair_attempts: 0},
    });

    assert.equal(res.patch_applied, true);
    assert.equal(res.tests_executed, true);
    assert.equal(res.tests_passed, false);
    assert.equal(res.timed_out, true);
    assert.equal(res.exit_code, 124);
    assert.equal(res.verified, false);
    assert.equal(res.temp_dir_cleaned, true);
    assert.ok(!fs.existsSync(res.temp_dir_path));
  })
);

results.push(
  test('8. File-size resource violation (RLIMIT_FSIZE) is enforced and flagged', () => {
    const res = runSandboxCli('verify', {
      file: 'app.py',
      files: {
        'app.py': 'x = 1\n',
        'test_bigfile.py':
          'import unittest\nclass B(unittest.TestCase):\n    def test_write_too_large(self):\n        with open("blob.bin", "wb") as f:\n            f.write(b"A" * (3 * 1024 * 1024))\n            f.flush()\n',
      },
      proposed_code: 'x = 2\n',
      policy: {fsize_mb: 1, max_repair_attempts: 0},
    });

    assert.equal(res.patch_applied, true);
    assert.equal(res.tests_executed, true);
    assert.equal(res.tests_passed, false);
    assert.equal(res.resource_limited, true);
    assert.equal(res.verified, false);
    assert.equal(res.temp_dir_cleaned, true);
    assert.ok(!fs.existsSync(res.temp_dir_path));
  })
);

results.push(
  test('9. Host application secrets are scrubbed and invisible inside sandbox execution', () => {
    const sentinel = 'SUPER_SECRET_SENTINEL_XYZ_987654';
    const res = runSandboxCli(
      'verify',
      {
        file: 'app.py',
        files: {
          'app.py': 'x = 1\n',
          'test_env.py':
            'import os, unittest\nclass E(unittest.TestCase):\n    def test_no_secrets(self):\n        for k, v in os.environ.items():\n            assert "SUPER_SECRET_SENTINEL" not in v, f"Leaked via {k}"\n            assert "CODESARTHI_TEST_SECRET_TOKEN" not in k\n',
        },
        proposed_code: 'x = 2\n',
        policy: {max_repair_attempts: 0},
      },
      {CODESARTHI_TEST_SECRET_TOKEN: sentinel}
    );

    assert.equal(res.tests_executed, true);
    assert.equal(res.tests_passed, true);
    assert.equal(res.temp_dir_cleaned, true);
  })
);

results.push(
  test('10. Mocked Docker isolation contract sets verified=true ONLY with clean Docker run + all 5 flags', () => {
    const out = runInlinePythonJson<{
      ok_res: {
        patch_generated: boolean;
        patch_applied: boolean;
        tests_executed: boolean;
        tests_passed: boolean;
        sandbox_isolation_verified: boolean;
        verified: boolean;
      };
      fail_res: {
        sandbox_isolation_verified: boolean;
        tests_passed: boolean;
        verified: boolean;
      };
    }>(`
import json
from engine.v3_sandbox import handle_verify

payload = {
    "file": "app.py",
    "files": {
        "app.py": "def f():\\n    try:\\n        return 1\\n    except:\\n        return 0\\n",
        "test_app.py": "import unittest\\nclass T(unittest.TestCase):\\n    def test_ok(self): pass\\n",
    },
    "finding": {"file": "app.py", "line": 4, "defect_type": "exception_handling"},
    "policy": {"max_repair_attempts": 0},
}

ok_res = handle_verify(
    payload,
    docker_runner_override=lambda argv, timeout: {"exit_code": 0, "stdout": "1 passed", "stderr": "", "timed_out": False},
)
fail_res = handle_verify(
    payload,
    docker_runner_override=lambda argv, timeout: {"exit_code": 125, "stdout": "", "stderr": "cannot connect to the docker daemon", "timed_out": False},
)
print(json.dumps({
    "ok_res": {k: ok_res[k] for k in ("patch_generated", "patch_applied", "tests_executed", "tests_passed", "sandbox_isolation_verified", "verified")},
    "fail_res": {k: fail_res[k] for k in ("sandbox_isolation_verified", "tests_passed", "verified")},
}))
`);
    assert.deepEqual(out.ok_res, {
      patch_generated: true,
      patch_applied: true,
      tests_executed: true,
      tests_passed: true,
      sandbox_isolation_verified: true,
      verified: true,
    });
    assert.deepEqual(out.fail_res, {
      sandbox_isolation_verified: false,
      tests_passed: false,
      verified: false,
    });
  })
);

results.push(
  test('11. HTTP security rule blocks direct host repo_dir when allow_host_repo_path=False', () => {
    const res = runSandboxCli('verify', {
      repo_dir: '/etc',
      _allow_host_repo_path: false,
      file: 'passwd',
    });
    assert.equal(res.patch_applied, false);
    assert.equal(res.verified, false);
    assert.ok((res.error || '').toLowerCase().includes('disabled'));
  })
);

results.push(
  test('12. Preserved frozen V1 test.jsonl SHA-256 and FAISS index directory remain intact', () => {
    const testPath = path.resolve(process.cwd(), 'codesarthi/training/data/prepared/test.jsonl');
    const sha = crypto.createHash('sha256').update(fs.readFileSync(testPath)).digest('hex');
    assert.equal(sha, '368ab227726ca5aeb4bd0850819950e0526fc6c7cc4c30d7a644eee827a2339a');
    const faissDir = path.resolve(process.cwd(), '.codesarthi_data/faiss_indexes');
    assert.ok(fs.existsSync(faissDir));
    assert.ok(fs.readdirSync(faissDir).length >= 1);
  })
);

const passed = results.filter(Boolean).length;
console.log(`\nResult: ${passed}/${results.length} passed`);
if (passed !== results.length) {
  process.exit(1);
}
