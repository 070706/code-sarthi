import {useEffect, useState, type FormEvent} from 'react';
import {Download} from 'lucide-react';
import {apiFetch, apiUrl} from '../../lib/api';
import type {AuthUser, InfraStatus, RetrievalStrategy, Severity, UserSettings} from '../../types';

interface SettingsPageProps {
  user: AuthUser;
  status: InfraStatus | null;
  onUserUpdated: (user: AuthUser) => void;
}

type StatusWithSupabase = InfraStatus & {
  supabase?: {readyForServerSync?: boolean; mode?: string};
};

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
      setMessage('Settings saved.');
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

  const supa = (status as StatusWithSupabase | null)?.supabase;
  const integrationRows = status
    ? [
        {
          label: 'GitHub API',
          ok: status.githubTokenConfigured,
          text: status.githubTokenConfigured ? 'Connected' : 'Not set',
        },
        {
          label: 'Webhook Secret',
          ok: status.githubWebhookSecretConfigured,
          text: status.githubWebhookSecretConfigured ? 'Configured' : 'Not set',
        },
        {
          label: 'Model Provider',
          ok: status.adapterConfigured || status.vllmConfigured,
          text: status.vllmConfigured
            ? 'vLLM'
            : status.adapterConfigured
            ? 'QLoRA Adapter'
            : 'AST Engine',
        },
        {
          label: 'Supabase Storage',
          ok: Boolean(supa?.readyForServerSync || status.databaseIsSupabase),
          text: supa?.readyForServerSync
            ? 'Connected'
            : supa?.mode === 'publishable_only'
            ? 'Publishable key only'
            : supa?.mode === 'not_configured'
            ? 'Local JSON'
            : status.databaseIsSupabase
            ? 'Connected'
            : 'Local JSON',
        },
        {
          label: 'Vector Index',
          ok: status.faissConfigured,
          text: status.faissConfigured ? 'Ready' : 'Unavailable',
        },
        {
          label: 'Docker Sandbox',
          ok: status.dockerAvailable,
          text: status.dockerAvailable ? 'Available' : 'Unavailable',
        },
      ]
    : [];

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-[#DCE8FA] pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#0B1220]">Settings</h1>
          <p className="mt-1 text-sm text-slate-600">
            Configure review defaults, sandbox limits, and account details.
          </p>
        </div>
        <a
          href={apiUrl('/api/repo/download')}
          className="neon-btn inline-flex items-center gap-1.5 px-4 py-2 text-xs font-medium rounded-lg whitespace-nowrap shrink-0"
        >
          <Download className="w-3.5 h-3.5" />
          Download Source ZIP
        </a>
      </div>

      {message && (
        <div className="p-3 rounded-lg bg-[#EBF3FF] border border-[#BFD8FF] text-xs text-[#004ECC]">
          {message}
        </div>
      )}
      {error && (
        <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700">
          {error}
        </div>
      )}

      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
        <div className="xl:col-span-7 space-y-5">
          {settings && (
            <form onSubmit={handleSaveSettings} className="surface-card p-5 space-y-4">
              <h2 className="text-sm font-semibold text-[#0B1220]">Review & Sandbox Defaults</h2>
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-xs">
                <div>
                  <label className="block text-slate-600 mb-1">
                    Min confidence: <span className="font-mono font-semibold text-[#0B1220]">{settings.minConfidence.toFixed(2)}</span>
                  </label>
                  <input
                    type="range"
                    min={0.1}
                    max={0.95}
                    step={0.05}
                    value={settings.minConfidence}
                    onChange={(e) => setSettings({...settings, minConfidence: Number(e.target.value)})}
                    className="w-full accent-[#0066FF]"
                  />
                </div>
                <div>
                  <label className="block text-slate-600 mb-1">Minimum severity</label>
                  <select
                    value={settings.minSeverity}
                    onChange={(e) => setSettings({...settings, minSeverity: e.target.value as Severity})}
                    className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
                  >
                    <option value="low">low</option>
                    <option value="medium">medium</option>
                    <option value="high">high</option>
                    <option value="critical">critical</option>
                  </select>
                </div>
                <div>
                  <label className="block text-slate-600 mb-1">Default retrieval strategy</label>
                  <select
                    value={settings.defaultStrategy}
                    onChange={(e) => setSettings({...settings, defaultStrategy: e.target.value as RetrievalStrategy})}
                    className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
                  >
                    <option value="graph">graph</option>
                    <option value="similarity">similarity</option>
                    <option value="combined">combined</option>
                    <option value="diff">diff</option>
                  </select>
                </div>
                <div>
                  <label className="block text-slate-600 mb-1">Token budget</label>
                  <input
                    type="number"
                    min={512}
                    max={16384}
                    value={settings.maxTokens}
                    onChange={(e) => setSettings({...settings, maxTokens: Number(e.target.value)})}
                    className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] tabular-nums focus:outline-none focus:bg-white focus:border-[#0066FF]"
                  />
                </div>
                <div className="sm:col-span-2">
                  <label className="block text-slate-600 mb-1">Ignored folders</label>
                  <input
                    type="text"
                    value={ignoredText}
                    onChange={(e) => setIgnoredText(e.target.value)}
                    className="w-full px-3 py-2 font-mono bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
                  />
                </div>
                <div>
                  <label className="block text-slate-600 mb-1">Sandbox timeout (s)</label>
                  <input
                    type="number"
                    min={5}
                    max={300}
                    value={settings.sandboxTimeoutSeconds}
                    onChange={(e) => setSettings({...settings, sandboxTimeoutSeconds: Number(e.target.value)})}
                    className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] tabular-nums focus:outline-none focus:bg-white focus:border-[#0066FF]"
                  />
                </div>
                <div>
                  <label className="block text-slate-600 mb-1">Sandbox memory (MB)</label>
                  <input
                    type="number"
                    min={128}
                    max={4096}
                    value={settings.sandboxMemoryMb}
                    onChange={(e) => setSettings({...settings, sandboxMemoryMb: Number(e.target.value)})}
                    className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] tabular-nums focus:outline-none focus:bg-white focus:border-[#0066FF]"
                  />
                </div>
              </div>
              <label className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer">
                <input
                  type="checkbox"
                  checked={settings.autoReviewEnabled}
                  onChange={(e) => setSettings({...settings, autoReviewEnabled: e.target.checked})}
                  className="rounded border-[#D4E3FA] accent-[#0066FF]"
                />
                Auto-review incoming GitHub PR webhooks
              </label>
              <button
                type="submit"
                className="neon-btn px-4 py-2 text-xs font-medium rounded-lg cursor-pointer"
              >
                Save Settings
              </button>
            </form>
          )}

          <form onSubmit={handleSaveProfile} className="surface-card p-5 space-y-3">
            <h2 className="text-sm font-semibold text-[#0B1220]">Account</h2>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
              <div>
                <label className="block text-slate-600 mb-1">Full name</label>
                <input
                  type="text"
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
                />
              </div>
              <div>
                <label className="block text-slate-600 mb-1">Email</label>
                <input
                  type="text"
                  disabled
                  value={user.email}
                  className="w-full px-3 py-2 bg-[#F1F5FB] border border-[#E6EFFC] rounded-lg text-slate-500"
                />
              </div>
            </div>
            <button
              type="submit"
              className="px-4 py-2 text-xs font-medium text-[#0B1220] bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] rounded-lg cursor-pointer"
            >
              Update Profile
            </button>
          </form>
        </div>

        <div className="xl:col-span-5 surface-card p-5 space-y-3">
          <h2 className="text-sm font-semibold text-[#0B1220]">Integrations</h2>
          <div className="divide-y divide-[#EEF4FD]">
            {integrationRows.map((row) => (
              <div key={row.label} className="py-3 flex items-center justify-between text-xs gap-2">
                <span className="text-slate-700 font-medium">{row.label}</span>
                <span className={`font-medium ${row.ok ? 'text-emerald-700' : 'text-slate-500'}`}>
                  {row.text}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}
