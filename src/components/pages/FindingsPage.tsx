import {useEffect, useMemo, useState} from 'react';
import {Search, Wrench} from 'lucide-react';
import {apiFetch} from '../../lib/api';
import type {FindingItem, FindingStatus, NavSection, Severity} from '../../types';

interface FindingsPageProps {
  onPatchCreated: (section: NavSection) => void;
}

const SEV_COLOR: Record<Severity, string> = {
  critical: 'text-rose-400',
  high: 'text-amber-400',
  medium: 'text-blue-400',
  low: 'text-slate-400',
};

export function FindingsPage({onPatchCreated}: FindingsPageProps) {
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
  }, [severityFilter, statusFilter, search]);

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
      setMessage('Patch generated and AST syntax verified.');
      await loadFindings();
      onPatchCreated('patches');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Patch generation failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="border-b border-slate-800 pb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-white">Findings Management</h1>
        <p className="mt-1 text-sm text-slate-400">
          Review evidence-backed defects discovered across repositories, triage statuses, and
          generate validated minimal patches.
        </p>
      </div>

      {/* Filters */}
      <div className="flex flex-wrap items-center gap-3">
        <div className="relative flex-1 min-w-[220px] max-w-sm">
          <Search className="w-4 h-4 text-slate-500 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search issue title or file path..."
            className="w-full pl-9 pr-3 py-2 text-xs bg-[#0F1623] border border-slate-700 rounded-md text-slate-100"
          />
        </div>
        <select
          value={severityFilter}
          onChange={(e) => setSeverityFilter(e.target.value)}
          className="px-3 py-2 text-xs bg-[#0F1623] border border-slate-700 rounded-md text-slate-200"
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
          className="px-3 py-2 text-xs bg-[#0F1623] border border-slate-700 rounded-md text-slate-200"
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
        <div className="p-3 rounded-lg bg-emerald-950/40 border border-emerald-800/60 text-xs text-emerald-300">
          {message}
        </div>
      )}
      {error && (
        <div className="p-3 rounded-lg bg-rose-950/40 border border-rose-800/60 text-xs text-rose-300">
          {error}
        </div>
      )}

      {findings.length === 0 ? (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-8 text-center text-sm text-slate-400">
          No findings match the active filters.
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
          <div className="xl:col-span-7 bg-[#0F1623] border border-slate-800 rounded-lg overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="bg-[#0B101B] border-b border-slate-800 text-left text-slate-400">
                    <th className="px-4 py-2.5">Issue & location</th>
                    <th className="px-3 py-2.5">Severity</th>
                    <th className="px-3 py-2.5 text-right">Conf.</th>
                    <th className="px-3 py-2.5">Source</th>
                    <th className="px-4 py-2.5">Status</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {findings.map((f) => (
                    <tr
                      key={f.id}
                      onClick={() => setSelectedId(f.id)}
                      className={`cursor-pointer transition-colors ${
                        f.id === selectedId ? 'bg-blue-950/40' : 'hover:bg-slate-800/30'
                      }`}
                    >
                      <td className="px-4 py-3 min-w-[210px]">
                        <div className="font-medium text-slate-100">{f.title}</div>
                        <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                          {f.filePath}:{f.line}
                        </div>
                      </td>
                      <td className={`px-3 py-3 capitalize font-medium ${SEV_COLOR[f.severity]}`}>
                        {f.severity}
                      </td>
                      <td className="px-3 py-3 text-right font-mono tabular-nums text-slate-300">
                        {f.confidence.toFixed(2)}
                      </td>
                      <td className="px-3 py-3 font-mono text-[11px] text-slate-400">{f.detectionSource}</td>
                      <td className="px-4 py-3 capitalize text-slate-300">{f.status}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="xl:col-span-5 bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-4">
            {selected && (
              <>
                <div>
                  <div className="text-xs font-mono text-slate-500">
                    {selected.repoFullName} · {selected.filePath}:{selected.line}
                  </div>
                  <h2 className="mt-1 text-base font-semibold text-white">{selected.title}</h2>
                </div>

                <div className="space-y-2 text-xs text-slate-300">
                  <div>
                    <span className="text-slate-500 block mb-0.5">Description</span>
                    {selected.description}
                  </div>
                  <div>
                    <span className="text-slate-500 block mb-0.5">Why it matters</span>
                    {selected.reason}
                  </div>
                  <div>
                    <span className="text-slate-500 block mb-1">Supporting code evidence</span>
                    <pre className="p-2.5 rounded bg-[#0B101B] border border-slate-800 text-cyan-300 font-mono text-[11.5px] overflow-x-auto">
                      {selected.evidence}
                    </pre>
                  </div>
                  <div>
                    <span className="text-slate-500 block mb-0.5">Suggested fix</span>
                    {selected.suggestedFix}
                  </div>
                </div>

                <div className="pt-3 border-t border-slate-800 flex flex-wrap gap-2">
                  {(['confirmed', 'rejected', 'verified'] as FindingStatus[]).map((st) => (
                    <button
                      key={st}
                      type="button"
                      disabled={busy}
                      onClick={() => handleStatusChange(selected.id, st)}
                      className="px-3 py-1.5 text-xs font-medium text-slate-200 bg-[#151D2E] border border-slate-700 hover:bg-slate-800 rounded-md capitalize cursor-pointer"
                    >
                      Mark {st}
                    </button>
                  ))}
                  <button
                    type="button"
                    disabled={busy}
                    onClick={() => handleGeneratePatch(selected.id)}
                    className="inline-flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md cursor-pointer disabled:opacity-50"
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
