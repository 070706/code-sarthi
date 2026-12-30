import {useEffect, useMemo, useState} from 'react';
import {Search, Wrench} from 'lucide-react';
import {apiFetch} from '../../lib/api';
import type {FindingItem, FindingStatus, NavSection, Severity} from '../../types';

interface FindingsPageProps {
  onPatchCreated: (section: NavSection) => void;
  refreshKey?: number;
  onDataChanged?: () => void;
}

const SEV_COLOR: Record<Severity, string> = {
  critical: 'text-rose-600',
  high: 'text-amber-600',
  medium: 'text-[#0066FF]',
  low: 'text-slate-500',
};

export function FindingsPage({onPatchCreated, refreshKey = 0, onDataChanged}: FindingsPageProps) {
  const [findings, setFindings] = useState<FindingItem[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [search, setSearch] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadFindings = async () => {
    const params = new URLSearchParams();
    if (severityFilter) params.set('severity', severityFilter);
    if (statusFilter) params.set('status', statusFilter);
    if (search.trim()) params.set('q', search.trim());
    const res = await apiFetch<{findings: FindingItem[]}>(`/api/findings?${params.toString()}`);
    setFindings(res.findings);
    if (res.findings.length > 0 && !res.findings.some((f) => f.id === selectedId)) {
      setSelectedId(res.findings[0].id);
    }
  };

  useEffect(() => {
    loadFindings().catch((err) => setError(err instanceof Error ? err.message : 'Failed to load findings.'));
  }, [severityFilter, statusFilter, search, refreshKey]);

  const selected = useMemo(() => findings.find((f) => f.id === selectedId) || null, [findings, selectedId]);

  const handleStatusChange = async (id: string, status: FindingStatus) => {
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/api/findings/${id}/status`, {
        method: 'PATCH',
        body: JSON.stringify({status}),
      });
      await loadFindings();
      onDataChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Status update failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleGeneratePatch = async (id: string) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await apiFetch(`/api/findings/${id}/patch`, {method: 'POST'});
      setMessage('Patch generated.');
      await loadFindings();
      onDataChanged?.();
      onPatchCreated('patches');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Patch generation failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="border-b border-[#DCE8FA] pb-5">
        <h1 className="text-2xl font-bold tracking-tight text-[#0B1220]">Findings</h1>
        <p className="mt-0.5 text-sm text-slate-500">
          Triage detected defects and generate patches.
        </p>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[220px] max-w-sm">
          <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search issue or file path..."
            className="w-full pl-9 pr-3 py-2 text-xs bg-white border border-[#DCE8FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 focus:outline-none focus:border-[#0066FF]"
          />
        </div>
        <select
          value={severityFilter}
          onChange={(e) => setSeverityFilter(e.target.value)}
          className="px-3 py-2 text-xs bg-white border border-[#DCE8FA] rounded-lg text-[#0B1220] focus:outline-none focus:border-[#0066FF]"
        >
          <option value="">All severities</option>
          <option value="critical">Critical</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </select>
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          className="px-3 py-2 text-xs bg-white border border-[#DCE8FA] rounded-lg text-[#0B1220] focus:outline-none focus:border-[#0066FF]"
        >
          <option value="">All statuses</option>
          <option value="new">New</option>
          <option value="confirmed">Confirmed</option>
          <option value="rejected">Rejected</option>
          <option value="fixed">Fixed</option>
          <option value="verified">Verified</option>
        </select>
      </div>

      {message && (
        <div className="p-3 rounded-xl bg-[#EBF3FF] border border-[#BFD8FF] text-xs font-medium text-[#004ECC]">
          {message}
        </div>
      )}
      {error && (
        <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700">
          {error}
        </div>
      )}

      {findings.length === 0 ? (
        <div className="surface-card p-10 text-center text-sm text-slate-500">
          No findings match the current filters.
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
          <div className="xl:col-span-7 surface-card overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="bg-[#F5F9FF] border-b border-[#E6EFFC] text-left text-slate-500">
                    <th className="px-4 py-2.5 font-medium">Issue</th>
                    <th className="px-3 py-2.5 font-medium">Severity</th>
                    <th className="px-3 py-2.5 font-medium text-right">Conf.</th>
                    <th className="px-4 py-2.5 font-medium">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#EEF4FD]">
                  {findings.map((f) => (
                    <tr
                      key={f.id}
                      onClick={() => setSelectedId(f.id)}
                      className={`cursor-pointer ${
                        f.id === selectedId ? 'bg-[#EBF3FF]' : 'hover:bg-[#F8FBFF]'
                      }`}
                    >
                      <td className="px-4 py-3 min-w-[210px]">
                        <div className="font-semibold text-[#0B1220]">{f.title}</div>
                        <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                          {f.filePath}:{f.line}
                        </div>
                      </td>
                      <td className={`px-3 py-3 capitalize font-semibold ${SEV_COLOR[f.severity]}`}>
                        {f.severity}
                      </td>
                      <td className="px-3 py-3 text-right font-mono tabular-nums text-slate-600">
                        {f.confidence.toFixed(2)}
                      </td>
                      <td className="px-4 py-3 capitalize text-slate-600">{f.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="xl:col-span-5 surface-card p-5 space-y-4">
            {selected && (
              <>
                <div>
                  <div className="text-xs font-mono text-slate-500">
                    {selected.repoFullName} · {selected.filePath}:{selected.line}
                  </div>
                  <h2 className="mt-1 text-base font-bold text-[#0B1220]">{selected.title}</h2>
                </div>

                <div className="space-y-3 text-xs text-slate-700">
                  <div>
                    <span className="text-slate-400 font-medium block mb-0.5">Reason</span>
                    {selected.reason}
                  </div>
                  <div>
                    <span className="text-slate-400 font-medium block mb-1">Evidence</span>
                    <pre className="p-2.5 rounded-lg bg-[#F5F9FF] border border-[#DCE8FA] text-[#004ECC] font-mono text-[11.5px] overflow-x-auto">
                      {selected.evidence}
                    </pre>
                  </div>
                  <div>
                    <span className="text-slate-400 font-medium block mb-0.5">Suggested fix</span>
                    {selected.suggestedFix}
                  </div>
                </div>

                <div className="pt-3 border-t border-[#E6EFFC] flex flex-wrap gap-2">
                  {(['confirmed', 'rejected', 'verified'] as FindingStatus[]).map((st) => (
                    <button
                      key={st}
                      type="button"
                      disabled={busy}
                      onClick={() => handleStatusChange(selected.id, st)}
                      className="px-3 py-1.5 text-xs font-medium text-slate-700 bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] rounded-lg capitalize cursor-pointer"
                    >
                      {st}
                    </button>
                  ))}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleGeneratePatch(selected.id)}
                    className="neon-btn inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-semibold rounded-lg cursor-pointer disabled:opacity-50"
                  >
                    <Wrench className="w-3.5 h-3.5" />
                    Generate Patch
                  </button>
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
