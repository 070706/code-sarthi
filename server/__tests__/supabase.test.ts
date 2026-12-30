import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {
  buildSupabaseHeaders,
  downloadArtifactFromSupabase,
  getSupabaseStatus,
  syncStoreToSupabase,
  uploadArtifactToSupabase,
} from '../supabase';
import type {DataStore} from '../store';

let passed = 0;
async function test(name: string, fn: () => Promise<void> | void) {
  await fn();
  passed += 1;
  console.log(`PASS ${passed}: ${name}`);
}

const EXPECTED_TABLES = [
  'users',
  'user_settings',
  'repositories',
  'pull_requests',
  'review_sessions',
  'findings',
  'patches',
  'datasets',
  'model_versions',
  'training_jobs',
  'evaluation_runs',
  'developer_ratings',
  'activity_logs',
  'webhook_deliveries',
  'published_pr_comments',
];

async function run() {
  await test('Schema migration creates all 15 tables with RLS enabled and private storage bucket', () => {
    const sqlPath = path.resolve(process.cwd(), 'supabase/migrations/001_codesarthi_schema.sql');
    assert.ok(fs.existsSync(sqlPath), '001_codesarthi_schema.sql missing');
    const sql = fs.readFileSync(sqlPath, 'utf-8');

    for (const table of EXPECTED_TABLES) {
      assert.ok(
        sql.includes(`create table if not exists public.${table}`),
        `missing CREATE TABLE for ${table}`
      );
      assert.ok(
        sql.includes(`alter table public.${table} enable row level security;`),
        `missing RLS enablement for ${table}`
      );
    }
    assert.ok(sql.includes("values ('codesarthi-artifacts', 'codesarthi-artifacts', false)"));
  });

  await test('No hardcoded Supabase URL or keys exist in source, docs, or .env.example', () => {
    const secretPattern = /sb_(?:publishable|secret)_[A-Za-z0-9_-]{10,}|vhvxvbyynqaabtmxttje/;
    const targets = ['server/supabase.ts', 'server/envConfig.ts', 'server/store.ts', 'server.ts', '.env.example', 'supabase/migrations/001_codesarthi_schema.sql', 'supabase/README.md'];
    for (const rel of targets) {
      const content = fs.readFileSync(path.resolve(process.cwd(), rel), 'utf-8');
      assert.ok(!secretPattern.test(content), `hardcoded Supabase credential/project ref found in ${rel}`);
    }
  });

  await test('buildSupabaseHeaders handles opaque sb_* keys and legacy JWT keys properly', () => {
    const opaque = buildSupabaseHeaders('sb_secret_example_opaque_key');
    assert.equal(opaque.apikey, 'sb_secret_example_opaque_key');
    assert.equal(opaque.Authorization, undefined);

    const legacyJwt = buildSupabaseHeaders('eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test.sig');
    assert.equal(legacyJwt.apikey, 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test.sig');
    assert.equal(legacyJwt.Authorization, 'Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.test.sig');
  });

  await test('getSupabaseStatus distinguishes not_configured, publishable_only, and service_configured without leaking secrets', () => {
    const saved = {
      url: process.env.SUPABASE_URL,
      anon: process.env.SUPABASE_ANON_KEY,
      service: process.env.SUPABASE_SERVICE_ROLE_KEY,
    };
    try {
      delete process.env.SUPABASE_URL;
      delete process.env.SUPABASE_ANON_KEY;
      delete process.env.SUPABASE_SERVICE_ROLE_KEY;
      const none = getSupabaseStatus();
      assert.equal(none.mode, 'not_configured');
      assert.equal(none.readyForServerSync, false);

      process.env.SUPABASE_URL = 'https://example.supabase.co';
      process.env.SUPABASE_ANON_KEY = 'sb_publishable_dummy_test_value';
      const pubOnly = getSupabaseStatus();
      assert.equal(pubOnly.mode, 'publishable_only');
      assert.equal(pubOnly.readyForServerSync, false);
      assert.ok(!JSON.stringify(pubOnly).includes('dummy_test_value'));

      process.env.SUPABASE_SERVICE_ROLE_KEY = 'sb_secret_dummy_test_value';
      const svc = getSupabaseStatus();
      assert.equal(svc.mode, 'service_configured');
      assert.equal(svc.readyForServerSync, true);
      assert.ok(!JSON.stringify(svc).includes('dummy_test_value'));
    } finally {
      if (saved.url === undefined) delete process.env.SUPABASE_URL;
      else process.env.SUPABASE_URL = saved.url;
      if (saved.anon === undefined) delete process.env.SUPABASE_ANON_KEY;
      else process.env.SUPABASE_ANON_KEY = saved.anon;
      if (saved.service === undefined) delete process.env.SUPABASE_SERVICE_ROLE_KEY;
      else process.env.SUPABASE_SERVICE_ROLE_KEY = saved.service;
    }
  });

  await test('Storage upload/download and PostgREST upsert reject traversal and send exact headers', async () => {
    const savedUrl = process.env.SUPABASE_URL;
    const savedService = process.env.SUPABASE_SERVICE_ROLE_KEY;
    const origFetch = globalThis.fetch;
    const calls: Array<{url: string; method: string; headers: Record<string, string>}> = [];

    process.env.SUPABASE_URL = 'https://example.supabase.co';
    process.env.SUPABASE_SERVICE_ROLE_KEY = 'sb_secret_mock_key_value';
    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      calls.push({
        url,
        method: init?.method || 'GET',
        headers: (init?.headers as Record<string, string>) || {},
      });
      if (url.includes('/storage/v1/object/') && (init?.method || 'GET') === 'GET') {
        return new Response(Buffer.from('vec-bytes'), {status: 200});
      }
      return new Response('', {status: 201});
    }) as typeof fetch;

    try {
      await assert.rejects(() => uploadArtifactToSupabase('../escape.bin', 'x'));

      const uploaded = await uploadArtifactToSupabase('faiss_indexes/repo_1.vectors.f32', Buffer.from([1, 2, 3]));
      assert.equal(uploaded.bucket, 'codesarthi-artifacts');
      assert.ok(calls.some((c) => c.url.endsWith('/storage/v1/object/codesarthi-artifacts/faiss_indexes/repo_1.vectors.f32') && c.headers['x-upsert'] === 'true'));

      const downloaded = await downloadArtifactFromSupabase('faiss_indexes/repo_1.vectors.f32');
      assert.equal(downloaded.toString('utf-8'), 'vec-bytes');

      const mockStore: DataStore = {
        users: [
          {
            id: 'usr_1',
            email: 'dev@example.com',
            fullName: 'Dev User',
            passwordHash: 'hash',
            role: 'developer',
            githubUsername: null,
            githubConnected: false,
            createdAt: '2026-01-01T00:00:00.000Z',
            updatedAt: '2026-01-01T00:00:00.000Z',
          },
        ],
        repositories: [],
        pullRequests: [],
        reviewSessions: [],
        findings: [],
        patches: [],
        datasets: [],
        models: [],
        trainingJobs: [],
        evaluationRuns: [],
        developerRatings: [],
        activityLogs: [],
        settings: [],
        webhookDeliveries: [],
        publishedPrComments: [],
      };
      await syncStoreToSupabase(mockStore);
      const userUpsert = calls.find((c) => c.url.includes('/rest/v1/users?on_conflict=id'));
      assert.ok(userUpsert, 'expected PostgREST users upsert call');
      assert.equal(userUpsert.method, 'POST');
      assert.equal(userUpsert.headers.apikey, 'sb_secret_mock_key_value');
      assert.equal(userUpsert.headers.Authorization, undefined);
      assert.equal(userUpsert.headers.Prefer, 'resolution=merge-duplicates,return=minimal');
    } finally {
      globalThis.fetch = origFetch;
      if (savedUrl === undefined) delete process.env.SUPABASE_URL;
      else process.env.SUPABASE_URL = savedUrl;
      if (savedService === undefined) delete process.env.SUPABASE_SERVICE_ROLE_KEY;
      else process.env.SUPABASE_SERVICE_ROLE_KEY = savedService;
    }
  });

  console.log(`\nAll ${passed} Supabase tests passed.`);
}

run().catch((err) => {
  console.error(err);
  process.exit(1);
});
