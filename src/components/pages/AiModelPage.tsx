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
  const [hfTokenConfigured, setHfTokenConfigured] = useState(false);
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
    setHfTokenConfigured(Boolean(mRes.hfTokenConfigured));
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
      setMessage('Active review model updated.');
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
      setError(err instanceof Error ? err.message : 'Could not queue training configuration.');
    }
  };

  const handleCancel = async (id: string) => {
    await apiFetch(`/api/models/training-jobs/${id}/cancel`, {method: 'POST'});
    await loadData();
  };

  return (
    <div className="space-y-6">
      <div className="border-b border-slate-800 pb-5">
        <h1 className="text-2xl font-semibold tracking-tight text-white">AI Model & QLoRA Training</h1>
        <p className="mt-1 text-sm text-slate-400">
          Manage the target <code className="text-cyan-300">{hfBaseModel}</code> model with zero paid
          LLM APIs. Default development runs in free <code className="font-mono text-slate-200">ast_only</code> mode;
          attach a local QLoRA adapter trained on Kaggle free T4 x2 GPUs or configure an optional vLLM endpoint later.
        </p>
      </div>

      {!adapterConfigured && !vllmConfigured && (
        <div className="p-3.5 rounded-lg bg-amber-950/35 border border-amber-800/50 text-xs text-amber-200 space-y-1">
          <div>
            Active provider: <code className="font-mono">{modelProvider}</code>. No fine-tuned QLoRA adapter (
            <code className="font-mono">CODESARTHI_ADAPTER_PATH</code>) or optional{' '}
            <code className="font-mono">VLLM_BASE_URL</code> is attached yet. vLLM is not required during development.
          </div>
          <div className="text-amber-300/80">
            Reviews honestly run the deterministic AST + call-graph engine and never pretend to be a fine-tuned LLM.
            {hfTokenConfigured ? ' Server-side HF_TOKEN is configured for private Hugging Face repos.' : ''}
          </div>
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

      {/* Registered Models */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {models.map((m) => (
          <div key={m.id} className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-3">
            <div className="flex items-start justify-between gap-2">
              <div>
                <h2 className="text-sm font-semibold text-white">{m.adapterName}</h2>
                <div className="mt-0.5 font-mono text-xs text-slate-400">{m.baseModel}</div>
              </div>
              <span
                className={`text-xs font-mono ${
                  m.inferenceStatus === 'ready'
                    ? 'text-emerald-400'
                    : m.inferenceStatus === 'dev_fallback'
                    ? 'text-cyan-400'
                    : 'text-amber-400'
                }`}
              >
                {m.isActive ? 'active · ' : ''}
                {m.inferenceStatus}
              </span>
            </div>
            <div className="text-xs text-slate-400 tabular-nums">
              {m.version} · {m.quantization} · context {m.contextLength}
            </div>
            <p className="text-xs text-slate-300">{m.notes}</p>
            <button
              type="button"
              disabled={m.isActive || m.inferenceStatus === 'not_connected'}
              onClick={() => handleActivate(m.id)}
              className="px-3 py-1.5 text-xs font-medium text-white bg-blue-600 hover:bg-blue-500 rounded-md cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
            >
              {m.isActive ? 'Currently Active' : 'Activate Adapter'}
            </button>
          </div>
        ))}
      </div>

      {/* Configure QLoRA Job */}
      <form onSubmit={handleQueueJob} className="bg-[#0F1623] border border-slate-800 rounded-lg p-5 space-y-4">
        <h2 className="text-sm font-semibold text-white">Configure QLoRA Fine-Tuning Job</h2>
        <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-xs">
          <div className="col-span-2">
            <label className="block text-slate-400 mb-1">Training dataset</label>
            <select
              value={datasetId}
              onChange={(e) => setDatasetId(e.target.value)}
              className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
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
            <label className="block text-slate-400 mb-1">GPU profile</label>
            <select
              value={gpuMode}
              onChange={(e) => setGpuMode(e.target.value as '24gb' | '16gb')}
              className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100"
            >
              <option value="24gb">24 GB (4096 ctx)</option>
              <option value="16gb">16 GB (2048 ctx)</option>
            </select>
          </div>
          <div>
            <label className="block text-slate-400 mb-1">Epochs</label>
            <input
              type="number"
              min={1}
              max={10}
              value={epochs}
              onChange={(e) => setEpochs(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100 tabular-nums"
            />
          </div>
          <div>
            <label className="block text-slate-400 mb-1">Learning rate</label>
            <input
              type="number"
              step="0.00005"
              value={learningRate}
              onChange={(e) => setLearningRate(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100 tabular-nums"
            />
          </div>
          <div>
            <label className="block text-slate-400 mb-1">LoRA rank (r)</label>
            <input
              type="number"
              value={loraRank}
              onChange={(e) => setLoraRank(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100 tabular-nums"
            />
          </div>
          <div>
            <label className="block text-slate-400 mb-1">LoRA alpha</label>
            <input
              type="number"
              value={loraAlpha}
              onChange={(e) => setLoraAlpha(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100 tabular-nums"
            />
          </div>
          <div>
            <label className="block text-slate-400 mb-1">Batch size</label>
            <input
              type="number"
              min={1}
              max={16}
              value={batchSize}
              onChange={(e) => setBatchSize(Number(e.target.value))}
              className="w-full px-3 py-2 bg-[#090D16] border border-slate-700 rounded-md text-slate-100 tabular-nums"
            />
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 pt-2 border-t border-slate-800">
          <div className="space-y-1 text-[11px] text-slate-400">
            <div>
              <span className="text-slate-500 mr-1.5">Kaggle T4 x2 (free ~30 hrs/wk):</span>
              <code>python training/kaggle_train_qlora.py --data data/cleaned_reviews.jsonl</code>
            </div>
            <div>
              <span className="text-slate-500 mr-1.5">Local GPU:</span>
              <code>python -m src.training.train_qlora --config config.yaml --gpu-mode {gpuMode}</code>
            </div>
          </div>
          <button
            type="submit"
            className="px-4 py-2 text-xs font-medium text-white bg-violet-600 hover:bg-violet-500 rounded-md cursor-pointer"
          >
            Register Training Job
          </button>
        </div>
      </form>

      {/* Jobs History */}
      {jobs.length > 0 && (
        <div className="bg-[#0F1623] border border-slate-800 rounded-lg overflow-hidden">
          <div className="px-5 py-3 border-b border-slate-800 text-xs font-semibold text-white">
            Registered training jobs
          </div>
          <div className="divide-y divide-slate-800/70">
            {jobs.map((job) => (
              <div key={job.id} className="px-5 py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs">
                <div>
                  <div className="font-mono text-slate-200">
                    {job.id} · {job.gpuMode} · r={job.loraRank}/α={job.loraAlpha} · {job.epochs} epochs
                  </div>
                  <div className="mt-0.5 text-slate-500">{job.status} · dataset: {job.datasetName}</div>
                </div>
                {job.status === 'awaiting_gpu_worker' && (
                  <button
                    type="button"
                    onClick={() => handleCancel(job.id)}
                    className="px-3 py-1 text-xs text-rose-300 border border-rose-800/50 rounded hover:bg-rose-950/40 cursor-pointer"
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
