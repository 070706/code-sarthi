#!/usr/bin/env python3
"""CodeSarthi V3 Model Provider Abstraction (local_transformers + PEFT QLoRA + AST fallback).

Integrates the existing CodeSarthi V2 QLoRA adapter (on top of Qwen/Qwen2.5-Coder-7B-Instruct)
into the V3 review & context retrieval pipeline WITHOUT training a new model and WITHOUT
modifying the original V2 adapter, datasets, or V2/V3 AST engines.

Strict honesty invariants:
  - Never silently reports AST-only analysis as LLM analysis.
  - Never claims adapter inference works until real weights are loaded and executed.
  - Never exposes HF_TOKEN or secret values in API responses or logs.
  - Loads base model + PEFT adapter ONCE per process (thread-safe singleton cache).
"""

from __future__ import annotations

import concurrent.futures
import gc
import importlib.util
import json
import os
import re
import shutil
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import codesarthi_context_v3 as ctx3  # noqa: E402
import codesarthi_engine as v2  # noqa: E402
import codesarthi_v3 as v3  # noqa: E402

DEFAULT_BASE_MODEL = "Qwen/Qwen2.5-Coder-7B-Instruct"
DEFAULT_TIMEOUT_S = 90.0
DEFAULT_MAX_NEW_TOKENS = 1024
DEFAULT_TEMPERATURE = 0.1
DEFAULT_TOP_P = 0.9

_REQUIRED_PKGS = ("torch", "transformers", "peft", "bitsandbytes", "accelerate")
_JSON_ARRAY_RE = re.compile(r"\[\s*(?:\{.*?\}\s*(?:,\s*\{.*?\}\s*)*)?\]", re.DOTALL)
_WEIGHT_EXTENSIONS = (".safetensors", ".bin")


class ModelProviderError(RuntimeError):
    """Structured error raised when a requested LLM provider cannot execute."""


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _normalize_provider(raw: str | None) -> str:
    val = (raw or os.getenv("MODEL_PROVIDER") or "ast_only").strip().lower()
    if val in {"local_transformers", "transformers", "peft"}:
        return "local_transformers"
    if val == "vllm":
        return "vllm"
    return "ast_only"


def _detect_packages() -> dict[str, bool]:
    return {pkg: importlib.util.find_spec(pkg) is not None for pkg in _REQUIRED_PKGS}


def _detect_hardware(pkgs: dict[str, bool]) -> dict[str, Any]:
    cuda_available = False
    mps_available = False
    bf16_supported = False
    gpu_name: str | None = None
    vram_gb: float | None = None

    if pkgs.get("torch"):
        try:
            import torch

            cuda_available = bool(torch.cuda.is_available())
            mps_available = bool(hasattr(torch.backends, "mps") and torch.backends.mps.is_available())
            if cuda_available:
                props = torch.cuda.get_device_properties(0)
                gpu_name = str(props.name)
                vram_gb = round(props.total_memory / (1024**3), 2)
                bf16_supported = bool(torch.cuda.is_bf16_supported())
        except Exception:
            pass

    nf4_supported = bool(cuda_available and pkgs.get("bitsandbytes"))
    device = "cuda" if cuda_available else ("mps" if mps_available else "cpu")
    return {
        "device": device,
        "cuda_available": cuda_available,
        "mps_available": mps_available,
        "bf16_supported": bf16_supported,
        "nf4_supported": nf4_supported,
        "gpu_name": gpu_name,
        "vram_gb": vram_gb,
        "nvidia_smi_found": bool(shutil.which("nvidia-smi")),
    }


