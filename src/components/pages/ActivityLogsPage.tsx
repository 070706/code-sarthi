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
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-4 border-b border-[#DCE8FA] pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#0B1220]">Activity</h1>
          <p className="mt-1 text-sm text-slate-600">
            Recent actions across repositories, reviews, patches, and settings.
          </p>
        </div>
        <select
          value={categoryFilter}
          onChange={(e) => setCategoryFilter(e.target.value)}
          className="px-3 py-2 text-xs bg-white border border-[#DCE8FA] rounded-lg text-[#0B1220] focus:outline-none focus:border-[#0066FF]"
        >
          <option value="">All categories</option>
          {categories.map((cat) => (
            <option key={cat} value={cat}>
              {cat}
            </option>
          ))}
        </select>
      </div>

      <div className="surface-card overflow-hidden">
        {visible.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">No activity yet.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#F5F9FF] border-b border-[#DCE8FA] text-left text-slate-600">
                  <th className="px-5 py-2.5 font-medium">Time</th>
                  <th className="px-3 py-2.5 font-medium">Category</th>
                  <th className="px-3 py-2.5 font-medium">Action</th>
                  <th className="px-3 py-2.5 font-medium">Status</th>
                  <th className="px-5 py-2.5 font-medium">Details</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#EEF4FD]">
                {visible.map((log) => (
                  <tr key={log.id} className="hover:bg-[#F8FBFF]">
                    <td className="px-5 py-2.5 font-mono text-slate-500 whitespace-nowrap tabular-nums">
                      {new Date(log.createdAt).toLocaleString()}
                    </td>
                    <td className="px-3 py-2.5 font-mono text-[#0066FF] whitespace-nowrap">{log.category}</td>
                    <td className="px-3 py-2.5 text-[#0B1220] font-medium">{log.action}</td>
                    <td
                      className={`px-3 py-2.5 font-medium ${
                        log.status === 'ok'
                          ? 'text-emerald-700'
                          : log.status === 'warning'
                          ? 'text-amber-700'
                          : 'text-rose-600'
                      }`}
                    >
                      {log.status}
                    </td>
                    <td className="px-5 py-2.5 text-slate-600">{log.details || '—'}</td>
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
