import {useState, type FormEvent} from 'react';
import {ArrowRight, GitPullRequest, Layers, Wrench} from 'lucide-react';
import {apiFetch, setAuthToken} from '../lib/api';
import type {AuthUser} from '../types';

interface AuthGateProps {
  onAuthenticated: (user: AuthUser) => void;
}

export function AuthGate({onAuthenticated}: AuthGateProps) {
  const [mode, setMode] = useState<'register' | 'login'>('register');
  const [fullName, setFullName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const handleSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const endpoint = mode === 'register' ? '/api/auth/register' : '/api/auth/login';
      const body = mode === 'register' ? {fullName, email, password} : {email, password};
      const res = await apiFetch<{token: string; user: AuthUser}>(endpoint, {
        method: 'POST',
        body: JSON.stringify(body),
      });
      setAuthToken(res.token);
      onAuthenticated(res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Authentication failed.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#F5F9FF] flex items-center justify-center p-6 relative overflow-hidden">
      {/* Subtle neon blue atmospheric glow */}
      <div
        aria-hidden="true"
        className="pointer-events-none fixed -top-32 -right-32 w-[480px] h-[480px] rounded-full bg-[#00A3FF]/12 blur-3xl"
      />
      <div
        aria-hidden="true"
        className="pointer-events-none fixed -bottom-32 -left-32 w-[420px] h-[420px] rounded-full bg-[#0066FF]/10 blur-3xl"
      />

      <div className="relative w-full max-w-4xl grid grid-cols-1 lg:grid-cols-12 rounded-2xl overflow-hidden bg-white border border-[#DCE8FA] shadow-[0_24px_64px_-24px_rgba(0,102,255,0.2)]">
        {/* Brand Panel */}
        <div className="lg:col-span-6 p-8 lg:p-11 flex flex-col justify-between bg-gradient-to-br from-[#F8FBFF] via-white to-[#EDF5FF] border-b lg:border-b-0 lg:border-r border-[#E6EFFC]">
          <div className="space-y-5">
            <div className="inline-flex items-center gap-2.5 text-lg font-bold tracking-tight text-[#0B1220]">
              <span className="w-3 h-3 rounded-sm bg-gradient-to-br from-[#0066FF] to-[#00B4FF] shadow-[0_0_12px_rgba(0,140,255,0.75)]" aria-hidden="true" />
              CodeSarthi
            </div>
            <h1 className="text-3xl lg:text-[34px] font-bold tracking-tight text-[#0B1220] leading-[1.15]">
              Code review that understands your whole repo.
            </h1>
            <p className="text-sm text-slate-600 leading-relaxed max-w-sm">
              Catch real defects, verify every finding with line evidence, and ship clean patches faster.
            </p>
          </div>

          <div className="mt-10 grid grid-cols-1 gap-3 text-xs text-slate-700">
            <div className="flex items-center gap-3">
              <Layers className="w-4 h-4 text-[#0066FF] shrink-0" />
              <span>Call-graph context &amp; semantic symbol search</span>
            </div>
            <div className="flex items-center gap-3">
              <GitPullRequest className="w-4 h-4 text-[#0066FF] shrink-0" />
              <span>Diff-aware PR security &amp; bug detection</span>
            </div>
            <div className="flex items-center gap-3">
              <Wrench className="w-4 h-4 text-[#0066FF] shrink-0" />
              <span>Minimal patches with syntax checks</span>
            </div>
          </div>
        </div>

        {/* Auth Form Panel */}
        <div className="lg:col-span-6 p-8 lg:p-11 flex flex-col justify-center bg-white">
          <div className="flex items-center gap-1 p-1 bg-[#F0F6FF] rounded-xl mb-6">
            <button
              type="button"
              onClick={() => {
                setMode('register');
                setError(null);
              }}
              className={`flex-1 py-2 text-xs font-semibold rounded-lg cursor-pointer ${
                mode === 'register'
                  ? 'bg-white text-[#0055E6] shadow-sm'
                  : 'text-slate-600 hover:text-[#0B1220]'
              }`}
            >
              Create Account
            </button>
            <button
              type="button"
              onClick={() => {
                setMode('login');
                setError(null);
              }}
              className={`flex-1 py-2 text-xs font-semibold rounded-lg cursor-pointer ${
                mode === 'login'
                  ? 'bg-white text-[#0055E6] shadow-sm'
                  : 'text-slate-600 hover:text-[#0B1220]'
              }`}
            >
              Sign In
            </button>
          </div>

          <form onSubmit={handleSubmit} className="space-y-4">
            {mode === 'register' && (
              <div>
                <label className="block text-xs font-medium text-slate-700 mb-1.5" htmlFor="auth-name">
                  Full name
                </label>
                <input
                  id="auth-name"
                  type="text"
                  required
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  placeholder="Alex Rivera"
                  className="w-full px-3.5 py-2.5 text-sm bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-[#0066FF] focus:ring-2 focus:ring-[#0080FF]/20"
                />
              </div>
            )}

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1.5" htmlFor="auth-email">
                Email address
              </label>
              <input
                id="auth-email"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                placeholder="you@company.com"
                className="w-full px-3.5 py-2.5 text-sm bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-[#0066FF] focus:ring-2 focus:ring-[#0080FF]/20"
              />
            </div>

            <div>
              <label className="block text-xs font-medium text-slate-700 mb-1.5" htmlFor="auth-password">
                Password
              </label>
              <input
                id="auth-password"
                type="password"
                required
                minLength={8}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Minimum 8 characters"
                className="w-full px-3.5 py-2.5 text-sm bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-[#0066FF] focus:ring-2 focus:ring-[#0080FF]/20"
              />
            </div>

            {error && (
              <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700">
                {error}
              </div>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="neon-btn w-full py-2.5 px-4 text-sm font-semibold rounded-lg inline-flex items-center justify-center gap-2 cursor-pointer disabled:opacity-60"
            >
              {submitting
                ? mode === 'register'
                  ? 'Creating account...'
                  : 'Signing in...'
                : mode === 'register'
                ? 'Get Started'
                : 'Sign In'}
              <ArrowRight className="w-4 h-4" />
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