def _inspect_adapter_path(adapter_path: str) -> dict[str, bool]:
    cleaned = adapter_path.strip()
    if not cleaned:
        return {
            "adapter_configured": False,
            "adapter_exists_local": False,
            "adapter_has_config": False,
            "adapter_has_weights": False,
            "adapter_is_hf_repo": False,
        }
    p = Path(cleaned)
    exists_local = p.exists()
    if exists_local and p.is_dir():
        has_config = (p / "adapter_config.json").is_file()
        has_weights = any(
            f.is_file() and f.suffix.lower() in _WEIGHT_EXTENSIONS and f.stat().st_size > 0
            for f in p.iterdir()
        )
        return {
            "adapter_configured": True,
            "adapter_exists_local": True,
            "adapter_has_config": has_config,
            "adapter_has_weights": has_weights,
            "adapter_is_hf_repo": False,
        }
    is_hf_repo = bool(not exists_local and re.match(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", cleaned))
    return {
        "adapter_configured": True,
        "adapter_exists_local": False,
        "adapter_has_config": False,
        "adapter_has_weights": False,
        "adapter_is_hf_repo": is_hf_repo,
    }


def extract_json_findings(raw_text: str) -> tuple[list[dict[str, Any]], bool]:
    """Parse JSON array of findings from model output; returns (items, valid_json)."""
    stripped = raw_text.strip()
    if not stripped:
        return [], False
    if stripped.startswith("```"):
        stripped = re.sub(
            r"^```(?:json)?\s*|\s*```$", "", stripped, flags=re.IGNORECASE | re.DOTALL
        ).strip()

    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, list):
            return [x for x in parsed if isinstance(x, dict)], True
        if isinstance(parsed, dict):
            return [parsed], True
        return [], False
    except json.JSONDecodeError:
        pass

    match = _JSON_ARRAY_RE.search(stripped)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, list):
                return [x for x in parsed if isinstance(x, dict)], True
        except json.JSONDecodeError:
            return [], False
    return [], False


def normalize_model_findings(
    raw_items: list[dict[str, Any]],
    adapter_attached: bool,
    provider_name: str,
) -> list[dict[str, Any]]:
    """Normalize raw LLM JSON items strictly into the V3 9-field finding schema (preserving critical)."""
    normalized: list[dict[str, Any]] = []
    source = "v2_qlora_adapter_llm" if adapter_attached else f"{provider_name}_base_llm"
    for item in raw_items:
        file_path = str(item.get("file") or "").strip()
        issue = str(item.get("issue") or "").strip()
        reason = str(item.get("reason") or item.get("description") or "").strip()
        evidence = str(item.get("evidence") or "").strip()
        if not file_path or not issue or not reason or not evidence:
            continue
        try:
            line = max(1, int(item.get("line") or 0))
            confidence = float(item.get("confidence") if item.get("confidence") is not None else 0.7)
        except (TypeError, ValueError):
            continue
        sev_raw = str(item.get("severity") or "medium").strip().lower()
        severity = sev_raw if sev_raw in v3.V3_SEVERITY_RANK else "medium"
        cat_raw = str(item.get("category") or "correctness").strip().lower()
        category = cat_raw if cat_raw in v3.V3_CATEGORIES else "correctness"
        suggested_fix = str(item.get("suggested_fix") or "Review and address the defect on the reported line.").strip()
        normalized.append(
            v3._make_v3_finding(
                file_path=file_path,
                line=line,
                issue=issue,
                reason=reason,
                severity=severity,
                confidence=confidence,
                evidence=evidence,
                category=category,
                suggested_fix=suggested_fix,
                defect_type=str(item.get("defect_type") or category),
                source=source,
                status_tier="confirmed" if confidence >= 0.78 else "potential",
                cross_file_context=item.get("cross_file_context") if isinstance(item.get("cross_file_context"), list) else [],
            )
        )
    return normalized


