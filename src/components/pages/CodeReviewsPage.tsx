import {useEffect, useState} from 'react';
import {apiFetch} from '../../lib/api';
import type {ReviewSessionItem} from '../../types';

interface CodeReviewsPageProps {
  refreshKey?: number;
}

export function CodeReviewsPage({refreshKey = 0}: CodeReviewsPageProps) {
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
  }, [refreshKey]);

  const selected = reviews.find((r) => r.id === selectedId) || null;

  return (
    <div className="space-y-6">
      <div className="border-b border-[#DCE8FA] pb-5">
        <h1 className="text-2xl font-bold tracking-tight text-[#0B1220]">Code Reviews</h1>
        <p className="mt-0.5 text-sm text-slate-500">
          Review history, retrieved context chunks, and filtered noise.
        </p>
      </div>

      {loading ? (
        <div className="text-xs text-slate-400">Loading reviews...</div>
      ) : reviews.length === 0 ? (
        <div className="surface-card p-10 text-center text-sm text-slate-500">
          No review sessions yet. Run a PR review to see results here.
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
          <aside className="lg:col-span-4 surface-card overflow-hidden divide-y divide-[#EEF4FD]">
            {reviews.map((rev) => (
              <button
                key={rev.id}
                type="button"
                onClick={() => setSelectedId(rev.id)}
                className={`w-full text-left px-4 py-3 cursor-pointer ${
                  rev.id === selectedId ? 'bg-[#EBF3FF] text-[#0055E6]' : 'hover:bg-[#F8FBFF] text-slate-700'
                }`}
              >
                <div className="text-xs font-semibold truncate">{rev.prTitle}</div>
                <div className="mt-1 text-[11px] text-slate-500 font-mono tabular-nums">
                  {rev.strategy} · {rev.keptFindingsCount} kept / {rev.droppedFindingsCount} dropped · {rev.latencyMs.toFixed(0)}ms
                </div>
              </button>
            ))}
          </aside>

          <section className="lg:col-span-8 space-y-5 min-w-0">
            {selected && (
              <>
                <div className="surface-card p-5 space-y-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h2 className="text-sm font-bold text-[#0B1220]">{selected.prTitle}</h2>
                    <span className="text-xs font-mono text-[#0066FF]">{selected.strategy}</span>
                  </div>
                  <div className="grid grid-cols-2 sm:grid-cols-4 gap-4 pt-3 border-t border-[#E6EFFC] text-xs tabular-nums">
                    <div>
                      <div className="text-slate-500">Tokens</div>
                      <div className="font-mono font-semibold text-[#0B1220] mt-0.5">
                        {selected.totalTokens} / {selected.maxTokens}
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-500">Found</div>
                      <div className="font-mono font-semibold text-emerald-600 mt-0.5">
                        {selected.keptFindingsCount}
                      </div>
                    </div>
                    <div>
                      <div className="text-slate-500">Filtered</div>
                      <div className="font-mono font-semibold text-amber-600 mt-0.5">{selected.droppedFindingsCount}</div>
                    </div>
                    <div>
                      <div className="text-slate-500">Duration</div>
                      <div className="font-mono font-semibold text-[#0B1220] mt-0.5">{selected.latencyMs.toFixed(0)} ms</div>
                    </div>
                  </div>
                </div>

                <div className="surface-card overflow-hidden">
                  <div className="px-5 py-3 border-b border-[#E6EFFC] text-xs font-semibold text-[#0B1220]">
                    Retrieved context ({selected.retrievedChunks.length})
                  </div>
                  {selected.retrievedChunks.length === 0 ? (
                    <div className="p-5 text-xs text-slate-400">No extra context chunks retrieved.</div>
                  ) : (
                    <div className="overflow-x-auto">
                      <table className="w-full text-xs">
                        <thead>
                          <tr className="bg-[#F5F9FF] text-slate-500 border-b border-[#E6EFFC] text-left">
                            <th className="px-4 py-2 font-medium">Symbol</th>
                            <th className="px-4 py-2 font-medium">File</th>
                            <th className="px-4 py-2 font-medium">Reason</th>
                            <th className="px-4 py-2 font-medium text-right">Score</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-[#EEF4FD]">
                          {selected.retrievedChunks.map((ch) => (
                            <tr key={ch.chunk_id} className="hover:bg-[#F8FBFF]">
                              <td className="px-4 py-2.5 font-mono text-[#0B1220]">{ch.symbol_name}</td>
                              <td className="px-4 py-2.5 font-mono text-slate-500">
                                {ch.file_path}:{ch.start_line}-{ch.end_line}
                              </td>
                              <td className="px-4 py-2.5 text-[#0066FF]">{ch.reason}</td>
                              <td className="px-4 py-2.5 text-right font-mono tabular-nums text-slate-600">{ch.score.toFixed(2)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>

                {selected.droppedFindings.length > 0 && (
                  <div className="surface-card overflow-hidden">
                    <div className="px-5 py-3 border-b border-[#E6EFFC] text-xs font-semibold text-[#0B1220]">
                      Filtered noise ({selected.droppedFindings.length})
                    </div>
                    <div className="divide-y divide-[#EEF4FD]">
                      {selected.droppedFindings.map((df, i) => (
                        <div key={i} className="px-5 py-3 text-xs flex flex-wrap items-center justify-between gap-2">
                          <span className="text-slate-700">{String(df.issue || 'Finding')}</span>
                          <span className="font-mono text-amber-700">{String(df.drop_reason || 'filtered')}</span>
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
