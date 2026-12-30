import fs from 'fs';
import path from 'path';

export type ModelProviderKind = 'ast_only' | 'local_transformers' | 'vllm';

export interface EnvConfig {
  port: number;
  modelProvider: ModelProviderKind;
  hfBaseModel: string;
  adapterPath: string;
  adapterExistsOnDisk: boolean;
  adapterHasConfig: boolean;
  adapterHasWeights: boolean;
  hfTokenConfigured: boolean;
  inferenceTimeoutS: number;
  maxNewTokens: number;
  loadIn4Bit: boolean;
  allowAstFallback: boolean;
  vllmConfigured: boolean;
  vllmModel: string;
  faissIndexDir: string;
  databaseConfigured: boolean;
  databaseIsSupabase: boolean;
  supabaseUrlConfigured: boolean;
  supabaseAnonKeyConfigured: boolean;
  supabaseServiceKeyConfigured: boolean;
  supabaseStorageBucket: string;
  supabaseConfigured: boolean;
  redisConfigured: boolean;
  redisIsUpstash: boolean;
  githubTokenConfigured: boolean;
  githubWebhookSecretConfigured: boolean;
  warnings: string[];
}

function normalizeProvider(raw: string | undefined): ModelProviderKind {
  const val = (raw || 'ast_only').trim().toLowerCase();
  if (val === 'local_transformers' || val === 'transformers' || val === 'peft') {
    return 'local_transformers';
  }
  if (val === 'vllm') {
    return 'vllm';
  }
  return 'ast_only';
}

function parseBoolEnv(raw: string | undefined, fallback: boolean): boolean {
  if (!raw || !raw.trim()) return fallback;
  return ['1', 'true', 'yes', 'on'].includes(raw.trim().toLowerCase());
}

