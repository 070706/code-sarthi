-- CodeSarthi V3 — Supabase PostgreSQL Schema & Storage Migration
-- Run this script once in the Supabase Dashboard -> SQL Editor.
-- It is idempotent (safe to re-run) and enables Row Level Security (RLS) on every table.
-- Backend requests MUST use a server-side secret key (SUPABASE_SERVICE_ROLE_KEY / sb_secret_...),
-- which bypasses RLS. Anonymous/publishable keys are denied by default so private code and
-- findings are never exposed publicly.

create extension if not exists pgcrypto;

-- Helper trigger to keep updated_at current
create or replace function public.codesarthi_set_updated_at()
returns trigger
language plpgsql
as $$
begin
  new.updated_at = now();
  return new;
end;
$$;

-- 1. Users
create table if not exists public.users (
  id text primary key,
  email text not null unique,
  full_name text not null,
  password_hash text not null,
  role text not null default 'developer' check (role in ('developer', 'admin')),
  github_username text,
  github_connected boolean not null default false,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

drop trigger if exists trg_users_updated_at on public.users;
create trigger trg_users_updated_at before update on public.users
for each row execute function public.codesarthi_set_updated_at();

-- 2. User Settings
create table if not exists public.user_settings (
  user_id text primary key references public.users(id) on delete cascade,
  min_confidence double precision not null default 0.65,
  min_severity text not null default 'low' check (min_severity in ('critical', 'high', 'medium', 'low')),
  ignored_folders jsonb not null default '[]'::jsonb,
  auto_review_enabled boolean not null default false,
  default_strategy text not null default 'graph' check (default_strategy in ('diff', 'similarity', 'graph', 'combined')),
  max_tokens integer not null default 4096,
  sandbox_timeout_seconds integer not null default 60,
  sandbox_memory_mb integer not null default 512,
  updated_at timestamptz not null default now()
);

drop trigger if exists trg_user_settings_updated_at on public.user_settings;
create trigger trg_user_settings_updated_at before update on public.user_settings
for each row execute function public.codesarthi_set_updated_at();

-- 3. Repositories
create table if not exists public.repositories (
  id text primary key,
  owner_id text not null references public.users(id) on delete cascade,
  full_name text not null,
  description text not null default '',
  default_branch text not null default 'main',
  source_type text not null check (source_type in ('workspace', 'github', 'custom')),
  repo_url text,
  languages jsonb not null default '{}'::jsonb,
  last_commit_sha text not null default '',
  indexing_status text not null default 'idle',
  last_scanned_at timestamptz,
  stats jsonb not null default '{}'::jsonb,
  skipped_breakdown jsonb,
  skipped_files jsonb,
  parse_errors jsonb,
  fetch_errors jsonb,
  truncated boolean default false,
  parser_backends jsonb,
  fetch_method text,
  last_incremental_summary jsonb,
  vector_index jsonb,
  last_error text,
  file_hashes jsonb not null default '{}'::jsonb,
  files_content jsonb not null default '{}'::jsonb,
  indexed_files jsonb not null default '[]'::jsonb,
  chunks jsonb not null default '[]'::jsonb,
  graph jsonb not null default '{"nodes":[],"edges":[]}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_repositories_owner on public.repositories(owner_id);
create index if not exists idx_repositories_full_name on public.repositories(full_name);

drop trigger if exists trg_repositories_updated_at on public.repositories;
create trigger trg_repositories_updated_at before update on public.repositories
for each row execute function public.codesarthi_set_updated_at();

-- 4. Pull Requests
create table if not exists public.pull_requests (
  id text primary key,
  owner_id text not null references public.users(id) on delete cascade,
  repository_id text not null references public.repositories(id) on delete cascade,
  repo_full_name text not null,
  pr_number integer not null,
  title text not null,
  author text not null default '',
  source_branch text not null default '',
  target_branch text not null default 'main',
  status text not null default 'open' check (status in ('open', 'closed', 'merged')),
  review_status text not null default 'unreviewed' check (review_status in ('unreviewed', 'reviewed')),
  changed_files jsonb not null default '[]'::jsonb,
  additions integer not null default 0,
  deletions integer not null default 0,
  diff_text text not null default '',
  updated_files_content jsonb not null default '{}'::jsonb,
  head_commit_sha text,
  base_commit_sha text,
  event_source text,
  last_delivery_id text,
  last_action text,
  last_publication_status text,
  published_comment_count integer default 0,
  skipped_duplicate_comments integer default 0,
  ignored_files_count integer default 0,
  last_review_duration_ms integer,
  patch_approval_required boolean default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_pull_requests_owner on public.pull_requests(owner_id);
create index if not exists idx_pull_requests_repo on public.pull_requests(repository_id);
create index if not exists idx_pull_requests_repo_number on public.pull_requests(repository_id, pr_number);

drop trigger if exists trg_pull_requests_updated_at on public.pull_requests;
create trigger trg_pull_requests_updated_at before update on public.pull_requests
for each row execute function public.codesarthi_set_updated_at();

-- 5. Review Sessions
create table if not exists public.review_sessions (
  id text primary key,
  owner_id text not null references public.users(id) on delete cascade,
  repository_id text not null references public.repositories(id) on delete cascade,
  repo_full_name text not null,
  pull_request_id text references public.pull_requests(id) on delete set null,
  pr_number integer,
  pr_title text not null,
  strategy text not null check (strategy in ('diff', 'similarity', 'graph', 'combined')),
  engine_label text not null,
  engine_version text default 'v3',
  context_layers jsonb,
  status text not null default 'completed' check (status in ('completed', 'failed')),
  raw_findings_count integer not null default 0,
  kept_findings_count integer not null default 0,
  dropped_findings_count integer not null default 0,
  drop_summary jsonb not null default '{}'::jsonb,
  dropped_findings jsonb not null default '[]'::jsonb,
  diff_tokens integer not null default 0,
  retrieved_tokens integer not null default 0,
  total_tokens integer not null default 0,
  max_tokens integer not null default 4096,
  retrieved_chunks jsonb not null default '[]'::jsonb,
  latency_ms double precision not null default 0,
  created_at timestamptz not null default now()
);

create index if not exists idx_review_sessions_owner on public.review_sessions(owner_id);
create index if not exists idx_review_sessions_repo on public.review_sessions(repository_id);
create index if not exists idx_review_sessions_pr on public.review_sessions(pull_request_id);

-- 6. Findings
create table if not exists public.findings (
  id text primary key,
  owner_id text not null references public.users(id) on delete cascade,
  review_session_id text not null references public.review_sessions(id) on delete cascade,
  repository_id text not null references public.repositories(id) on delete cascade,
  repo_full_name text not null,
  pull_request_id text references public.pull_requests(id) on delete set null,
  pr_number integer,
  file_path text not null,
  line integer not null,
  title text not null,
  description text not null default '',
  reason text not null default '',
  severity text not null check (severity in ('critical', 'high', 'medium', 'low')),
  confidence double precision not null default 0,
  evidence text not null default '',
  defect_type text not null default 'general',
  suggested_fix text not null default '',
  detection_source text not null default '',
  category text,
  status_tier text,
  cross_file_context jsonb,
  status text not null default 'new' check (status in ('new', 'confirmed', 'rejected', 'fixed', 'verified')),
  patch_id text,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_findings_owner on public.findings(owner_id);
create index if not exists idx_findings_review on public.findings(review_session_id);
create index if not exists idx_findings_repo on public.findings(repository_id);
create index if not exists idx_findings_severity_status on public.findings(severity, status);

drop trigger if exists trg_findings_updated_at on public.findings;
create trigger trg_findings_updated_at before update on public.findings
for each row execute function public.codesarthi_set_updated_at();

-- 7. Patches
create table if not exists public.patches (
  id text primary key,
  owner_id text not null references public.users(id) on delete cascade,
  finding_id text not null references public.findings(id) on delete cascade,
  repository_id text not null references public.repositories(id) on delete cascade,
  repo_full_name text not null,
  file_path text not null,
  finding_title text not null,
  original_code text not null,
  proposed_code text not null,
  unified_diff text not null default '',
  applied_rule text not null default '',
  explanation text not null default '',
  syntax_valid boolean not null default false,
  syntax_error text,
  status text not null default 'pending' check (status in ('pending', 'approved', 'rejected', 'passed', 'failed')),
  sandbox_runs jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_patches_owner on public.patches(owner_id);
create index if not exists idx_patches_finding on public.patches(finding_id);

drop trigger if exists trg_patches_updated_at on public.patches;
create trigger trg_patches_updated_at before update on public.patches
for each row execute function public.codesarthi_set_updated_at();

-- 8. Datasets
create table if not exists public.datasets (
  id text primary key,
  name text not null,
  purpose text not null default '',
  source_url text not null default '',
  status text not null default 'not_downloaded' check (status in ('not_downloaded', 'uploaded', 'validated', 'prepared')),
  record_count integer not null default 0,
  cleaned_count integer not null default 0,
  train_count integer not null default 0,
  val_count integer not null default 0,
  stats jsonb,
  raw_records jsonb not null default '[]'::jsonb,
  cleaned_sample jsonb not null default '[]'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

drop trigger if exists trg_datasets_updated_at on public.datasets;
create trigger trg_datasets_updated_at before update on public.datasets
for each row execute function public.codesarthi_set_updated_at();

-- 9. Model Versions
create table if not exists public.model_versions (
  id text primary key,
  base_model text not null,
  adapter_name text not null,
  version text not null,
  quantization text not null default '',
  context_length integer not null default 4096,
  inference_status text not null default 'not_connected' check (inference_status in ('not_connected', 'ready', 'dev_fallback')),
  is_active boolean not null default false,
  notes text not null default '',
  created_at timestamptz not null default now()
);

-- 10. Training Jobs
create table if not exists public.training_jobs (
  id text primary key,
  owner_id text not null references public.users(id) on delete cascade,
  base_model text not null,
  dataset_id text references public.datasets(id) on delete set null,
  dataset_name text not null default '',
  gpu_mode text not null check (gpu_mode in ('24gb', '16gb')),
  epochs integer not null default 1,
  learning_rate double precision not null default 0.0002,
  lora_rank integer not null default 16,
  lora_alpha integer not null default 32,
  batch_size integer not null default 4,
  status text not null default 'awaiting_gpu_worker' check (status in ('awaiting_gpu_worker', 'cancelled')),
  message text not null default '',
  created_at timestamptz not null default now()
);

create index if not exists idx_training_jobs_owner on public.training_jobs(owner_id);

-- 11. Evaluation Runs
create table if not exists public.evaluation_runs (
  id text primary key,
  owner_id text not null references public.users(id) on delete cascade,
  name text not null,
  repository_id text not null references public.repositories(id) on delete cascade,
  repo_full_name text not null,
  strategies jsonb not null default '[]'::jsonb,
  note text not null default '',
  created_at timestamptz not null default now()
);

create index if not exists idx_evaluation_runs_owner on public.evaluation_runs(owner_id);

-- 12. Developer Ratings
create table if not exists public.developer_ratings (
  id text primary key,
  owner_id text not null references public.users(id) on delete cascade,
  finding_id text not null references public.findings(id) on delete cascade,
  finding_title text not null default '',
  correctness integer not null,
  relevance integer not null,
  clarity integer not null,
  actionability integer not null,
  overall_usefulness integer not null,
  notes text not null default '',
  created_at timestamptz not null default now()
);

create index if not exists idx_developer_ratings_owner on public.developer_ratings(owner_id);

-- 13. Activity Logs
create table if not exists public.activity_logs (
  id text primary key,
  owner_id text references public.users(id) on delete set null,
  category text not null,
  action text not null,
  status text not null default 'ok' check (status in ('ok', 'warning', 'error')),
  details text not null default '',
  created_at timestamptz not null default now()
);

create index if not exists idx_activity_logs_owner on public.activity_logs(owner_id);
create index if not exists idx_activity_logs_created_at on public.activity_logs(created_at desc);

-- 14. Webhook Deliveries
create table if not exists public.webhook_deliveries (
  id text primary key,
  delivery_id text not null,
  event text not null,
  action text,
  repository_full_name text not null,
  pr_number integer,
  head_commit_sha text,
  event_source text not null check (event_source in ('live_webhook', 'signed_webhook_replay')),
  signature_verified boolean not null default false,
  status text not null,
  review_session_id text references public.review_sessions(id) on delete set null,
  files_reviewed integer not null default 0,
  ignored_files_count integer not null default 0,
  findings_count integer not null default 0,
  dropped_noise_count integer not null default 0,
  duplicate_comments_skipped integer not null default 0,
  publication_status text,
  duration_ms integer not null default 0,
  detail text not null default '',
  received_at timestamptz not null default now()
);

create index if not exists idx_webhook_deliveries_delivery_id on public.webhook_deliveries(delivery_id);
create index if not exists idx_webhook_deliveries_received_at on public.webhook_deliveries(received_at desc);

-- 15. Published PR Comments
create table if not exists public.published_pr_comments (
  id text primary key,
  owner_id text references public.users(id) on delete set null,
  repository_id text not null references public.repositories(id) on delete cascade,
  repo_full_name text not null,
  pr_number integer not null,
  pull_request_id text not null references public.pull_requests(id) on delete cascade,
  review_session_id text not null references public.review_sessions(id) on delete cascade,
  finding_id text references public.findings(id) on delete set null,
  fingerprint text not null,
  file_path text not null,
  line integer not null,
  severity text not null check (severity in ('critical', 'high', 'medium', 'low')),
  issue text not null,
  evidence text not null default '',
  body text not null default '',
  commit_sha text,
  publication_status text not null,
  github_review_id bigint,
  created_at timestamptz not null default now()
);

create index if not exists idx_published_pr_comments_pr on public.published_pr_comments(pull_request_id);
create index if not exists idx_published_pr_comments_fingerprint on public.published_pr_comments(fingerprint);

-- Private Supabase Storage bucket for FAISS vector indexes, metadata, and repository snapshots
insert into storage.buckets (id, name, public)
values ('codesarthi-artifacts', 'codesarthi-artifacts', false)
on conflict (id) do nothing;

-- Enable Row Level Security (RLS) on every application table.
-- No anon/public policies are added: only the server-side service_role / secret key can access rows.
alter table public.users enable row level security;
alter table public.user_settings enable row level security;
alter table public.repositories enable row level security;
alter table public.pull_requests enable row level security;
alter table public.review_sessions enable row level security;
alter table public.findings enable row level security;
alter table public.patches enable row level security;
alter table public.datasets enable row level security;
alter table public.model_versions enable row level security;
alter table public.training_jobs enable row level security;
alter table public.evaluation_runs enable row level security;
alter table public.developer_ratings enable row level security;
alter table public.activity_logs enable row level security;
alter table public.webhook_deliveries enable row level security;
alter table public.published_pr_comments enable row level security;