def build_chatml_review_prompt(diff_text: str, context: dict[str, Any], files: dict[str, str]) -> str:
    """Build a compact Qwen2.5-Coder ChatML prompt preserving V3 context retrieval chunks."""
    chunk_blocks: list[str] = []
    chunks_by_id: dict[str, str] = {}
    for fp, content in files.items():
        chunks_by_id[fp] = content

    for ch in context.get("chunks") or []:
        fp = str(ch.get("file_path") or "")
        s_line = int(ch.get("start_line") or 1)
        e_line = int(ch.get("end_line") or s_line)
        snippet = ""
        if fp in chunks_by_id:
            flines = chunks_by_id[fp].splitlines()
            snippet = "\n".join(flines[max(0, s_line - 1) : min(len(flines), e_line)])
        chunk_blocks.append(
            f"### Context ({ch.get('layer', 'context')}): {fp}:{s_line}-{e_line} ({ch.get('symbol_name', '')})\n{snippet}"
        )

    context_section = "\n\n".join(chunk_blocks[:8]) if chunk_blocks else "(no external context chunks retrieved)"
    schema_hint = (
        'Return ONLY a JSON array. Return [] when the change is clean. Each defect object must contain: '
        '{"file","line","issue","reason","severity":"low|medium|high|critical","confidence":0.0-1.0,'
        '"evidence":"verbatim substring from code","category":"security|correctness|performance|reliability",'
        '"suggested_fix"}.'
    )
    return (
        "<|im_start|>system\n"
        "You are CodeSarthi, a repository-aware code review assistant. "
        f"{schema_hint}<|im_end|>\n"
        "<|im_start|>user\n"
        f"Retrieved Repository Context:\n{context_section}\n\n"
        f"Diff:\n{diff_text.strip()}<|im_end|>\n"
        "<|im_start|>assistant\n"
    )


@dataclass
class ProviderConfig:
    requested_provider: str
    base_model: str
    adapter_path: str
    timeout_s: float
    max_new_tokens: int
    temperature: float
    top_p: float
    load_in_4bit: bool
    allow_ast_fallback: bool
    vllm_base_url: str

    @classmethod
    def from_env(cls, overrides: dict[str, Any] | None = None) -> "ProviderConfig":
        ov = overrides or {}
        return cls(
            requested_provider=_normalize_provider(ov.get("provider") or os.getenv("MODEL_PROVIDER")),
            base_model=str(ov.get("base_model") or os.getenv("HF_BASE_MODEL") or DEFAULT_BASE_MODEL).strip(),
            adapter_path=str(ov.get("adapter_path") if ov.get("adapter_path") is not None else (os.getenv("CODESARTHI_ADAPTER_PATH") or "")).strip(),
            timeout_s=float(ov.get("timeout_s") if ov.get("timeout_s") is not None else (os.getenv("CODESARTHI_INFERENCE_TIMEOUT_S") or DEFAULT_TIMEOUT_S)),
            max_new_tokens=int(ov.get("max_new_tokens") if ov.get("max_new_tokens") is not None else (os.getenv("CODESARTHI_MAX_NEW_TOKENS") or DEFAULT_MAX_NEW_TOKENS)),
            temperature=float(ov.get("temperature") if ov.get("temperature") is not None else (os.getenv("CODESARTHI_TEMPERATURE") or DEFAULT_TEMPERATURE)),
            top_p=float(ov.get("top_p") if ov.get("top_p") is not None else (os.getenv("CODESARTHI_TOP_P") or DEFAULT_TOP_P)),
            load_in_4bit=bool(ov.get("load_in_4bit")) if "load_in_4bit" in ov else _env_bool("CODESARTHI_LOAD_IN_4BIT", True),
            allow_ast_fallback=bool(ov.get("allow_ast_fallback")) if "allow_ast_fallback" in ov else _env_bool("CODESARTHI_ALLOW_AST_FALLBACK", True),
            vllm_base_url=str(ov.get("vllm_base_url") if ov.get("vllm_base_url") is not None else (os.getenv("VLLM_BASE_URL") or "")).strip().rstrip("/"),
        )


