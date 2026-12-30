import {useEffect, useMemo, useRef, useState, type FormEvent} from 'react';
import {
  AlertTriangle,
  ArrowUpRight,
  ChevronDown,
  ChevronRight,
  FolderGit2,
  Plus,
  RefreshCw,
  Search,
  Trash2,
} from 'lucide-react';
import {apiFetch} from '../../lib/api';
import type {
  GraphEdge,
  GraphNode,
  IndexedFileDetail,
  IndexingProgress,
  RepositorySummary,
  VectorSearchResponse,
} from '../../types';
import {CodeViewer} from '../CodeViewer';

function statusColorClass(status: RepositorySummary['indexingStatus']): string {
  if (status === 'indexed') return 'text-emerald-700';
  if (status === 'partial') return 'text-amber-700';
  if (status === 'error') return 'text-rose-600';
  return 'text-[#0066FF]';
}

function skipReasonLabel(reason: string): string {
  switch (reason) {
    case 'ignored_dir':
      return 'Ignored directories';
    case 'unsupported_language':
      return 'Unsupported extensions';
    case 'binary_file':
      return 'Binary files';
    case 'ignored_lockfile':
      return 'Dependency lockfiles';
    case 'ignored_minified':
      return 'Minified bundles';
    case 'sensitive_file':
      return 'Sensitive files';
    case 'too_large':
      return 'Oversized files';
    case 'fetch_failed':
      return 'Fetch errors';
    case 'limit_exceeded':
      return 'File cap reached';
    default:
      return reason;
  }
}

