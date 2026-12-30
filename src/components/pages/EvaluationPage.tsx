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
      setError('Select a repository and pull request first.');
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
      setMessage('Retrieval comparison complete.');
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
      setMessage('V2 vs V3 benchmark complete.');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Benchmark failed.');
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
      setMessage('Rating saved.');
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Rating failed.');
    } finally {
      setBusy(false);
    }
  };

  const latestRun = runs[0] || null;

  return (
    <div className="space-y-6">
      <div className="border-b border-[#DCE8FA] pb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-[#0B1220]">Evaluation</h1>
        <p className="mt-1 text-sm text-slate-600">
          Compare retrieval strategies, benchmark V2 vs V3, and rate findings.
        </p>
      </div>

      {/* Run Ablation Controls */}
      <div className="surface-card p-5 flex flex-col md:flex-row md:items-end gap-3">
        <div className="flex-1">
          <label className="block text-xs font-medium text-slate-600 mb-1">Repository</label>
          <select
            value={repoId}
            onChange={(e) => setRepoId(e.target.value)}
            className="w-full px-3 py-2 text-xs bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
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
          <label className="block text-xs font-medium text-slate-600 mb-1">Pull request</label>
          <select
            value={prId}
            onChange={(e) => setPrId(e.target.value)}
            className="w-full px-3 py-2 text-xs bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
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
          className="neon-btn px-4 py-2 text-xs font-medium rounded-lg whitespace-nowrap cursor-pointer disabled:opacity-50"
        >
          Run Comparison
        </button>
        <button
          type="button"
          disabled={benchmarkBusy}
          onClick={handleRunV3Benchmark}
          className="px-4 py-2 text-xs font-medium text-[#0055E6] bg-[#EBF3FF] hover:bg-[#DCEBFF] border border-[#BFD8FF] rounded-lg whitespace-nowrap cursor-pointer disabled:opacity-50"
        >
          {benchmarkBusy ? 'Running...' : 'V2 vs V3 Benchmark'}
        </button>
      </div>

      {benchmark && (
        <div className="surface-card p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-[#0B1220]">V2 vs V3 Benchmark</h2>
            <span className="text-[11px] text-slate-500">{benchmark.note}</span>
          </div>
          {[
            {title: `Frozen V1 Test (${benchmark.frozen_v1_test.count})`, systems: benchmark.frozen_v1_test.systems},
            {title: `V3 Adversarial Suite (${benchmark.v3_adversarial_benchmark.count})`, systems: benchmark.v3_adversarial_benchmark.systems},
          ].map((suite) => (
            <div key={suite.title} className="space-y-2">
              <div className="text-xs font-semibold text-slate-700">{suite.title}</div>
              <div className="overflow-x-auto border border-[#DCE8FA] rounded-lg">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="bg-[#F5F9FF] text-slate-600 border-b border-[#DCE8FA] text-left">
                      <th className="px-3 py-2 font-medium">System</th>
                      <th className="px-2 py-2 text-right font-medium">Precision</th>
                      <th className="px-2 py-2 text-right font-medium">Recall</th>
                      <th className="px-2 py-2 text-right font-medium">F1</th>
                      <th className="px-2 py-2 text-right font-medium">False Alarm</th>
                      <th className="px-2 py-2 text-right font-medium">TP / FN</th>
                      <th className="px-2 py-2 text-right font-medium">FP / TN</th>
                      <th className="px-2 py-2 text-right font-medium">Loc. Acc</th>
                      <th className="px-3 py-2 text-right font-medium">Schema</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#EEF4FD] font-mono tabular-nums">
                    {suite.systems.map((s) => (
                      <tr key={s.system} className={s.system.includes('V3') ? 'bg-[#EBF3FF] text-[#004ECC]' : 'text-slate-700'}>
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
        <div className="p-3 rounded-lg bg-[#EBF3FF] border border-[#BFD8FF] text-xs text-[#004ECC]">
          {message}
        </div>
      )}
      {error && (
        <div className="p-3 rounded-lg bg-rose-50 border border-rose-200 text-xs text-rose-700">
          {error}
        </div>
      )}

      {latestRun ? (
        <div className="space-y-5">
          <div className="surface-card p-5 space-y-3">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h2 className="text-sm font-semibold text-[#0B1220]">{latestRun.name}</h2>
              <span className="text-xs text-slate-500">{latestRun.note}</span>
            </div>
            <div className="h-64">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={latestRun.strategies} margin={{top: 8, right: 8, left: -16, bottom: 0}}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#E6EFFC" />
                  <XAxis dataKey="strategy" stroke="#64748B" fontSize={12} />
                  <YAxis stroke="#64748B" fontSize={12} allowDecimals={false} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: '#FFFFFF',
                      borderColor: '#DCE8FA',
                      borderRadius: 10,
                      color: '#0B1220',
                      fontSize: 12,
                      boxShadow: '0 8px 24px rgba(0, 74, 194, 0.08)',
                    }}
                  />
                  <Legend wrapperStyle={{fontSize: 12}} />
                  <Bar dataKey="retrievedChunks" fill="#00B4FF" name="Retrieved Chunks" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="keptFindings" fill="#0066FF" name="Kept Findings" radius={[4, 4, 0, 0]} />
                  <Bar dataKey="droppedFindings" fill="#F59E0B" name="Suppressed" radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="surface-card overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-xs">
                <thead>
                  <tr className="bg-[#F5F9FF] border-b border-[#DCE8FA] text-left text-slate-600">
                    <th className="px-5 py-2.5 font-medium">Strategy</th>
                    <th className="px-3 py-2.5 text-right font-medium">Chunks</th>
                    <th className="px-3 py-2.5 text-right font-medium">Tokens</th>
                    <th className="px-3 py-2.5 text-right font-medium">Raw</th>
                    <th className="px-3 py-2.5 text-right font-medium">Kept</th>
                    <th className="px-3 py-2.5 text-right font-medium">Dropped</th>
                    <th className="px-5 py-2.5 text-right font-medium">Latency</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#EEF4FD] font-mono tabular-nums">
                  {latestRun.strategies.map((s) => (
                    <tr key={s.strategy} className="hover:bg-[#F8FBFF]">
                      <td className="px-5 py-2.5 text-[#0B1220] font-semibold">{s.strategy}</td>
                      <td className="px-3 py-2.5 text-right text-[#0066FF]">{s.retrievedChunks}</td>
                      <td className="px-3 py-2.5 text-right text-slate-700">{s.totalTokens}</td>
                      <td className="px-3 py-2.5 text-right text-slate-500">{s.rawFindings}</td>
                      <td className="px-3 py-2.5 text-right text-emerald-700">{s.keptFindings}</td>
                      <td className="px-3 py-2.5 text-right text-amber-700">{s.droppedFindings}</td>
                      <td className="px-5 py-2.5 text-right text-slate-600">{s.latencyMs.toFixed(1)}ms</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : (
        <div className="surface-card p-8 text-center text-sm text-slate-500">
          Run a comparison above to see retrieval metrics.
        </div>
      )}

      {/* Developer Rating Form */}
      <form onSubmit={handleSubmitRating} className="surface-card p-5 space-y-4">
        <h2 className="text-sm font-semibold text-[#0B1220]">Rate Finding (1–5)</h2>
        {findings.length === 0 ? (
          <div className="text-xs text-slate-500">Review a pull request to rate findings.</div>
        ) : (
          <>
            <select
              value={ratingFindingId}
              onChange={(e) => setRatingFindingId(e.target.value)}
              className="w-full px-3 py-2 text-xs bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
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
                  <label className="block text-slate-600 mb-1">
                    {dim.label}: <span className="text-[#0B1220] font-semibold font-mono">{dim.value}</span>
                  </label>
                  <input
                    type="range"
                    min={1}
                    max={5}
                    value={dim.value}
                    onChange={(e) => dim.setter(Number(e.target.value))}
                    className="w-full accent-[#0066FF]"
                  />
                </div>
              ))}
            </div>
            <input
              type="text"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
              placeholder="Optional notes..."
              className="w-full px-3 py-2 text-xs bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-[#0066FF]"
            />
            <button
              type="submit"
              disabled={busy}
              className="neon-btn px-4 py-2 text-xs font-medium rounded-lg cursor-pointer disabled:opacity-50"
            >
              Save Rating
            </button>
          </>
        )}

        {ratings.length > 0 && (
          <div className="pt-3 border-t border-[#EEF4FD] space-y-2">
            <div className="text-xs font-semibold text-[#0B1220]">Recent ratings ({ratings.length})</div>
            {ratings.slice(0, 5).map((r) => (
              <div key={r.id} className="text-xs text-slate-600 flex justify-between gap-2">
                <span className="truncate text-[#0B1220]">{r.findingTitle}</span>
                <span className="font-mono text-[#0066FF] font-semibold tabular-nums shrink-0">
                  {r.overallUsefulness}/5
                </span>
              </div>
            ))}
          </div>
        )}
      </form>
    </div>
  );
}
