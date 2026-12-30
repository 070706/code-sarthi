import {useEffect, useState, type FormEvent} from 'react';
import {apiFetch} from '../../lib/api';
import type {DatasetItem, ModelVersionItem, TrainingJobItem} from '../../types';

export function AiModelPage() {
  const [models, setModels] = useState<ModelVersionItem[]>([]);
  const [jobs, setJobs] = useState<TrainingJobItem[]>([]);
  const [datasets, setDatasets] = useState<DatasetItem[]>([]);
  const [modelProvider, setModelProvider] = useState<string>('ast_only');
  const [adapterConfigured, setAdapterConfigured] = useState(false);
  const [hfBaseModel, setHfBaseModel] = useState('Qwen/Qwen2.5-Coder-7B-Instruct');
  const [vllmConfigured, setVllmConfigured] = useState(false);

  const [datasetId, setDatasetId] = useState('');
  const [gpuMode, setGpuMode] = useState<'24gb' | '16gb'>('16gb');
  const [epochs, setEpochs] = useState(3);
  const [learningRate, setLearningRate] = useState(0.0002);
  const [loraRank, setLoraRank] = useState(32);
  const [loraAlpha, setLoraAlpha] = useState(64);
  const [batchSize, setBatchSize] = useState(2);

  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadData = async () => {
    const [mRes, dRes] = await Promise.all([
      apiFetch<{
        models: ModelVersionItem[];
        trainingJobs: TrainingJobItem[];
        modelProvider: string;
        adapterConfigured: boolean;
        hfBaseModel: string;
        hfTokenConfigured: boolean;
        vllmConfigured: boolean;
      }>('/api/models'),
      apiFetch<{datasets: DatasetItem[]}>('/api/datasets'),
    ]);
    setModels(mRes.models);
    setJobs(mRes.trainingJobs);
    setModelProvider(mRes.modelProvider || 'ast_only');
    setAdapterConfigured(Boolean(mRes.adapterConfigured));
    setHfBaseModel(mRes.hfBaseModel || 'Qwen/Qwen2.5-Coder-7B-Instruct');
    setVllmConfigured(Boolean(mRes.vllmConfigured));
    setDatasets(dRes.datasets);
  };

  useEffect(() => {
    loadData().catch(() => undefined);
  }, []);

  const handleActivate = async (id: string) => {
    setError(null);
    setMessage(null);
    try {
      await apiFetch(`/api/models/${id}/activate`, {method: 'POST'});
      setMessage('Active model updated.');
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Activation failed.');
    }
  };

  const handleQueueJob = async (e: FormEvent) => {
    e.preventDefault();
    setError(null);
    setMessage(null);
    try {
      const res = await apiFetch<{job: TrainingJobItem}>('/api/models/train', {
        method: 'POST',
        body: JSON.stringify({datasetId: datasetId || null, gpuMode, epochs, learningRate, loraRank, loraAlpha, batchSize}),
      });
      setMessage(res.job.message);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not queue training job.');
    }
  };

  const handleCancel = async (id: string) => {
    await apiFetch(`/api/models/training-jobs/${id}/cancel`, {method: 'POST'});
    await loadData();
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col sm:flex-row sm:items-end justify-between gap-3 border-b border-[#DCE8FA] pb-5">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-[#0B1220]">AI Models</h1>
          <p className="mt-1 text-sm text-slate-600">
            Active provider: <span className="font-mono font-medium text-[#0055E6]">{modelProvider}</span> · Base model{' '}
            <span className="font-mono text-[#0B1220]">{hfBaseModel}</span>
          </p>
        </div>
        {!adapterConfigured && !vllmConfigured && (
          <div className="text-xs font-medium text-amber-700 shrink-0">
            AST engine active · no adapter attached
          </div>
        )}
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

      {/* Registered Models */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {models.map((m) => (
          <div
            key={m.id}
            className={`surface-card p-5 space-y-3 flex flex-col justify-between ${
              m.isActive ? 'border-[#0066FF]/60 bg-[#F8FBFF]' : ''
            }`}
          >
            <div className="space-y-2">
              <div className="flex items-start justify-between gap-2">
                <div className="min-w-0">
                  <h2 className="text-sm font-semibold text-[#0B1220] truncate">{m.adapterName}</h2>
                  <div className="mt-0.5 font-mono text-[11px] text-slate-500 truncate">{m.baseModel}</div>
                </div>
                <span
                  className={`text-[11px] font-medium whitespace-nowrap shrink-0 ${
                    m.inferenceStatus === 'ready'
                      ? 'text-emerald-700'
                      : m.inferenceStatus === 'dev_fallback'
                      ? 'text-[#0066FF]'
                      : 'text-amber-700'
                  }`}
                >
                  {m.isActive ? 'active · ' : ''}
                  {m.inferenceStatus}
                </span>
              </div>
              <div className="text-xs text-slate-500 tabular-nums">
                {m.version} · {m.quantization} · {m.contextLength} ctx
              </div>
              <p className="text-xs text-slate-600 leading-relaxed">{m.notes}</p>
            </div>
            <button
              type="button"
              disabled={m.isActive || m.inferenceStatus === 'not_connected'}
              onClick={() => handleActivate(m.id)}
              className={`w-full px-3 py-2 text-xs font-medium rounded-lg cursor-pointer disabled:opacity-45 disabled:cursor-not-allowed ${
                m.isActive
                  ? 'bg-[#EBF3FF] text-[#0055E6] border border-[#BFD8FF]'
                  : 'neon-btn'
              }`}
            >
              {m.isActive ? 'Active' : 'Activate'}
            </button>
          </div>
        ))}
      </div>

      {/* Configure QLoRA Job */}
      <form onSubmit={handleQueueJob} className="surface-card p-5 space-y-4">
        <h2 className="text-sm font-semibold text-[#0B1220]">Queue QLoRA Training Job</h2>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
          <div className="col-span-2">
            <label className="block text-slate-600 mb-1">Dataset</label>
            <select
              value={datasetId}
              onChange={(e) => setDatasetId(e.target.value)}
              className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
            >
              <option value="">Select dataset (optional)...</option>
              {datasets.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.name} ({d.status})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-slate-600 mb-1">GPU profile</label>
            <select
              value={gpuMode}
              onChange={(e) => setGpuMode(e.target.value as '24gb' | '16gb')}
              className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] focus:outline-none focus:bg-white focus:border-[#0066FF]"
            >
              <option value="24gb">24 GB (4096 ctx)</option>
              <option value="16gb">16 GB (2048 ctx)</option>
            </select>
          </div>
          <div>
            <label className="block text-slate-600 mb-1">Epochs</label>
            <input
              type="number"
              min={1}
              max={10}
              value={epochs}
              onChange={(e) => setEpochs(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] tabular-nums focus:outline-none focus:bg-white focus:border-[#0066FF]"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">Learning rate</label>
            <input
              type="number"
              step="0.00005"
              value={learningRate}
              onChange={(e) => setLearningRate(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] tabular-nums focus:outline-none focus:bg-white focus:border-[#0066FF]"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">LoRA rank (r)</label>
            <input
              type="number"
              value={loraRank}
              onChange={(e) => setLoraRank(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] tabular-nums focus:outline-none focus:bg-white focus:border-[#0066FF]"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">LoRA alpha</label>
            <input
              type="number"
              value={loraAlpha}
              onChange={(e) => setLoraAlpha(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] tabular-nums focus:outline-none focus:bg-white focus:border-[#0066FF]"
            />
          </div>
          <div>
            <label className="block text-slate-600 mb-1">Batch size</label>
            <input
              type="number"
              min={1}
              max={16}
              value={batchSize}
              onChange={(e) => setBatchSize(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#F8FBFF] border border-[#D4E3FA] rounded-lg text-[#0B1220] tabular-nums focus:outline-none focus:bg-white focus:border-[#0066FF]"
            />
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 pt-3 border-t border-[#EEF4FD]">
          <code className="text-[11px] text-slate-600 bg-[#F8FBFF] border border-[#DCE8FA] px-2.5 py-1 rounded-md">
            python -m src.training.train_qlora --config config.yaml --gpu-mode {gpuMode}
          </code>
          <button
            type="submit"
            className="neon-btn px-4 py-2 text-xs font-medium rounded-lg cursor-pointer"
          >
            Queue Job
          </button>
        </div>
      </form>

      {/* Jobs History */}
      {jobs.length > 0 && (
        <div className="surface-card overflow-hidden">
          <div className="px-5 py-3 border-b border-[#E6EFFC] text-xs font-semibold text-[#0B1220]">
            Training jobs
          </div>
          <div className="divide-y divide-[#EEF4FD]">
            {jobs.map((job) => (
              <div key={job.id} className="px-5 py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
                <div>
                  <div className="font-mono font-medium text-[#0B1220]">
                    {job.id} · {job.gpuMode} · r={job.loraRank}/α={job.loraAlpha} · {job.epochs} ep
                  </div>
                  <div className="mt-0.5 text-slate-500">
                    {job.status} · {job.datasetName}
                  </div>
                </div>
                {job.status === 'awaiting_gpu_worker' && (
                  <button
                    type="button"
                    onClick={() => handleCancel(job.id)}
                    className="px-3 py-1 text-xs font-medium text-rose-600 bg-rose-50 border border-rose-200 rounded-lg hover:bg-rose-100 cursor-pointer"
                  >
                    Cancel
                  </button>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
