"""Pluggable model provider interface decoupling CodeSarthi backend from LLM training & hosting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from src.review.schemas import ReviewFinding


class ModelNotReadyError(RuntimeError):
    """Raised when a configured LLM provider (local QLoRA adapter or optional vLLM) is unavailable."""


@dataclass(frozen=True)
class ProviderStatus:
    """Honest runtime status of the configured code-review model provider."""

    provider: str
    ready: bool
    base_model: str
    adapter_path: str | None
    adapter_available: bool
    endpoint_configured: bool
    detail: str


@runtime_checkable
class CodeReviewModelProvider(Protocol):
    """Contract implemented by local Transformers+PEFT, optional vLLM, or future fine-tuned providers."""

    def status(self) -> ProviderStatus:
        """Return whether the provider is loaded/reachable without fabricating readiness."""
        ...

    def review(self, prompt: str, diff: str = "") -> list[ReviewFinding]:
        """Generate structured JSON review findings from a budgeted prompt."""
        ...
