"""Task 3: Diff-only, similarity-based, and graph-based context builders within a fixed token budget."""

from __future__ import annotations

import re
from typing import Literal

from loguru import logger

from src.indexer.graph_store import CallGraphStore
from src.indexer.vector_store import FAISSVectorStore
from src.review.schemas import BuiltContext, CodeChunk, ContextChunk

try:
    import tiktoken

    _ENCODER = tiktoken.get_encoding("cl100k_base")
except Exception:  # pragma: no cover - fallback when tiktoken vocab download unavailable
    _ENCODER = None


_DIFF_FILE_RE = re.compile(r"^\+\+\+\s+b/(.+)$")
_DIFF_HUNK_RE = re.compile(r"^@@\s+-\d+(?:,\d+)?\s+\+(\d+)(?:,(\d+))?\s+@@")


def count_tokens(text: str) -> int:
    """Count tokens using cl100k_base when available, falling back to ~4 chars/token."""
    if not text:
        return 0
    if _ENCODER is not None:
        return len(_ENCODER.encode(text, disallowed_special=()))
    return max(1, (len(text) + 3) // 4)


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Truncate text cleanly to fit within ``max_tokens``."""
    if max_tokens <= 0:
        return ""
    if count_tokens(text) <= max_tokens:
        return text
    if _ENCODER is not None:
        encoded = _ENCODER.encode(text, disallowed_special=())[:max_tokens]
        return _ENCODER.decode(encoded)
    return text[: max_tokens * 4]


def parse_diff_changed_lines(diff: str) -> dict[str, list[int]]:
    """Extract mapping of modified repository file path -> list of changed new-file lines."""
    changed: dict[str, list[int]] = {}
    current_file: str | None = None
    new_line_no = 0

    for raw_line in diff.splitlines():
        file_match = _DIFF_FILE_RE.match(raw_line)
        if file_match:
            candidate = file_match.group(1).strip()
            current_file = None if candidate == "/dev/null" else candidate
            if current_file:
                changed.setdefault(current_file, [])
            continue

        hunk_match = _DIFF_HUNK_RE.match(raw_line)
        if hunk_match:
            new_line_no = int(hunk_match.group(1))
            continue

        if current_file is None:
            continue

        if raw_line.startswith("+") and not raw_line.startswith("+++"):
            changed[current_file].append(new_line_no)
            new_line_no += 1
        elif raw_line.startswith("-") and not raw_line.startswith("---"):
            # Record anchor line so deletions still pull enclosing function context
            changed[current_file].append(max(1, new_line_no))
        elif raw_line.startswith(" ") or raw_line == "":
            new_line_no += 1

    return changed


class ContextBuilder:
    """Assembles bounded review prompts under diff-only, similarity, or graph strategies."""

    def __init__(
        self,
        graph_store: CallGraphStore | None = None,
        vector_store: FAISSVectorStore | None = None,
        hop_depth: int = 2,
        top_k_similar: int = 8,
    ) -> None:
        self.graph_store = graph_store
        self.vector_store = vector_store
        self.hop_depth = hop_depth
        self.top_k_similar = top_k_similar

    def build_context(
        self,
        diff: str,
        strategy: Literal["graph", "similarity", "combined", "diff"] = "combined",
        max_tokens: int = 4096,
    ) -> BuiltContext:
        """Build a token-budgeted context object for the selected retrieval strategy."""
        if strategy not in {"graph", "similarity", "combined", "diff"}:
            raise ValueError(
                f"Unsupported strategy '{strategy}'. Expected 'graph', 'similarity', 'combined', or 'diff'."
            )

        diff_budget = max_tokens if strategy == "diff" else int(max_tokens * 0.55)
        trimmed_diff = truncate_to_tokens(diff, diff_budget)
        diff_tokens = count_tokens(trimmed_diff)
        remaining_budget = max(0, max_tokens - diff_tokens - 160)  # reserve instruction framing tokens

        packed_chunks: list[ContextChunk] = []
        retrieved_tokens = 0

        if strategy == "similarity" and self.vector_store is not None and remaining_budget > 0:
            changed_files = set(parse_diff_changed_lines(diff).keys())
            candidates = self.vector_store.search(
                query=trimmed_diff,
                top_k=self.top_k_similar,
                exclude_files=changed_files,
            )
            packed_chunks, retrieved_tokens = self._pack_chunks(
                [(chunk, f"FAISS similarity ({score:.2f})") for chunk, score in candidates],
                remaining_budget,
            )
        elif strategy in {"graph", "combined"} and remaining_budget > 0:
            ordered = self._gather_graph_candidates(diff, include_faiss=(strategy == "combined"))
            packed_chunks, retrieved_tokens = self._pack_chunks(ordered, remaining_budget)

        prompt = self._render_prompt(trimmed_diff, packed_chunks, strategy)
        total_used = count_tokens(prompt)
        logger.debug(
            "Built context: strategy={}, chunks={}, used={}/{} tokens",
            strategy,
            len(packed_chunks),
            total_used,
            max_tokens,
        )
        return BuiltContext(
            strategy=strategy,
            max_tokens=max_tokens,
            used_tokens=min(total_used, max_tokens),
            diff_tokens=diff_tokens,
            retrieved_tokens=retrieved_tokens,
            diff=trimmed_diff,
            chunks=packed_chunks,
            rendered_prompt=prompt,
        )

    def _gather_graph_candidates(self, diff: str, include_faiss: bool = True) -> list[tuple[CodeChunk, str]]:
        candidates: list[tuple[CodeChunk, str]] = []
        seen_ids: set[str] = set()

        if self.graph_store is not None:
            changed_map = parse_diff_changed_lines(diff)
            seed_chunks: list[CodeChunk] = []

            for file_path, lines in changed_map.items():
                hits = self.graph_store.find_chunks_overlapping_lines(file_path, lines)
                if not hits:
                    hits = self.graph_store.find_chunks_in_file(file_path)
                for chunk in hits:
                    if chunk.chunk_id not in seen_ids:
                        seed_chunks.append(chunk)
                        seen_ids.add(chunk.chunk_id)

            # Priority 1: Direct callers/callees via NetworkX call graph
            neighbors = self.graph_store.get_neighbors(
                [c.chunk_id for c in seed_chunks],
                depth=self.hop_depth,
                direction="both",
            )
            for neighbor_chunk, hop, relation in neighbors:
                if neighbor_chunk.chunk_id not in seen_ids:
                    candidates.append((neighbor_chunk, f"{hop}-hop {relation}"))
                    seen_ids.add(neighbor_chunk.chunk_id)

            # Priority 2: Enclosing full symbols for modified lines
            for seed in seed_chunks:
                candidates.append((seed, "enclosing changed symbol"))

        # Priority 3: Combine/backfill with local FAISS semantic similarity search
        if include_faiss and self.vector_store is not None:
            for sim_chunk, score in self.vector_store.search(query=diff, top_k=self.top_k_similar):
                if sim_chunk.chunk_id not in seen_ids:
                    candidates.append((sim_chunk, f"FAISS similarity ({score:.2f})"))
                    seen_ids.add(sim_chunk.chunk_id)

        return candidates

    @staticmethod
    def _pack_chunks(
        candidates: list[tuple[CodeChunk, str]],
        budget: int,
    ) -> tuple[list[ContextChunk], int]:
        packed: list[ContextChunk] = []
        used = 0

        for chunk, reason in candidates:
            header = f"# File: {chunk.file_path}:{chunk.start_line}-{chunk.end_line} | {chunk.symbol_name} ({reason})\n"
            body = header + chunk.code.strip()
            tok_count = count_tokens(body)
            if used + tok_count > budget:
                leftover = budget - used
                if leftover < 80:
                    continue
                body = truncate_to_tokens(body, leftover)
                tok_count = count_tokens(body)
            packed.append(
                ContextChunk(
                    file_path=chunk.file_path,
                    symbol_name=chunk.symbol_name,
                    reason=reason,
                    token_count=tok_count,
                    content=body,
                    start_line=chunk.start_line,
                    end_line=chunk.end_line,
                )
            )
            used += tok_count
            if used >= budget:
                break
        return packed, used

    @staticmethod
    def _render_prompt(
        diff: str,
        chunks: list[ContextChunk],
        strategy: str,
    ) -> str:
        sections = [
            "You are CodeSarthi, a repository-aware code reviewer.",
            "Analyze the pull request diff and related repository context for concrete defects,",
            "cross-file signature/contract mismatches, security vulnerabilities, or unhandled edge cases.",
            "Return ONLY a strict JSON array where each element matches:",
            '{"file": str, "line": int, "issue": str, "reason": str, "severity": "low|medium|high", "confidence": float, "evidence": str}',
            "Do not report style nitpicks. Quote an exact substring from the diff or context in 'evidence'.",
            f"\n=== RETRIEVAL STRATEGY: {strategy} ===",
        ]
        if chunks:
            sections.append("\n=== RELATED REPOSITORY CONTEXT ===")
            for chunk in chunks:
                sections.append(chunk.content)
        sections.append("\n=== PULL REQUEST DIFF ===")
        sections.append(diff)
        sections.append("\n=== JSON REVIEW FINDINGS ===")
        return "\n".join(sections)


def build_context(
    diff: str,
    strategy: Literal["graph", "similarity", "combined", "diff"] = "combined",
    max_tokens: int = 4096,
    graph_store: CallGraphStore | None = None,
    vector_store: FAISSVectorStore | None = None,
) -> BuiltContext:
    """Unified functional API requested by Task 3 for clean strategy comparisons."""
    builder = ContextBuilder(graph_store=graph_store, vector_store=vector_store)
    return builder.build_context(diff=diff, strategy=strategy, max_tokens=max_tokens)
