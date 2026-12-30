import {useEffect, useState} from 'react';
import {apiFetch} from '../../lib/api';
import type {ReviewSessionItem} from '../../types';

export function CodeReviewsPage() {
  const [reviews, setReviews] = useState<ReviewSessionItem[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    apiFetch<{reviews: ReviewSessionItem[]}>('/api/reviews')
      .then((res) => {
        setReviews(res.reviews);
        if (res.reviews[0]) setSelectedId(res.reviews[0].id);
      })
      .finally(() => setLoading(false));
  }, []);

  const selected = reviews.find((r) => r.id === selectedId) || null;

  return (
    <div className="space-y-6">
      <div className="border-b border-slate-800 pb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-white">Code Review Sessions</h1>
        <p className="mt-1 text-sm text-slate-400">
          Inspect retrieved repository context, token budget allocation, detection engine label, and
          false-positive suppression reasons for every review session.
        </p>
      </div>

      {loading ? (
        <div className="text-xs text-slate-500">Loading review history...</div>
      ) : reviews.length === 0 ? (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-8 text-center text-sm text-slate-400">
          No review sessions yet. Run a review from the Pull Requests page to inspect retrieval and
          noise-filtering audit logs.
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          <aside className="lg:col-span-4 bg-[#0F1623] border border-slate-800 rounded-lg divide-y divide-slate-800/70">
            {reviews.map((rev) => (
              <button
                key={rev.id}
                type="button"
                onClick={() => setSelectedId(rev.id)}
                className={`w-full text-left px-4 py-3 cursor-pointer transition-colors ${
                  rev.id === selectedId ? 'bg-blue-950/40 text-white' : 'hover:bg-slate-800/30 text-slate-300'
                }`}
              >
                <div className="text-xs font-medium truncate">{rev.prTitle}</div>
                <div className="mt-1 text-[11px] text-slate-500 font-mono tabular-nums">
                  {rev.strategy} · {rev.keptFindingsCount} kept / {rev.droppedFindingsCount} dropped · {rev.latencyMs.toFixed(1)}ms
                </div>
              </button>
            ))}
          </aside>

          <section className="lg:col-span-8 space-y-5 min-w-0">
            {selected && (
              <>
                <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-sm font-semibold text-white">{selected.prTitle}</h2>
                    <span className="text-xs font-mono text-cyan-300">{selected.engineLabel}</span>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-2 border-t border-slate-800 text-xs tabular-nums">
                    <div>
                      <div className="text-slate-500">Strategy / Engine</div>
                      <div className="font-mono text-white mt-0.5">
                        {selected.strategy} · {(selected.engineVersion || 'v2').toUpperCase()}
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-500">Tokens used</div>
                      <div className="font-mono text-white mt-0.5">
                        {selected.totalTokens} / {selected.maxTokens}
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-500">Raw → Kept</div>
                      <div className="font-mono text-emerald-300 mt-0.5">
                        {selected.rawFindingsCount} → {selected.keptFindingsCount}
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-500">Suppressed</div>
                      <div className="font-mono text-amber-300 mt-0.5">{selected.droppedFindingsCount}</div>
                    </div>
                  </div>
                </div>

                <div className="bg-[#0F1623] border border-slate-800 rounded-lg overflow-hidden">
                  <div className="px-5 py-3 border-b border-slate-800 text-xs font-semibold text-white">
                    Retrieved repository context ({selected.retrievedChunks.length} chunks)
                  </div>
                  {selected.retrievedChunks.length === 0 ? (
                    <div className="p-5 text-xs text-slate-500">
                      No additional context chunks retrieved (diff-only strategy or no matching graph/similarity neighbors).
                    </div>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs">
                        <thead>
                          <tr className="bg-[#0B101B] text-slate-400 border-b border-slate-800 text-left">
                            <th className="px-4 py-2">Symbol</th>
                            <th className="px-4 py-2">File & lines</th>
                            <th className="px-4 py-2">Retrieval reason</th>
                            <th className="px-4 py-2 text-right">Score</th>
                            <th className="px-4 py-2 text-right">Tokens</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-800/70">
                          {selected.retrievedChunks.map((ch) => (
                            <tr key={ch.chunk_id}>
                              <td className="px-4 py-2.5 font-mono text-slate-200">{ch.symbol_name}</td>
                              <td className="px-4 py-2.5 font-mono text-slate-400">
                                {ch.file_path}:{ch.start_line}-{ch.end_line}
                              </td>
                              <td className="px-4 py-2.5 text-cyan-300">{ch.reason}</td>
                              <td className="px-4 py-2.5 text-right font-mono tabular-nums">{ch.score.toFixed(2)}</td>
                              <td className="px-4 py-2.5 text-right font-mono tabular-nums">{ch.tokens}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                {selected.droppedFindings.length > 0 && (
                  <div className="bg-[#0F1623] border border-slate-800 rounded-lg overflow-hidden">
                    <div className="px-5 py-3 border-b border-slate-800 text-xs font-semibold text-white">
                      Suppressed low-value or duplicate findings
                    </div>
                    <div className="divide-y divide-slate-800/70">
                      {selected.droppedFindings.map((df, i) => (
                        <div key={i} className="px-5 py-3 text-xs flex flex-wrap items-center justify-between gap-2">
                          <span className="text-slate-300">{String(df.issue || 'Finding')}</span>
                          <span className="font-mono text-amber-300">{String(df.drop_reason || 'filtered')}</span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      )}
    </div>
  );
}
