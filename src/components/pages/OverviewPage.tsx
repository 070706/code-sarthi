import {useEffect, useState} from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {ArrowRight} from 'lucide-react';
import {apiFetch} from '../../lib/api';
import type {NavSection, OverviewResponse} from '../../types';

interface OverviewPageProps {
  onNavigate: (section: NavSection) => void;
}

const SEVERITY_COLORS: Record<string, string> = {
  Critical: '#F43F5E',
  High: '#F59E0B',
  Medium: '#3B82F6',
  Low: '#64748B',
};

export function OverviewPage({onNavigate}: OverviewPageProps) {
  const [data, setData] = useState<OverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    apiFetch<OverviewResponse>('/api/dashboard/overview')
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Failed to load overview.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  if (loading) {
    return (
      <div className="space-y-4">
        <div className="h-8 w-56 bg-slate-800/60 rounded animate-pulse" />
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {Array.from({length: 4}).map((_, idx) => (
            <div key={idx} className="h-24 bg-[#0F1623] border border-slate-800 rounded-lg animate-pulse" />
          ))}
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="p-5 bg-rose-950/40 border border-rose-800/60 rounded-lg text-sm text-rose-200">
        {error || 'Unable to load dashboard metrics.'}
      </div>
    );
  }

  const {stats, repoBreakdown, recentActivity} = data;
  const severityChartData = [
    {name: 'Critical', value: stats.bySeverity.critical},
    {name: 'High', value: stats.bySeverity.high},
    {name: 'Medium', value: stats.bySeverity.medium},
    {name: 'Low', value: stats.bySeverity.low},
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-slate-800 pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">Engineering Overview</h1>
          <p className="mt-1 text-sm text-slate-400">
            Live metrics computed directly from your indexed repositories, review sessions, findings, and patches.
          </p>
        </div>
        {stats.connectedRepos === 0 && (
          <button
            type="button"
            onClick={() => onNavigate('repositories')}
            className="inline-flex items-center gap-2 px-4 py-2 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer"
          >
            Connect Repository
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        )}
      </div>

      {/* Primary KPI Grid */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-4">
          <div className="text-xs text-slate-400">Connected repositories</div>
          <div className="mt-1.5 text-2xl font-semibold tabular-nums text-white">
            {stats.connectedRepos}
          </div>
          <div className="mt-1 text-xs text-slate-500 tabular-nums">
            {stats.totalPullRequests} pull requests tracked
          </div>
        </div>
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-4">
          <div className="text-xs text-slate-400">Total reviews run</div>
          <div className="mt-1.5 text-2xl font-semibold tabular-nums text-white">
            {stats.totalReviews}
          </div>
          <div className="mt-1 text-xs text-slate-500 tabular-nums">
            {stats.suppressedNoiseRate.toFixed(1)}% raw noise suppressed
          </div>
        </div>
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-4">
          <div className="text-xs text-slate-400">Active findings</div>
          <div className="mt-1.5 text-2xl font-semibold tabular-nums text-white">
            {stats.totalFindings}
          </div>
          <div className="mt-1 text-xs text-slate-500 tabular-nums">
            {stats.confirmedBugs} confirmed / fixed
          </div>
        </div>
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-4">
          <div className="text-xs text-slate-400">Patches passing validation</div>
          <div className="mt-1.5 text-2xl font-semibold tabular-nums text-white">
            {stats.patchesPassing} / {stats.patchesGenerated}
          </div>
          <div className="mt-1 text-xs text-slate-500 tabular-nums">
            {stats.bySeverity.critical} critical · {stats.bySeverity.high} high
          </div>
        </div>
      </div>

      {/* Empty Onboarding Prompt when zero repos */}
      {stats.connectedRepos === 0 && (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-6 flex flex-col md:flex-row md:items-center justify-between gap-4">
          <div className="space-y-1 max-w-xl">
            <h2 className="text-sm font-semibold text-white">No repositories indexed yet</h2>
            <p className="text-xs text-slate-400 leading-relaxed">
              Every statistic on this dashboard comes from real backend records. Go to Repositories to
              index the built-in <code className="text-cyan-300">codesarthi/</code> Python codebase,
              connect a public GitHub repository, or upload Python source files.
            </p>
          </div>
          <button
            type="button"
            onClick={() => onNavigate('repositories')}
            className="px-4 py-2 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer"
          >
            Index First Repository
          </button>
        </div>
      )}

      {/* Charts */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
        <div className="xl:col-span-6 bg-[#0F1623] border border-slate-800 rounded-lg p-5">
          <h2 className="text-sm font-semibold text-white mb-4">Findings by severity</h2>
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={severityChartData} margin={{top: 8, right: 8, left: -18, bottom: 0}}>
                <CartesianGrid strokeDasharray="3 3" stroke="#1E293B" />
                <XAxis dataKey="name" stroke="#94A3B8" fontSize={12} tickLine={false} />
                <YAxis stroke="#94A3B8" fontSize={12} allowDecimals={false} tickLine={false} />
                <Tooltip
                  contentStyle={{backgroundColor: '#0B101B', borderColor: '#334155', fontSize: 12}}
                  labelStyle={{color: '#E2E8F0'}}
                />
                <Bar dataKey="value" radius={[4, 4, 0, 0]}>
                  {severityChartData.map((entry) => (
                    <Cell key={entry.name} fill={SEVERITY_COLORS[entry.name] || '#3B82F6'} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="xl:col-span-6 bg-[#0F1623] border border-slate-800 rounded-lg p-5">
          <h2 className="text-sm font-semibold text-white mb-4">Repository symbol & finding count</h2>
          {repoBreakdown.length === 0 ? (
            <div className="h-60 flex items-center justify-center text-xs text-slate-500 border border-dashed border-slate-800 rounded-md">
              Index a repository to populate symbol and finding distribution.
            </div>
          ) : (
            <div className="h-60">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={repoBreakdown} margin={{top: 8, right: 8, left: -18, bottom: 0}}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1E293B" />
                  <XAxis dataKey="name" stroke="#94A3B8" fontSize={11} tickLine={false} />
                  <YAxis stroke="#94A3B8" fontSize={12} allowDecimals={false} tickLine={false} />
                  <Tooltip
                    contentStyle={{backgroundColor: '#0B101B', borderColor: '#334155', fontSize: 12}}
                  />
                  <Bar dataKey="functions" fill="#3B82F6" radius={[4, 4, 0, 0]} name="Functions" />
                  <Bar dataKey="classes" fill="#8B5CF6" radius={[4, 4, 0, 0]} name="Classes" />
                  <Bar dataKey="findings" fill="#06B6D4" radius={[4, 4, 0, 0]} name="Findings" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      {/* Recent Activity */}
      <div className="bg-[#0F1623] border border-slate-800 rounded-lg overflow-hidden">
        <div className="px-5 py-3.5 border-b border-slate-800 flex items-center justify-between">
          <h2 className="text-sm font-semibold text-white">Recent activity</h2>
          <button
            type="button"
            onClick={() => onNavigate('activity')}
            className="text-xs text-cyan-400 hover:underline cursor-pointer"
          >
            View all logs
          </button>
        </div>
        {recentActivity.length === 0 ? (
          <div className="p-5 text-xs text-slate-500">No events recorded yet.</div>
        ) : (
          <div className="divide-y divide-slate-800/70">
            {recentActivity.map((item) => (
              <div key={item.id} className="px-5 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-1 text-xs">
                <div className="min-w-0">
                  <span className="font-medium text-slate-200">{item.action}</span>
                  {item.details && (
                    <span className="text-slate-500 ml-2 truncate">· {item.details}</span>
                  )}
                </div>
                <div className="text-slate-500 font-mono tabular-nums shrink-0">
                  {item.category} · {new Date(item.createdAt).toLocaleTimeString()}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
