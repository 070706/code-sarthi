import {useEffect, useMemo, useState} from 'react';
import {apiFetch} from '../../lib/api';
import type {ActivityLogItem} from '../../types';

export function ActivityLogsPage() {
  const [logs, setLogs] = useState<ActivityLogItem[]>([]);
  const [categoryFilter, setCategoryFilter] = useState('');

  useEffect(() => {
    apiFetch<{logs: ActivityLogItem[]}>('/api/dashboard/activity')
      .then((res) => setLogs(res.logs))
      .catch(() => undefined);
  }, []);

  const categories = useMemo(
    () => Array.from(new Set(logs.map((l) => l.category))).sort(),
    [logs]
  );

  const visible = categoryFilter ? logs.filter((l) => l.category === categoryFilter) : logs;

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-slate-800 pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">Activity Logs</h1>
          <p className="mt-1 text-sm text-slate-400">
            Audit trail of authentication, repository indexing, pull request reviews, patches, dataset
            cleaning, and configuration updates.
          </p>
        </div>
        <select
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
          className="px-3 py-2 text-xs bg-[#0F1623] border border-slate-700 rounded-md text-slate-200"
        >
          <option value="">All categories</option>
          {categories.map((cat) => (
            <option key={cat} value={cat}>
              {cat}
            </option>
          ))}
        </select>
      </div>

      <div className="bg-[#0F1623] border border-slate-800 rounded-lg overflow-hidden">
        {visible.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-400">No activity records yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#0B101B] border-b border-slate-800 text-left text-slate-400">
                  <th className="px-5 py-2.5">Time</th>
                  <th className="px-3 py-2.5">Category</th>
                  <th className="px-3 py-2.5">Action</th>
                  <th className="px-3 py-2.5">Status</th>
                  <th className="px-5 py-2.5">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {visible.map((log) => (
                  <tr key={log.id} className="hover:bg-slate-800/25">
                    <td className="px-5 py-2.5 font-mono text-slate-400 whitespace-nowrap tabular-nums">
                      {new Date(log.createdAt).toLocaleString()}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-cyan-300 whitespace-nowrap">{log.category}</td>
                    <td className="px-3 py-2.5 text-slate-100">{log.action}</td>
                    <td
                      className={`px-3 py-2.5 font-mono ${
                        log.status === 'ok'
                          ? 'text-emerald-400'
                          : log.status === 'warning'
                          ? 'text-amber-400'
                          : 'text-rose-400'
                      }`}
                    >
                      {log.status}
                    </td>
                    <td className="px-5 py-2.5 text-slate-400">{log.details || '—'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
