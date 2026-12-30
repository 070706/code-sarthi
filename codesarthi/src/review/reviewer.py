"""Configurable zero-cost code review inference engine for CodeSarthi.

Supports three explicit provider modes (via MODEL_PROVIDER / backend):
  - ``ast_only`` (default): Zero-cost development mode using static/AST checks (no LLM required).
  - ``local_transformers``: Loads base Qwen2.5-Coder + fine-tuned QLoRA adapter via PyTorch +
    Transformers + PEFT (supports local directory or private Hugging Face repo via HF_TOKEN).
  - ``vllm`` (optional): Connects to a self-hosted vLLM server via VLLM_BASE_URL if deployed later.

Never calls paid LLM APIs (Gemini/OpenAI/Anthropic) and never fabricates LLM findings when the
fine-tuned model is not yet trained or attached.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import httpx
from loguru import logger

from src.retrieval.context_builder import parse_diff_changed_lines
from src.review.provider import ModelNotReadyError, ProviderStatus
from src.review.schemas import ReviewFinding, Severity

_JSON_BLOCK_RE = re.compile(r"\[\s*\{.*?\}\s*\]", re.DOTALL)


def _extract_json_array(raw_text: str) -> list[dict[str, Any]]:
    """Extract and parse the first valid JSON array from LLM output."""
    stripped = raw_text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*|\s*```$", "", stripped, flags=re.IGNORECASE | re.DOTALL).strip()

    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, list):
            return [item for item in parsed if isinstance(item, dict)]
        if isinstance(parsed, dict):
            return [parsed]
    except json.JSONDecodeError:
        pass

    match = _JSON_BLOCK_RE.search(stripped)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, list):
                return [item for item in parsed if isinstance(item, dict)]
        except json.JSONDecodeError:
            return []
    return []


def _normalize_backend(raw: str | None) -> str:
    val = (raw or os.getenv("MODEL_PROVIDER") or "ast_only").strip().lower()
    if val in {"local_transformers", "transformers", "peft"}:
        return "local_transformers"
    if val == "vllm":
        return "vllm"
    if val == "auto":
        return "auto"
    return "ast_only"


class CodeSarthiReviewer:
    """Executes structured JSON code review using local Transformers+PEFT or optional vLLM."""

    def __init__(
        self,
        base_model: str | None = None,
        adapter_path: str | Path | None = None,
        vllm_base_url: str | None = None,
        backend: str | None = None,
        hf_token: str | None = None,
        max_new_tokens: int = 1024,
        temperature: float = 0.1,
        top_p: float = 0.9,
        dry_run: bool = False,
    ) -> None:
        self.base_model = base_model or os.getenv("HF_BASE_MODEL") or "Qwen/Qwen2.5-Coder-7B-Instruct"
        resolved_adapter = adapter_path if adapter_path is not None else os.getenv("CODESARTHI_ADAPTER_PATH")
        self.adapter_path = str(resolved_adapter).strip() if resolved_adapter and str(resolved_adapter).strip() else None
        resolved_vllm = vllm_base_url if vllm_base_url is not None else os.getenv("VLLM_BASE_URL")
        self.vllm_base_url = str(resolved_vllm).rstrip("/") if resolved_vllm and str(resolved_vllm).strip() else ""
        self.backend = _normalize_backend(backend)
        self.hf_token = hf_token if hf_token is not None else (os.getenv("HF_TOKEN") or None)
        self.max_new_tokens = max_new_tokens
        self.temperature = temperature
        self.top_p = top_p
        self.dry_run = dry_run

        self._hf_model: Any = None
        self._hf_tokenizer: Any = None

    def _adapter_is_local(self) -> bool:
        return bool(self.adapter_path and Path(self.adapter_path).exists())

    def _adapter_is_hf_repo_id(self) -> bool:
        return bool(self.adapter_path and not self._adapter_is_local() and "/" in self.adapter_path)

    def status(self) -> ProviderStatus:
        """Return honest readiness info without raising or fabricating availability."""
        if self.dry_run or self.backend == "ast_only":
            return ProviderStatus(
                provider="ast_only",
                ready=True,
                base_model=self.base_model,
                adapter_path=self.adapter_path,
                adapter_available=self._adapter_is_local(),
                endpoint_configured=bool(self.vllm_base_url),
                detail="Zero-cost deterministic mode active; fine-tuned Qwen2.5-Coder model not invoked.",
            )
        if self.backend == "vllm":
            return ProviderStatus(
                provider="vllm",
                ready=bool(self.vllm_base_url),
                base_model=self.base_model,
                adapter_path=self.adapter_path,
                adapter_available=self._adapter_is_local(),
                endpoint_configured=bool(self.vllm_base_url),
                detail=(
                    f"Optional vLLM endpoint configured at {self.vllm_base_url}."
                    if self.vllm_base_url
                    else "VLLM_BASE_URL is not configured."
                ),
            )
        has_adapter = self._adapter_is_local() or self._adapter_is_hf_repo_id()
        return ProviderStatus(
            provider="local_transformers",
            ready=has_adapter,
            base_model=self.base_model,
            adapter_path=self.adapter_path,
            adapter_available=self._adapter_is_local(),
            endpoint_configured=bool(self.vllm_base_url),
            detail=(
                f"Local Transformers + PEFT ready for adapter '{self.adapter_path}'."
                if has_adapter
                else "No QLoRA adapter attached yet. Train on Kaggle free T4 GPUs and set CODESARTHI_ADAPTER_PATH."
            ),
        )

    def review(self, prompt: str, diff: str = "") -> list[ReviewFinding]:
        """Generate structured ReviewFinding objects for the supplied prompt."""
        if self.dry_run or self.backend == "ast_only":
            return self._dry_run_review(diff or prompt)

        raw_output = self.generate_raw(prompt)
        raw_items = _extract_json_array(raw_output)
        findings: list[ReviewFinding] = []
        for item in raw_items:
            try:
                sev_raw = str(item.get("severity", "medium")).lower()
                severity = Severity(sev_raw) if sev_raw in {"low", "medium", "high"} else Severity.MEDIUM
                findings.append(
                    ReviewFinding(
                        file=str(item["file"]),
                        line=max(1, int(item["line"])),
                        issue=str(item["issue"]),
                        reason=str(item["reason"]),
                        severity=severity,
                        confidence=min(1.0, max(0.0, float(item.get("confidence", 0.7)))),
                        evidence=str(item["evidence"]),
                        source="tuned_llm" if self.adapter_path else "base_llm",
                    )
                )
            except Exception as exc:
                logger.warning("Skipping malformed LLM finding {}: {}", item, exc)
        return findings

    def generate_raw(self, prompt: str) -> str:
        """Dispatch to configured zero-cost provider; never calls paid cloud APIs."""
        if self.dry_run or self.backend == "ast_only":
            return "[]"

        if self.backend == "vllm":
            if not self.vllm_base_url:
                raise ModelNotReadyError("Optional vLLM provider selected, but VLLM_BASE_URL is not set.")
            return self._call_vllm(prompt)

        if self.backend == "auto":
            if self.vllm_base_url:
                try:
                    return self._call_vllm(prompt)
                except Exception as exc:
                    logger.warning("Optional vLLM endpoint unavailable ({}); trying local Transformers+PEFT.", exc)
            return self._call_transformers(prompt)

        # Default LLM path: local PyTorch + Transformers + PEFT QLoRA adapter
        return self._call_transformers(prompt)

    def _call_vllm(self, prompt: str) -> str:
        url = f"{self.vllm_base_url}/chat/completions"
        payload = {
            "model": self.base_model,
            "messages": [
                {"role": "system", "content": "You are CodeSarthi. Output strict JSON only."},
                {"role": "user", "content": prompt},
            ],
            "temperature": self.temperature,
            "top_p": self.top_p,
            "max_tokens": self.max_new_tokens,
        }
        with httpx.Client(timeout=90.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
        return str(data["choices"][0]["message"]["content"])

    def _call_transformers(self, prompt: str) -> str:
        if not self.adapter_path:
            logger.warning("CODESARTHI_ADAPTER_PATH is unset; loading base model without QLoRA adapter.")
        elif not self._adapter_is_local() and not self._adapter_is_hf_repo_id():
            raise ModelNotReadyError(
                f"Configured QLoRA adapter '{self.adapter_path}' was not found on disk. "
                "Train on Kaggle free T4 GPUs and download the adapter or provide a Hugging Face repo ID."
            )

        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig
        except ImportError as exc:
            raise ModelNotReadyError(
                "Local Transformers inference requires torch, transformers, peft, and bitsandbytes. "
                "Install requirements.txt on a local GPU host or keep MODEL_PROVIDER=ast_only."
            ) from exc

        if self._hf_model is None or self._hf_tokenizer is None:
            token_kw = {"token": self.hf_token} if self.hf_token else {}
            self._hf_tokenizer = AutoTokenizer.from_pretrained(
                self.base_model, trust_remote_code=True, **token_kw
            )

            load_kwargs: dict[str, Any] = {"device_map": "auto", "trust_remote_code": True, **token_kw}
            if torch.cuda.is_available():
                load_kwargs["quantization_config"] = BitsAndBytesConfig(
                    load_in_4bit=True,
                    bnb_4bit_quant_type="nf4",
                    bnb_4bit_use_double_quant=True,
                    bnb_4bit_compute_dtype=torch.float16,
                )

            model = AutoModelForCausalLM.from_pretrained(self.base_model, **load_kwargs)
            if self.adapter_path:
                from peft import PeftModel

                model = PeftModel.from_pretrained(model, self.adapter_path, **token_kw)
            model.eval()
            self._hf_model = model

        inputs = self._hf_tokenizer(prompt, return_tensors="pt").to(self._hf_model.device)
        with torch.no_grad():
            generated = self._hf_model.generate(
                **inputs,
                max_new_tokens=self.max_new_tokens,
                temperature=max(self.temperature, 1e-5),
                top_p=self.top_p,
                do_sample=self.temperature > 0.0,
            )
        output_tokens = generated[0][inputs["input_ids"].shape[1] :]
        return self._hf_tokenizer.decode(output_tokens, skip_special_tokens=True)

    @staticmethod
    def _dry_run_review(diff: str) -> list[ReviewFinding]:
        """Deterministic heuristic analyzer used ONLY in zero-cost dry_run / ast_only mode.

        Tagged strictly as source='dev_heuristic_dry_run' so it never impersonates a trained LLM.
        """
        findings: list[ReviewFinding] = []
        changed = parse_diff_changed_lines(diff)
        current_file = next(iter(changed.keys()), "unknown.py")
        line_no = 1

        rules = [
            (
                re.compile(r"execute\(\s*f['\"]"),
                "Potential SQL injection via formatted query",
                "String interpolation builds an untrusted SQL command. Use parameterized placeholders instead.",
                Severity.HIGH,
                0.93,
                "security",
            ),
            (
                re.compile(r"\beval\s*\("),
                "Unsafe eval() call on dynamic expression",
                "eval() executes arbitrary code. Replace with ast.literal_eval() or an explicit parser.",
                Severity.HIGH,
                0.91,
                "security",
            ),
            (
                re.compile(r"\bexcept\s*:\s*$"),
                "Bare except suppresses KeyboardInterrupt and SystemExit",
                "Catch specific exception types so fatal signals and unexpected bugs remain visible.",
                Severity.MEDIUM,
                0.81,
                "error_handling",
            ),
            (
                re.compile(r"password\s*=\s*['\"][^'\"]+['\"]", re.IGNORECASE),
                "Hardcoded secret literal detected",
                "Read credentials from environment variables or a secret manager rather than committing literals.",
                Severity.HIGH,
                0.95,
                "security",
            ),
            (
                re.compile(r"\.get\([^)]+\)\."),
                "Unchecked attribute access on Optional dict.get() result",
                "dict.get() returns None when the key is missing, risking AttributeError at runtime.",
                Severity.MEDIUM,
                0.78,
                "null_deref",
            ),
            (
                re.compile(r"def\s+\w+\([^)]*=\s*(\[\]|\{\})"),
                "Mutable default argument shared across calls",
                "Default list/dict objects persist state across invocations; default to None and initialize inside.",
                Severity.MEDIUM,
                0.86,
                "mutable_default",
            ),
        ]

        for raw_line in diff.splitlines():
            if raw_line.startswith("+++ b/"):
                current_file = raw_line[6:].strip()
                continue
            hunk = re.match(r"^@@\s+-\d+(?:,\d+)?\s+\+(\d+)", raw_line)
            if hunk:
                line_no = int(hunk.group(1))
                continue
            if raw_line.startswith("+") and not raw_line.startswith("+++"):
                content = raw_line[1:]
                for pattern, issue, reason, severity, conf, defect_type in rules:
                    if pattern.search(content):
                        findings.append(
                            ReviewFinding(
                                file=current_file,
                                line=line_no,
                                issue=issue,
                                reason=reason,
                                severity=severity,
                                confidence=conf,
                                evidence=content.strip(),
                                source="dev_heuristic_dry_run",
                                defect_type=defect_type,
                            )
                        )
                line_no += 1
            elif raw_line.startswith(" "):
                line_no += 1

        return findings
