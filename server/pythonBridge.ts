import {spawn} from 'child_process';
import fs from 'fs';
import path from 'path';

const ENGINE_PATH = path.resolve(process.cwd(), 'engine', 'codesarthi_engine.py');
const V3_ENGINE_PATH = path.resolve(process.cwd(), 'engine', 'codesarthi_v3.py');
const V3_PROVIDER_PATH = path.resolve(process.cwd(), 'engine', 'v3_model_provider.py');
const V3_SANDBOX_PATH = path.resolve(process.cwd(), 'engine', 'v3_sandbox.py');
const V3_CONTEXT_PATH = path.resolve(process.cwd(), 'engine', 'codesarthi_context_v3.py');
const V3_NOISE_PATH = path.resolve(process.cwd(), 'engine', 'v3_noise_reduction.py');
const TIMEOUT_MS = 60_000;

function spawnPythonScript<T>(
  scriptPath: string,
  command: string | null,
  payload: Record<string, unknown>,
  timeoutMs = TIMEOUT_MS
): Promise<T> {
  return new Promise((resolve, reject) => {
    const args = command ? [scriptPath, command] : [scriptPath];
    const proc = spawn('python3', args, {
      shell: false,
      stdio: ['pipe', 'pipe', 'pipe'],
    });

    let stdout = '';
    let stderr = '';
    let settled = false;

    const timer = setTimeout(() => {
      if (!settled) {
        settled = true;
        proc.kill('SIGKILL');
        reject(new Error(`Python engine timed out after ${timeoutMs / 1000}s.`));
      }
    }, timeoutMs);

    proc.stdout.on('data', (chunk: Buffer) => {
      stdout += chunk.toString('utf-8');
    });

    proc.stderr.on('data', (chunk: Buffer) => {
      stderr += chunk.toString('utf-8');
    });

    proc.on('error', (err) => {
      clearTimeout(timer);
      if (!settled) {
        settled = true;
        reject(new Error(`Failed to launch python3: ${err.message}`));
      }
    });

    proc.on('close', (code) => {
      clearTimeout(timer);
      if (settled) return;
      settled = true;
      if (code !== 0) {
        reject(new Error(stderr.trim() || `Python engine exited with code ${code}`));
        return;
      }
      try {
        resolve(JSON.parse(stdout) as T);
      } catch {
        reject(new Error(`Invalid JSON from Python engine: ${stdout.slice(0, 300)}`));
      }
    });

    proc.stdin.write(JSON.stringify(payload));
    proc.stdin.end();
  });
}

export function runPythonEngine<T = Record<string, unknown>>(
  command: 'index' | 'review' | 'patch' | 'clean_dataset' | 'vector_search' | 'vector_stats',
  payload: Record<string, unknown>
): Promise<T> {
  return spawnPythonScript<T>(ENGINE_PATH, command, payload);
}

export function runV3Engine<T = Record<string, unknown>>(
  command: 'review' | 'patch' | 'evaluate_benchmark',
  payload: Record<string, unknown>
): Promise<T> {
  return spawnPythonScript<T>(V3_ENGINE_PATH, command, payload);
}

export function runV3ModelProvider<T = Record<string, unknown>>(
  command: 'health' | 'review',
  payload: Record<string, unknown> = {},
  timeoutMs = 105_000
): Promise<T> {
  return spawnPythonScript<T>(V3_PROVIDER_PATH, command, payload, timeoutMs);
}

export function runV3Sandbox<T = Record<string, unknown>>(
  command: 'health' | 'verify',
  payload: Record<string, unknown> = {},
  timeoutMs = 120_000
): Promise<T> {
  return spawnPythonScript<T>(V3_SANDBOX_PATH, command, payload, timeoutMs);
}

export function runTask3Context<T = Record<string, unknown>>(
  command: 'retrieve' | 'review',
  payload: Record<string, unknown>,
  timeoutMs = TIMEOUT_MS
): Promise<T> {
  return spawnPythonScript<T>(V3_CONTEXT_PATH, command, payload, timeoutMs);
}

export function runNoiseReductionV3<T = Record<string, unknown>>(
  payload: Record<string, unknown>,
  timeoutMs = TIMEOUT_MS
): Promise<T> {
  return spawnPythonScript<T>(V3_NOISE_PATH, null, payload, timeoutMs);
}

export function collectWorkspaceFiles(
  dir: string,
  base: string,
  ignored = new Set([
    '.git', '.hg', '.svn', '.venv', 'venv', 'env', '__pycache__',
    'node_modules', 'dist', 'build', 'out', '.next', 'target', 'vendor', 'coverage',
  ])
): Record<string, string> {
  const result: Record<string, string> = {};
  if (!fs.existsSync(dir)) return result;

  const walk = (current: string) => {
    for (const entry of fs.readdirSync(current, {withFileTypes: true})) {
      if (ignored.has(entry.name) || entry.name.endsWith('.egg-info')) continue;
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (entry.isFile()) {
        const rel = path.relative(base, full).split(path.sep).join('/');
        if (/\.(py|js|jsx|mjs|cjs|ts|tsx|mts|cts|yaml|yml|md|txt|json)$/i.test(entry.name)) {
          const stat = fs.statSync(full);
          if (stat.size <= 512_000) {
            result[rel] = fs.readFileSync(full, 'utf-8');
          }
        }
      }
    }
  };

  walk(dir);
  return result;
}
