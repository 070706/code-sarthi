# Supabase Setup Guide (CodeSarthi)

CodeSarthi includes a complete PostgreSQL schema migration and a server-side Supabase Storage + PostgREST sync adapter (`server/supabase.ts`).

Because a **publishable key** (`sb_publishable_...`) cannot run DDL (`CREATE TABLE`) or bypass Row Level Security (RLS), follow these two steps once to activate live Supabase persistence:

## 1. Apply the Schema in Supabase

1. Open your Supabase project dashboard -> **SQL Editor** -> **New query**.
2. Paste the contents of [`migrations/001_codesarthi_schema.sql`](./migrations/001_codesarthi_schema.sql) and click **Run**.
3. Verify under **Table Editor** that all 15 tables (`users`, `repositories`, `pull_requests`, `review_sessions`, `findings`, `patches`, etc.) exist with **RLS enabled**, and under **Storage** that the private bucket `codesarthi-artifacts` exists.

## 2. Configure Server Environment Variables

Set these variables in your host environment (never commit real keys or hardcode them in source files):

```bash
SUPABASE_URL=https://<your-project-ref>.supabase.co
SUPABASE_SERVICE_ROLE_KEY=<your-server-side-secret-key>   # sb_secret_... or legacy service_role JWT
SUPABASE_ANON_KEY=<your-publishable-key>                   # optional (sb_publishable_...)
SUPABASE_STORAGE_BUCKET=codesarthi-artifacts               # optional default
```

## Runtime Behavior

- When `SUPABASE_URL` and `SUPABASE_SERVICE_ROLE_KEY` are set and the schema tables exist, the backend hydrates `DataStore` from Supabase on startup and performs non-blocking background upserts after every `saveStore()` call.
- FAISS index artifacts and snapshots can be uploaded/downloaded via `uploadArtifactToSupabase()` / `downloadArtifactFromSupabase()` in `server/supabase.ts` into the private `codesarthi-artifacts` bucket.
- If only a publishable key is provided or the schema migration has not been run yet, the server logs a clear warning and falls back safely to local `.codesarthi_data/store.json` so existing workflows keep working without downtime.
