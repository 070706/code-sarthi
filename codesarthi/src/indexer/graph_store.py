"""Task 1: NetworkX call/dependency graph with incremental commit-based re-indexing."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Iterable

import networkx as nx
from loguru import logger

from src.indexer.parser import PythonASTParser, compute_file_hash
from src.review.schemas import CodeChunk


class CallGraphStore:
    """Maintains a directed symbol call graph and tracks file hashes for incremental updates."""

    def __init__(
        self,
        repo_root: str | Path,
        parser: PythonASTParser | None = None,
        state_file: str | Path = ".codesarthi/index_state.json",
        graph_file: str | Path = ".codesarthi/call_graph.graphml",
    ) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.parser = parser or PythonASTParser()
        self.state_path = self.repo_root / state_file
        self.graph_path = self.repo_root / graph_file

        self.graph: nx.DiGraph = nx.DiGraph()
        self.chunks: dict[str, CodeChunk] = {}
        self.file_hashes: dict[str, str] = {}
        self.file_commits: dict[str, str] = {}
        self.file_chunks: dict[str, list[str]] = {}
        self._symbol_index: dict[str, list[str]] = {}

    def build_full_index(self, commit_hash: str = "HEAD") -> int:
        """Parse every Python file in the repository and rebuild the call graph."""
        self.graph.clear()
        self.chunks.clear()
        self.file_hashes.clear()
        self.file_commits.clear()
        self.file_chunks.clear()
        self._symbol_index.clear()

        parsed_chunks = self.parser.parse_repository(self.repo_root, commit_hash=commit_hash)
        for chunk in parsed_chunks:
            self._register_chunk(chunk)
            abs_path = self.repo_root / chunk.file_path
            if chunk.file_path not in self.file_hashes and abs_path.exists():
                content = abs_path.read_text(encoding="utf-8", errors="replace")
                self.file_hashes[chunk.file_path] = compute_file_hash(content)
                self.file_commits[chunk.file_path] = commit_hash

        self._rebuild_call_edges()
        logger.info(
            "Built call graph with {} nodes and {} edges.",
            self.graph.number_of_nodes(),
            self.graph.number_of_edges(),
        )
        return len(self.chunks)

    def refresh_changed_files(
        self,
        changed_files: Iterable[str],
        commit_hash: str,
    ) -> dict[str, list[str]]:
        """Incrementally re-index only modified or newly added files.

        Unchanged files (matching SHA-256 content hash and commit hash) are skipped.
        Deleted files have their chunks and incident edges removed.
        """
        summary: dict[str, list[str]] = {"updated": [], "skipped": [], "removed": []}

        for raw_file in changed_files:
            rel_path = Path(raw_file).as_posix()
            abs_path = self.repo_root / rel_path

            if not abs_path.exists():
                if rel_path in self.file_chunks:
                    self._remove_file_chunks(rel_path)
                    summary["removed"].append(rel_path)
                continue

            if not rel_path.endswith(".py"):
                summary["skipped"].append(rel_path)
                continue

            content = abs_path.read_text(encoding="utf-8", errors="replace")
            content_hash = compute_file_hash(content)

            if self.file_hashes.get(rel_path) == content_hash and self.file_commits.get(rel_path) == commit_hash:
                summary["skipped"].append(rel_path)
                continue

            self._remove_file_chunks(rel_path)
            new_chunks = self.parser.parse_file(
                abs_path,
                repo_root=self.repo_root,
                commit_hash=commit_hash,
                source_code=content,
            )
            for chunk in new_chunks:
                self._register_chunk(chunk)

            self.file_hashes[rel_path] = content_hash
            self.file_commits[rel_path] = commit_hash
            summary["updated"].append(rel_path)

        if summary["updated"] or summary["removed"]:
            self._rebuild_call_edges()

        logger.info(
            "Incremental refresh @ {}: updated={}, skipped={}, removed={}",
            commit_hash[:8],
            len(summary["updated"]),
            len(summary["skipped"]),
            len(summary["removed"]),
        )
        return summary

    def get_neighbors(
        self,
        chunk_ids: Iterable[str],
        depth: int = 2,
        direction: str = "both",
    ) -> list[tuple[CodeChunk, int, str]]:
        """Traverse callers and callees within ``depth`` hops of seed chunks.

        Returns list of ``(CodeChunk, hop_distance, relationship_label)`` tuples.
        """
        visited: dict[str, tuple[int, str]] = {}
        frontier: list[tuple[str, int]] = [(cid, 0) for cid in chunk_ids if cid in self.graph]
        seed_set = {cid for cid, _ in frontier}

        while frontier:
            current_id, current_depth = frontier.pop(0)
            if current_depth >= depth:
                continue

            candidates: list[tuple[str, str]] = []
            if direction in {"both", "callees"}:
                for succ in self.graph.successors(current_id):
                    candidates.append((succ, "callee"))
            if direction in {"both", "callers"}:
                for pred in self.graph.predecessors(current_id):
                    candidates.append((pred, "caller"))

            for neighbor_id, relation in candidates:
                if neighbor_id in seed_set:
                    continue
                next_depth = current_depth + 1
                if neighbor_id not in visited or next_depth < visited[neighbor_id][0]:
                    visited[neighbor_id] = (next_depth, relation)
                    frontier.append((neighbor_id, next_depth))

        results: list[tuple[CodeChunk, int, str]] = []
        for cid, (hop, relation) in sorted(visited.items(), key=lambda kv: (kv[1][0], kv[0])):
            if cid in self.chunks:
                results.append((self.chunks[cid], hop, relation))
        return results

    def find_chunks_in_file(self, file_path: str) -> list[CodeChunk]:
        """Return all indexed CodeChunks belonging to ``file_path``."""
        norm = Path(file_path).as_posix()
        chunk_ids = self.file_chunks.get(norm, [])
        return [self.chunks[cid] for cid in chunk_ids if cid in self.chunks]

    def find_chunks_overlapping_lines(self, file_path: str, lines: Iterable[int]) -> list[CodeChunk]:
        """Return chunks whose [start_line, end_line] overlaps any changed line number."""
        line_set = set(lines)
        matched: list[CodeChunk] = []
        for chunk in self.find_chunks_in_file(file_path):
            if any(chunk.start_line <= ln <= chunk.end_line for ln in line_set):
                matched.append(chunk)
        return matched

    def save(self) -> None:
        """Persist graph structure and incremental file-hash state to disk."""
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.graph_path.parent.mkdir(parents=True, exist_ok=True)

        state = {
            "file_hashes": self.file_hashes,
            "file_commits": self.file_commits,
            "chunks": [chunk.model_dump(mode="json") for chunk in self.chunks.values()],
        }
        self.state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")
        nx.write_graphml(self.graph, self.graph_path)
        logger.debug("Saved graph state to {} and {}", self.state_path, self.graph_path)

    def load(self) -> bool:
        """Load persisted state if available; returns True on success."""
        if not self.state_path.exists():
            return False
        raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        self.chunks.clear()
        self.file_chunks.clear()
        self._symbol_index.clear()
        self.graph.clear()

        self.file_hashes = dict(raw.get("file_hashes", {}))
        self.file_commits = dict(raw.get("file_commits", {}))
        for item in raw.get("chunks", []):
            self._register_chunk(CodeChunk.model_validate(item))
        self._rebuild_call_edges()
        return True

    def _register_chunk(self, chunk: CodeChunk) -> None:
        self.chunks[chunk.chunk_id] = chunk
        self.file_chunks.setdefault(chunk.file_path, []).append(chunk.chunk_id)

        short_name = chunk.symbol_name.split(".")[-1]
        self._symbol_index.setdefault(chunk.symbol_name, []).append(chunk.chunk_id)
        if short_name != chunk.symbol_name:
            self._symbol_index.setdefault(short_name, []).append(chunk.chunk_id)

        self.graph.add_node(
            chunk.chunk_id,
            file_path=chunk.file_path,
            symbol_name=chunk.symbol_name,
            symbol_type=chunk.symbol_type.value,
            start_line=chunk.start_line,
            end_line=chunk.end_line,
            commit_hash=chunk.commit_hash,
        )

    def _remove_file_chunks(self, rel_path: str) -> None:
        old_ids = self.file_chunks.pop(rel_path, [])
        for cid in old_ids:
            chunk = self.chunks.pop(cid, None)
            if chunk is not None:
                for key in {chunk.symbol_name, chunk.symbol_name.split(".")[-1]}:
                    bucket = self._symbol_index.get(key, [])
                    if cid in bucket:
                        bucket.remove(cid)
            if cid in self.graph:
                self.graph.remove_node(cid)
        self.file_hashes.pop(rel_path, None)
        self.file_commits.pop(rel_path, None)

    def _rebuild_call_edges(self) -> None:
        """Resolve symbolic call names into verified edges via same-file scope or explicit imports."""
        edges_to_remove = list(self.graph.edges())
        self.graph.remove_edges_from(edges_to_remove)

        # Build per-file symbol lookup so unrelated bare names never link across files
        file_symbols: dict[str, dict[str, str]] = {}
        module_to_file: dict[str, str] = {}
        for cid, chunk in self.chunks.items():
            file_symbols.setdefault(chunk.file_path, {})[chunk.symbol_name] = cid
            mod = chunk.file_path.replace("\\", "/")
            if mod.endswith(".py"):
                mod = mod[:-3]
            dotted = mod.replace("/", ".")
            module_to_file[dotted] = chunk.file_path
            module_to_file[dotted.split(".")[-1]] = chunk.file_path

        for chunk_id, chunk in self.chunks.items():
            same_file = file_symbols.get(chunk.file_path, {})
            imported_targets: dict[str, str] = {}
            for imp in chunk.imports:
                if imp.startswith("from ") and " import " in imp:
                    mod_part, names_part = imp[5:].split(" import ", 1)
                    mod_clean = mod_part.strip().lstrip(".")
                    target_fp = module_to_file.get(mod_clean) or module_to_file.get(mod_clean.split(".")[-1])
                    if not target_fp:
                        continue
                    t_syms = file_symbols.get(target_fp, {})
                    for raw_name in names_part.split(","):
                        tok = raw_name.strip()
                        if " as " in tok:
                            orig, alias = [p.strip() for p in tok.split(" as ", 1)]
                        else:
                            orig, alias = tok, tok
                        if orig in t_syms:
                            imported_targets[alias] = t_syms[orig]
                elif imp.startswith("import "):
                    for raw_name in imp[7:].split(","):
                        tok = raw_name.strip()
                        if " as " in tok:
                            mod_name, alias = [p.strip() for p in tok.split(" as ", 1)]
                        else:
                            mod_name, alias = tok, tok.split(".")[0]
                        target_fp = module_to_file.get(mod_name) or module_to_file.get(mod_name.split(".")[-1])
                        if target_fp:
                            for sym_name, sym_id in file_symbols.get(target_fp, {}).items():
                                imported_targets[f"{alias}.{sym_name}"] = sym_id

            enclosing_class = chunk.symbol_name.split(".")[0] if "." in chunk.symbol_name else None
            for raw_call in chunk.calls:
                target_id: str | None = None
                if enclosing_class and raw_call.startswith(("self.", "cls.")):
                    attr = raw_call.split(".", 1)[1].split(".")[0]
                    target_id = same_file.get(f"{enclosing_class}.{attr}")
                elif raw_call in same_file:
                    target_id = same_file[raw_call]
                elif raw_call in imported_targets:
                    target_id = imported_targets[raw_call]

                if target_id and target_id != chunk_id:
                    self.graph.add_edge(chunk_id, target_id, call_name=raw_call)