export function RepositoriesPage() {
  const [repos, setRepos] = useState<RepositorySummary[]>([]);
  const [selectedId, setSelectedId] = useState<string>('');
  const [graphNodes, setGraphNodes] = useState<GraphNode[]>([]);
  const [graphEdges, setGraphEdges] = useState<GraphEdge[]>([]);
  const [repoFiles, setRepoFiles] = useState<string[]>([]);
  const [fileDetails, setFileDetails] = useState<IndexedFileDetail[]>([]);
  const [activeFilePath, setActiveFilePath] = useState<string>('');
  const [activeFileContent, setActiveFileContent] = useState<string>('');
  const [activeFileLang, setActiveFileLang] = useState<string>('python');
  const [activeFileError, setActiveFileError] = useState<string | null>(null);
  const [highlightRange, setHighlightRange] = useState<{start: number; end: number; key: number} | null>(null);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [liveProgress, setLiveProgress] = useState<IndexingProgress | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [edgeFilter, setEdgeFilter] = useState<'calls' | 'imports' | 'all'>('calls');
  const [graphSearch, setGraphSearch] = useState('');
  const [showAllNodes, setShowAllNodes] = useState(false);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const [showSkippedDetails, setShowSkippedDetails] = useState(false);
  const [showErrorDetails, setShowErrorDetails] = useState(false);
  const sourceViewerRef = useRef<HTMLDivElement | null>(null);

  const [vectorQuery, setVectorQuery] = useState('');
  const [vectorSearching, setVectorSearching] = useState(false);
  const [vectorError, setVectorError] = useState<string | null>(null);
  const [vectorResults, setVectorResults] = useState<VectorSearchResponse | null>(null);

  const [githubInput, setGithubInput] = useState('');
  const [customName, setCustomName] = useState('demo/billing-python');
  const [showCustomForm, setShowCustomForm] = useState(false);
  const [customBillingCode, setCustomBillingCode] = useState(
`def charge_customer(customer_id: str, amount_cents: int, currency: str) -> dict:
    if amount_cents <= 0:
        raise ValueError("amount_cents must be positive")
    return {"customer": customer_id, "amount": amount_cents, "currency": currency}
`
  );
  const [customWebhookCode, setCustomWebhookCode] = useState(
`from billing import charge_customer

def handle_invoice_paid(event: dict) -> dict:
    email = event.get("email").lower()
    return charge_customer(event["customer"], event["amount"])
`
  );

  const refreshList = async (preferredId?: string) => {
    const res = await apiFetch<{repositories: RepositorySummary[]}>('/api/repositories');
    setRepos(res.repositories);
    const nextId = preferredId || selectedId || res.repositories[0]?.id || '';
    if (nextId && res.repositories.some((r) => r.id === nextId)) {
      setSelectedId(nextId);
    } else if (res.repositories[0]) {
      setSelectedId(res.repositories[0].id);
    } else {
      setSelectedId('');
      setGraphNodes([]);
      setGraphEdges([]);
      setRepoFiles([]);
      setFileDetails([]);
    }
  };

  useEffect(() => {
    refreshList()
      .catch((err) => setError(err instanceof Error ? err.message : 'Failed to load repositories.'))
      .finally(() => setLoading(false));
  }, []);

  const loadRepoArtifacts = async (repoId: string) => {
    const [g, f] = await Promise.all([
      apiFetch<{nodes: GraphNode[]; edges: GraphEdge[]}>(`/api/repositories/${repoId}/graph`),
      apiFetch<{files: string[]; fileDetails?: IndexedFileDetail[]}>(`/api/repositories/${repoId}/files`),
    ]);
    setGraphNodes(g.nodes);
    setGraphEdges(g.edges);
    setRepoFiles(f.files);
    setFileDetails(f.fileDetails || []);
    if (f.files.length > 0) {
      setActiveFilePath((prev) => (f.files.includes(prev) ? prev : f.files[0]));
    } else {
      setActiveFilePath('');
      setActiveFileContent('');
    }
  };

  useEffect(() => {
    if (!selectedId) return;
    setSelectedNodeId(null);
    setHighlightRange(null);
    setShowSkippedDetails(false);
    setShowErrorDetails(false);
    setVectorResults(null);
    setVectorError(null);
    setVectorQuery('');
    loadRepoArtifacts(selectedId).catch(() => {
      setGraphNodes([]);
      setGraphEdges([]);
      setRepoFiles([]);
      setFileDetails([]);
    });
  }, [selectedId]);

  useEffect(() => {
    if (!selectedId || !activeFilePath) return;
    apiFetch<{content: string; language?: string; parseError?: string | null}>(
      `/api/repositories/${selectedId}/files?path=${encodeURIComponent(activeFilePath)}`
    )
      .then((res) => {
        setActiveFileContent(res.content);
        setActiveFileLang(
          res.language ||
            (activeFilePath.endsWith('.py')
              ? 'python'
              : /\.(jsx?|mjs|cjs)$/i.test(activeFilePath)
              ? 'javascript'
              : /\.(tsx?|mts|cts)$/i.test(activeFilePath)
              ? 'typescript'
              : 'text')
        );
        setActiveFileError(res.parseError || null);
      })
      .catch(() => {
        setActiveFileContent('');
        setActiveFileError(null);
      });
  }, [selectedId, activeFilePath]);

  useEffect(() => {
    if (!busy || !selectedId) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      apiFetch<{progress: IndexingProgress}>(`/api/repositories/${selectedId}/progress`)
        .then((res) => {
          if (!cancelled && res.progress) {
            setLiveProgress(res.progress);
          }
        })
        .catch(() => {});
    }, 600);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [busy, selectedId]);

  const selectedRepo = useMemo(() => repos.find((r) => r.id === selectedId) || null, [repos, selectedId]);
  const nodeMap = useMemo(() => new Map(graphNodes.map((n) => [n.id, n])), [graphNodes]);

  const activeEdgesAll = useMemo(() => {
    if (edgeFilter === 'all') return graphEdges;
    return graphEdges.filter((e) => e.edge_type === edgeFilter);
  }, [graphEdges, edgeFilter]);

  const callEdgeCount = useMemo(
    () => graphEdges.filter((e) => e.edge_type === 'calls').length,
    [graphEdges]
  );
  const importEdgeCount = useMemo(
    () => graphEdges.filter((e) => e.edge_type === 'imports').length,
    [graphEdges]
  );

  const layout = useMemo(() => {
    const q = graphSearch.trim().toLowerCase();
    const baseNodes =
      edgeFilter === 'imports'
        ? graphNodes.filter((n) => n.type === 'file')
        : edgeFilter === 'calls'
        ? graphNodes.filter((n) => n.type !== 'file')
        : graphNodes;

    const matchingNodes = q
      ? baseNodes.filter(
          (n) =>
            n.label.toLowerCase().includes(q) ||
            n.file_path.toLowerCase().includes(q) ||
            n.type.toLowerCase().includes(q)
        )
      : baseNodes;

    const degree = new Map<string, number>();
    for (const e of activeEdgesAll) {
      degree.set(e.source, (degree.get(e.source) || 0) + 1);
      degree.set(e.target, (degree.get(e.target) || 0) + 1);
    }
    const sorted = [...matchingNodes].sort((a, b) => {
      const da = degree.get(a.id) || 0;
      const db = degree.get(b.id) || 0;
      if (db !== da) return db - da;
      return a.file_path.localeCompare(b.file_path) || (a.start_line || 0) - (b.start_line || 0);
    });

    const maxVisible = showAllNodes ? sorted.length : Math.min(sorted.length, 36);
    const visible = sorted.slice(0, maxVisible);
    const ids = new Set(visible.map((n) => n.id));
    const cols = 3;
    const positioned = visible.map((node, idx) => {
      const col = idx % cols;
      const row = Math.floor(idx / cols);
      return {
        ...node,
        x: 112 + col * 208,
        y: 52 + row * 72,
      };
    });
    const posMap = new Map(positioned.map((p) => [p.id, p]));
    const visibleEdges = activeEdgesAll
      .filter((e) => ids.has(e.source) && ids.has(e.target))
      .map((e) => ({...e, from: posMap.get(e.source)!, to: posMap.get(e.target)!}));
    const height = Math.max(220, Math.ceil(visible.length / cols) * 72 + 48);
    return {
      nodes: positioned,
      edges: visibleEdges,
      totalMatching: sorted.length,
      totalHidden: Math.max(0, sorted.length - visible.length),
      height,
    };
  }, [graphNodes, activeEdgesAll, edgeFilter, graphSearch, showAllNodes]);

  const selectedNode = selectedNodeId ? nodeMap.get(selectedNodeId) || null : null;
  const selectedRelations = useMemo(() => {
    if (!selectedNodeId) return {incoming: [] as GraphEdge[], outgoing: [] as GraphEdge[], neighborIds: new Set<string>()};
    const incoming = graphEdges.filter((e) => e.target === selectedNodeId);
    const outgoing = graphEdges.filter((e) => e.source === selectedNodeId);
    const neighborIds = new Set<string>([selectedNodeId]);
    for (const e of incoming) neighborIds.add(e.source);
    for (const e of outgoing) neighborIds.add(e.target);
    return {incoming, outgoing, neighborIds};
  }, [selectedNodeId, graphEdges]);

  const jumpToSource = (node: GraphNode) => {
    setActiveFilePath(node.file_path);
    const start = node.start_line || 1;
    const end = node.end_line || start;
    setHighlightRange({start, end, key: Date.now()});
    window.setTimeout(() => {
      sourceViewerRef.current?.scrollIntoView({behavior: 'smooth', block: 'nearest'});
    }, 80);
  };

  const jumpToChunkRange = (filePath: string, startLine: number, endLine: number, chunkId?: string) => {
    setActiveFilePath(filePath);
    setHighlightRange({start: Math.max(1, startLine), end: Math.max(startLine, endLine), key: Date.now()});
    if (chunkId && nodeMap.has(chunkId)) {
      setSelectedNodeId(chunkId);
    }
    window.setTimeout(() => {
      sourceViewerRef.current?.scrollIntoView({behavior: 'smooth', block: 'nearest'});
    }, 80);
  };

  const handleVectorSearch = async (e: FormEvent) => {
    e.preventDefault();
    if (!selectedRepo || !vectorQuery.trim()) return;
    setVectorSearching(true);
    setVectorError(null);
    try {
      const res = await apiFetch<VectorSearchResponse>(`/api/repositories/${selectedRepo.id}/search`, {
        method: 'POST',
        body: JSON.stringify({
          query: vectorQuery.trim(),
          topK: 6,
          includeGraphNeighbors: true,
        }),
      });
      setVectorResults(res);
    } catch (err) {
      setVectorResults(null);
      setVectorError(err instanceof Error ? err.message : 'Search failed.');
    } finally {
      setVectorSearching(false);
    }
  };

  const handleIndexWorkspace = async () => {
    setBusy(true);
    setError(null);
    setMessage(null);
    setLiveProgress(null);
    try {
      const res = await apiFetch<{
        repository: RepositorySummary;
        indexSummary: {durationMs: number; updatedFiles: number; failedFiles: number; status: string};
      }>('/api/repositories', {method: 'POST', body: JSON.stringify({sourceType: 'workspace'})});
      setMessage(
        `Indexed ${res.repository.fullName} (${res.repository.stats.parsedFilesCount ?? res.indexSummary.updatedFiles} files in ${res.indexSummary.durationMs}ms).`
      );
      await refreshList(res.repository.id);
      await loadRepoArtifacts(res.repository.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Workspace indexing failed.');
    } finally {
      setBusy(false);
    }
  };

  const handleConnectGitHub = async (e: FormEvent) => {
    e.preventDefault();
    if (!githubInput.trim()) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    setLiveProgress({
      repositoryId: 'pending',
      active: true,
      stage: 'discovering',
      message: `Fetching ${githubInput.trim()}...`,
      discovered: 0,
      fetched: 0,
      parsed: 0,
      skipped: 0,
      failed: 0,
      percent: 25,
      updatedAt: new Date().toISOString(),
    });
    try {
      const res = await apiFetch<{
        repository: RepositorySummary;
        indexSummary: {failedFiles: number; status: string; truncated: boolean};
      }>('/api/repositories', {
        method: 'POST',
        body: JSON.stringify({sourceType: 'github', repoInput: githubInput.trim()}),
      });
      setGithubInput('');
      setMessage(
        `Indexed ${res.repository.fullName} (${res.repository.stats.parsedFilesCount ?? res.repository.stats.totalFiles} files, ${res.repository.stats.graphEdges} edges).`
      );
      await refreshList(res.repository.id);
      await loadRepoArtifacts(res.repository.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'GitHub connection failed.');
    } finally {
      setBusy(false);
      setLiveProgress(null);
    }
  };

  const handleCreateCustom = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setMessage(null);
    try {
      const res = await apiFetch<{repository: RepositorySummary}>('/api/repositories', {
        method: 'POST',
        body: JSON.stringify({
          sourceType: 'custom',
          fullName: customName.trim(),
          description: 'Custom multi-file Python repository',
          files: {
            'billing.py': customBillingCode,
            'webhook.py': customWebhookCode,
          },
        }),
      });
      setShowCustomForm(false);
      setMessage(`Indexed ${res.repository.fullName}.`);
      await refreshList(res.repository.id);
      await loadRepoArtifacts(res.repository.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to create repository.');
    } finally {
      setBusy(false);
    }
  };

  const handleReindex = async (forceFull = false) => {
    if (!selectedRepo) return;
    setBusy(true);
    setError(null);
    setMessage(null);
    setLiveProgress({
      repositoryId: selectedRepo.id,
      active: true,
      stage: 'discovering',
      message: forceFull
        ? `Running full scan on ${selectedRepo.fullName}...`
        : `Checking changes for ${selectedRepo.fullName}...`,
      discovered: selectedRepo.stats.totalFilesDiscovered || 0,
      fetched: 0,
      parsed: 0,
      skipped: 0,
      failed: 0,
      percent: 15,
      updatedAt: new Date().toISOString(),
    });
    try {
      const res = await apiFetch<{
        repository: RepositorySummary;
        mode: string;
        updatedFiles: string[];
        skippedFiles: string[];
        removedFiles: string[];
        durationMs: number;
        note?: string;
      }>(`/api/repositories/${selectedRepo.id}/index`, {
        method: 'POST',
        body: JSON.stringify({forceFull}),
      });
      setMessage(
        `${res.mode === 'up_to_date' ? 'Up to date' : 'Re-indexed'} in ${res.durationMs}ms · ${res.updatedFiles.length} updated, ${res.removedFiles.length} removed.`
      );
      await refreshList(selectedRepo.id);
      await loadRepoArtifacts(selectedRepo.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Refresh failed.');
    } finally {
      setBusy(false);
      setLiveProgress(null);
    }
  };

  const handleDelete = async (id: string) => {
    setBusy(true);
    setError(null);
    try {
      await apiFetch(`/api/repositories/${id}`, {method: 'DELETE'});
      setMessage('Repository removed.');
      await refreshList();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to remove repository.');
    } finally {
      setBusy(false);
    }
  };

  const activeFileDetail = fileDetails.find((f) => f.filePath === activeFilePath) || null;
  const skippedEntries = Object.entries(selectedRepo?.skippedBreakdown || {}).sort((a, b) => b[1] - a[1]);
  const allErrors = [
    ...(selectedRepo?.fetchErrors || []).map((e) => ({kind: 'fetch', ...e})),
    ...(selectedRepo?.parseErrors || []).map((e) => ({kind: 'parse', ...e})),
  ];

  return (
    <div className="space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-end justify-between gap-4 border-b border-[#DCE8FA] pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#0B1220]">Repositories</h1>
          <p className="mt-1 text-sm text-slate-600">
            Connect GitHub repos, explore call graphs, and search indexed symbols.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <button
            type="button"
            disabled={busy}
            onClick={handleIndexWorkspace}
            className="neon-btn inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-lg whitespace-nowrap cursor-pointer disabled:opacity-60"
          >
            <FolderGit2 className="w-3.5 h-3.5" />
            Index Workspace
          </button>
          <button
            type="button"
            onClick={() => setShowCustomForm((prev) => !prev)}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium text-[#0B1220] bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] rounded-lg whitespace-nowrap cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" />
            Custom Files
          </button>
        </div>
      </div>

      {/* GitHub Repo Connect Form */}
      <form
        onSubmit={handleConnectGitHub}
        className="surface-card p-3.5 flex flex-col sm:flex-row gap-2.5"
      >
        <input
          type="text"
          value={githubInput}
          onChange={(e) => setGithubInput(e.target.value)}
          placeholder="owner/repo or https://github.com/owner/repo"
          className="flex-1 px-3.5 py-2 text-sm bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-[#0066FF]"
        />
        <button
          type="submit"
          disabled={busy || !githubInput.trim()}
          className="neon-btn px-4 py-2 text-xs font-medium rounded-lg whitespace-nowrap cursor-pointer disabled:opacity-50"
        >
          Connect GitHub
        </button>
      </form>

      {/* Live Indexing Progress */}
      {busy && liveProgress && (
        <div className="surface-card p-4 space-y-2 border-[#BFD8FF] bg-[#F4F9FF]">
          <div className="flex items-center justify-between text-xs">
            <span className="text-[#004ECC] font-medium">{liveProgress.message}</span>
            <span className="font-mono text-slate-600 tabular-nums">{liveProgress.percent}%</span>
          </div>
          <div className="h-1.5 w-full rounded-full bg-[#DCE8FA] overflow-hidden">
            <div
              className="h-full bg-gradient-to-r from-[#0066FF] to-[#00B4FF] transition-all duration-300"
              style={{width: `${Math.max(8, Math.min(100, liveProgress.percent))}%`}}
            />
          </div>
          <div className="text-[11px] text-slate-600 tabular-nums">
            {liveProgress.parsed} parsed · {liveProgress.skipped} skipped · {liveProgress.failed} failed
          </div>
        </div>
      )}

      {showCustomForm && (
        <form onSubmit={handleCreateCustom} className="surface-card p-5 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-semibold text-[#0B1220]">Add custom Python files</h2>
            <button
              type="button"
              onClick={() => setShowCustomForm(false)}
              className="text-xs text-slate-500 hover:text-[#0B1220] cursor-pointer"
            >
              Cancel
            </button>
          </div>
          <input
            type="text"
            value={customName}
            onChange={(e) => setCustomName(e.target.value)}
            required
            className="w-full sm:w-80 px-3 py-2 text-sm bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
          />
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            <div>
              <label className="block font-mono text-xs text-slate-600 mb-1">billing.py</label>
              <textarea
                rows={6}
                value={customBillingCode}
                onChange={(e) => setCustomBillingCode(e.target.value)}
                className="w-full p-3 font-mono text-xs bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
              />
            </div>
            <div>
              <label className="block font-mono text-xs text-slate-600 mb-1">webhook.py</label>
              <textarea
                rows={6}
                value={customWebhookCode}
                onChange={(e) => setCustomWebhookCode(e.target.value)}
                className="w-full p-3 font-mono text-xs bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
              />
            </div>
          </div>
          <button
            type="submit"
            disabled={busy}
            className="neon-btn px-4 py-2 text-xs font-medium rounded-lg cursor-pointer disabled:opacity-50"
          >
            Index Repository
          </button>
        </form>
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

      {/* Repository List + Details */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-5 items-start">
        <aside className="lg:col-span-4 surface-card overflow-hidden">
          <div className="px-4 py-3 border-b border-[#E6EFFC] text-xs font-semibold text-[#0B1220]">
            Repositories ({repos.length})
          </div>
          {loading ? (
            <div className="p-4 text-xs text-slate-500">Loading...</div>
          ) : repos.length === 0 ? (
            <div className="p-5 text-xs text-slate-500">
              No repositories indexed yet.
            </div>
          ) : (
            <div className="divide-y divide-[#EEF4FD]">
              {repos.map((repo) => {
                const active = repo.id === selectedId;
                return (
                  <button
                    key={repo.id}
                    type="button"
                    onClick={() => setSelectedId(repo.id)}
                    className={`w-full text-left px-4 py-3 transition-colors cursor-pointer ${
                      active ? 'bg-[#EBF3FF] text-[#0055E6]' : 'hover:bg-[#F5F9FF] text-[#0B1220]'
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="font-mono text-xs font-semibold truncate">{repo.fullName}</span>
                      <span className={`text-[11px] font-medium shrink-0 ${statusColorClass(repo.indexingStatus)}`}>
                        {repo.indexingStatus}
                      </span>
                    </div>
                    <div className="mt-1 text-[11px] text-slate-500 tabular-nums">
                      {repo.stats.parsedFilesCount ?? repo.stats.totalFiles} files ·{' '}
                      {repo.stats.totalFunctions} funcs · {repo.stats.graphEdges} edges
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </aside>

        <section className="lg:col-span-8 space-y-5 min-w-0">
          {selectedRepo ? (
            <>
              <div className="surface-card p-5 space-y-4">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h2 className="font-mono text-base font-semibold text-[#0B1220] truncate">{selectedRepo.fullName}</h2>
                    <div className="mt-1 text-xs text-slate-500">
                      {selectedRepo.defaultBranch}
                      {selectedRepo.lastCommitSha ? ` · ${selectedRepo.lastCommitSha.slice(0, 7)}` : ''}
                      {' · '}
                      <span className={statusColorClass(selectedRepo.indexingStatus)}>{selectedRepo.indexingStatus}</span>
                    </div>
                  </div>
                  <div className="flex flex-wrap items-center gap-2 shrink-0">
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleReindex(false)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-[#0B1220] bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] rounded-lg cursor-pointer disabled:opacity-50"
                    >
                      <RefreshCw className={`w-3.5 h-3.5 ${busy ? 'animate-spin' : ''}`} />
                      Re-index
                    </button>
                    {selectedRepo.sourceType === 'github' && (
                      <button
                        type="button"
                        disabled={busy}
                        onClick={() => handleReindex(true)}
                        className="px-2.5 py-1.5 text-xs font-medium text-slate-600 bg-white border border-[#DCE8FA] hover:border-[#0066FF]/50 hover:text-[#0066FF] rounded-lg cursor-pointer disabled:opacity-50"
                      >
                        Full Scan
                      </button>
                    )}
                    <button
                      type="button"
                      disabled={busy}
                      onClick={() => handleDelete(selectedRepo.id)}
                      className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium text-rose-600 bg-rose-50 border border-rose-200 hover:bg-rose-100 rounded-lg cursor-pointer"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                      Remove
                    </button>
                  </div>
                </div>

                {(selectedRepo.indexingStatus === 'partial' || selectedRepo.truncated || selectedRepo.lastError) && (
                  <div className="flex items-start gap-2.5 p-3 rounded-lg bg-amber-50 border border-amber-200 text-xs text-amber-800">
                    <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-amber-600" />
                    <div>
                      {selectedRepo.lastError
                        ? selectedRepo.lastError
                        : selectedRepo.truncated
                        ? 'Index is partial — repository exceeded the file cap.'
                        : `Partial index: ${allErrors.length} file(s) had errors.`}
                    </div>
                  </div>
                )}

                <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-3 border-t border-[#EEF4FD] text-xs">
                  <div>
                    <div className="text-slate-500">Parsed files</div>
                    <div className="mt-0.5 text-base font-semibold tabular-nums text-[#0B1220]">
                      {selectedRepo.stats.parsedFilesCount ?? selectedRepo.stats.totalFiles}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Symbols</div>
                    <div className="mt-0.5 text-base font-semibold tabular-nums text-[#0B1220]">
                      {selectedRepo.stats.totalFunctions + selectedRepo.stats.totalClasses}
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Graph edges</div>
                    <div className="mt-0.5 text-base font-semibold tabular-nums text-[#0066FF]">
                      {graphEdges.length}
                      <span className="text-[11px] font-normal text-slate-500 ml-1">
                        ({callEdgeCount} call · {importEdgeCount} imp)
                      </span>
                    </div>
                  </div>
                  <div>
                    <div className="text-slate-500">Languages</div>
                    <div className="mt-1 text-xs text-slate-700 truncate">
                      {Object.entries(selectedRepo.languages || {})
                        .sort((a, b) => b[1] - a[1])
                        .slice(0, 3)
                        .map(([lang]) => lang)
                        .join(', ') || '—'}
                    </div>
                  </div>
                </div>

                {(skippedEntries.length > 0 || allErrors.length > 0) && (
                  <div className="flex flex-wrap gap-4 pt-1 text-xs">
                    {skippedEntries.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setShowSkippedDetails((v) => !v)}
                        className="inline-flex items-center gap-1 text-slate-500 hover:text-[#0B1220] cursor-pointer"
                      >
                        {showSkippedDetails ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                        Skipped ({selectedRepo.stats.skippedFilesCount ?? 0})
                      </button>
                    )}
                    {allErrors.length > 0 && (
                      <button
                        type="button"
                        onClick={() => setShowErrorDetails((v) => !v)}
                        className="inline-flex items-center gap-1 text-rose-600 hover:text-rose-700 cursor-pointer"
                      >
                        {showErrorDetails ? <ChevronDown className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
                        Errors ({allErrors.length})
                      </button>
                    )}
                  </div>
                )}

                {showSkippedDetails && skippedEntries.length > 0 && (
                  <div className="bg-[#F8FBFF] border border-[#DCE8FA] rounded-lg p-3 space-y-2 text-[11px]">
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-1.5">
                      {skippedEntries.map(([reason, count]) => (
                        <div key={reason} className="flex items-center justify-between gap-2 text-slate-700">
                          <span className="truncate">{skipReasonLabel(reason)}</span>
                          <span className="font-mono text-slate-500 tabular-nums shrink-0">{count}</span>
                        </div>
                      ))}
                    </div>
                    {(selectedRepo.skippedFiles?.length || 0) > 0 && (
                      <div className="pt-2 border-t border-[#DCE8FA] max-h-36 overflow-y-auto font-mono text-slate-500 space-y-0.5">
                        {selectedRepo.skippedFiles!.slice(0, 80).map((sf, idx) => (
                          <div key={`${sf.filePath}-${idx}`} className="flex items-center justify-between gap-3">
                            <span className="truncate">{sf.filePath}</span>
                            <span className="text-slate-400 shrink-0">{sf.reason}</span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {showErrorDetails && allErrors.length > 0 && (
                  <div className="bg-rose-50 border border-rose-200 rounded-lg p-3 max-h-40 overflow-y-auto text-[11px] font-mono space-y-1">
                    {allErrors.map((errItem, idx) => (
                      <div key={idx} className="text-rose-700">
                        <span className="font-semibold">[{errItem.kind}]</span> {errItem.filePath}: {errItem.error}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Semantic Vector Search */}
              <div className="surface-card p-5 space-y-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <h3 className="text-sm font-semibold text-[#0B1220]">Symbol Search</h3>
                  {selectedRepo.vectorIndex && (
                    <span className="text-[11px] text-slate-500 tabular-nums">
                      {selectedRepo.vectorIndex.vectorCount} indexed
                    </span>
                  )}
                </div>
                <form onSubmit={handleVectorSearch} className="flex flex-col sm:flex-row gap-2">
                  <div className="relative flex-1">
                    <Search className="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
                    <input
                      type="text"
                      value={vectorQuery}
                      onChange={(e) => setVectorQuery(e.target.value)}
                      placeholder="Search functions, classes, or behavior..."
                      className="w-full pl-9 pr-3 py-1.5 text-xs bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-[#0066FF]"
                    />
                  </div>
                  <button
                    type="submit"
                    disabled={vectorSearching || !vectorQuery.trim()}
                    className="neon-btn px-3.5 py-1.5 text-xs font-medium rounded-lg whitespace-nowrap cursor-pointer disabled:opacity-50"
                  >
                    {vectorSearching ? 'Searching...' : 'Search'}
                  </button>
                </form>
                {vectorError && (
                  <div className="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-[11px] text-rose-700">
                    {vectorError}
                  </div>
                )}
                {vectorResults && (
                  <div className="space-y-2.5 pt-1">
                    {vectorResults.results.length === 0 ? (
                      <div className="text-xs text-slate-500">No matching symbols found.</div>
                    ) : (
                      <div className="space-y-1.5">
                        {vectorResults.results.map((hit) => (
                          <button
                            key={hit.chunk_id}
                            type="button"
                            onClick={() =>
                              jumpToChunkRange(hit.file_path, hit.start_line, hit.end_line, hit.chunk_id)
                            }
                            className="w-full text-left bg-[#F8FBFF] hover:bg-[#EBF3FF] border border-[#DCE8FA] hover:border-[#0066FF]/40 rounded-lg px-3 py-2 flex items-center justify-between gap-3 cursor-pointer transition-colors"
                          >
                            <div className="min-w-0">
                              <div className="font-mono text-xs font-medium text-[#0B1220] truncate">
                                {hit.function_name}{' '}
                                <span className="text-slate-500 font-normal text-[11px]">{hit.symbol_type}</span>
                              </div>
                              <div className="font-mono text-[11px] text-slate-500 truncate">
                                {hit.file_path}:{hit.start_line}–{hit.end_line}
                              </div>
                            </div>
                            <span className="font-mono text-[11px] font-semibold text-[#0066FF] tabular-nums shrink-0">
                              {hit.score.toFixed(2)}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                    {vectorResults.graph_neighbors.length > 0 && (
                      <div className="pt-2 border-t border-[#EEF4FD] flex flex-wrap gap-1.5">
                        {vectorResults.graph_neighbors.map((nb) => (
                          <button
                            key={nb.chunk_id}
                            type="button"
                            onClick={() =>
                              jumpToChunkRange(nb.file_path, nb.start_line, nb.end_line, nb.chunk_id)
                            }
                            className="px-2.5 py-1 rounded-md bg-[#F5F9FF] hover:bg-[#EBF3FF] border border-[#DCE8FA] font-mono text-[10px] text-slate-700 hover:text-[#0055E6] cursor-pointer"
                          >
                            {nb.function_name}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </div>

              {/* Interactive Call & Dependency Graph */}
              <div className="surface-card p-5 space-y-3">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-[#0B1220]">Call Graph</h3>
                    <span className="text-[11px] text-slate-500 tabular-nums">
                      {layout.nodes.length} of {layout.totalMatching} nodes · {layout.edges.length} edges
                    </span>
                  </div>
                  <div className="flex flex-wrap items-center gap-2">
                    <div className="relative">
                      <Search className="w-3 h-3 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2 pointer-events-none" />
                      <input
                        type="text"
                        value={graphSearch}
                        onChange={(e) => setGraphSearch(e.target.value)}
                        placeholder="Filter..."
                        className="pl-7 pr-2.5 py-1 text-[11px] bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] placeholder:text-slate-400 w-36 focus:outline-none focus:bg-white focus:border-[#0066FF]"
                      />
                    </div>
                    <div className="inline-flex rounded-lg border border-[#DCE8FA] overflow-hidden text-[11px]">
                      {(['calls', 'imports', 'all'] as const).map((mode) => (
                        <button
                          key={mode}
                          type="button"
                          onClick={() => {
                            setEdgeFilter(mode);
                            setSelectedNodeId(null);
                          }}
                          className={`px-2.5 py-1 capitalize cursor-pointer ${
                            edgeFilter === mode
                              ? 'bg-[#0066FF] text-white font-medium'
                              : 'bg-white text-slate-600 hover:bg-[#F5F9FF] hover:text-[#0B1220]'
                          }`}
                        >
                          {mode}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                {layout.nodes.length === 0 ? (
                  <div className="py-8 text-center text-xs text-slate-500 border border-dashed border-[#DCE8FA] rounded-lg">
                    {graphSearch ? 'No nodes match your filter.' : 'No symbols extracted yet.'}
                  </div>
                ) : (
                  <>
                    <div className="overflow-auto max-h-[420px] bg-[#F8FBFF] border border-[#DCE8FA] rounded-lg p-2">
                      <svg
                        viewBox={`0 0 650 ${layout.height}`}
                        className="w-full min-w-[540px]"
                        role="img"
                        aria-label="Repository call and dependency graph"
                      >
                        <defs>
                          <marker id="cg-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                            <path d="M 0 0 L 10 5 L 0 10 z" fill="#0080FF" />
                          </marker>
                          <marker id="cg-arrow-imp" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
                            <path d="M 0 0 L 10 5 L 0 10 z" fill="#6366F1" />
                          </marker>
                        </defs>
                        {layout.edges.map((e, i) => {
                          const isRelated =
                            !selectedNodeId || e.source === selectedNodeId || e.target === selectedNodeId;
                          const isImp = e.edge_type === 'imports';
                          return (
                            <line
                              key={i}
                              x1={e.from.x}
                              y1={e.from.y}
                              x2={e.to.x}
                              y2={e.to.y}
                              stroke={isImp ? '#6366F1' : '#0080FF'}
                              strokeDasharray={isImp ? '4 3' : undefined}
                              strokeOpacity={isRelated ? 0.78 : 0.14}
                              strokeWidth={isRelated && selectedNodeId ? 2 : 1.3}
                              markerEnd={isImp ? 'url(#cg-arrow-imp)' : 'url(#cg-arrow)'}
                            />
                          );
                        })}
                        {layout.nodes.map((node) => {
                          const isSelected = node.id === selectedNodeId;
                          const isDimmed = selectedNodeId !== null && !selectedRelations.neighborIds.has(node.id);
                          const strokeColor = isSelected
                            ? '#0066FF'
                            : node.type === 'class'
                            ? '#6366F1'
                            : node.type === 'file'
                            ? '#059669'
                            : '#93C5FD';
                          return (
                            <g
                              key={node.id}
                              transform={`translate(${node.x - 88}, ${node.y - 22})`}
                              onClick={() => setSelectedNodeId((prev) => (prev === node.id ? null : node.id))}
                              className="cursor-pointer"
                              opacity={isDimmed ? 0.35 : 1}
                            >
                              <rect
                                width="176"
                                height="44"
                                rx="7"
                                fill={isSelected ? '#EBF3FF' : '#FFFFFF'}
                                stroke={strokeColor}
                                strokeWidth={isSelected ? '2.2' : '1.2'}
                              />
                              <text x="10" y="19" fill="#0B1220" fontSize="10.5" fontFamily="JetBrains Mono, monospace" fontWeight="600">
                                {node.label.length > 22 ? `${node.label.slice(0, 21)}…` : node.label}
                              </text>
                              <text x="10" y="34" fill="#64748B" fontSize="9.5" fontFamily="DM Sans, sans-serif">
                                {node.type} · {node.file_path.split('/').pop()}
                                {node.start_line ? `:${node.start_line}` : ''}
                              </text>
                            </g>
                          );
                        })}
                      </svg>
                    </div>

                    {layout.totalHidden > 0 && (
                      <div className="flex justify-center">
                        <button
                          type="button"
                          onClick={() => setShowAllNodes(true)}
                          className="text-xs font-medium text-[#0066FF] hover:underline cursor-pointer"
                        >
                          Show all {layout.totalMatching} nodes
                        </button>
                      </div>
                    )}
                    {showAllNodes && layout.totalMatching > 36 && (
                      <div className="flex justify-center">
                        <button
                          type="button"
                          onClick={() => setShowAllNodes(false)}
                          className="text-xs text-slate-500 hover:text-[#0B1220] cursor-pointer"
                        >
                          Show top 36
                        </button>
                      </div>
                    )}
                  </>
                )}

                {selectedNode && (
                  <div className="bg-[#F8FBFF] border border-[#BFD8FF] rounded-lg p-4 space-y-3 text-xs">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="font-mono text-sm font-semibold text-[#0B1220] break-all">{selectedNode.label}</div>
                        <div className="text-[11px] font-mono text-slate-500 mt-0.5 break-all">
                          {selectedNode.file_path}
                          {selectedNode.start_line
                            ? `:${selectedNode.start_line}–${selectedNode.end_line ?? selectedNode.start_line}`
                            : ''}
                          {' · '}
                          {selectedNode.type}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() => jumpToSource(selectedNode)}
                        className="neon-btn inline-flex items-center gap-1 px-3 py-1.5 text-xs font-medium rounded-lg shrink-0 cursor-pointer"
                      >
                        View source
                        <ArrowUpRight className="w-3.5 h-3.5" />
                      </button>
                    </div>
                    {selectedNode.signature && (
                      <div className="font-mono text-[11px] bg-white border border-[#DCE8FA] rounded-md px-2.5 py-1.5 text-[#004ECC] overflow-x-auto">
                        {selectedNode.signature}
                      </div>
                    )}
                    {selectedNode.docstring && (
                      <div className="text-[11px] text-slate-600">{selectedNode.docstring}</div>
                    )}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 pt-2 border-t border-[#DCE8FA] text-[11px]">
                      <div>
                        <div className="text-slate-500 mb-1">Incoming ({selectedRelations.incoming.length})</div>
                        {selectedRelations.incoming.length === 0 ? (
                          <div className="text-slate-400">None</div>
                        ) : (
                          <ul className="space-y-1 max-h-28 overflow-y-auto">
                            {selectedRelations.incoming.map((e, i) => {
                              const srcNode = nodeMap.get(e.source);
                              return (
                                <li key={i} className="font-mono text-slate-700 truncate">
                                  <button
                                    type="button"
                                    onClick={() => srcNode && setSelectedNodeId(srcNode.id)}
                                    className="hover:text-[#0066FF] cursor-pointer text-left"
                                  >
                                    ← {srcNode?.label || e.source}
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </div>
                      <div>
                        <div className="text-slate-500 mb-1">Outgoing ({selectedRelations.outgoing.length})</div>
                        {selectedRelations.outgoing.length === 0 ? (
                          <div className="text-slate-400">None</div>
                        ) : (
                          <ul className="space-y-1 max-h-28 overflow-y-auto">
                            {selectedRelations.outgoing.map((e, i) => {
                              const dstNode = nodeMap.get(e.target);
                              return (
                                <li key={i} className="font-mono text-slate-700 truncate">
                                  <button
                                    type="button"
                                    onClick={() => dstNode && setSelectedNodeId(dstNode.id)}
                                    className="hover:text-[#0066FF] cursor-pointer text-left"
                                  >
                                    → {dstNode?.label || e.target}
                                  </button>
                                </li>
                              );
                            })}
                          </ul>
                        )}
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* File Snapshot Viewer */}
              <div ref={sourceViewerRef} className="surface-card p-5 space-y-3">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
                  <div>
                    <h3 className="text-sm font-semibold text-[#0B1220]">Source Viewer</h3>
                    {activeFileDetail && (
                      <div className="text-[11px] text-slate-500 mt-0.5 tabular-nums">
                        {activeFileDetail.language} · {activeFileDetail.lineCount} lines · {activeFileDetail.chunkCount} symbols
                      </div>
                    )}
                  </div>
                  <select
                    value={activeFilePath}
                    onChange={(e) => {
                      setActiveFilePath(e.target.value);
                      setHighlightRange(null);
                    }}
                    className="px-3 py-1.5 text-xs font-mono bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] max-w-xs focus:outline-none focus:bg-white focus:border-[#0066FF]"
                  >
                    {repoFiles.map((fp) => {
                      const d = fileDetails.find((x) => x.filePath === fp);
                      return (
                        <option key={fp} value={fp}>
                          {fp}
                          {d ? ` (${d.chunkCount})` : ''}
                        </option>
                      );
                    })}
                  </select>
                </div>
                {activeFileError && (
                  <div className="p-2.5 rounded-lg bg-rose-50 border border-rose-200 text-[11px] font-mono text-rose-700">
                    Parse error: {activeFileError}
                  </div>
                )}
                {activeFileContent ? (
                  <CodeViewer
                    content={activeFileContent}
                    language={activeFileLang}
                    maxHeightClass="max-h-80"
                    highlightStartLine={highlightRange?.start}
                    highlightEndLine={highlightRange?.end}
                    scrollKey={highlightRange?.key}
                  />
                ) : (
                  <div className="text-xs text-slate-500">Select a file to view source.</div>
                )}
              </div>
            </>
          ) : (
            <div className="surface-card p-10 text-center text-sm text-slate-500">
              Select or connect a repository to inspect its graph and files.
            </div>
          )}
        </section>
      </div>
    </div>
  );
}