class LocalTransformersSingleton:
    """Thread-safe singleton cache so base model + V2 PEFT adapter load only once."""

    def __init__(self, loader_fn=None) -> None:
        self._lock = threading.Lock()
        self._model: Any = None
        self._tokenizer: Any = None
        self._cache_key: tuple[str, str, bool] | None = None
        self._load_count: int = 0
        self._loaded_at: float | None = None
        self._last_quant_mode: str = "unloaded"
        self._custom_loader = loader_fn

    @property
    def is_loaded(self) -> bool:
        return self._model is not None and self._tokenizer is not None

    @property
    def load_count(self) -> int:
        return self._load_count

    @property
    def quant_mode(self) -> str:
        return self._last_quant_mode

    def ensure_loaded(self, cfg: ProviderConfig, hw: dict[str, Any]) -> tuple[Any, Any]:
        key = (cfg.base_model, cfg.adapter_path, bool(cfg.load_in_4bit and hw.get("nf4_supported")))
        with self._lock:
            if self._model is not None and self._tokenizer is not None and self._cache_key == key:
                return self._model, self._tokenizer

            # Release previously cached instance before loading a different model/adapter
            if self._model is not None:
                self._unload_locked()

            if self._custom_loader is not None:
                model, tokenizer, quant_mode = self._custom_loader(cfg, hw)
            else:
                model, tokenizer, quant_mode = self._load_real_peft_model(cfg, hw)

            self._model = model
            self._tokenizer = tokenizer
            self._cache_key = key
            self._load_count += 1
            self._loaded_at = time.time()
            self._last_quant_mode = quant_mode
            return model, tokenizer

    @staticmethod
    def _load_real_peft_model(cfg: ProviderConfig, hw: dict[str, Any]) -> tuple[Any, Any, str]:
        adapter_info = _inspect_adapter_path(cfg.adapter_path)
        if cfg.adapter_path:
            if adapter_info["adapter_exists_local"]:
                if not adapter_info["adapter_has_config"] or not adapter_info["adapter_has_weights"]:
                    raise ModelProviderError(
                        f"Adapter directory '{cfg.adapter_path}' is missing adapter_config.json or weight files (.safetensors/.bin)."
                    )
            elif not adapter_info["adapter_is_hf_repo"]:
                raise ModelProviderError(
                    f"CODESARTHI_ADAPTER_PATH='{cfg.adapter_path}' is neither a local adapter directory nor a valid Hugging Face repo ID."
                )

        try:
            import torch
            from peft import PeftModel
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:
            raise ModelProviderError(
                "local_transformers requires torch, transformers, peft, and accelerate. "
                "See docs/V3_QLORA_ADAPTER_INTEGRATION.md for GPU setup instructions."
            ) from exc

        hf_token = (os.getenv("HF_TOKEN") or "").strip() or None
        token_kw: dict[str, Any] = {"token": hf_token} if hf_token else {}

        tokenizer = AutoTokenizer.from_pretrained(cfg.base_model, trust_remote_code=False, **token_kw)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token

        load_kwargs: dict[str, Any] = {"trust_remote_code": False, **token_kw}
        quant_mode = "fp32_cpu"

        if cfg.load_in_4bit and hw.get("nf4_supported"):
            from transformers import BitsAndBytesConfig

            compute_dtype = torch.bfloat16 if hw.get("bf16_supported") else torch.float16
            load_kwargs["quantization_config"] = BitsAndBytesConfig(
                load_in_4bit=True,
                bnb_4bit_quant_type="nf4",
                bnb_4bit_use_double_quant=True,
                bnb_4bit_compute_dtype=compute_dtype,
            )
            load_kwargs["device_map"] = "auto"
            quant_mode = f"nf4_4bit_{'bf16' if hw.get('bf16_supported') else 'fp16'}"
        elif hw.get("cuda_available"):
            load_kwargs["torch_dtype"] = torch.bfloat16 if hw.get("bf16_supported") else torch.float16
            load_kwargs["device_map"] = "auto"
            quant_mode = "cuda_bf16" if hw.get("bf16_supported") else "cuda_fp16"
        elif hw.get("mps_available"):
            load_kwargs["torch_dtype"] = torch.float16
            quant_mode = "mps_fp16"

        base = AutoModelForCausalLM.from_pretrained(cfg.base_model, **load_kwargs)
        if cfg.adapter_path:
            # Read-only inference load; never mutates the original V2 adapter files
            model = PeftModel.from_pretrained(base, cfg.adapter_path, is_trainable=False, **token_kw)
        else:
            model = base
        model.eval()
        return model, tokenizer, quant_mode

    def generate(self, cfg: ProviderConfig, hw: dict[str, Any], prompt: str) -> str:
        """Run bounded-timeout inference using the reused singleton model."""
        model, tokenizer = self.ensure_loaded(cfg, hw)

        def _run() -> str:
            if self._custom_loader is not None:
                return str(model.generate_text(prompt, max_new_tokens=cfg.max_new_tokens, temperature=cfg.temperature))
            import torch

            inputs = tokenizer(prompt, return_tensors="pt")
            target_device = getattr(model, "device", None)
            if target_device is not None:
                inputs = {k: v.to(target_device) for k, v in inputs.items()}
            with torch.inference_mode():
                out = model.generate(
                    **inputs,
                    max_new_tokens=cfg.max_new_tokens,
                    temperature=max(cfg.temperature, 1e-5),
                    top_p=cfg.top_p,
                    do_sample=cfg.temperature > 0.0,
                    pad_token_id=tokenizer.eos_token_id,
                )
            gen_ids = out[0][inputs["input_ids"].shape[1] :]
            return str(tokenizer.decode(gen_ids, skip_special_tokens=True))

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(_run)
            try:
                return future.result(timeout=max(0.05, cfg.timeout_s))
            except concurrent.futures.TimeoutError as exc:
                raise ModelProviderError(
                    f"local_transformers inference timed out after {cfg.timeout_s}s."
                ) from exc

    def _unload_locked(self) -> None:
        self._model = None
        self._tokenizer = None
        self._cache_key = None
        self._last_quant_mode = "unloaded"
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:
            pass

    def unload(self) -> None:
        with self._lock:
            self._unload_locked()


