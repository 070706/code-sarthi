import {useEffect, useState, type FormEvent} from 'react';
import {Download} from 'lucide-react';
import {apiFetch} from '../../lib/api';
import type {AuthUser, InfraStatus, RetrievalStrategy, Severity, UserSettings} from '../../types';

interface SettingsPageProps {
  user: AuthUser;
  status: InfraStatus | null;
  onUserUpdated: (user: AuthUser) => void;
}

export function SettingsPage({user, status, onUserUpdated}: SettingsPageProps) {
  const [settings, setSettings] = useState<UserSettings | null>(null);
  const [ignoredText, setIgnoredText] = useState('');
  const [fullName, setFullName] = useState(user.fullName);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<{settings: UserSettings}>('/api/settings')
      .then((res) => {
        setSettings(res.settings);
        setIgnoredText(res.settings.ignoredFolders.join(', '));
      })
      .catch(() => undefined);
  }, []);

  const handleSaveSettings = async (e: FormEvent) => {
    e.preventDefault();
    if (!settings) return;
    setMessage(null);
    setError(null);
    try {
      const res = await apiFetch<{settings: UserSettings}>('/api/settings', {
        method: 'PATCH',
        body: JSON.stringify({
          ...settings,
          ignoredFolders: ignoredText.split(',').map((s) => s.trim()).filter(Boolean),
        }),
      });
      setSettings(res.settings);
      setMessage('Review and sandbox settings saved.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save settings.');
    }
  };

  const handleSaveProfile = async (e: FormEvent) => {
    e.preventDefault();
    setMessage(null);
    setError(null);
    try {
      const res = await apiFetch<{user: AuthUser}>('/api/auth/profile', {
        method: 'PATCH',
        body: JSON.stringify({fullName}),
      });
      onUserUpdated(res.user);
      setMessage('Profile updated.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Profile update failed.');
    }
  };

  const infraRows = status
    ? [
        {label: 'Python 3.11 AST Engine', ok: status.pythonEngineAvailable, text: status.pythonEngineAvailable ? 'configured' : 'not available'},
        {label: 'Ruff Static Analyzer', ok: status.ruffAvailable, text: status.ruffAvailable ? 'configured' : 'not available'},
        {label: 'Bandit Security Scanner', ok: status.banditAvailable, text: status.banditAvailable ? 'configured' : 'not available'},
        {label: 'Docker Sandbox Daemon (local dev)', ok: status.dockerAvailable, text: status.dockerAvailable ? 'configured' : 'not available'},
        {label: 'GitHub Access Token (server)', ok: status.githubTokenConfigured, text: status.githubTokenConfigured ? 'configured' : 'not set (optional)'},
        {label: 'GitHub Webhook Secret (server)', ok: status.githubWebhookSecretConfigured, text: status.githubWebhookSecretConfigured ? 'configured' : 'not set (optional)'},
        {label: `Model Provider (${status.hfBaseModel})`, ok: true, text: status.modelProvider},
        {label: 'Local QLoRA Adapter (CODESARTHI_ADAPTER_PATH)', ok: status.adapterConfigured, text: status.adapterConfigured ? 'attached' : 'not attached (optional)'},
        {label: 'Hugging Face Token (private repos)', ok: status.hfTokenConfigured, text: status.hfTokenConfigured ? 'configured' : 'not set (optional)'},
        {label: `Optional vLLM Endpoint (${status.vllmModel})`, ok: status.vllmConfigured, text: status.vllmConfigured ? 'configured' : 'disabled (optional)'},
        {label: `FAISS Local Vector Store (${status.faissIndexDir})`, ok: status.faissConfigured, text: status.faissConfigured ? 'configured' : 'not available'},
        {label: 'faiss-cpu Python Package', ok: status.faissAvailable, text: status.faissAvailable ? 'installed' : 'dense-cosine fallback'},
        {label: 'NetworkX Python Package', ok: status.networkxAvailable, text: status.networkxAvailable ? 'installed' : 'not available'},
        {label: 'Tree-sitter Python Bindings', ok: status.treeSitterAvailable, text: status.treeSitterAvailable ? 'installed' : 'not available'},
        {
          label: status.databaseIsSupabase ? 'Supabase PostgreSQL (DATABASE_URL)' : 'Supabase / PostgreSQL DATABASE_URL',
          ok: status.postgresConfigured,
          text: status.postgresConfigured ? (status.databaseIsSupabase ? 'supabase connected' : 'configured') : 'optional (local JSON active)',
        },
        {
          label: status.redisIsUpstash ? 'Upstash Redis (REDIS_URL)' : 'Upstash / Redis REDIS_URL (optional)',
          ok: status.redisConfigured,
          text: status.redisConfigured ? (status.redisIsUpstash ? 'upstash connected' : 'configured') : 'disabled (optional)',
        },
      ]
    : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-slate-800 pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">Settings & Deployment</h1>
          <p className="mt-1 text-sm text-slate-400">
            Configure review thresholds, ignored folders, sandbox limits, account profile, and
            inspect live server integration availability.
          </p>
        </div>
        <a
          href="/api/repo/download"
          className="inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md whitespace-nowrap shrink-0"
        >
          <Download className="w-3.5 h-3.5" />
          Download Full Source ZIP
        </a>
      </div>

      {message && (
        <div className="p-3 rounded-lg bg-emerald-950/40 border border-emerald-800/60 text-xs text-emerald-300">
          {message}
        </div>
      )}
      {error && (
        <div className="p-3 rounded-lg bg-rose-950/40 border border-rose-800/60 text-xs text-rose-300">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
        <div className="xl:col-span-7 space-y-5">
          {settings && (
            <form onSubmit={handleSaveSettings} className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-4">
              <h2 className="text-sm font-semibold text-white">Review & Sandbox Defaults</h2>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
                <div>
                  <label className="block text-slate-400 mb-1">
                    Min confidence: <span className="font-mono text-white">{settings.minConfidence.toFixed(2)}</span>
                  </label>
                  <input
                    type="range"
                    min={0.1}
                    max={0.95}
                    step={0.05}
                    value={settings.minConfidence}
                    onChange={(e) => setSettings({...settings, minConfidence: Number(e.target.value)})}
                    className="w-full accent-blue-500"
                  />
                </div>
                <div>
                  <label className="block text-slate-400 mb-1">Minimum severity</label>
                  <select
                    value={settings.minSeverity}
                    onChange={(e) => setSettings({...settings, minSeverity: e.target.value as Severity})}
                    className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
                  >
                    <option value="low">low</option>
                    <option value="medium">medium</option>
                    <option value="high">high</option>
                    <option value="critical">critical</option>
                  </select>
                </div>
                <div>
                  <label className="block text-slate-400 mb-1">Default retrieval strategy</label>
                  <select
                    value={settings.defaultStrategy}
                    onChange={(e) => setSettings({...settings, defaultStrategy: e.target.value as RetrievalStrategy})}
                    className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
                  >
                    <option value="graph">graph</option>
                    <option value="similarity">similarity</option>
                    <option value="combined">combined</option>
                    <option value="diff">diff</option>
                  </select>
                </div>
                <div>
                  <label className="block text-slate-400 mb-1">Token budget</label>
                  <input
                    type="number"
                    min={512}
                    max={16384}
                    value={settings.maxTokens}
                    onChange={(e) => setSettings({...settings, maxTokens: Number(e.target.value)})}
                    className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100 tabular-nums"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="block text-slate-400 mb-1">Ignored folders (comma-separated)</label>
                  <input
                    type="text"
                    value={ignoredText}
                    onChange={(e) => setIgnoredText(e.target.value)}
                    className="w-full px-3 py-2 font-mono bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
                  />
                </div>
                <div>
                  <label className="block text-slate-400 mb-1">Sandbox timeout (seconds)</label>
                  <input
                    type="number"
                    min={5}
                    max={300}
                    value={settings.sandboxTimeoutSeconds}
                    onChange={(e) => setSettings({...settings, sandboxTimeoutSeconds: Number(e.target.value)})}
                    className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100 tabular-nums"
                  />
                </div>
                <div>
                  <label className="block text-slate-400 mb-1">Sandbox memory limit (MB)</label>
                  <input
                    type="number"
                    min={128}
                    max={4096}
                    value={settings.sandboxMemoryMb}
                    onChange={(e) => setSettings({...settings, sandboxMemoryMb: Number(e.target.value)})}
                    className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100 tabular-nums"
                  />
                </div>
              </div>
              <label className="flex items-center gap-2 text-xs text-slate-300 cursor-pointer">
                <input
                  type="checkbox"
                  checked={settings.autoReviewEnabled}
                  onChange={(e) => setSettings({...settings, autoReviewEnabled: e.target.checked})}
                  className="rounded border-slate-600"
                />
                Automatically trigger review on incoming GitHub PR webhooks
              </label>
              <button
                type="submit"
                className="px-4 py-2 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md cursor-pointer"
              >
                Save Settings
              </button>
            </form>
          )}

          <form onSubmit={handleSaveProfile} className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-3">
            <h2 className="text-sm font-semibold text-white">Account Profile</h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <div>
                <label className="block text-slate-400 mb-1">Full name</label>
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
                />
              </div>
              <div>
                <label className="block text-slate-400 mb-1">Email</label>
                <input
                  type="text"
                  disabled
                  value={user.email}
                  className="w-full px-3 py-2 bg-[#0B101B] border border-slate-800 rounded-md text-slate-400"
                />
              </div>
            </div>
            <button
              type="submit"
              className="px-4 py-2 text-xs font-medium text-slate-200 bg-[#151D2E] border border-slate-700 hover:bg-slate-800 rounded-md cursor-pointer"
            >
              Update Profile
            </button>
          </form>
        </div>

        <div className="xl:col-span-5 bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-3">
          <h2 className="text-sm font-semibold text-white">Environment Connections</h2>
          <p className="text-xs text-slate-400">
            Live check of external binaries and server-side secrets (values are never exposed to the browser).
          </p>
          <div className="divide-y divide-slate-800/70">
            {infraRows.map((row) => (
              <div key={row.label} className="py-2.5 flex items-center justify-between text-xs gap-2">
                <span className="text-slate-300">{row.label}</span>
                <span className={`font-mono ${row.ok ? 'text-emerald-400' : 'text-slate-500'}`}>
                  {row.text}
                </span>
              </div>
            ))}
          </div>
          <div className="pt-2 border-t border-slate-800 text-[11px] text-slate-500 space-y-1">
            <div>Production deployment files included in the ZIP download:</div>
            <div className="font-mono text-slate-400">backend/app/models/schema.py · infrastructure/docker-compose.yml</div>
          </div>
        </div>
      </div>
    </div>
  );
}