export function getEnvConfig(): EnvConfig {
  const warnings: string[] = [];
  const requestedRaw = process.env.MODEL_PROVIDER;
  let modelProvider = normalizeProvider(requestedRaw);

  if (requestedRaw && !['ast_only', 'local_transformers', 'transformers', 'peft', 'vllm'].includes(requestedRaw.trim().toLowerCase())) {
    warnings.push(`Unknown MODEL_PROVIDER="${requestedRaw}"; falling back safely to "ast_only".`);
    modelProvider = 'ast_only';
  }

  const hfBaseModel = (process.env.HF_BASE_MODEL || process.env.VLLM_MODEL_NAME || 'Qwen/Qwen2.5-Coder-7B-Instruct').trim();
  const adapterPath = (process.env.CODESARTHI_ADAPTER_PATH || '').trim();
  const resolvedAdapter = adapterPath ? path.resolve(process.cwd(), adapterPath) : '';
  const adapterExistsOnDisk = Boolean(resolvedAdapter) && fs.existsSync(resolvedAdapter);
  let adapterHasConfig = false;
  let adapterHasWeights = false;
  if (adapterExistsOnDisk && fs.statSync(resolvedAdapter).isDirectory()) {
    adapterHasConfig = fs.existsSync(path.join(resolvedAdapter, 'adapter_config.json'));
    adapterHasWeights = fs
      .readdirSync(resolvedAdapter)
      .some((name) => /\.(safetensors|bin)$/i.test(name));
  }
  const hfTokenConfigured = Boolean(process.env.HF_TOKEN?.trim());
  const inferenceTimeoutS = Math.max(5, Number(process.env.CODESARTHI_INFERENCE_TIMEOUT_S || 90));
  const maxNewTokens = Math.max(64, Number(process.env.CODESARTHI_MAX_NEW_TOKENS || 1024));
  const loadIn4Bit = parseBoolEnv(process.env.CODESARTHI_LOAD_IN_4BIT, true);
  const allowAstFallback = parseBoolEnv(process.env.CODESARTHI_ALLOW_AST_FALLBACK, true);
  const vllmUrl = (process.env.VLLM_BASE_URL || '').trim();
  const vllmConfigured = Boolean(vllmUrl);
  const vllmModel = (process.env.VLLM_MODEL_NAME || hfBaseModel).trim();

  if (modelProvider === 'local_transformers' && !adapterExistsOnDisk && !hfTokenConfigured) {
    warnings.push(
      'MODEL_PROVIDER=local_transformers is set, but CODESARTHI_ADAPTER_PATH does not exist locally and HF_TOKEN is unset; model will report not ready.'
    );
  }
  if (modelProvider === 'local_transformers' && adapterExistsOnDisk && (!adapterHasConfig || !adapterHasWeights)) {
    warnings.push(
      'CODESARTHI_ADAPTER_PATH exists but is missing adapter_config.json or weight files (.safetensors/.bin).'
    );
  }
  if (modelProvider === 'vllm' && !vllmConfigured) {
    warnings.push(
      'MODEL_PROVIDER=vllm is set, but VLLM_BASE_URL is empty; falling back gracefully to ast_only until configured.'
    );
  }

  const dbUrl = (process.env.DATABASE_URL || '').trim();
  const supabaseUrl = (process.env.SUPABASE_URL || '').trim();
  const supabaseAnonKey = (process.env.SUPABASE_ANON_KEY || process.env.SUPABASE_PUBLISHABLE_KEY || '').trim();
  const supabaseServiceKey = (process.env.SUPABASE_SERVICE_ROLE_KEY || process.env.SUPABASE_SECRET_KEY || '').trim();
  const supabaseStorageBucket = (process.env.SUPABASE_STORAGE_BUCKET || 'codesarthi-artifacts').trim() || 'codesarthi-artifacts';
  const supabaseUrlConfigured = Boolean(supabaseUrl);
  const supabaseAnonKeyConfigured = Boolean(supabaseAnonKey);
  const supabaseServiceKeyConfigured = Boolean(supabaseServiceKey);
  const supabaseConfigured = supabaseUrlConfigured && supabaseServiceKeyConfigured;
  if (supabaseUrlConfigured && !supabaseServiceKeyConfigured && supabaseAnonKeyConfigured) {
    warnings.push(
      'SUPABASE_URL and a publishable/anon key are set, but SUPABASE_SERVICE_ROLE_KEY is missing; server-side schema sync and private storage remain disabled until a secret key is configured.'
    );
  }
  const redisUrl = (process.env.REDIS_URL || '').trim();
  const faissIndexDir = process.env.FAISS_INDEX_DIR?.trim()
    ? path.resolve(process.cwd(), process.env.FAISS_INDEX_DIR.trim())
    : path.resolve(process.cwd(), '.codesarthi_data', 'faiss_indexes');

  return {
    port: Number(process.env.PORT || 3000),
    modelProvider,
    hfBaseModel,
    adapterPath,
    adapterExistsOnDisk,
    adapterHasConfig,
    adapterHasWeights,
    hfTokenConfigured,
    inferenceTimeoutS,
    maxNewTokens,
    loadIn4Bit,
    allowAstFallback,
    vllmConfigured,
    vllmModel,
    faissIndexDir,
    databaseConfigured: Boolean(dbUrl) || supabaseConfigured,
    databaseIsSupabase: dbUrl.includes('supabase.co') || dbUrl.includes('supabase.com') || supabaseUrlConfigured,
    supabaseUrlConfigured,
    supabaseAnonKeyConfigured,
    supabaseServiceKeyConfigured,
    supabaseStorageBucket,
    supabaseConfigured,
    redisConfigured: Boolean(redisUrl),
    redisIsUpstash: redisUrl.includes('upstash.io'),
    githubTokenConfigured: Boolean(process.env.GITHUB_TOKEN?.trim()),
    githubWebhookSecretConfigured: Boolean(process.env.GITHUB_WEBHOOK_SECRET?.trim()),
    warnings,
  };
}