_DEFAULT_SINGLETON = LocalTransformersSingleton()


def get_model_health(
    cfg: ProviderConfig | None = None,
    singleton: LocalTransformersSingleton | None = None,
) -> dict[str, Any]:
    """Return honest readiness and hardware diagnostics (zero secret values exposed)."""
    c = cfg or ProviderConfig.from_env()
    s = singleton or _DEFAULT_SINGLETON
    pkgs = _detect_packages()
    hw = _detect_hardware(pkgs)
    adapter = _inspect_adapter_path(c.adapter_path)
    hf_token_configured = bool((os.getenv("HF_TOKEN") or "").strip())

    missing: list[str] = []
    warnings: list[str] = []

    if c.requested_provider == "local_transformers":
        for pkg in ("torch", "transformers", "peft", "accelerate"):
            if not pkgs.get(pkg):
                missing.append(f"python_package:{pkg}")
        if c.load_in_4bit and hw["cuda_available"] and not pkgs.get("bitsandbytes"):
            missing.append("python_package:bitsandbytes")
        if not adapter["adapter_configured"]:
            missing.append("env:CODESARTHI_ADAPTER_PATH")
        elif adapter["adapter_exists_local"]:
            if not adapter["adapter_has_config"]:
                missing.append("file:adapter_config.json")
            if not adapter["adapter_has_weights"]:
                missing.append("file:adapter_weights(.safetensors/.bin)")
        elif not adapter["adapter_is_hf_repo"]:
            missing.append("valid_adapter_path_or_hf_repo_id")
        if not hw["cuda_available"]:
            warnings.append(
                "No CUDA GPU detected; 4-bit NF4 quantization requires CUDA + bitsandbytes. "
                "7B CPU inference is impractically slow for interactive PR reviews."
            )

    local_ready = (
        pkgs.get("torch", False)
        and pkgs.get("transformers", False)
        and pkgs.get("peft", False)
        and pkgs.get("accelerate", False)
        and adapter["adapter_configured"]
        and (
            (adapter["adapter_exists_local"] and adapter["adapter_has_config"] and adapter["adapter_has_weights"])
            or adapter["adapter_is_hf_repo"]
        )
    )
    if c.requested_provider == "ast_only":
        ready = True
    elif c.requested_provider == "vllm":
        ready = bool(c.vllm_base_url)
        if not ready:
            missing.append("env:VLLM_BASE_URL")
    else:
        ready = bool(local_ready or s._custom_loader is not None)

    return {
        "requested_provider": c.requested_provider,
        "ready": ready,
        "base_model": c.base_model,
        "adapter_configured": adapter["adapter_configured"],
        "adapter_exists_local": adapter["adapter_exists_local"],
        "adapter_has_config": adapter["adapter_has_config"],
        "adapter_has_weights": adapter["adapter_has_weights"],
        "adapter_is_hf_repo": adapter["adapter_is_hf_repo"],
        "hf_token_configured": hf_token_configured,
        "vllm_configured": bool(c.vllm_base_url),
        "load_in_4bit_requested": c.load_in_4bit,
        "allow_ast_fallback": c.allow_ast_fallback,
        "timeout_s": c.timeout_s,
        "max_new_tokens": c.max_new_tokens,
        "model_loaded": s.is_loaded,
        "model_load_count": s.load_count,
        "quant_mode": s.quant_mode,
        "dependencies": pkgs,
        "hardware": hw,
        "real_inference_verified": bool(s.is_loaded and s._custom_loader is None),
        "missing_requirements": missing,
        "warnings": warnings,
    }


