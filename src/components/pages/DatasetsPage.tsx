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
      setMessage(`Uploaded JSONL records to ${selected.name}. Run "Clean & Split" to filter vague, rude, and duplicate comments.`);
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
        `Cleaned ${selected.name}: kept ${res.dataset.cleanedCount}/${res.dataset.recordCount} records (${res.dataset.trainCount} train / ${res.dataset.valCount} val).`
      );
      await loadDatasets();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Dataset preparation failed.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="border-b border-slate-800 pb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-white">Datasets & Cleaning Pipeline</h1>
        <p className="mt-1 text-sm text-slate-400">
          Track the five project datasets. External corpora start in an honest{' '}
          <code className="text-amber-300">not_downloaded</code> state until you upload JSONL records
          for real validation, deduplication, vague/rude comment filtering, and train/val splitting.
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
              className={`text-left p-4 rounded-lg border transition-colors cursor-pointer ${
                active
                  ? 'bg-blue-950/35 border-blue-500/70 text-white'
                  : 'bg-[#0F1623] border-slate-800 text-slate-300 hover:border-slate-700'
              }`}
            >
              <div className="text-xs font-semibold">{ds.name}</div>
              <div className="mt-1 text-[11px] font-mono text-slate-400">{ds.status}</div>
              <div className="mt-2 text-[11px] text-slate-500 tabular-nums">
                {ds.recordCount} raw · {ds.cleanedCount} clean
              </div>
            </button>
          );
        })}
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

      {selected && (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-4">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-white">{selected.name}</h2>
              <p className="mt-0.5 text-xs text-slate-400">{selected.purpose}</p>
            </div>
            <a
              href={selected.sourceUrl}
              target="_blank"
              rel="noreferrer"
              className="text-xs text-cyan-400 hover:underline"
            >
              Dataset source ↗
            </a>
          </div>

          <div className="space-y-2">
            <div className="flex items-center justify-between text-xs">
              <label className="text-slate-300">Upload JSONL records to validate & clean</label>
              <button
                type="button"
                onClick={() => setJsonlInput(SAMPLE_JSONL)}
                className="text-cyan-400 hover:underline cursor-pointer"
              >
                Insert sample JSONL (5 test rows)
              </button>
            </div>
            <textarea
              rows={6}
              value={jsonlInput}
              onChange={(e) => setJsonlInput(e.target.value)}
              placeholder='{"file": "app.py", "line": 10, "patch": "...", "comment": "..."}'
              className="w-full p-3 font-mono text-xs bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
            />
          </div>

          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={busy || !jsonlInput.trim()}
              onClick={handleUpload}
              className="px-4 py-2 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md cursor-pointer disabled:opacity-50"
            >
              Upload JSONL
            </button>
            <button
              type="button"
              disabled={busy || selected.recordCount === 0}
              onClick={handlePrepare}
              className="px-4 py-2 text-xs font-medium text-white bg-violet-600 hover:bg-violet-500 rounded-md cursor-pointer disabled:opacity-50"
            >
              Clean & Split (Python Engine)
            </button>
          </div>

          {selected.stats && (
            <div className="pt-4 border-t border-slate-800 space-y-2">
              <div className="text-xs font-semibold text-white">Cleaning report</div>
              <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-7 gap-2 text-xs tabular-nums">
                {Object.entries(selected.stats).map(([k, v]) => (
                  <div key={k} className="p-2.5 bg-[#0B101B] border border-slate-800 rounded">
                    <div className="text-[10px] text-slate-500">{k.replace('dropped_', 'drop: ')}</div>
                    <div className="font-mono text-sm text-white mt-0.5">{v}</div>
                  </div>
                ))}
              </div>
              <div className="text-xs text-slate-400 tabular-nums">
                Split: <strong className="text-slate-200">{selected.trainCount}</strong> train /{' '}
                <strong className="text-slate-200">{selected.valCount}</strong> validation
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
