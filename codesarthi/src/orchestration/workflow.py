"""LangGraph workflow orchestrating: retrieve -> review -> patch -> test -> filter."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Literal, TypedDict

from loguru import logger

from src.filtering.noise_filter import NoiseFilter
from src.indexer.graph_store import CallGraphStore
from src.indexer.vector_store import FAISSVectorStore
from src.retrieval.context_builder import ContextBuilder
from src.review.reviewer import CodeSarthiReviewer
from src.review.schemas import BuiltContext, PatchResult, ReviewFinding
from src.sandbox.patcher import PatchGenerator
from src.sandbox.runner import SandboxRunner

try:
    from langgraph.graph import END, StateGraph

    _HAS_LANGGRAPH = True
except ImportError:  # pragma: no cover
    END = "__end__"
    StateGraph = None  # type: ignore[assignment]
    _HAS_LANGGRAPH = False


class ReviewState(TypedDict, total=False):
    """Typed state passed sequentially across the 5 LangGraph pipeline nodes."""

    repo_root: str
    diff: str
    strategy: Literal["graph", "similarity", "combined", "diff"]
    max_tokens: int
    source_files: dict[str, str]
    context: BuiltContext
    raw_findings: list[ReviewFinding]
    proposed_patches: dict[int, str]
    patch_results: list[PatchResult]
    final_findings: list[ReviewFinding]
    dropped_findings_count: int
    drop_reasons: dict[str, int]
    latency_seconds: float
    total_tokens: int
    stage_trace: list[str]


class CodeSarthiWorkflow:
    """Compiles and executes the 5-stage CodeSarthi LangGraph state machine."""

    def __init__(
        self,
        graph_store: CallGraphStore | None = None,
        vector_store: FAISSVectorStore | None = None,
        reviewer: CodeSarthiReviewer | None = None,
        sandbox_runner: SandboxRunner | None = None,
        noise_filter: NoiseFilter | None = None,
        enable_sandbox: bool = True,
        dry_run: bool = True,
    ) -> None:
        self.context_builder = ContextBuilder(graph_store=graph_store, vector_store=vector_store)
        self.reviewer = reviewer or CodeSarthiReviewer(dry_run=dry_run)
        self.patch_generator = PatchGenerator(reviewer=self.reviewer, dry_run=dry_run)
        self.sandbox_runner = sandbox_runner or SandboxRunner()
        self.noise_filter = noise_filter or NoiseFilter()
        self.enable_sandbox = enable_sandbox
        self._compiled_graph = self._compile_graph()

    def _compile_graph(self) -> Any:
        if not _HAS_LANGGRAPH:
            logger.warning("langgraph not installed; using sequential node execution fallback.")
            return None

        workflow = StateGraph(ReviewState)
        workflow.add_node("retrieve", self._node_retrieve)
        workflow.add_node("review", self._node_review)
        workflow.add_node("patch", self._node_patch)
        workflow.add_node("test", self._node_test)
        workflow.add_node("filter", self._node_filter)

        workflow.set_entry_point("retrieve")
        workflow.add_edge("retrieve", "review")
        workflow.add_edge("review", "patch")
        workflow.add_edge("patch", "test")
        workflow.add_edge("test", "filter")
        workflow.add_edge("filter", END)
        return workflow.compile()

    def run(
        self,
        diff: str,
        repo_root: str | Path = ".",
        strategy: Literal["graph", "similarity", "combined", "diff"] = "combined",
        max_tokens: int = 4096,
        source_files: dict[str, str] | None = None,
    ) -> ReviewState:
        """Execute retrieve -> review -> patch -> test -> filter and return final state."""
        start = time.monotonic()
        initial_state: ReviewState = {
            "repo_root": str(Path(repo_root).resolve()),
            "diff": diff,
            "strategy": strategy,
            "max_tokens": max_tokens,
            "source_files": dict(source_files or {}),
            "raw_findings": [],
            "proposed_patches": {},
            "patch_results": [],
            "final_findings": [],
            "dropped_findings_count": 0,
            "drop_reasons": {},
            "stage_trace": [],
        }

        if self._compiled_graph is not None:
            final_state: ReviewState = self._compiled_graph.invoke(initial_state)
        else:
            state = dict(initial_state)
            for node in (
                self._node_retrieve,
                self._node_review,
                self._node_patch,
                self._node_test,
                self._node_filter,
            ):
                state.update(node(state))  # type: ignore[arg-type]
            final_state = state  # type: ignore[assignment]

        final_state["latency_seconds"] = round(time.monotonic() - start, 3)
        if "context" in final_state:
            final_state["total_tokens"] = final_state["context"].used_tokens
        return final_state

    def _node_retrieve(self, state: ReviewState) -> dict[str, Any]:
        ctx = self.context_builder.build_context(
            diff=state["diff"],
            strategy=state.get("strategy", "graph"),
            max_tokens=state.get("max_tokens", 4096),
        )
        trace = [*state.get("stage_trace", []), "retrieve"]
        return {"context": ctx, "stage_trace": trace}

    def _node_review(self, state: ReviewState) -> dict[str, Any]:
        ctx = state["context"]
        findings = self.reviewer.review(prompt=ctx.rendered_prompt, diff=state["diff"])
        trace = [*state.get("stage_trace", []), "review"]
        return {"raw_findings": findings, "stage_trace": trace}

    def _node_patch(self, state: ReviewState) -> dict[str, Any]:
        root = Path(state["repo_root"])
        source_files = state.get("source_files", {})
        proposed: dict[int, str] = {}

        for idx, finding in enumerate(state.get("raw_findings", [])):
            content = source_files.get(finding.file)
            if content is None:
                candidate = root / finding.file
                if candidate.exists():
                    content = candidate.read_text(encoding="utf-8", errors="replace")
            if content is not None:
                diff_patch = self.patch_generator.propose_patch(finding, content)
                if diff_patch.strip():
                    proposed[idx] = diff_patch
                    finding.suggested_patch = diff_patch

        trace = [*state.get("stage_trace", []), "patch"]
        return {"proposed_patches": proposed, "stage_trace": trace}

    def _node_test(self, state: ReviewState) -> dict[str, Any]:
        patch_results: list[PatchResult] = []
        if self.enable_sandbox:
            root = Path(state["repo_root"])
            for idx, finding in enumerate(state.get("raw_findings", [])):
                if idx not in state.get("proposed_patches", {}):
                    continue
                res = self.sandbox_runner.verify_and_repair(
                    repo_root=root,
                    finding=finding,
                    patch_generator=self.patch_generator,
                )
                patch_results.append(res)
                if res.verified:
                    finding.patch_verified = True
                    finding.suggested_patch = res.final_diff

        trace = [*state.get("stage_trace", []), "test"]
        return {"patch_results": patch_results, "stage_trace": trace}

    def _node_filter(self, state: ReviewState) -> dict[str, Any]:
        filter_report = self.noise_filter.filter_findings(
            findings=state.get("raw_findings", []),
            source_files=state.get("source_files", {}),
            repo_root=state["repo_root"],
            diff_text=state["diff"],
        )
        trace = [*state.get("stage_trace", []), "filter"]
        return {
            "final_findings": filter_report.kept,
            "dropped_findings_count": len(filter_report.dropped),
            "drop_reasons": filter_report.drop_reasons,
            "stage_trace": trace,
        }
