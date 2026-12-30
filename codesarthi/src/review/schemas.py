"""Pydantic data contracts shared across CodeSarthi modules."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class Severity(str, Enum):
    """Supported severity levels ordered from lowest to highest."""

    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"

    def rank(self) -> int:
        order = {Severity.LOW: 1, Severity.MEDIUM: 2, Severity.HIGH: 3}
        return order[self]


class SymbolType(str, Enum):
    """AST symbol kinds extracted by Tree-sitter."""

    FUNCTION = "function"
    ASYNC_FUNCTION = "async_function"
    METHOD = "method"
    CLASS = "class"
    MODULE = "module"


class CodeChunk(BaseModel):
    """Indexed repository symbol chunk with provenance and call metadata."""

    chunk_id: str = Field(..., description="Stable identifier: file_path::symbol_name::start_line")
    file_path: str
    start_line: int = Field(..., ge=1)
    end_line: int = Field(..., ge=1)
    commit_hash: str
    symbol_name: str
    symbol_type: SymbolType
    imports: list[str] = Field(default_factory=list)
    calls: list[str] = Field(default_factory=list)
    signature: str = ""
    docstring: str = ""
    code: str

    @field_validator("end_line")
    @classmethod
    def validate_line_range(cls, value: int, info: Any) -> int:
        start = info.data.get("start_line")
        if start is not None and value < start:
            raise ValueError(f"end_line ({value}) cannot be less than start_line ({start})")
        return value


class ReviewFinding(BaseModel):
    """Structured review finding matching Task 4 QLoRA JSON output contract."""

    file: str = Field(..., description="Repository-relative POSIX file path")
    line: int = Field(..., ge=1, description="1-based target line number in the file")
    issue: str = Field(..., min_length=3, description="Concise defect headline")
    reason: str = Field(..., min_length=5, description="Root-cause explanation and cross-file impact")
    severity: Severity = Field(default=Severity.MEDIUM)
    confidence: float = Field(..., ge=0.0, le=1.0)
    evidence: str = Field(..., min_length=1, description="Exact code substring supporting this finding")
    source: Literal["static_ruff", "static_bandit", "base_llm", "tuned_llm", "dev_heuristic_dry_run", "codesarthi"] = "codesarthi"
    defect_type: str = Field(default="general")
    patch_verified: bool = Field(default=False)
    suggested_patch: str | None = Field(default=None)
    metadata: dict[str, Any] = Field(default_factory=dict)

    def to_contract_dict(self) -> dict[str, Any]:
        """Serialize strictly to the 7-field fine-tuning output schema."""
        return {
            "file": self.file,
            "line": self.line,
            "issue": self.issue,
            "reason": self.reason,
            "severity": self.severity.value,
            "confidence": round(self.confidence, 4),
            "evidence": self.evidence,
        }


class PatchAttempt(BaseModel):
    """Single Docker sandbox verification attempt."""

    attempt_number: int = Field(..., ge=1)
    unified_diff: str
    exit_code: int
    passed: bool
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    timed_out: bool = False


class PatchResult(BaseModel):
    """Aggregated outcome of patch generation and sandbox repair loops."""

    finding_id: str
    target_file: str
    applied: bool
    verified: bool
    final_diff: str = ""
    attempts: list[PatchAttempt] = Field(default_factory=list)
    error: str | None = None

    @property
    def attempt_count(self) -> int:
        return len(self.attempts)


class ContextChunk(BaseModel):
    """Single context slice packed into the LLM prompt budget."""

    file_path: str
    symbol_name: str
    reason: str
    token_count: int
    content: str
    start_line: int = 1
    end_line: int = 1


class BuiltContext(BaseModel):
    """Prompt context returned by context_builder.build_context()."""

    strategy: Literal["graph", "similarity", "combined", "diff"]
    max_tokens: int
    used_tokens: int
    diff_tokens: int
    retrieved_tokens: int
    diff: str
    chunks: list[ContextChunk] = Field(default_factory=list)
    rendered_prompt: str


class BenchmarkItem(BaseModel):
    """Task 2 PR evaluation record (60 defective + 40 clean schema)."""

    item_id: str
    repo: str
    commit_hash: str
    is_defective: bool
    location: str = Field(default="", description="file_path:line for defective changes")
    defect_type: str = Field(default="none", description="e.g. signature_mismatch, null_deref, security")
    severity: Severity = Field(default=Severity.LOW)
    diff: str
    files: dict[str, str] = Field(default_factory=dict, description="Optional snapshot of changed/related files")
    test_command: str = Field(default="pytest -q")
    source_dataset: str = Field(default="custom")
    notes: str = Field(default="")


class ReviewReport(BaseModel):
    """Full pipeline report persisted by the webhook dashboard."""

    review_id: str
    repo_full_name: str
    pr_number: int
    pr_title: str = ""
    commit_sha: str
    strategy: str = "graph"
    findings: list[ReviewFinding] = Field(default_factory=list)
    dropped_findings_count: int = 0
    drop_reasons: dict[str, int] = Field(default_factory=dict)
    patch_results: list[PatchResult] = Field(default_factory=list)
    latency_seconds: float = 0.0
    total_tokens: int = 0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
