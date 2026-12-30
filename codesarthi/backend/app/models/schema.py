"""Production PostgreSQL SQLAlchemy schema matching all 21 required CodeSarthi entities."""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)


class User(Base, TimestampMixin):
    __tablename__ = "users"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="developer", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)


class GitHubAccount(Base, TimestampMixin):
    __tablename__ = "github_accounts"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True, nullable=False)
    github_username: Mapped[str] = mapped_column(String(120), nullable=False)
    encrypted_access_token: Mapped[str] = mapped_column(Text, nullable=False)
    scopes: Mapped[str] = mapped_column(String(255), default="repo", nullable=False)


class Repository(Base, TimestampMixin):
    __tablename__ = "repositories"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    owner_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    default_branch: Mapped[str] = mapped_column(String(120), default="main", nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), default="github", nullable=False)
    languages: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    last_commit_sha: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    indexing_status: Mapped[str] = mapped_column(String(32), default="idle", nullable=False)
    last_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class RepositoryCommit(Base, TimestampMixin):
    __tablename__ = "repository_commits"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    message: Mapped[str] = mapped_column(Text, default="")
    author: Mapped[str] = mapped_column(String(120), default="")


class IndexedFile(Base, TimestampMixin):
    __tablename__ = "indexed_files"
    __table_args__ = (Index("ix_indexed_files_repo_path", "repository_id", "file_path", unique=True),)
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    file_path: Mapped[str] = mapped_column(String(512), nullable=False)
    language: Mapped[str] = mapped_column(String(40), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    line_count: Mapped[int] = mapped_column(Integer, default=0)


class CodeChunkRecord(Base, TimestampMixin):
    __tablename__ = "code_chunks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    file_path: Mapped[str] = mapped_column(String(512), index=True)
    language: Mapped[str] = mapped_column(String(40))
    symbol_name: Mapped[str] = mapped_column(String(255), index=True)
    symbol_type: Mapped[str] = mapped_column(String(40))
    start_line: Mapped[int] = mapped_column(Integer)
    end_line: Mapped[int] = mapped_column(Integer)
    commit_sha: Mapped[str] = mapped_column(String(64))
    source_code: Mapped[str] = mapped_column(Text)


class DependencyEdge(Base, TimestampMixin):
    __tablename__ = "dependency_edges"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    source_node: Mapped[str] = mapped_column(String(512), index=True)
    target_node: Mapped[str] = mapped_column(String(512), index=True)
    edge_type: Mapped[str] = mapped_column(String(32))  # calls | imports


class PullRequest(Base, TimestampMixin):
    __tablename__ = "pull_requests"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    pr_number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    author: Mapped[str] = mapped_column(String(120), default="")
    source_branch: Mapped[str] = mapped_column(String(120), default="")
    target_branch: Mapped[str] = mapped_column(String(120), default="main")
    status: Mapped[str] = mapped_column(String(32), default="open")
    diff_text: Mapped[str] = mapped_column(Text, default="")
    additions: Mapped[int] = mapped_column(Integer, default=0)
    deletions: Mapped[int] = mapped_column(Integer, default=0)


class ReviewSession(Base, TimestampMixin):
    __tablename__ = "review_sessions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    pull_request_id: Mapped[str | None] = mapped_column(ForeignKey("pull_requests.id", ondelete="SET NULL"), nullable=True)
    strategy: Mapped[str] = mapped_column(String(32), default="graph")
    engine_label: Mapped[str] = mapped_column(String(120), nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="completed")
    raw_findings_count: Mapped[int] = mapped_column(Integer, default=0)
    kept_findings_count: Mapped[int] = mapped_column(Integer, default=0)
    dropped_findings_count: Mapped[int] = mapped_column(Integer, default=0)
    tokens_used: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0)


class Finding(Base, TimestampMixin):
    __tablename__ = "findings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    review_session_id: Mapped[str] = mapped_column(ForeignKey("review_sessions.id", ondelete="CASCADE"), index=True)
    repository_id: Mapped[str] = mapped_column(ForeignKey("repositories.id", ondelete="CASCADE"), index=True)
    file_path: Mapped[str] = mapped_column(String(512))
    line: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    description: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    severity: Mapped[str] = mapped_column(String(24), index=True)
    confidence: Mapped[float] = mapped_column(Float)
    evidence: Mapped[str] = mapped_column(Text)
    defect_type: Mapped[str] = mapped_column(String(64), default="general")
    detection_source: Mapped[str] = mapped_column(String(48), index=True)
    status: Mapped[str] = mapped_column(String(32), default="new", index=True)


