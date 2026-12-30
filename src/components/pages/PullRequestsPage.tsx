import {useEffect, useState, type FormEvent} from 'react';
import {Play, RefreshCw, Wrench} from 'lucide-react';
import {apiFetch} from '../../lib/api';
import type {
  FindingItem,
  GitHubIntegrationStatus,
  NavSection,
  PullRequestItem,
  RepositorySummary,
  RetrievalStrategy,
  Severity,
  WebhookDeliveryItem,
} from '../../types';
import {CodeViewer} from '../CodeViewer';

interface PullRequestsPageProps {
  onReviewCompleted: (section: NavSection) => void;
  onDataChanged?: () => void;
}

const SEV_COLOR: Record<Severity, string> = {
  critical: 'text-rose-600',
  high: 'text-amber-600',
  medium: 'text-[#0066FF]',
  low: 'text-slate-500',
};

const SAMPLE_DEFECTIVE_DIFF = `diff --git a/webhook.py b/webhook.py
--- a/webhook.py
+++ b/webhook.py
@@ -1,5 +1,7 @@
 from billing import charge_customer
 
 def handle_invoice_paid(event: dict) -> dict:
     email = event.get("email").lower()
+    cursor.execute(f"SELECT * FROM invoices WHERE email = '{email}'")
     return charge_customer(event["customer"], event["amount"])`;