def review_with_model_provider(
    payload: dict[str, Any],
    singleton: LocalTransformersSingleton | None = None,
) -> dict[str, Any]:
    """Execute V3 context retrieval + configured model provider with honest fallback tracking."""
    t0 = time.monotonic()
    cfg = ProviderConfig.from_env(payload.get("model_config") or {})
    s = singleton or _DEFAULT_SINGLETON
    health = get_model_health(cfg, s)

    files: dict[str, str] = dict(payload.get("files") or {})
    diff_text: str = str(payload.get("diff") or "")
    chunks: list[dict[str, Any]] = payload.get("chunks") or []
    graph: dict[str, Any] = payload.get("graph") or {"nodes": [], "edges": []}
    strategy: str = str(payload.get("strategy") or "combined")
    max_tokens: int = int(payload.get("max_tokens") or 4096)
    min_confidence: float = float(payload.get("min_confidence") if payload.get("min_confidence") is not None else 0.65)
    min_severity: str = str(payload.get("min_severity") or "low")
    require_evidence: bool = bool(payload.get("require_evidence", True))

    # Preserve existing V3 Task 3 context retrieval unchanged
    context = ctx3.retrieve_context_task3(
        diff_text=diff_text,
        files=files,
        chunks=chunks,
        graph=graph,
        strategy=strategy,
        max_tokens=max_tokens,
        repository_id=payload.get("repository_id"),
        index_dir=payload.get("index_dir"),
    )

    llm_invoked = False
    fallback_active = False
    fallback_reason: str | None = None
    active_provider = "ast_only"
    analysis_mode = "ast_only"
    raw_findings: list[dict[str, Any]] = []
    json_valid = True

    def _run_ast_fallback(reason: str) -> None:
        nonlocal active_provider, analysis_mode, fallback_active, fallback_reason, raw_findings
        active_provider = "ast_only"
        analysis_mode = "ast_only_fallback"
        fallback_active = True
        fallback_reason = reason
        ast_res = v3.handle_review_v3({
            "files": files,
            "diff": diff_text,
            "chunks": chunks,
            "graph": graph,
            "strategy": strategy,
            "max_tokens": max_tokens,
            "min_confidence": min_confidence,
            "min_severity": min_severity,
            "require_evidence": require_evidence,
        })
        raw_findings = list(ast_res.get("kept_findings") or [])

    if cfg.requested_provider == "ast_only":
        ast_res = v3.handle_review_v3({
            "files": files,
            "diff": diff_text,
            "chunks": chunks,
            "graph": graph,
            "strategy": strategy,
            "max_tokens": max_tokens,
            "min_confidence": min_confidence,
            "min_severity": min_severity,
            "require_evidence": require_evidence,
        })
        raw_findings = list(ast_res.get("kept_findings") or [])
    elif cfg.requested_provider == "local_transformers":
        if not health["ready"]:
            msg = f"local_transformers not ready: {', '.join(health['missing_requirements']) or 'missing adapter/runtime'}"
            if not cfg.allow_ast_fallback:
                return {
                    "ok": False,
                    "error": msg,
                    "error_code": "model_not_ready",
                    "requested_provider": cfg.requested_provider,
                    "active_provider": "none",
                    "analysis_mode": "unavailable",
                    "llm_invoked": False,
                    "fallback_active": False,
                    "fallback_reason": msg,
                    "model_health": health,
                    "context": context,
                    "kept_findings": [],
                    "dropped_findings": [],
                }
            _run_ast_fallback(msg)
        else:
            prompt = build_chatml_review_prompt(diff_text, context, files)
            try:
                raw_text = s.generate(cfg, health["hardware"], prompt)
                parsed_items, json_valid = extract_json_findings(raw_text)
                if not json_valid:
                    raise ModelProviderError("Model output was not a valid JSON array matching CodeSarthi schema.")
                raw_findings = normalize_model_findings(
                    parsed_items,
                    adapter_attached=bool(cfg.adapter_path),
                    provider_name="local_transformers",
                )
                active_provider = "local_transformers"
                analysis_mode = "llm_adapter" if s._custom_loader is None else "llm_adapter_mock_test"
                llm_invoked = True
            except Exception as exc:
                msg = f"local_transformers failed ({exc})"
                if not cfg.allow_ast_fallback:
                    return {
                        "ok": False,
                        "error": msg,
                        "error_code": "inference_failed",
                        "requested_provider": cfg.requested_provider,
                        "active_provider": "none",
                        "analysis_mode": "unavailable",
                        "llm_invoked": False,
                        "fallback_active": False,
                        "fallback_reason": msg,
                        "model_health": get_model_health(cfg, s),
                        "context": context,
                        "kept_findings": [],
                        "dropped_findings": [],
                    }
                _run_ast_fallback(msg)
    elif cfg.requested_provider == "vllm":
        msg = "vLLM endpoint not configured or not invoked in this runner; using AST-only fallback."
        if not cfg.allow_ast_fallback:
            return {
                "ok": False,
                "error": msg,
                "error_code": "model_not_ready",
                "requested_provider": cfg.requested_provider,
                "active_provider": "none",
                "analysis_mode": "unavailable",
                "llm_invoked": False,
                "fallback_active": False,
                "fallback_reason": msg,
                "model_health": health,
                "context": context,
                "kept_findings": [],
                "dropped_findings": [],
            }
        _run_ast_fallback(msg)

    kept, dropped = v3.validate_findings_v3(
        raw_findings, files, diff_text, min_confidence, min_severity, require_evidence
    )
    return {
        "ok": True,
        "requested_provider": cfg.requested_provider,
        "active_provider": active_provider,
        "analysis_mode": analysis_mode,
        "llm_invoked": llm_invoked,
        "fallback_active": fallback_active,
        "fallback_reason": fallback_reason,
        "json_valid": json_valid,
        "model_health": get_model_health(cfg, s),
        "context": context,
        "raw_count": len(raw_findings),
        "kept_findings": kept,
        "dropped_findings": dropped,
        "latency_ms": round((time.monotonic() - t0) * 1000, 2),
    }


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "Missing command (health | review)"}))
        sys.exit(1)
    cmd = sys.argv[1]
    raw = sys.stdin.read()
    payload = json.loads(raw) if raw.strip() else {}
    if cmd == "health":
        cfg = ProviderConfig.from_env(payload.get("model_config") or {})
        print(json.dumps(get_model_health(cfg)))
    elif cmd == "review":
        print(json.dumps(review_with_model_provider(payload)))
    else:
        print(json.dumps({"error": f"Unknown command: {cmd}"}))
        sys.exit(1)


if __name__ == "__main__":
    main()