class Patch(Base, TimestampMixin):
    __tablename__ = "patches"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    finding_id: Mapped[str] = mapped_column(ForeignKey("findings.id", ondelete="CASCADE"), index=True)
    file_path: Mapped[str] = mapped_column(String(512))
    unified_diff: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(32), default="pending")


class SandboxRun(Base, TimestampMixin):
    __tablename__ = "sandbox_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    patch_id: Mapped[str] = mapped_column(ForeignKey("patches.id", ondelete="CASCADE"), index=True)
    backend: Mapped[str] = mapped_column(String(48))  # docker | static_ast_only
    attempt_number: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(32))
    exit_code: Mapped[int] = mapped_column(Integer, default=0)
    duration_ms: Mapped[float] = mapped_column(Float, default=0.0)


class SandboxLog(Base, TimestampMixin):
    __tablename__ = "sandbox_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    sandbox_run_id: Mapped[str] = mapped_column(ForeignKey("sandbox_runs.id", ondelete="CASCADE"), index=True)
    stdout: Mapped[str] = mapped_column(Text, default="")
    stderr: Mapped[str] = mapped_column(Text, default="")


class Dataset(Base, TimestampMixin):
    __tablename__ = "datasets"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    purpose: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(32), default="not_downloaded")
    record_count: Mapped[int] = mapped_column(Integer, default=0)
    cleaned_count: Mapped[int] = mapped_column(Integer, default=0)


class DatasetRecord(Base, TimestampMixin):
    __tablename__ = "dataset_records"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    dataset_id: Mapped[str] = mapped_column(ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    is_valid: Mapped[bool] = mapped_column(Boolean, default=True)


class ModelVersion(Base, TimestampMixin):
    __tablename__ = "model_versions"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    base_model: Mapped[str] = mapped_column(String(200), default="Qwen/Qwen2.5-Coder-7B-Instruct")
    adapter_name: Mapped[str] = mapped_column(String(200))
    version: Mapped[str] = mapped_column(String(40))
    quantization: Mapped[str] = mapped_column(String(40), default="4-bit NF4")
    is_active: Mapped[bool] = mapped_column(Boolean, default=False)
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)


class TrainingJob(Base, TimestampMixin):
    __tablename__ = "training_jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    model_version_id: Mapped[str | None] = mapped_column(ForeignKey("model_versions.id", ondelete="SET NULL"), nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="awaiting_gpu_worker")
    config: Mapped[dict] = mapped_column(JSON, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


class EvaluationRun(Base, TimestampMixin):
    __tablename__ = "evaluation_runs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String(160))
    strategy: Mapped[str] = mapped_column(String(48))
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)


class DeveloperRating(Base, TimestampMixin):
    __tablename__ = "developer_ratings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    finding_id: Mapped[str] = mapped_column(ForeignKey("findings.id", ondelete="CASCADE"), index=True)
    reviewer_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    correctness: Mapped[int] = mapped_column(Integer)
    relevance: Mapped[int] = mapped_column(Integer)
    clarity: Mapped[int] = mapped_column(Integer)
    actionability: Mapped[int] = mapped_column(Integer)
    overall_usefulness: Mapped[int] = mapped_column(Integer)


class ActivityLog(Base, TimestampMixin):
    __tablename__ = "activity_logs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    category: Mapped[str] = mapped_column(String(64), index=True)
    action: Mapped[str] = mapped_column(String(160))
    status: Mapped[str] = mapped_column(String(32), default="ok")
    details: Mapped[str] = mapped_column(Text, default="")


class ApplicationSetting(Base, TimestampMixin):
    __tablename__ = "application_settings"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    min_confidence: Mapped[float] = mapped_column(Float, default=0.65)
    min_severity: Mapped[str] = mapped_column(String(24), default="low")
    ignored_folders: Mapped[list] = mapped_column(JSON, default=list)
    auto_review_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    sandbox_timeout_seconds: Mapped[int] = mapped_column(Integer, default=60)
    sandbox_memory_mb: Mapped[int] = mapped_column(Integer, default=512)