export function PullRequestsPage({onReviewCompleted, onDataChanged}: PullRequestsPageProps) {
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [prs, setPrs] = useState<PullRequestItem[]>([]);
  const [ghStatus, setGhStatus] = useState<GitHubIntegrationStatus | null>(null);
  const [deliveries, setDeliveries] = useState<WebhookDeliveryItem[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState('');
  const [title, setTitle] = useState('');
  const [sourceBranch, setSourceBranch] = useState('feature/billing-update');
  const [diffText, setDiffText] = useState('');
  const [strategy, setStrategy] = useState<RetrievalStrategy>('graph');
  const [busy, setBusy] = useState(false);
  const [patchingId, setPatchingId] = useState<string | null>(null);
  const [lastReviewResult, setLastReviewResult] = useState<{
    prTitle: string;
    strategy: string;
    keptCount: number;
    droppedCount: number;
    totalTokens: number;
    findings: FindingItem[];
  } | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = async () => {
    const [rRes, pRes, sRes, dRes] = await Promise.all([
      apiFetch<{repositories: RepositorySummary[]}>('/api/repositories'),
      apiFetch<{pullRequests: PullRequestItem[]}>('/api/pull-requests'),
      apiFetch<GitHubIntegrationStatus>('/api/github/integration/status').catch(() => null),
      apiFetch<{deliveries: WebhookDeliveryItem[]}>('/api/github/webhook/deliveries?limit=12').catch(() => ({
        deliveries: [],
      })),
    ]);
    setRepos(rRes.repositories);
    setPrs(pRes.pullRequests);
    setGhStatus(sRes);
    setDeliveries(dRes.deliveries);
    if (!selectedRepoId && rRes.repositories[0]) {
      setSelectedRepoId(rRes.repositories[0].id);
    }
  };

  useEffect(() => {
    loadData().catch((err) => setError(err instanceof Error ? err.message : 'Failed to load PRs.'));
  }, []);

  const handleSyncGitHub = async () => {
    if (!selectedRepoId) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await apiFetch<{added: number; total: number}>('/api/pull-requests/sync', {
        method: 'POST',
        body: JSON.stringify({repositoryId: selectedRepoId}),
      });
      setMessage(`Synced ${res.added} new PR(s) (${res.total} fetched).`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'GitHub PR sync failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleCreatePr = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedRepoId || !title.trim() || !diffText.trim()) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      await apiFetch('/api/pull-requests', {
        method: 'POST',
        body: JSON.stringify({
          repositoryId: selectedRepoId,
          title: title.trim(),
          sourceBranch,
          diffText,
        }),
      });
      setTitle('');
      setDiffText('');
      setMessage('Pull request saved.');
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create pull request.');
    } finally {
      setBusy(false);
    }
  };

  const handleRunReview = async (prId: string) => {
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const targetPr = prs.find((p) => p.id === prId);
      const res = await apiFetch<{
        review: {keptFindingsCount: number; droppedFindingsCount: number; totalTokens: number; strategy: string};
        findings: FindingItem[];
      }>(`/api/pull-requests/${prId}/review`, {
        method: 'POST',
        body: JSON.stringify({strategy}),
      });
      setLastReviewResult({
        prTitle: targetPr ? `#${targetPr.prNumber} ${targetPr.title}` : 'Pull request review',
        strategy: res.review.strategy,
        keptCount: res.review.keptFindingsCount,
        droppedCount: res.review.droppedFindingsCount,
        totalTokens: res.review.totalTokens,
        findings: res.findings || [],
      });
      setMessage(
        `Review finished (${res.review.strategy}): ${res.review.keptFindingsCount} found · ${res.review.droppedFindingsCount} filtered · ${res.review.totalTokens} tokens.`
      );
      await loadData();
      onDataChanged?.();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'PR review failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleGeneratePatch = async (findingId: string) => {
    setPatchingId(findingId);
    setError(null);
    try {
      await apiFetch(`/api/findings/${findingId}/patch`, {method: 'POST'});
      onDataChanged?.();
      onReviewCompleted('patches');
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Patch generation failed.');
    } finally {
      setPatchingId(null);
    }
  };

  const selectedRepo = repos.find((r) => r.id === selectedRepoId);

  return (
    <div className="space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-4 border-b border-[#DCE8FA] pb-5">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-[#0B1220]">Pull Requests</h1>
          <p className="mt-0.5 text-sm text-slate-500">
            Sync GitHub PRs or paste a unified diff to run automated review.
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <label htmlFor="pr-strategy" className="text-xs font-medium text-slate-500">
            Strategy
          </label>
          <select
            id="pr-strategy"
            value={strategy}
            onChange={(e) => setStrategy(e.target.value as RetrievalStrategy)}
            className="px-3 py-1.5 text-xs font-medium bg-white border border-[#DCE8FA] rounded-lg text-[#0B1220] focus:outline-none focus:border-[#0066FF]"
          >
            <option value="graph">Graph</option>
            <option value="similarity">Similarity</option>
            <option value="combined">Combined</option>
            <option value="diff">Diff only</option>
          </select>
        </div>
      </div>

      {/* Create / Sync PR Form */}
      <form onSubmit={handleCreatePr} className="surface-card p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-[#0B1220]">Submit diff</h2>
          <div className="flex items-center gap-3">
            <button
              type="button"
              onClick={() => {
                setTitle('Invoice lookup update');
                setDiffText(SAMPLE_DEFECTIVE_DIFF);
              }}
              className="text-xs font-semibold text-[#0066FF] hover:underline cursor-pointer"
            >
              Load sample diff
            </button>
            {selectedRepo?.sourceType === 'github' && (
              <button
                type="button"
                disabled={busy}
                onClick={handleSyncGitHub}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold text-[#0B1220] bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] rounded-lg cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                Sync GitHub
              </button>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <select
            value={selectedRepoId}
            onChange={(e) => setSelectedRepoId(e.target.value)}
            required
            className="px-3 py-2 text-sm bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
          >
            <option value="">Select repository...</option>
            {repos.map((r) => (
              <option key={r.id} value={r.id}>
                {r.fullName}
              </option>
            ))}
          </select>
          <input
            type="text"
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="Pull request title"
            required
            className="px-3 py-2 text-sm bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-[#0066FF]"
          />
          <input
            type="text"
            value={sourceBranch}
            onChange={(e) => setSourceBranch(e.target.value)}
            placeholder="Branch"
            className="px-3 py-2 text-sm bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
          />
        </div>

        <textarea
          rows={6}
          value={diffText}
          onChange={(e) => setDiffText(e.target.value)}
          placeholder="Paste unified git diff..."
          required
          className="w-full p-3 font-mono text-xs bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0F172A] placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-[#0066FF]"
        />

        <div className="flex flex-wrap items-center justify-between gap-3">
          <span className="text-xs text-slate-400 font-mono">
            {ghStatus ? `Webhook: ${ghStatus.webhookEndpoint}` : ''}
          </span>
          <button
            type="submit"
            disabled={busy || !selectedRepoId}
            className="neon-btn px-4 py-2 text-xs font-semibold rounded-lg cursor-pointer disabled:opacity-50"
          >
            Save Pull Request
          </button>
        </div>
      </form>

      {message && (
        <div className="p-3.5 rounded-xl bg-[#EBF3FF] border border-[#BFD8FF] text-xs text-[#004ECC] flex flex-wrap items-center justify-between gap-3">
          <span className="font-medium">{message}</span>
          <div className="flex items-center gap-4 shrink-0 font-semibold">
            <button type="button" onClick={() => onReviewCompleted('findings')} className="hover:underline cursor-pointer">
              Findings
            </button>
            <button type="button" onClick={() => onReviewCompleted('reviews')} className="hover:underline cursor-pointer">
              Reviews
            </button>
            <button type="button" onClick={() => onReviewCompleted('overview')} className="hover:underline cursor-pointer">
              Overview
            </button>
          </div>
        </div>
      )}

      {lastReviewResult && lastReviewResult.findings.length > 0 && (
        <div className="surface-card p-5 space-y-3 border-[#B3D2FF]">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <h2 className="text-sm font-semibold text-[#0B1220]">
              New findings — {lastReviewResult.prTitle}
            </h2>
            <span className="text-xs font-mono text-[#0066FF]">
              {lastReviewResult.findings.length} detected · {lastReviewResult.strategy}
            </span>
          </div>
          <div className="divide-y divide-[#EEF4FD]">
            {lastReviewResult.findings.map((f) => (
              <div key={f.id} className="py-3.5 first:pt-1 last:pb-1 space-y-2">
                <div className="flex flex-col sm:flex-row sm:items-start justify-between gap-3">
                  <div className="min-w-0 space-y-1">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span className={`font-semibold capitalize ${SEV_COLOR[f.severity]}`}>
                        {f.severity}
                      </span>
                      <span className="font-semibold text-[#0B1220]">{f.title}</span>
                      <span className="font-mono text-[11px] text-slate-500">
                        {f.filePath}:{f.line}
                      </span>
                    </div>
                    <p className="text-xs text-slate-600">{f.reason}</p>
                  </div>
                  <button
                    type="button"
                    disabled={busy || patchingId === f.id}
                    onClick={() => handleGeneratePatch(f.id)}
                    className="neon-btn inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-semibold rounded-lg whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
                  >
                    <Wrench className="w-3.5 h-3.5" />
                    {patchingId === f.id ? 'Generating...' : 'Generate Patch'}
                  </button>
                </div>
                {f.evidence && (
                  <pre className="p-2.5 rounded-lg bg-[#F5F9FF] border border-[#DCE8FA] text-[#004ECC] font-mono text-[11.5px] overflow-x-auto">
                    {f.evidence}
                  </pre>
                )}
              </div>
            ))}
          </div>
        </div>
      )}

      {error && (
        <div className="p-3 rounded-xl bg-rose-50 border border-rose-200 text-xs text-rose-700">
          {error}
        </div>
      )}

      {/* PR List */}
      <div className="space-y-4">
        {prs.length === 0 ? (
          <div className="surface-card p-10 text-center text-sm text-slate-500">
            No pull requests yet. Submit a diff above or sync from GitHub.
          </div>
        ) : (
          prs.map((pr) => (
            <div key={pr.id} className="surface-card p-5 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div className="min-w-0">
                  <div className="text-sm font-semibold text-[#0B1220]">
                    #{pr.prNumber} {pr.title}
                  </div>
                  <div className="mt-0.5 text-xs text-slate-500 font-mono tabular-nums">
                    {pr.repoFullName} · {pr.sourceBranch} → {pr.targetBranch} · +{pr.additions} / -{pr.deletions} · {pr.reviewStatus}
                  </div>
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => handleRunReview(pr.id)}
                  className="neon-btn inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-semibold rounded-lg whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
                >
                  <Play className="w-3.5 h-3.5" />
                  Run CodeSarthi Review
                </button>
              </div>
              <CodeViewer content={pr.diffText} language="diff" maxHeightClass="max-h-48" />
            </div>
          ))
        )}
      </div>

      {deliveries.length > 0 && (
        <div className="surface-card p-5 space-y-3">
          <h2 className="text-sm font-semibold text-[#0B1220]">Webhook deliveries</h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="text-slate-500 border-b border-[#E6EFFC]">
                <tr>
                  <th className="py-2 pr-3 font-medium">PR</th>
                  <th className="py-2 pr-3 font-medium">Action</th>
                  <th className="py-2 pr-3 font-medium">Status</th>
                  <th className="py-2 pr-3 font-medium">Findings</th>
                  <th className="py-2 font-medium text-right">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#EEF4FD] font-mono text-[11px] text-slate-700">
                {deliveries.map((d) => (
                  <tr key={d.id} className="hover:bg-[#F8FBFF]">
                    <td className="py-2 pr-3">
                      {d.repositoryFullName}
                      {d.prNumber ? `#${d.prNumber}` : ''}
                    </td>
                    <td className="py-2 pr-3">{d.action || d.event}</td>
                    <td className="py-2 pr-3">{d.status}</td>
                    <td className="py-2 pr-3 tabular-nums">{d.findingsCount}</td>
                    <td className="py-2 text-right tabular-nums">{d.durationMs} ms</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
