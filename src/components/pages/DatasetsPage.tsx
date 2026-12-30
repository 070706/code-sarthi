import {useEffect, useState} from 'react';
import {apiFetch} from '../../lib/api';
import type {DatasetItem} from '../../types';

const SAMPLE_JSONL = `{"file": "db.py", "line": 12, "patch": "+cursor.execute(f'SELECT * FROM t WHERE id={uid}')", "comment": "Use parameterized query placeholders to prevent SQL injection attacks."}
{"file": "db.py", "line": 12, "patch": "+cursor.execute(f'SELECT * FROM t WHERE id={uid}')", "comment": "Use parameterized query placeholders to prevent SQL injection attacks."}
{"file": "utils.py", "line": 4, "patch": "+return x + 1", "comment": "LGTM"}
{"file": "auth.py", "line": 9, "patch": "+if not token: return None", "comment": "This code is stupid and terrible, rewrite it."}
{"file": "api.py", "line": 18, "patch": "+email = payload.get('email').lower()", "comment": "Guard against None returned by dict.get() before calling .lower() to avoid AttributeError."}`;

export function DatasetsPage() {
  const [datasets, setDatasets] = useState<DatasetItem[]>([]);
  const [selectedId, setSelectedId] = useState('ds_codereviewer');
  const [jsonlInput, setJsonlInput] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadDatasets = async () => {
    const res = await apiFetch<{datasets: DatasetItem[]}>('/api/datasets');
    setDatasets(res.datasets);
  };

  useEffect(() => {
    loadDatasets().catch(() => undefined);
  }, []);

  const selected = datasets.find((d) => d.id === selectedId) || datasets[0];

  const handleUpload = async () => {
    if (!selected || !jsonlInput.trim()) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await apiFetch(`/api/datasets/${selected.id}/upload`, {
        method: 'POST',
        body: JSON.stringify({jsonl: jsonlInput}),
      });
      setMessage(`Uploaded records to ${selected.name}.`);
      await loadDatasets();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Upload failed.');
    } finally {
      setBusy(false);
    }
  };

  const handlePrepare = async () => {
    if (!selected) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await apiFetch<{dataset: DatasetItem}>(`/api/datasets/${selected.id}/prepare`, {
        method: 'POST',
      });
      setMessage(
        `Cleaned ${selected.name}: ${res.dataset.cleanedCount}/${res.dataset.recordCount} kept (${res.dataset.trainCount} train / ${res.dataset.valCount} val).`
      );
      await loadDatasets();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Cleaning failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="border-b border-[#DCE8FA] pb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-[#0B1220]">Datasets</h1>
        <p className="mt-1 text-sm text-slate-600">
          Upload JSONL review corpora to deduplicate, filter noise, and build train/val splits.
        </p>
      </div>

      <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-5 gap-3">
        {datasets.map((ds) => {
          const active = ds.id === selectedId;
          return (
            <button
              key={ds.id}
              type="button"
              onClick={() => setSelectedId(ds.id)}
              className={`text-left p-4 rounded-xl border transition-all cursor-pointer ${
                active
                  ? 'bg-[#EBF3FF] border-[#0066FF]/60 text-[#0055E6] shadow-[0_2px_10px_rgba(0,102,255,0.08)]'
                  : 'bg-white border-[#DCE8FA] text-[#0B1220] hover:border-[#0066FF]/40'
              }`}
            >
              <div className="text-xs font-semibold truncate">{ds.name}</div>
              <div className={`mt-1 text-[11px] font-medium ${active ? 'text-[#0066FF]' : 'text-slate-500'}`}>
                {ds.status}
              </div>
              <div className="mt-2 text-[11px] text-slate-500 tabular-nums">
                {ds.recordCount} raw · {ds.cleanedCount} clean
              </div>
            </button>
          );
        })}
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

      {selected && (
        <div className="surface-card p-5 space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-[#0B1220]">{selected.name}</h2>
              <p className="mt-0.5 text-xs text-slate-600">{selected.purpose}</p>
            </div>
            <a
              href={selected.sourceUrl}
              target="_blank"
              rel="noreferrer"
              className="text-xs font-medium text-[#0066FF] hover:underline shrink-0"
            >
              Source ↗
            </a>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs">
              <label className="text-slate-600">JSONL records</label>
              <button
                type="button"
                onClick={() => setJsonlInput(SAMPLE_JSONL)}
                className="font-medium text-[#0066FF] hover:underline cursor-pointer"
              >
                Load sample JSONL
              </button>
            </div>
            <textarea
              rows={6}
              value={jsonlInput}
              onChange={(e) => setJsonlInput(e.target.value)}
              placeholder='{"file": "app.py", "line": 10, "patch": "...", "comment": "..."}'
              className="w-full p-3 font-mono text-xs bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-[#0066FF]"
            />
          </div>

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy || !jsonlInput.trim()}
              onClick={handleUpload}
              className="neon-btn px-4 py-2 text-xs font-medium rounded-lg cursor-pointer disabled:opacity-50"
            >
              Upload JSONL
            </button>
            <button
              type="button"
              disabled={busy || selected.recordCount === 0}
              onClick={handlePrepare}
              className="px-4 py-2 text-xs font-medium text-[#0055E6] bg-[#EBF3FF] border border-[#BFD8FF] hover:bg-[#DCEBFF] rounded-lg cursor-pointer disabled:opacity-50"
            >
              Clean & Split
            </button>
          </div>

          {selected.stats && (
            <div className="pt-4 border-t border-[#EEF4FD] space-y-2.5">
              <div className="text-xs font-semibold text-[#0B1220]">Cleaning summary</div>
              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-xs tabular-nums">
                {Object.entries(selected.stats).map(([k, v]) => (
                  <div key={k} className="p-2.5 bg-[#F8FBFF] border border-[#DCE8FA] rounded-lg">
                    <div className="text-[10px] text-slate-500 truncate">{k.replace('dropped_', 'drop: ')}</div>
                    <div className="font-mono font-semibold text-sm text-[#0B1220] mt-0.5">{v}</div>
                  </div>
                ))}
              </div>
              <div className="text-xs text-slate-600 tabular-nums">
                <strong className="text-[#0B1220]">{selected.trainCount}</strong> train ·{' '}
                <strong className="text-[#0B1220]">{selected.valCount}</strong> val
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
