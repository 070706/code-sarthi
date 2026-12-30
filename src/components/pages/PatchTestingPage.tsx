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
      setMessage('Re-ran AST syntax validation.');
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
      <div className="border-b border-slate-800 pb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-white">Patch Testing & Sandbox</h1>
        <p className="mt-1 text-sm text-slate-400">
          Inspect unified diffs, compare original vs proposed code side-by-side, download patch files,
          and inspect validation logs.
        </p>
      </div>

      {!status?.dockerAvailable && (
        <div className="p-3.5 rounded-lg bg-amber-950/35 border border-amber-800/50 text-xs text-amber-200">
          Docker daemon is not available in this host container. Patches currently run real Python{' '}
          <code className="font-mono">ast.parse()</code> syntax validation without executing untrusted
          repository code on the host. Build <code className="font-mono">docker/Dockerfile.sandbox</code>{' '}
          on a Docker host for full isolated pytest execution with <code className="font-mono">network_mode=none</code>.
        </div>
      )}

      {message && (
        <div className="p-3 rounded-lg bg-emerald-950/40 border border-emerald-800/60 text-xs text-emerald-300">
          {message}
        </div>
      )}

      {patches.length === 0 ? (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-8 text-center text-sm text-slate-400">
          No patches generated yet. Open a finding and click &ldquo;Generate Patch&rdquo;.
        </div>
      ) : (
        <div className="grid grid-cols-1 xl:grid-cols-12 gap-5 items-start">
          <aside className="xl:col-span-4 bg-[#0F1623] border border-slate-800 rounded-lg divide-y divide-slate-800/70">
            {patches.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => setSelectedId(p.id)}
                className={`w-full text-left px-4 py-3 cursor-pointer ${
                  p.id === selectedId ? 'bg-blue-950/40 text-white' : 'hover:bg-slate-800/30 text-slate-300'
                }`}
              >
                <div className="text-xs font-medium truncate">{p.findingTitle}</div>
                <div className="mt-1 font-mono text-[11px] text-slate-500">
                  {p.filePath} · {p.status} · {p.syntaxValid ? 'syntax ok' : 'syntax error'}
                </div>
              </button>
            ))}
          </aside>

          <section className="xl:col-span-8 space-y-4 min-w-0">
            {selected && (
              <>
                <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-3">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div>
                      <h2 className="text-sm font-semibold text-white">{selected.findingTitle}</h2>
                      <div className="mt-0.5 text-xs font-mono text-slate-400">
                        {selected.filePath} · rule={selected.appliedRule} · status={selected.status}
                      </div>
                    </div>
                    <div className="flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleRetest(selected.id)}
                        className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs bg-[#151D2E] border border-slate-700 hover:bg-slate-800 text-slate-200 rounded-md cursor-pointer"
                      >
                        <RefreshCw className="w-3.5 h-3.5" />
                        Re-run Check
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleStatus(selected.id, 'approved')}
                        className="inline-flex items-center gap-1 px-3 py-1.5 text-xs bg-emerald-700 hover:bg-emerald-600 text-white rounded-md cursor-pointer"
                      >
                        <Check className="w-3.5 h-3.5" />
                        Approve
                      </button>
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleStatus(selected.id, 'rejected')}
                        className="inline-flex items-center gap-1 px-3 py-1.5 text-xs bg-rose-900/60 hover:bg-rose-800/60 text-rose-200 rounded-md cursor-pointer"
                      >
                        <X className="w-3.5 h-3.5" />
                        Reject
                      </button>
                      <button
                        type="button"
                        onClick={() => handleDownload(selected)}
                        className="inline-flex items-center gap-1 px-3 py-1.5 text-xs bg-[#151D2E] border border-slate-700 hover:bg-slate-800 text-slate-200 rounded-md cursor-pointer"
                      >
                        <Download className="w-3.5 h-3.5" />
                        .patch
                      </button>
                    </div>
                  </div>
                  <p className="text-xs text-slate-300">{selected.explanation}</p>
                </div>

                {selected.unifiedDiff && (
                  <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-4 space-y-2">
                    <div className="text-xs font-semibold text-white">Unified diff</div>
                    <CodeViewer content={selected.unifiedDiff} language="diff" maxHeightClass="max-h-56" />
                  </div>
                )}

                <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
                  <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-4 space-y-2">
                    <div className="text-xs font-semibold text-slate-300">Original code</div>
                    <CodeViewer content={selected.originalCode} language="python" maxHeightClass="max-h-56" />
                  </div>
                  <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-4 space-y-2">
                    <div className="text-xs font-semibold text-emerald-300">Proposed code</div>
                    <CodeViewer content={selected.proposedCode} language="python" maxHeightClass="max-h-56" />
                  </div>
                </div>

                <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-4 space-y-2">
                  <div className="text-xs font-semibold text-white">Validation execution history</div>
                  {selected.sandboxRuns.map((run) => (
                    <div key={run.id} className="p-3 bg-[#0B101B] border border-slate-800 rounded-md text-xs space-y-1">
                      <div className="flex justify-between font-mono">
                        <span className={run.status === 'passed' ? 'text-emerald-400' : 'text-rose-400'}>
                          Attempt {run.attemptNumber} · {run.status} ({run.backend})
                        </span>
                        <span className="text-slate-500 tabular-nums">exit={run.exitCode} · {run.durationMs}ms</span>
                      </div>
                      {run.stdout && <div className="text-slate-300">{run.stdout}</div>}
                      {run.stderr && <div className="text-rose-300">{run.stderr}</div>}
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
