import {useEffect, useState} from 'react';
import {Check, Download, RefreshCw, X} from 'lucide-react';
import {apiFetch} from '../../lib/api';
import type {InfraStatus, PatchItem} from '../../types';
import {CodeViewer} from '../CodeViewer';

interface PatchTestingPageProps {
  status: InfraStatus | null;
}

export function PatchTestingPage({status}: PatchTestingPageProps) {
  const [patches, setPatches] = useState<PatchItem[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const loadPatches = async () => {
    const res = await apiFetch<{patches: PatchItem[]}>('/api/patches');
    setPatches(res.patches);
    if (res.patches.length > 0 && !res.patches.some((p) => p.id === selectedId)) {
      setSelectedId(res.patches[0].id);
    }
  };

  useEffect(() => {
    loadPatches().catch(() => undefined);
  }, []);

  const selected = patches.find((p) => p.id === selectedId) || null;

  const handleStatus = async (id: string, nextStatus: 'approved' | 'rejected') => {
    setBusy(true);
    try {
      await apiFetch(`/api/patches/${id}/status`, {
        method: 'PATCH',
        body: JSON.stringify({status: nextStatus}),
      });
      setMessage(`Patch marked ${nextStatus}.`);
      await loadPatches();
    } finally {
      setBusy(false);
    }
  };

  const handleRetest = async (id: string) => {
    setBusy(true);
    try {
      await apiFetch(`/api/patches/${id}/test`, {method: 'POST'});
      setMessage('Syntax check complete.');
      await loadPatches();
    } finally {
      setBusy(false);
    }
  };

  const handleDownload = (patch: PatchItem) => {
    const blob = new Blob([patch.unifiedDiff || patch.proposedCode], {type: 'text/plain;charset=utf-8'});
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${patch.id}.patch`;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-2 border-b border-[#DCE8FA] pb-5">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[#0B1220]">Patches</h1>
          <p className="mt-0.5 text-sm text-slate-500">
            Review generated diffs, verify syntax, and approve or export patches.
          </p>
        </div>
        {!status?.dockerAvailable && (
          <span className="text-xs font-medium text-amber-700 whitespace-nowrap">
            Syntax check only · Docker unavailable
          </span>
        )}
      </div>

      {message && (
        <div className="p-3 rounded-xl bg-[#EBF3FF] border border-[#BFD8FF] text-xs font-medium text-[#004ECC]">
          {message}
        </div>
      )}

      {patches.length === 0 ? (
        <div className="surface-card p-10 text-center text-sm text-slate-500">
          No patches yet. Generate one from any finding.
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
          <aside className="xl:col-span-4 surface-card overflow-hidden divide-y divide-[#EEF4FD]">
            {patches.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setSelectedId(p.id)}
                className={`w-full text-left px-4 py-3 cursor-pointer ${
                  p.id === selectedId ? 'bg-[#EBF3FF] text-[#0055E6]' : 'hover:bg-[#F8FBFF] text-slate-700'
                }`}
              >
                <div className="text-xs font-semibold truncate">{p.findingTitle}</div>
                <div className="mt-1 font-mono text-[11px] text-slate-500">
                  {p.filePath} · {p.status} · {p.syntaxValid ? 'valid' : 'error'}
                </div>
              </button>
            ))}
          </aside>

          <section className="xl:col-span-8 space-y-4 min-w-0">
            {selected && (
              <>
                <div className="surface-card p-5 space-y-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h2 className="text-sm font-bold text-[#0B1220]">{selected.findingTitle}</h2>
                      <div className="mt-0.5 text-xs font-mono text-slate-500">
                        {selected.filePath} · {selected.status}
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleRetest(selected.id)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] text-slate-700 rounded-lg cursor-pointer"
                      >
                        <RefreshCw className="w-3.5 h-3.5" />
                        Recheck
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleStatus(selected.id, 'approved')}
                        className="neon-btn inline-flex items-center gap-1 px-3 py-1.5 text-xs font-semibold rounded-lg cursor-pointer"
                      >
                        <Check className="w-3.5 h-3.5" />
                        Approve
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleStatus(selected.id, 'rejected')}
                        className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium bg-white border border-rose-200 hover:bg-rose-50 text-rose-700 rounded-lg cursor-pointer"
                      >
                        <X className="w-3.5 h-3.5" />
                        Reject
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDownload(selected)}
                        className="inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] text-slate-700 rounded-lg cursor-pointer"
                      >
                        <Download className="w-3.5 h-3.5" />
                        .patch
                      </button>
                    </div>
                  </div>
                  <p className="text-xs text-slate-600">{selected.explanation}</p>
                </div>

                {selected.unifiedDiff && (
                  <div className="surface-card p-4 space-y-2">
                    <div className="text-xs font-semibold text-[#0B1220]">Unified diff</div>
                    <CodeViewer content={selected.unifiedDiff} language="diff" maxHeightClass="max-h-56" />
                  </div>
                )}

                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <div className="surface-card p-4 space-y-2">
                    <div className="text-xs font-semibold text-slate-500">Original</div>
                    <CodeViewer content={selected.originalCode} language="python" maxHeightClass="max-h-56" />
                  </div>
                  <div className="surface-card p-4 space-y-2">
                    <div className="text-xs font-semibold text-[#0066FF]">Proposed</div>
                    <CodeViewer content={selected.proposedCode} language="python" maxHeightClass="max-h-56" />
                  </div>
                </div>

                <div className="surface-card p-4 space-y-2">
                  <div className="text-xs font-semibold text-[#0B1220]">Validation log</div>
                  {selected.sandboxRuns.map((run) => (
                    <div key={run.id} className="p-3 bg-[#F5F9FF] border border-[#DCE8FA] rounded-lg text-xs space-y-1">
                      <div className="flex justify-between font-mono">
                        <span className={run.status === 'passed' ? 'text-emerald-700 font-semibold' : 'text-rose-700 font-semibold'}>
                          Run #{run.attemptNumber} · {run.status}
                        </span>
                        <span className="text-slate-500 tabular-nums">{run.durationMs}ms</span>
                      </div>
                      {run.stdout && <div className="text-slate-700">{run.stdout}</div>}
                      {run.stderr && <div className="text-rose-700">{run.stderr}</div>}
                    </div>
                  ))}
                </div>
              </>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
