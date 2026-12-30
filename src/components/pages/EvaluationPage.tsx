import {useEffect, useState, type FormEvent} from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {apiFetch} from '../../lib/api';
import type {
  DeveloperRatingItem,
  EvaluationRunItem,
  FindingItem,
  PullRequestItem,
  RepositorySummary,
  V3BenchmarkResponse,
} from '../../types';

export function EvaluationPage() {
  const [runs, setRuns] = useState<EvaluationRunItem[]>([]);
  const [ratings, setRatings] = useState<DeveloperRatingItem[]>([]);
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [prs, setPrs] = useState<PullRequestItem[]>([]);
  const [findings, setFindings] = useState<FindingItem[]>([]);

  const [repoId, setRepoId] = useState('');
  const [prId, setPrId] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [ratingFindingId, setRatingFindingId] = useState('');
  const [correctness, setCorrectness] = useState(4);
  const [relevance, setRelevance] = useState(4);
  const [clarity, setClarity] = useState(4);
  const [actionability, setActionability] = useState(4);
  const [overallUsefulness, setOverallUsefulness] = useState(4);
  const [notes, setNotes] = useState('');
  const [benchmark, setBenchmark] = useState<V3BenchmarkResponse | null>(null);
  const [benchmarkBusy, setBenchmarkBusy] = useState(false);

  const loadAll = async () => {
    const [eRes, rRes, pRes, fRes] = await Promise.all([
      apiFetch<{runs: EvaluationRunItem[]; ratings: DeveloperRatingItem[]}>('/api/evaluation'),
      apiFetch<{repositories: RepositorySummary[]}>('/api/repositories'),
      apiFetch<{pullRequests: PullRequestItem[]}>('/api/pull-requests'),
      apiFetch<{findings: FindingItem[]}>('/api/findings'),
    ]);
    setRuns(eRes.runs);
    setRatings(eRes.ratings);
    setRepos(rRes.repositories);
    setPrs(pRes.pullRequests);
    setFindings(fRes.findings);
    if (!repoId && rRes.repositories[0]) setRepoId(rRes.repositories[0].id);
    if (!prId && pRes.pullRequests[0]) setPrId(pRes.pullRequests[0].id);
    if (!ratingFindingId && fRes.findings[0]) setRatingFindingId(fRes.findings[0].id);
  };

  useEffect(() => {
    loadAll().catch(() => undefined);
  }, []);

  const handleRunAblation = async () => {
    if (!repoId || !prId) {
      setError('Select an indexed repository and a pull request to compare retrieval strategies.');
      return;
    }
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await apiFetch('/api/evaluation/run', {
        method: 'POST',
        body: JSON.stringify({repositoryId: repoId, pullRequestId: prId}),
      });
      setMessage('Retrieval ablation complete across diff, similarity, graph, and combined strategies.');
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Evaluation run failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleRunV3Benchmark = async () => {
    setBenchmarkBusy(true);
    setError(null);
    setMessage(null);
    try {
      const data = await apiFetch<V3BenchmarkResponse>('/api/v3/evaluate/benchmark', {
        method: 'POST',
        body: JSON.stringify({}),
      });
      setBenchmark(data);
      setMessage('V2 vs V3 benchmark complete across frozen V1 test (14) and V3 adversarial suite (18).');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'V3 benchmark failed.');
    } finally {
      setBenchmarkBusy(false);
    }
  };

  const handleSubmitRating = async (e: FormEvent) => {
    e.preventDefault();
    if (!ratingFindingId) return;
    setBusy(true);
    setError(null);
    try {
      await apiFetch('/api/evaluation/ratings', {
        method: 'POST',
        body: JSON.stringify({
          findingId: ratingFindingId,
          correctness,
          relevance,
          clarity,
          actionability,
          overallUsefulness,
          notes,
        }),
      });
      setNotes('');
      setMessage('Developer rating recorded.');
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Rating submission failed.');
    } finally {
      setBusy(false);
    }
  };

  const latestRun = runs[0] || null;

  return (
    <div className="space-y-6">
      <div className="border-b border-slate-800 pb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-white">Evaluation & Experiments</h1>
        <p className="mt-1 text-sm text-slate-400">
          Compare <code className="text-cyan-300">diff</code>, <code className="text-cyan-300">similarity</code>,{' '}
          <code className="text-cyan-300">graph</code>, and <code className="text-cyan-300">combined</code>{' '}
          retrieval live against your indexed repositories, and record 5-dimension developer usefulness ratings.
        </p>
      </div>

      {/* Run Ablation Controls */}
      <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 flex flex-col md:flex-row md:items-end gap-3">
        <div className="flex-1">
          <label className="block text-xs text-slate-400 mb-1">Repository</label>
          <select
            value={repoId}
            onChange={(e) => setRepoId(e.target.value)}
            className="w-full px-3 py-2 text-xs bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
          >
            <option value="">Select repository...</option>
            {repos.map((r) => (
              <option key={r.id} value={r.id}>
                {r.fullName}
              </option>
            ))}
          </select>
        </div>
        <div className="flex-1">
          <label className="block text-xs text-slate-400 mb-1">Pull request</label>
          <select
            value={prId}
            onChange={(e) => setPrId(e.target.value)}
            className="w-full px-3 py-2 text-xs bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
          >
            <option value="">Select pull request...</option>
            {prs.map((p) => (
              <option key={p.id} value={p.id}>
                #{p.prNumber} {p.title}
              </option>
            ))}
          </select>
        </div>
        <button
          type="button"
          disabled={busy || !repoId || !prId}
          onClick={handleRunAblation}
          className="px-4 py-2 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md whitespace-nowrap cursor-pointer disabled:opacity-50"
        >
          Run Retrieval Comparison
        </button>
        <button
          type="button"
          disabled={benchmarkBusy}
          onClick={handleRunV3Benchmark}
          className="px-4 py-2 text-xs font-medium text-cyan-200 bg-cyan-950/70 hover:bg-cyan-900/70 border border-cyan-800/70 rounded-md whitespace-nowrap cursor-pointer disabled:opacity-50"
        >
          {benchmarkBusy ? 'Running V2 vs V3...' : 'Run V2 vs V3 Benchmark'}
        </button>
      </div>

      {benchmark && (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-white">V2 vs V3 Accuracy Benchmark (Synthetic Labeled Suites)</h2>
            <span className="text-[11px] text-slate-400">{benchmark.note}</span>
          </div>
          {[
            {title: `Frozen V1 Test Set (${benchmark.frozen_v1_test.count} examples — read-only)`, systems: benchmark.frozen_v1_test.systems},
            {title: `V3 Adversarial Suite (${benchmark.v3_adversarial_benchmark.count} examples)`, systems: benchmark.v3_adversarial_benchmark.systems},
          ].map((suite) => (
            <div key={suite.title} className="space-y-2">
              <div className="text-xs font-medium text-slate-300">{suite.title}</div>
              <div className="overflow-x-auto border border-slate-800 rounded-md">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="bg-[#0B101B] text-slate-400 border-b border-slate-800 text-left">
                      <th className="px-3 py-2">System</th>
                      <th className="px-2 py-2 text-right">Precision</th>
                      <th className="px-2 py-2 text-right">Recall</th>
                      <th className="px-2 py-2 text-right">F1</th>
                      <th className="px-2 py-2 text-right">False Alarm</th>
                      <th className="px-2 py-2 text-right">TP / FN</th>
                      <th className="px-2 py-2 text-right">FP / TN</th>
                      <th className="px-2 py-2 text-right">Loc. Acc</th>
                      <th className="px-3 py-2 text-right">Schema</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70 font-mono tabular-nums">
                    {suite.systems.map((s) => (
                      <tr key={s.system} className={s.system.includes('V3') ? 'bg-cyan-950/20 text-cyan-100' : 'text-slate-300'}>
                        <td className="px-3 py-2 font-sans font-medium">{s.system}</td>
                        <td className="px-2 py-2 text-right">{(s.precision * 100).toFixed(1)}%</td>
                        <td className="px-2 py-2 text-right">{(s.recall * 100).toFixed(1)}%</td>
                        <td className="px-2 py-2 text-right font-semibold">{(s.f1 * 100).toFixed(1)}%</td>
                        <td className="px-2 py-2 text-right">{(s.false_alarm_rate * 100).toFixed(1)}%</td>
                        <td className="px-2 py-2 text-right">{s.tp}/{s.fn}</td>
                        <td className="px-2 py-2 text-right">{s.fp}/{s.tn}</td>
                        <td className="px-2 py-2 text-right">{(s.localization_accuracy * 100).toFixed(1)}%</td>
                        <td className="px-3 py-2 text-right">{(s.schema_compliance * 100).toFixed(0)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          ))}
        </div>
      )}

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

      {latestRun ? (
        <div className="space-y-5">
          <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-white">{latestRun.name}</h2>
              <span className="text-xs text-slate-400">{latestRun.note}</span>
            </div>
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={latestRun.strategies} margin={{top: 8, right: 8, left: -16, bottom: 0}}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1E293B" />
                  <XAxis dataKey="strategy" stroke="#94A3B8" fontSize={12} />
                  <YAxis stroke="#94A3B8" fontSize={12} allowDecimals={false} />
                  <Tooltip contentStyle={{backgroundColor: '#0B101B', borderColor: '#334155', fontSize: 12}} />
                  <Legend wrapperStyle={{fontSize: 12}} />
                  <Bar dataKey="retrievedChunks" fill="#06B6D4" name="Retrieved Chunks" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="keptFindings" fill="#3B82F6" name="Kept Findings" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="droppedFindings" fill="#F59E0B" name="Suppressed" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="bg-[#0F1623] border border-slate-800 rounded-lg overflow-hidden">
            <table className="w-full text-xs">
              <thead>
                <tr className="bg-[#0B101B] border-b border-slate-800 text-left text-slate-400">
                  <th className="px-5 py-2.5">Strategy</th>
                  <th className="px-3 py-2.5 text-right">Chunks</th>
                  <th className="px-3 py-2.5 text-right">Tokens</th>
                  <th className="px-3 py-2.5 text-right">Raw</th>
                  <th className="px-3 py-2.5 text-right">Kept</th>
                  <th className="px-3 py-2.5 text-right">Dropped</th>
                  <th className="px-5 py-2.5 text-right">Latency</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 font-mono tabular-nums">
                {latestRun.strategies.map((s) => (
                  <tr key={s.strategy}>
                    <td className="px-5 py-2.5 text-slate-100 font-semibold">{s.strategy}</td>
                    <td className="px-3 py-2.5 text-right text-cyan-300">{s.retrievedChunks}</td>
                    <td className="px-3 py-2.5 text-right text-slate-300">{s.totalTokens}</td>
                    <td className="px-3 py-2.5 text-right text-slate-400">{s.rawFindings}</td>
                    <td className="px-3 py-2.5 text-right text-emerald-400">{s.keptFindings}</td>
                    <td className="px-3 py-2.5 text-right text-amber-400">{s.droppedFindings}</td>
                    <td className="px-5 py-2.5 text-right text-slate-300">{s.latencyMs.toFixed(1)}ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      ) : (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-8 text-center text-sm text-slate-400">
          No recorded evaluation runs yet. Select a repository and pull request above to run a live
          retrieval strategy comparison.
        </div>
      )}

      {/* Developer Rating Form */}
      <form onSubmit={handleSubmitRating} className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-4">
        <h2 className="text-sm font-semibold text-white">Human usefulness rating (1–5)</h2>
        {findings.length === 0 ? (
          <div className="text-xs text-slate-500">Run a review to generate findings before recording developer ratings.</div>
        ) : (
          <>
            <select
              value={ratingFindingId}
              onChange={(e) => setRatingFindingId(e.target.value)}
              className="w-full px-3 py-2 text-xs bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
            >
              {findings.map((f) => (
                <option key={f.id} value={f.id}>
                  {f.filePath}:{f.line} — {f.title}
                </option>
              ))}
            </select>
            <div className="grid grid-cols-2 sm:grid-cols-5 gap-3 text-xs">
              {[
                {label: 'Correctness', value: correctness, setter: setCorrectness},
                {label: 'Relevance', value: relevance, setter: setRelevance},
                {label: 'Clarity', value: clarity, setter: setClarity},
                {label: 'Actionability', value: actionability, setter: setActionability},
                {label: 'Usefulness', value: overallUsefulness, setter: setOverallUsefulness},
              ].map((dim) => (
                <div key={dim.label}>
                  <label className="block text-slate-400 mb-1">
                    {dim.label}: <span className="text-white font-mono">{dim.value}</span>
                  </label>
                  <input
                    type="range"
                    min={1}
                    max={5}
                    value={dim.value}
                    onChange={(e) => dim.setter(Number(e.target.value))}
                    className="w-full accent-blue-500"
                  />
                </div>
              ))}
            </div>
            <input
              type="text"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Optional reviewer notes..."
              className="w-full px-3 py-2 text-xs bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
            />
            <button
              type="submit"
              disabled={busy}
              className="px-4 py-2 text-xs font-medium text-white bg-violet-600 hover:bg-violet-500 rounded-md cursor-pointer"
            >
              Save Rating
            </button>
          </>
        )}

        {ratings.length > 0 && (
          <div className="pt-3 border-t border-slate-800 space-y-2">
            <div className="text-xs font-medium text-slate-300">Recorded ratings ({ratings.length})</div>
            {ratings.slice(0, 5).map((r) => (
              <div key={r.id} className="text-xs text-slate-400 flex justify-between gap-2">
                <span className="truncate text-slate-200">{r.findingTitle}</span>
                <span className="font-mono tabular-nums shrink-0">overall {r.overallUsefulness}/5</span>
              </div>
            ))}
          </div>
        )}
      </form>
    </div>
  );
}
