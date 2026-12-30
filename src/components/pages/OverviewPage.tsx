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
  refreshKey?: number;
}

const SEVERITY_COLORS: Record<string, string> = {
  Critical: '#E11D48',
  High: '#F59E0B',
  Medium: '#0066FF',
  Low: '#64748B',
};

export function OverviewPage({onNavigate, refreshKey = 0}: OverviewPageProps) {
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
  }, [refreshKey]);

  if (loading) {
    return (
      <div className="space-y-5">
        <div className="h-8 w-48 bg-[#E8F1FD] rounded-lg animate-pulse" />
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
          {Array.from({length: 4}).map((_, idx) => (
            <div key={idx} className="h-24 surface-card animate-pulse" />
          ))}
        </div>
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="p-4 bg-rose-50 border border-rose-200 rounded-xl text-sm text-rose-700">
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
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 border-b border-[#DCE8FA] pb-5">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[#0B1220]">Overview</h1>
          <p className="mt-0.5 text-sm text-slate-500">
            Repositories, reviews, findings, and patches at a glance.
          </p>
        </div>
        <div className="flex items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={() => onNavigate('repositories')}
            className="px-3.5 py-2 text-xs font-semibold text-[#0B1220] bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] rounded-lg whitespace-nowrap cursor-pointer"
          >
            Repositories
          </button>
          <button
            type="button"
            onClick={() => onNavigate('pull-requests')}
            className="neon-btn inline-flex items-center gap-1.5 px-4 py-2 text-xs font-semibold rounded-lg whitespace-nowrap cursor-pointer"
          >
            New PR Review
            <ArrowRight className="w-3.5 h-3.5" />
          </button>
        </div>
      </div>

      {/* Primary KPI Strip */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
        <button
          type="button"
          onClick={() => onNavigate('repositories')}
          className="surface-card p-5 text-left hover:border-[#0066FF]/50 cursor-pointer"
        >
          <div className="text-xs font-medium text-slate-500">Repositories</div>
          <div className="mt-1.5 text-3xl font-bold tabular-nums text-[#0B1220]">
            {stats.connectedRepos}
          </div>
          <div className="mt-1 text-xs text-slate-500 tabular-nums">
            {stats.totalPullRequests} pull requests
          </div>
        </button>
        <button
          type="button"
          onClick={() => onNavigate('reviews')}
          className="surface-card p-5 text-left hover:border-[#0066FF]/50 cursor-pointer"
        >
          <div className="text-xs font-medium text-slate-500">Reviews Run</div>
          <div className="mt-1.5 text-3xl font-bold tabular-nums text-[#0B1220]">
            {stats.totalReviews}
          </div>
          <div className="mt-1 text-xs text-[#0066FF] font-medium tabular-nums">
            {stats.suppressedNoiseRate.toFixed(1)}% noise filtered
          </div>
        </button>
        <button
          type="button"
          onClick={() => onNavigate('findings')}
          className="surface-card p-5 text-left hover:border-[#0066FF]/50 cursor-pointer"
        >
          <div className="text-xs font-medium text-slate-500">Active Findings</div>
          <div className="mt-1.5 text-3xl font-bold tabular-nums text-[#0B1220]">
            {stats.totalFindings}
          </div>
          <div className="mt-1 text-xs text-slate-500 tabular-nums">
            {stats.confirmedBugs} confirmed / fixed
          </div>
        </button>
        <button
          type="button"
          onClick={() => onNavigate('patches')}
          className="surface-card p-5 text-left hover:border-[#0066FF]/50 cursor-pointer"
        >
          <div className="text-xs font-medium text-slate-500">Patches Passed</div>
          <div className="mt-1.5 text-3xl font-bold tabular-nums text-[#0B1220]">
            {stats.patchesPassing} / {stats.patchesGenerated}
          </div>
          <div className="mt-1 text-xs text-slate-500 tabular-nums">
            {stats.bySeverity.critical} critical · {stats.bySeverity.high} high
          </div>
        </button>
      </div>

      {stats.connectedRepos === 0 && (
        <div className="surface-card p-6 flex flex-col sm:flex-row sm:items-center justify-between gap-4 bg-gradient-to-r from-white to-[#F0F7FF]">
          <div>
            <h2 className="text-sm font-semibold text-[#0B1220]">No repositories indexed yet</h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Connect a GitHub repository or index local files to get started.
            </p>
          </div>
          <button
            type="button"
            onClick={() => onNavigate('repositories')}
            className="neon-btn px-4 py-2 text-xs font-semibold rounded-lg whitespace-nowrap shrink-0 cursor-pointer"
          >
            Add Repository
          </button>
        </div>
      )}

      {/* Charts */}
      <div className="grid grid-cols-1 xl:grid-cols-12 gap-5">
        <div className="xl:col-span-6 surface-card p-5">
          <h2 className="text-sm font-semibold text-[#0B1220] mb-4">Findings by severity</h2>
          <div className="h-60">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={severityChartData} margin={{top: 8, right: 8, left: -18, bottom: 0}}>
                <CartesianGrid strokeDasharray="3 3" stroke="#E6EFFC" />
                <XAxis dataKey="name" stroke="#64748B" fontSize={12} tickLine={false} axisLine={{stroke: '#DCE8FA'}} />
                <YAxis stroke="#64748B" fontSize={12} allowDecimals={false} tickLine={false} axisLine={{stroke: '#DCE8FA'}} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: '#FFFFFF',
                    borderColor: '#DCE8FA',
                    borderRadius: 8,
                    fontSize: 12,
                    boxShadow: '0 8px 24px -8px rgba(0,102,255,0.18)',
                  }}
                  labelStyle={{color: '#0B1220', fontWeight: 600}}
                />
                <Bar dataKey="value" radius={[6, 6, 0, 0]}>
                  {severityChartData.map((entry) => (
                    <Cell key={entry.name} fill={SEVERITY_COLORS[entry.name] || '#0066FF'} />
                  ))}
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="xl:col-span-6 surface-card p-5">
          <h2 className="text-sm font-semibold text-[#0B1220] mb-4">Symbols &amp; findings by repo</h2>
          {repoBreakdown.length === 0 ? (
            <div className="h-60 flex items-center justify-center text-xs text-slate-400 border border-dashed border-[#DCE8FA] rounded-lg">
              Index a repository to view chart data.
            </div>
          ) : (
            <div className="h-60">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={repoBreakdown} margin={{top: 8, right: 8, left: -18, bottom: 0}}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E6EFFC" />
                  <XAxis dataKey="name" stroke="#64748B" fontSize={11} tickLine={false} axisLine={{stroke: '#DCE8FA'}} />
                  <YAxis stroke="#64748B" fontSize={12} allowDecimals={false} tickLine={false} axisLine={{stroke: '#DCE8FA'}} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#FFFFFF',
                      borderColor: '#DCE8FA',
                      borderRadius: 8,
                      fontSize: 12,
                      boxShadow: '0 8px 24px -8px rgba(0,102,255,0.18)',
                    }}
                  />
                  <Bar dataKey="functions" fill="#0066FF" radius={[6, 6, 0, 0]} name="Functions" />
                  <Bar dataKey="classes" fill="#00B4FF" radius={[6, 6, 0, 0]} name="Classes" />
                  <Bar dataKey="findings" fill="#0F172A" radius={[6, 6, 0, 0]} name="Findings" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>

      {/* Recent Activity */}
      <div className="surface-card overflow-hidden">
        <div className="px-5 py-3.5 border-b border-[#E6EFFC] flex items-center justify-between">
          <h2 className="text-sm font-semibold text-[#0B1220]">Recent activity</h2>
          <button
            type="button"
            onClick={() => onNavigate('activity')}
            className="text-xs font-semibold text-[#0066FF] hover:underline cursor-pointer"
          >
            View all
          </button>
        </div>
        {recentActivity.length === 0 ? (
          <div className="p-5 text-xs text-slate-400">No events yet.</div>
        ) : (
          <div className="divide-y divide-[#EEF4FD]">
            {recentActivity.map((item) => (
              <div key={item.id} className="px-5 py-3 flex flex-col sm:flex-row sm:items-center justify-between gap-1 text-xs hover:bg-[#F8FBFF]">
                <div className="min-w-0">
                  <span className="font-medium text-[#0B1220]">{item.action}</span>
                  {item.details && (
                    <span className="text-slate-500 ml-2 truncate">· {item.details}</span>
                  )}
                </div>
                <div className="text-slate-400 font-mono tabular-nums shrink-0">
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
