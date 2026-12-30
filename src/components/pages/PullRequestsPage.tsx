import {useEffect, useState, type FormEvent} from 'react';
import {Play, RefreshCw, ShieldCheck, Webhook} from 'lucide-react';
import {apiFetch} from '../../lib/api';
import type {
  GitHubIntegrationStatus,
  NavSection,
  PullRequestItem,
  RepositorySummary,
  RetrievalStrategy,
  WebhookDeliveryItem,
} from '../../types';
import {CodeViewer} from '../CodeViewer';

interface PullRequestsPageProps {
  onReviewCompleted: (section: NavSection) => void;
}

const SAMPLE_DEFECTIVE_DIFF = `diff --git a/webhook.py b/webhook.py
--- a/webhook.py
+++ b/webhook.py
@@ -1,5 +1,7 @@
 from billing import charge_customer
 
 def handle_invoice_paid(event: dict) -> dict:
     email = event.get("email").lower()
+    cursor.execute(f"SELECT * FROM invoices WHERE email = '{email}'")
     return charge_customer(event["customer"], event["amount"])`;

export function PullRequestsPage({onReviewCompleted}: PullRequestsPageProps) {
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
      setMessage(`Synced ${res.added} new open PR(s) from GitHub (${res.total} fetched).`);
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
      setMessage('Pull request saved. Click "Run Review" to analyze it against repository context.');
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
      const res = await apiFetch<{
        review: {keptFindingsCount: number; droppedFindingsCount: number; totalTokens: number; strategy: string};
      }>(`/api/pull-requests/${prId}/review`, {
        method: 'POST',
        body: JSON.stringify({strategy}),
      });
      setMessage(
        `Review finished (${res.review.strategy}): ${res.review.keptFindingsCount} finding(s) kept, ${res.review.droppedFindingsCount} suppressed, ${res.review.totalTokens} tokens used.`
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'PR review failed.');
    } finally {
      setBusy(false);
    }
  };

  const selectedRepo = repos.find((r) => r.id === selectedRepoId);

  return (
    <div className="space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-4 border-b border-slate-800 pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-white">Pull Requests</h1>
          <p className="mt-1 text-sm text-slate-400">
            Sync open pull requests from connected GitHub repositories or submit a unified diff to
            run repository-aware context retrieval and defect review.
          </p>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          <span className="text-xs text-slate-400">Review strategy:</span>
          <select
            value={strategy}
            onChange={(e) => setStrategy(e.target.value as RetrievalStrategy)}
            className="px-3 py-1.5 text-xs bg-[#0F1623] border border-slate-700 rounded-md text-slate-100"
          >
            <option value="graph">graph (callers/callees)</option>
            <option value="similarity">similarity (TF-IDF)</option>
            <option value="combined">combined (graph + TF-IDF)</option>
            <option value="diff">diff only</option>
          </select>
        </div>
      </div>

      {/* GitHub Webhook & Safety Status */}
      {ghStatus && (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-4">
          <div className="flex items-start gap-3">
            <Webhook className="w-4 h-4 text-cyan-400 mt-0.5 shrink-0" />
            <div className="space-y-1">
              <div className="text-xs font-semibold text-white">
                GitHub Webhook Endpoint:{' '}
                <span className="font-mono text-cyan-300">{ghStatus.webhookEndpoint}</span>
              </div>
              <div className="text-xs text-slate-400">
                Events: <span className="font-mono text-slate-300">pull_request</span> (
                {ghStatus.handledActions.join(', ')}) · {ghStatus.signatureAlgorithm} · Token:{' '}
                <span className={ghStatus.githubTokenConfigured ? 'text-emerald-400' : 'text-amber-300'}>
                  {ghStatus.githubTokenConfigured ? 'configured' : 'unset (dry-run)'}
                </span>{' '}
                · Webhook secret:{' '}
                <span className={ghStatus.githubWebhookSecretConfigured ? 'text-emerald-400' : 'text-amber-300'}>
                  {ghStatus.githubWebhookSecretConfigured ? 'configured' : 'unset'}
                </span>
              </div>
            </div>
          </div>
          <div className="flex items-center gap-2 text-xs text-emerald-300 bg-emerald-950/30 border border-emerald-800/50 rounded-md px-3 py-2 shrink-0">
            <ShieldCheck className="w-4 h-4 shrink-0" />
            <span>Manual approval required before any patch is applied</span>
          </div>
        </div>
      )}

      {/* Create / Sync PR Panel */}
      <form onSubmit={handleCreatePr} className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-sm font-semibold text-white">Submit or sync pull request</h2>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => {
                setTitle('Sample PR: Invoice SQL lookup (demo diff)');
                setDiffText(SAMPLE_DEFECTIVE_DIFF);
              }}
              className="text-xs text-cyan-400 hover:underline cursor-pointer"
            >
              Insert sample defective diff
            </button>
            {selectedRepo?.sourceType === 'github' && (
              <button
                type="button"
                disabled={busy}
                onClick={handleSyncGitHub}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-slate-200 bg-[#151D2E] border border-slate-700 hover:bg-slate-800 rounded-md cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                Sync from GitHub
              </button>
            )}
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
          <select
            value={selectedRepoId}
            onChange={(e) => setSelectedRepoId(e.target.value)}
            required
            className="px-3 py-2 text-sm bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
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
            className="px-3 py-2 text-sm bg-[#090D16] border border-slate-700 rounded-md text-slate-100 placeholder:text-slate-500"
          />
          <input
            type="text"
            value={sourceBranch}
            onChange={(e) => setSourceBranch(e.target.value)}
            placeholder="Source branch"
            className="px-3 py-2 text-sm bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
          />
        </div>

        <textarea
          rows={6}
          value={diffText}
          onChange={(e) => setDiffText(e.target.value)}
          placeholder="Paste unified git diff (--- a/..., +++ b/..., @@ ... @@)"
          required
          className="w-full p-3 font-mono text-xs bg-[#090D16] border border-slate-700 rounded-md text-slate-100 placeholder:text-slate-500"
        />

        <div className="flex items-center justify-between gap-3">
          <span className="text-xs text-slate-500">
            Uses your indexed repository call graph and Python AST engine to detect defects.
          </span>
          <button
            type="submit"
            disabled={busy || !selectedRepoId}
            className="px-4 py-2 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md cursor-pointer disabled:opacity-50"
          >
            Save Pull Request
          </button>
        </div>
      </form>

      {message && (
        <div className="p-3 rounded-lg bg-emerald-950/40 border border-emerald-800/60 text-xs text-emerald-300 flex items-center justify-between gap-3">
          <span>{message}</span>
          <button
            type="button"
            onClick={() => onReviewCompleted('findings')}
            className="underline font-medium whitespace-nowrap cursor-pointer"
          >
            View findings
          </button>
        </div>
      )}
      {error && (
        <div className="p-3 rounded-lg bg-rose-950/40 border border-rose-800/60 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* PR Table */}
      <div className="space-y-4">
        {prs.length === 0 ? (
          <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-8 text-center text-sm text-slate-400">
            No pull requests stored yet. Sync from a connected GitHub repo or submit a diff above.
          </div>
        ) : (
          prs.map((pr) => (
            <div key={pr.id} className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-3">
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
                <div>
                  <div className="text-sm font-semibold text-white">
                    #{pr.prNumber} {pr.title}
                  </div>
                  <div className="mt-0.5 text-xs text-slate-400 font-mono tabular-nums">
                    {pr.repoFullName} · {pr.sourceBranch} → {pr.targetBranch} · +{pr.additions} / -{pr.deletions} ·{' '}
                    {pr.reviewStatus}
                    {pr.eventSource ? ` · ${pr.eventSource === 'signed_webhook_replay' ? 'replayed' : pr.eventSource}` : ''}
                    {pr.lastAction ? ` (${pr.lastAction})` : ''}
                  </div>
                  {(pr.lastPublicationStatus ||
                    pr.skippedDuplicateComments ||
                    pr.ignoredFilesCount ||
                    pr.lastReviewDurationMs !== undefined) && (
                    <div className="mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-slate-400">
                      {pr.lastPublicationStatus && (
                        <span>
                          Comments:{' '}
                          <span className="font-mono text-slate-200">{pr.lastPublicationStatus}</span>
                        </span>
                      )}
                      {typeof pr.skippedDuplicateComments === 'number' && pr.skippedDuplicateComments > 0 && (
                        <span>Duplicates skipped: {pr.skippedDuplicateComments}</span>
                      )}
                      {typeof pr.ignoredFilesCount === 'number' && pr.ignoredFilesCount > 0 && (
                        <span>Ignored files: {pr.ignoredFilesCount}</span>
                      )}
                      {typeof pr.lastReviewDurationMs === 'number' && (
                        <span>Duration: {pr.lastReviewDurationMs} ms</span>
                      )}
                      {pr.patchApprovalRequired !== false && (
                        <span className="text-emerald-400">Patch approval: manual</span>
                      )}
                    </div>
                  )}
                </div>
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => handleRunReview(pr.id)}
                  className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md whitespace-nowrap shrink-0 cursor-pointer disabled:opacity-50"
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

      {/* Recent Webhook Deliveries */}
      {deliveries.length > 0 && (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-3">
          <h2 className="text-sm font-semibold text-white">Recent GitHub webhook deliveries</h2>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="text-slate-400 border-b border-slate-800">
                <tr>
                  <th className="py-2 pr-3 font-medium">PR</th>
                  <th className="py-2 pr-3 font-medium">Action</th>
                  <th className="py-2 pr-3 font-medium">Source</th>
                  <th className="py-2 pr-3 font-medium">Status</th>
                  <th className="py-2 pr-3 font-medium">Files / Ignored</th>
                  <th className="py-2 pr-3 font-medium">Findings / Dup Skipped</th>
                  <th className="py-2 pr-3 font-medium">Publication</th>
                  <th className="py-2 font-medium text-right">Time</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70 font-mono text-[11px] text-slate-300">
                {deliveries.map((d) => (
                  <tr key={d.id}>
                    <td className="py-2 pr-3">
                      {d.repositoryFullName}
                      {d.prNumber ? `#${d.prNumber}` : ''}
                    </td>
                    <td className="py-2 pr-3">{d.action || d.event}</td>
                    <td className="py-2 pr-3">
                      {d.eventSource === 'signed_webhook_replay' ? 'replayed' : 'live'}
                    </td>
                    <td className="py-2 pr-3">{d.status}</td>
                    <td className="py-2 pr-3 tabular-nums">
                      {d.filesReviewed} / {d.ignoredFilesCount}
                    </td>
                    <td className="py-2 pr-3 tabular-nums">
                      {d.findingsCount} / {d.duplicateCommentsSkipped}
                    </td>
                    <td className="py-2 pr-3">{d.publicationStatus || '—'}</td>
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
