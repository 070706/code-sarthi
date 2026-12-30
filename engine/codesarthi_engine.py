#!/usr/bin/env python3
"""Real CodeSarthi Python 3.11 analysis engine invoked by Express over JSON stdin/stdout.

Performs real AST parsing, incremental SHA-256 indexing, dependency & call graph construction
(NetworkX DiGraph when installed), persistent local FAISS CPU vector indexing (with honest
float32 binary cosine fallback when faiss-cpu is absent in a bare host), combined graph + vector
similarity retrieval within a fixed token budget, AST/static defect analysis, false-positive
filtering, minimal unified-diff patch generation + syntax verification, dataset cleaning, and
benchmark evaluation.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
from array import array
from collections import Counter, deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import faiss  # type: ignore
    import numpy as np  # type: ignore

    FAISS_AVAILABLE = True
except Exception:
    faiss = None
    np = None
    FAISS_AVAILABLE = False

try:
    import networkx as nx  # type: ignore

    NETWORKX_AVAILABLE = True
except Exception:
    nx = None
    NETWORKX_AVAILABLE = False

try:
    import tree_sitter  # type: ignore

    TREE_SITTER_AVAILABLE = True
except Exception:
    tree_sitter = None
    TREE_SITTER_AVAILABLE = False

VECTOR_DIM = 384
SAFE_REPO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
CAMEL_SPLIT_RE = re.compile(r"([a-z0-9])([A-Z])")


SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}
TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
DIFF_FILE_RE = re.compile(r"^\+\+\+\s+b/(.+)$")
DIFF_HUNK_RE = re.compile(r"^@@\s+-\d+(?:,\d+)?\s+\+(\d+)(?:,(\d+))?\s+@@")

VAGUE_RE = [
    re.compile(r"^\s*(lgtm|looks good|nice|thanks|thank you|approved|ship it|nit|ditto|\+1)\W*$", re.I),
    re.compile(r"^\s*(fix this|change this|update this|typo|oops|done)\W*$", re.I),
    re.compile(r"^\s*(why\??|what\??|huh\??|can you check\??)\s*$", re.I),
]
RUDE_TERMS = {
    "stupid", "idiot", "terrible", "horrible", "trash", "garbage",
    "lazy", "dumb", "wtf", "awful", "clueless", "pathetic",
}


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def count_tokens(text: str) -> int:
    return max(1, (len(text) + 3) // 4) if text else 0


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _extract_embedding_features(text: str) -> list[str]:
    """Tokenize code/query text with identifier splitting and token bigrams."""
    if not text:
        return []
    expanded = CAMEL_SPLIT_RE.sub(r"\1 \2", text)
    raw_tokens = TOKEN_RE.findall(expanded)
    features: list[str] = []
    lower_tokens: list[str] = []
    for tok in raw_tokens[:1200]:
        low = tok.lower()
        if len(low) <= 1:
            continue
        features.append(low)
        lower_tokens.append(low)
        # Split snake_case sub-tokens to improve semantic matching across naming styles
        if "_" in low:
            for part in low.split("_"):
                if len(part) >= 2:
                    features.append(part)
                    lower_tokens.append(part)
    # Add short bigrams for phrase/context sensitivity
    for i in range(min(len(lower_tokens) - 1, 250)):
        features.append(f"{lower_tokens[i]}::{lower_tokens[i + 1]}")
    return features


def embed_text_vector(text: str, dim: int = VECTOR_DIM) -> list[float]:
    """Deterministic L2-normalized float32 feature-hashing dense embedding."""
    vec = [0.0] * dim
    features = _extract_embedding_features(text)
    if not features:
        return vec
    counts = Counter(features)
    for feat, count in counts.items():
        weight = 1.0 + math.log(count)
        digest = hashlib.blake2b(feat.encode("utf-8", errors="replace"), digest_size=8).digest()
        val = int.from_bytes(digest, "little", signed=False)
        bucket = val % dim
        sign = 1.0 if ((val >> 32) & 1) == 0 else -1.0
        vec[bucket] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 0.0:
        inv = 1.0 / norm
        vec = [v * inv for v in vec]
    return vec


def make_embedding_id(repository_id: str, chunk_id: str) -> int:
    """Deterministic positive 62-bit int64 ID safe for FAISS IndexIDMap2."""
    digest = hashlib.sha256(f"{repository_id}:{chunk_id}".encode("utf-8", errors="replace")).digest()
    raw = int.from_bytes(digest[:8], "big", signed=False) & ((1 << 62) - 1)
    return raw or 1


def _chunk_text_for_embedding(chunk: dict[str, Any]) -> str:
    parts = [
        str(chunk.get("file_path") or ""),
        str(chunk.get("symbol_name") or ""),
        str(chunk.get("symbol_type") or ""),
        str(chunk.get("signature") or ""),
        str(chunk.get("docstring") or ""),
        str(chunk.get("code") or ""),
    ]
    return "\n".join(parts)


def _chunk_content_hash(chunk: dict[str, Any]) -> str:
    return sha256_text(_chunk_text_for_embedding(chunk))


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    _atomic_write_bytes(target, json.dumps(payload, indent=2).encode("utf-8"))


class LocalVectorIndex:
    """Persistent local vector store backed by FAISS CPU (IndexIDMap2 + IndexFlatIP).

    When faiss-cpu is not installed on a bare host, persists real L2-normalized IEEE 754 float32
    vectors to `.vectors.f32` and strict JSON metadata to `.meta.json` (never pickle), executing
    exact cosine inner-product similarity search. Always reports the active backend honestly.
    """

    def __init__(self, index_dir: str | Path, repository_id: str, dimension: int = VECTOR_DIM) -> None:
        if not SAFE_REPO_ID_RE.match(repository_id):
            raise ValueError(f"Invalid repository_id for vector index path: {repository_id!r}")
        self.repository_id = repository_id
        self.dimension = int(dimension)
        self.base_dir = Path(index_dir).resolve()
        self.base_dir.mkdir(parents=True, exist_ok=True)

        self.meta_path = (self.base_dir / f"{repository_id}.meta.json").resolve()
        self.faiss_path = (self.base_dir / f"{repository_id}.index").resolve()
        self.bin_path = (self.base_dir / f"{repository_id}.vectors.f32").resolve()

        # Defense-in-depth path traversal check
        for p in (self.meta_path, self.faiss_path, self.bin_path):
            if not str(p).startswith(str(self.base_dir) + os.sep):
                raise ValueError("Resolved vector index path escapes index_dir")

        self.faiss_available = FAISS_AVAILABLE
        self.backend = (
            "faiss-cpu (IndexIDMap2+IndexFlatIP)"
            if self.faiss_available
            else "local-dense-cosine (faiss-cpu not installed in host)"
        )
        self.index_type = "IndexIDMap2(IndexFlatIP)" if self.faiss_available else "FlatIP-float32-binary"
        self.index_path = self.faiss_path if self.faiss_available else self.bin_path

        self.entries_by_chunk: dict[str, dict[str, Any]] = {}
        self.ordered_ids: list[int] = []
        self.id_to_chunk: dict[int, str] = {}
        self.vectors_by_id: dict[int, list[float]] = {}
        self._faiss_index: Any = None
        self.updated_at: str | None = None

    def exists_on_disk(self) -> bool:
        if not self.meta_path.exists():
            return False
        if self.faiss_available:
            return self.faiss_path.exists()
        return self.bin_path.exists()

    def load(self) -> bool:
        """Load persisted index and strict JSON metadata from disk."""
        if not self.meta_path.exists():
            return False
        try:
            meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except Exception:
            return False
        if int(meta.get("dimension") or self.dimension) != self.dimension:
            return False

        entries = meta.get("entries") or []
        self.entries_by_chunk = {}
        self.id_to_chunk = {}
        self.ordered_ids = []
        self.vectors_by_id = {}
        self.updated_at = meta.get("updated_at")

        for ent in entries:
            cid = str(ent.get("chunk_id") or "")
            eid = int(ent.get("embedding_id") or 0)
            if not cid or eid <= 0:
                continue
            self.entries_by_chunk[cid] = ent
            self.id_to_chunk[eid] = cid
            self.ordered_ids.append(eid)

        if self.faiss_available and self.faiss_path.exists():
            try:
                self._faiss_index = faiss.read_index(str(self.faiss_path))
                # Also hydrate float32 bin if available for incremental reuse fallback
                return True
            except Exception:
                self._faiss_index = None
                return False

        if self.bin_path.exists():
            raw = self.bin_path.read_bytes()
            arr = array("f")
            arr.frombytes(raw)
            if sys.byteorder != "little":
                arr.byteswap()
            expected = len(self.ordered_ids) * self.dimension
            if len(arr) != expected:
                return False
            for idx, eid in enumerate(self.ordered_ids):
                start = idx * self.dimension
                self.vectors_by_id[eid] = arr[start : start + self.dimension].tolist()
            return True

        return False

    def _ensure_faiss_index(self) -> Any:
        if self._faiss_index is None:
            base = faiss.IndexFlatIP(self.dimension)
            self._faiss_index = faiss.IndexIDMap2(base)
        return self._faiss_index

    def save(self) -> None:
        """Atomically persist index vectors and JSON metadata to disk."""
        ts = utc_now_iso()
        self.updated_at = ts
        entries = [
            self.entries_by_chunk[self.id_to_chunk[eid]]
            for eid in self.ordered_ids
            if eid in self.id_to_chunk and self.id_to_chunk[eid] in self.entries_by_chunk
        ]

        if self.faiss_available:
            idx = self._ensure_faiss_index()
            tmp_path = self.faiss_path.with_suffix(".index.tmp")
            faiss.write_index(idx, str(tmp_path))
            os.replace(tmp_path, self.faiss_path)
            self.index_path = self.faiss_path
        else:
            flat = array("f")
            for eid in self.ordered_ids:
                vec = self.vectors_by_id.get(eid)
                if vec is None or len(vec) != self.dimension:
                    continue
                flat.extend(vec)
            if sys.byteorder != "little":
                flat.byteswap()
            _atomic_write_bytes(self.bin_path, flat.tobytes())
            self.index_path = self.bin_path

        meta_payload = {
            "schema_version": 1,
            "repository_id": self.repository_id,
            "backend": self.backend,
            "index_type": self.index_type,
            "faiss_available": self.faiss_available,
            "dimension": self.dimension,
            "vector_count": len(entries),
            "index_file": self.index_path.name,
            "updated_at": ts,
            "entries": entries,
        }
        _atomic_write_json(self.meta_path, meta_payload)

    def sync_chunks(self, chunks: list[dict[str, Any]]) -> dict[str, Any]:
        """Incrementally sync code chunks into the persisted local vector index.

        Reuses unchanged vectors via content SHA-256, updates modified chunks, and removes
        stale/deleted chunk embedding IDs.
        """
        loaded = self.load()
        if not loaded:
            self.entries_by_chunk = {}
            self.ordered_ids = []
            self.id_to_chunk = {}
            self.vectors_by_id = {}
            self._faiss_index = None

        added_count = 0
        updated_count = 0
        reused_count = 0
        removed_count = 0

        incoming_ids: set[str] = set()
        used_eids: set[int] = set(self.id_to_chunk.keys())
        remove_eids: list[int] = []
        add_eids: list[int] = []
        add_vecs: list[list[float]] = []

        new_entries_by_chunk: dict[str, dict[str, Any]] = {}
        new_id_to_chunk: dict[int, str] = {}
        new_ordered_ids: list[int] = []

        for ch in chunks:
            cid = str(ch.get("chunk_id") or "")
            if not cid:
                continue
            incoming_ids.add(cid)
            content_hash = _chunk_content_hash(ch)
            existing = self.entries_by_chunk.get(cid)

            if existing and existing.get("content_sha256") == content_hash:
                eid = int(existing["embedding_id"])
                # Refresh commit/line metadata without re-embedding unchanged content
                refreshed = {
                    **existing,
                    "repository_id": self.repository_id,
                    "file_path": str(ch.get("file_path") or existing.get("file_path") or ""),
                    "function_name": str(ch.get("symbol_name") or existing.get("function_name") or ""),
                    "symbol_type": str(ch.get("symbol_type") or existing.get("symbol_type") or "symbol"),
                    "start_line": int(ch.get("start_line") or existing.get("start_line") or 1),
                    "end_line": int(ch.get("end_line") or existing.get("end_line") or 1),
                    "commit_sha": str(ch.get("commit_sha") or existing.get("commit_sha") or ""),
                    "signature": str(ch.get("signature") or existing.get("signature") or "")[:180],
                    "language": str(ch.get("language") or existing.get("language") or "text"),
                }
                new_entries_by_chunk[cid] = refreshed
                new_id_to_chunk[eid] = cid
                new_ordered_ids.append(eid)
                reused_count += 1
                continue

            if existing:
                old_eid = int(existing["embedding_id"])
                remove_eids.append(old_eid)
                eid = old_eid
                updated_count += 1
            else:
                eid = make_embedding_id(self.repository_id, cid)
                while eid in used_eids or eid in new_id_to_chunk:
                    eid += 1
                used_eids.add(eid)
                added_count += 1

            vec = embed_text_vector(_chunk_text_for_embedding(ch), self.dimension)
            add_eids.append(eid)
            add_vecs.append(vec)
            if not self.faiss_available:
                self.vectors_by_id[eid] = vec

            entry = {
                "embedding_id": eid,
                "repository_id": self.repository_id,
                "chunk_id": cid,
                "file_path": str(ch.get("file_path") or ""),
                "function_name": str(ch.get("symbol_name") or ""),
                "symbol_type": str(ch.get("symbol_type") or "symbol"),
                "start_line": int(ch.get("start_line") or 1),
                "end_line": int(ch.get("end_line") or 1),
                "commit_sha": str(ch.get("commit_sha") or ""),
                "content_sha256": content_hash,
                "signature": str(ch.get("signature") or "")[:180],
                "language": str(ch.get("language") or "text"),
                "vector_dim": self.dimension,
            }
            new_entries_by_chunk[cid] = entry
            new_id_to_chunk[eid] = cid
            new_ordered_ids.append(eid)

        for old_cid, old_ent in self.entries_by_chunk.items():
            if old_cid not in incoming_ids:
                old_eid = int(old_ent["embedding_id"])
                remove_eids.append(old_eid)
                self.vectors_by_id.pop(old_eid, None)
                removed_count += 1

        if self.faiss_available:
            idx = self._ensure_faiss_index()
            if remove_eids:
                id_arr = np.asarray(sorted(set(remove_eids)), dtype=np.int64)
                idx.remove_ids(id_arr)
            if add_eids:
                mat = np.asarray(add_vecs, dtype=np.float32)
                faiss.normalize_L2(mat)
                ids = np.asarray(add_eids, dtype=np.int64)
                idx.add_with_ids(mat, ids)

        self.entries_by_chunk = new_entries_by_chunk
        self.id_to_chunk = new_id_to_chunk
        self.ordered_ids = new_ordered_ids
        self.save()

        return self.summary(
            added_count=added_count,
            updated_count=updated_count,
            reused_count=reused_count,
            removed_count=removed_count,
        )

    def search(
        self,
        query: str,
        top_k: int = 10,
        exclude_files: set[str] | None = None,
    ) -> list[dict[str, Any]]:
        """Execute exact cosine inner-product search over persisted vectors."""
        if not query.strip() or not self.ordered_ids:
            return []
        q_vec = embed_text_vector(query, self.dimension)
        if not any(q_vec):
            return []
        excl = exclude_files or set()
        limit = max(1, min(int(top_k), 100))

        hits: list[tuple[int, float]] = []
        if self.faiss_available and self._faiss_index is not None and self._faiss_index.ntotal > 0:
            q_mat = np.asarray([q_vec], dtype=np.float32)
            faiss.normalize_L2(q_mat)
            fetch_k = min(int(self._faiss_index.ntotal), max(limit * 3, limit))
            scores, ids = self._faiss_index.search(q_mat, fetch_k)
            for sc, eid in zip(scores[0].tolist(), ids[0].tolist()):
                if eid <= 0:
                    continue
                hits.append((int(eid), float(sc)))
        else:
            for eid in self.ordered_ids:
                vec = self.vectors_by_id.get(eid)
                if not vec:
                    continue
                dot = sum(a * b for a, b in zip(q_vec, vec))
                hits.append((eid, float(dot)))
            hits.sort(key=lambda pair: pair[1], reverse=True)

        results: list[dict[str, Any]] = []
        for eid, score in hits:
            cid = self.id_to_chunk.get(eid)
            if not cid:
                continue
            ent = self.entries_by_chunk.get(cid)
            if not ent:
                continue
            if ent.get("file_path") in excl:
                continue
            results.append({
                "embedding_id": ent["embedding_id"],
                "repository_id": ent["repository_id"],
                "chunk_id": ent["chunk_id"],
                "file_path": ent["file_path"],
                "function_name": ent["function_name"],
                "symbol_type": ent["symbol_type"],
                "start_line": ent["start_line"],
                "end_line": ent["end_line"],
                "commit_sha": ent.get("commit_sha", ""),
                "signature": ent.get("signature", ""),
                "language": ent.get("language", "text"),
                "vector_dim": ent.get("vector_dim", self.dimension),
                "score": round(score, 4),
            })
            if len(results) >= limit:
                break
        return results

    def summary(
        self,
        added_count: int = 0,
        updated_count: int = 0,
        reused_count: int = 0,
        removed_count: int = 0,
    ) -> dict[str, Any]:
        return {
            "repository_id": self.repository_id,
            "backend": self.backend,
            "index_type": self.index_type,
            "faiss_available": self.faiss_available,
            "dimension": self.dimension,
            "vector_count": len(self.ordered_ids),
            "added_count": added_count,
            "updated_count": updated_count,
            "reused_count": reused_count,
            "removed_count": removed_count,
            "index_path": str(self.index_path),
            "meta_path": str(self.meta_path),
            "updated_at": self.updated_at or utc_now_iso(),
        }



SUPPORTED_CODE_LANGUAGES = {
    "python",
    "javascript",
    "typescript",
    "java",
    "go",
    "rust",
    "c",
    "cpp",
}


def detect_language(path: str) -> str:
    ext = Path(path).suffix.lower()
    return {
        ".py": "python",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".mts": "typescript",
        ".cts": "typescript",
        ".js": "javascript",
        ".jsx": "javascript",
        ".mjs": "javascript",
        ".cjs": "javascript",
        ".java": "java",
        ".go": "go",
        ".rs": "rust",
        ".c": "c",
        ".h": "c",
        ".cpp": "cpp",
        ".cc": "cpp",
        ".cxx": "cpp",
        ".hpp": "cpp",
        ".hxx": "cpp",
        ".yaml": "yaml",
        ".yml": "yaml",
        ".json": "json",
        ".md": "markdown",
    }.get(ext, "text")


def parse_python_source(file_path: str, source: str, commit_sha: str) -> dict[str, Any]:
    """Parse a Python source string using stdlib ast (mirrors Tree-sitter chunk schema)."""
    lines = source.splitlines()
    line_count = len(lines)
    chunks: list[dict[str, Any]] = []
    imports: list[str] = []
    imported_modules: list[str] = []
    import_bindings: list[dict[str, Any]] = []

    try:
        tree = ast.parse(source, filename=file_path)
    except SyntaxError as exc:
        return {
            "file_path": file_path,
            "language": "python",
            "line_count": line_count,
            "imports": [],
            "imported_modules": [],
            "import_bindings": [],
            "chunks": [],
            "parse_error": f"SyntaxError at line {exc.lineno}: {exc.msg}",
            "parser_backend": "python-stdlib-ast",
        }

    # Walk top-level + nested function/class imports conservatively (skipping dead code isn't needed for bindings)
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".")[0]
                as_suffix = f" as {alias.asname}" if alias.asname else ""
                imports.append(f"import {alias.name}{as_suffix}")
                imported_modules.append(alias.name)
                import_bindings.append({
                    "local_name": local,
                    "module": alias.name,
                    "imported_name": None,
                    "level": 0,
                    "is_wildcard": False,
                    "is_default": False,
                    "is_require": False,
                })
        elif isinstance(node, ast.ImportFrom):
            mod_name = node.module or ""
            level = int(node.level or 0)
            mod_display = ("." * level) + mod_name
            names_display = ", ".join(
                f"{a.name} as {a.asname}" if a.asname else a.name for a in node.names
            )
            imports.append(f"from {mod_display} import {names_display}")
            if mod_display:
                imported_modules.append(mod_display)
            for alias in node.names:
                if alias.name == "*":
                    import_bindings.append({
                        "local_name": "*",
                        "module": mod_name,
                        "imported_name": "*",
                        "level": level,
                        "is_wildcard": True,
                        "is_default": False,
                        "is_require": False,
                    })
                else:
                    local = alias.asname or alias.name
                    import_bindings.append({
                        "local_name": local,
                        "module": mod_name,
                        "imported_name": alias.name,
                        "level": level,
                        "is_wildcard": False,
                        "is_default": False,
                        "is_require": False,
                    })

    def collect_calls(target: ast.AST, skip_nested_methods: bool = False) -> list[str]:
        found: set[str] = set()

        def walk_node(curr: ast.AST, is_root: bool = False) -> None:
            if skip_nested_methods and not is_root and isinstance(curr, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return
            if isinstance(curr, ast.Call):
                try:
                    found.add(ast.unparse(curr.func))
                except Exception:
                    pass
            for child in ast.iter_child_nodes(curr):
                walk_node(child, False)

        walk_node(target, True)
        return sorted(found)

    def extract_params(node: ast.FunctionDef | ast.AsyncFunctionDef) -> dict[str, Any]:
        pos_args = [a.arg for a in node.args.args if a.arg not in {"self", "cls"}]
        defaults_count = len(node.args.defaults)
        required_pos = pos_args[: max(0, len(pos_args) - defaults_count)]
        kwonly_required = [
            a.arg
            for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults)
            if d is None
        ]
        return {
            "total_positional": len(pos_args),
            "required_positional": len(required_pos),
            "has_vararg": node.args.vararg is not None,
            "has_kwarg": node.args.kwarg is not None,
            "param_names": pos_args,
            "required_kwonly": kwonly_required,
        }

    def make_chunk(node: ast.AST, name: str, sym_type: str, skip_nested_methods: bool = False) -> dict[str, Any]:
        start_line = max(1, int(getattr(node, "lineno", 1)))
        raw_end = int(getattr(node, "end_lineno", start_line) or start_line)
        end_line = max(start_line, min(max(1, line_count), raw_end))
        snippet = "\n".join(lines[start_line - 1 : end_line])
        sig = lines[start_line - 1].strip() if 0 <= start_line - 1 < len(lines) else ""
        doc = ""
        params_meta: dict[str, Any] = {}
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)):
            raw_doc = ast.get_docstring(node) or ""
            doc = raw_doc.strip().splitlines()[0] if raw_doc.strip() else ""
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            params_meta = extract_params(node)
        return {
            "chunk_id": f"{file_path}::{name}::{start_line}",
            "file_path": file_path,
            "language": "python",
            "symbol_name": name,
            "symbol_type": sym_type,
            "start_line": start_line,
            "end_line": end_line,
            "commit_sha": commit_sha,
            "signature": sig[:180],
            "docstring": doc[:180],
            "imports": imports,
            "calls": collect_calls(node, skip_nested_methods=skip_nested_methods),
            "params": params_meta,
            "code": snippet,
            "parser_backend": "python-stdlib-ast",
        }

    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            chunks.append(make_chunk(node, node.name, "class", skip_nested_methods=True))
            for item in node.body:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    chunks.append(make_chunk(item, f"{node.name}.{item.name}", "method"))
        elif isinstance(node, ast.AsyncFunctionDef):
            chunks.append(make_chunk(node, node.name, "async_function"))
        elif isinstance(node, ast.FunctionDef):
            chunks.append(make_chunk(node, node.name, "function"))

    if not chunks and source.strip():
        chunks.append(make_chunk(tree, "<module>", "module"))

    return {
        "file_path": file_path,
        "language": "python",
        "line_count": line_count,
        "imports": imports,
        "imported_modules": sorted(set(imported_modules)),
        "import_bindings": import_bindings,
        "chunks": chunks,
        "parse_error": None,
        "parser_backend": "python-stdlib-ast",
    }


def _posix_dirname(file_path: str) -> str:
    parts = file_path.replace("\\", "/").split("/")
    return "/".join(parts[:-1])


def _posix_normjoin(base_dir: str, rel: str) -> str:
    parts = [p for p in (base_dir.split("/") if base_dir else []) if p]
    for seg in rel.replace("\\", "/").split("/"):
        if not seg or seg == ".":
            continue
        if seg == "..":
            if parts:
                parts.pop()
            else:
                return ""
        else:
            parts.append(seg)
    return "/".join(parts)


def _resolve_python_module(
    source_file: str,
    module: str,
    level: int,
    indexed_files_set: set[str],
    imported_name: str | None = None,
) -> str | None:
    """Strictly resolve a Python import/from-import to an actual indexed file path."""
    base_dir = _posix_dirname(source_file)
    candidates: list[str] = []

    if level > 0:
        # Relative import: level=1 -> same dir, level=2 -> parent dir, etc.
        parts = [p for p in (base_dir.split("/") if base_dir else []) if p]
        ascend = level - 1
        if ascend > len(parts):
            return None
        anchor = "/".join(parts[: len(parts) - ascend])
        mod_rel = module.replace(".", "/") if module else ""
        if mod_rel:
            prefix = f"{anchor}/{mod_rel}" if anchor else mod_rel
            candidates.extend([f"{prefix}.py", f"{prefix}/__init__.py"])
        if imported_name and imported_name != "*":
            sub = f"{mod_rel}/{imported_name}" if mod_rel else imported_name
            prefix2 = f"{anchor}/{sub}" if anchor else sub
            candidates.extend([f"{prefix2}.py", f"{prefix2}/__init__.py"])
    else:
        if not module:
            return None
        mod_rel = module.replace(".", "/")
        # Exact path from repo root
        candidates.extend([f"{mod_rel}.py", f"{mod_rel}/__init__.py"])
        # Same directory sibling import (e.g., `from billing import charge_customer` inside `src/api/`)
        if base_dir:
            candidates.extend([f"{base_dir}/{mod_rel}.py", f"{base_dir}/{mod_rel}/__init__.py"])
        # Also allow `from pkg import submod` resolving to `pkg/submod.py`
        if imported_name and imported_name != "*":
            candidates.append(f"{mod_rel}/{imported_name}.py")
            candidates.append(f"{mod_rel}/{imported_name}/__init__.py")
            if base_dir:
                candidates.append(f"{base_dir}/{mod_rel}/{imported_name}.py")
                candidates.append(f"{base_dir}/{mod_rel}/{imported_name}/__init__.py")
        # Support common `src/` package roots strictly (e.g., `codesarthi/src/indexer/parser.py`)
        if mod_rel.startswith("src/"):
            for fp in indexed_files_set:
                if fp.endswith(f"/{mod_rel}.py") or fp.endswith(f"/{mod_rel}/__init__.py"):
                    return fp
        elif "/" not in mod_rel and "." not in module:
            # Bare single-segment import: match only exact root file or same-dir sibling (already checked above)
            pass

    for cand in candidates:
        if cand in indexed_files_set:
            return cand
    return None


def _resolve_jsts_module(
    source_file: str,
    specifier: str,
    indexed_files_set: set[str],
) -> str | None:
    """Strictly resolve a relative JS/TS import/require specifier to an actual indexed file."""
    if not specifier.startswith("."):
        # Ignore external packages (react, express, axios, etc.)
        return None
    base_dir = _posix_dirname(source_file)
    joined = _posix_normjoin(base_dir, specifier)
    if not joined:
        return None
    exts = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts")
    candidates = [joined]
    for ext in exts:
        candidates.append(f"{joined}{ext}")
    for ext in exts:
        candidates.append(f"{joined}/index{ext}")
    for cand in candidates:
        if cand in indexed_files_set:
            return cand
    return None


def _resolve_java_module(
    module: str,
    indexed_files_set: set[str],
) -> str | None:
    """Strictly resolve a Java package/class import to an actual indexed .java file."""
    cleaned = module.strip().rstrip(".*").strip(".")
    if not cleaned:
        return None
    parts = cleaned.split(".")
    suffixes = [f"{'/'.join(parts)}.java"]
    # Static member import (e.g. com.example.Util.format -> com/example/Util.java)
    if len(parts) > 1:
        suffixes.append(f"{'/'.join(parts[:-1])}.java")
    for suffix in suffixes:
        if suffix in indexed_files_set:
            return suffix
        tail = f"/{suffix}"
        for fp in indexed_files_set:
            if fp.endswith(tail):
                return fp
    return None


def _resolve_go_module(
    source_file: str,
    module: str,
    indexed_files_set: set[str],
) -> str | None:
    """Strictly resolve a Go import path to an indexed .go file in the matching repo package dir."""
    mod = module.strip().strip("/")
    if not mod or "/" not in mod:
        return None
    go_files = [fp for fp in indexed_files_set if fp.endswith(".go") and fp != source_file]
    if not go_files:
        return None
    # Match exact repo directory or longest suffix matching module path (e.g. github.com/org/repo/pkg/auth -> pkg/auth)
    segs = mod.split("/")
    for start in range(len(segs)):
        rel_dir = "/".join(segs[start:])
        if not rel_dir:
            continue
        matches = sorted(
            fp for fp in go_files
            if _posix_dirname(fp) == rel_dir or _posix_dirname(fp).endswith(f"/{rel_dir}")
        )
        if matches:
            return matches[0]
        # Avoid matching unrelated single-segment stdlib-like tail names
        if start == len(segs) - 2:
            break
    return None


def _resolve_rust_module(
    source_file: str,
    module: str,
    indexed_files_set: set[str],
) -> str | None:
    """Strictly resolve a Rust `use` path (crate::, super::, self::) to an indexed .rs file."""
    raw = module.strip().split("{", 1)[0].rstrip(":*").strip()
    if not raw:
        return None
    base_dir = _posix_dirname(source_file)
    prefixes: list[str] = []
    if raw.startswith("crate::"):
        rel = raw[len("crate::"):].replace("::", "/")
        prefixes.extend([rel, f"src/{rel}"])
    elif raw.startswith("self::"):
        rel = raw[len("self::"):].replace("::", "/")
        prefixes.append(_posix_normjoin(base_dir, rel))
    elif raw.startswith("super::"):
        rest = raw
        anchor = base_dir
        while rest.startswith("super::"):
            rest = rest[len("super::"):]
            anchor = _posix_dirname(anchor)
        rel = rest.replace("::", "/")
        prefixes.append(_posix_normjoin(anchor, rel))
    else:
        return None

    for pref in prefixes:
        if not pref:
            continue
        parts = pref.split("/")
        for cand_base in [pref, "/".join(parts[:-1]) if len(parts) > 1 else ""]:
            if not cand_base:
                continue
            for cand in (f"{cand_base}.rs", f"{cand_base}/mod.rs"):
                if cand in indexed_files_set:
                    return cand
    return None


def _resolve_c_include(
    source_file: str,
    include_path: str,
    indexed_files_set: set[str],
) -> str | None:
    """Strictly resolve a C/C++ #include header/source path to an actual indexed file."""
    inc = include_path.strip().replace("\\", "/")
    if not inc:
        return None
    base_dir = _posix_dirname(source_file)
    candidates = [
        _posix_normjoin(base_dir, inc),
        inc,
        f"include/{inc}",
        f"src/{inc}",
    ]
    for cand in candidates:
        if cand and cand in indexed_files_set:
            return cand
    return None


def build_dependency_graph(
    files_meta: list[dict[str, Any]],
    chunks: list[dict[str, Any]],
) -> dict[str, Any]:
    """Construct a genuine, scope- and import-verified dependency & call graph.

    Never generates artificial cross-file edges by matching bare short names globally.
    Every edge records its resolution rule:
      - imported_module       (file -> file)
      - same_file             (symbol -> symbol within the same file)
      - self_method           (method -> sibling method on self/cls/this in same class)
      - imported_symbol       (symbol -> symbol explicitly imported from resolved repo file)
      - imported_module_attr  (symbol -> mod.fn where mod is an explicitly imported repo file)
    """
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    edge_keys: set[tuple[str, str, str]] = set()

    indexed_files_set = {fm["file_path"] for fm in files_meta}
    file_lang = {fm["file_path"]: fm["language"] for fm in files_meta}

    # Index symbols strictly per file: file_path -> { symbol_name -> chunk_id }
    file_symbols: dict[str, dict[str, str]] = {}
    file_default_symbol: dict[str, str] = {}

    for fm in files_meta:
        fp = fm["file_path"]
        nodes.append({
            "id": f"file:{fp}",
            "label": Path(fp).name,
            "file_path": fp,
            "type": "file",
            "language": fm["language"],
            "line_count": fm.get("line_count", 0),
            "parser_backend": fm.get("parser_backend", "unknown"),
        })
        file_symbols[fp] = {}

    for ch in chunks:
        cid = ch["chunk_id"]
        fp = ch["file_path"]
        nodes.append({
            "id": cid,
            "label": ch["symbol_name"],
            "file_path": fp,
            "type": ch["symbol_type"],
            "language": ch.get("language", file_lang.get(fp, "text")),
            "start_line": ch["start_line"],
            "end_line": ch["end_line"],
            "signature": ch.get("signature", ""),
            "docstring": ch.get("docstring", ""),
            "commit_sha": ch.get("commit_sha", ""),
            "parser_backend": ch.get("parser_backend", "unknown"),
        })
        sym_map = file_symbols.setdefault(fp, {})
        sym_map[ch["symbol_name"]] = cid
        if ch.get("symbol_name") == "default" or ch.get("exported"):
            if fp not in file_default_symbol and ch["symbol_type"] != "module":
                file_default_symbol[fp] = cid
            elif ch.get("symbol_name") == "default":
                file_default_symbol[fp] = cid

    def add_edge(src: str, dst: str, edge_type: str, label: str, resolution: str) -> None:
        if src == dst:
            return
        key = (src, dst, edge_type)
        if key not in edge_keys:
            edge_keys.add(key)
            edges.append({
                "source": src,
                "target": dst,
                "edge_type": edge_type,
                "label": label,
                "resolution": resolution,
            })

    # Per-file resolved import bindings:
    # file_path -> { local_name -> (target_file_path, imported_name_or_none, is_default, is_wildcard) }
    resolved_bindings: dict[str, dict[str, tuple[str, str | None, bool, bool]]] = {}

    for fm in files_meta:
        fp = fm["file_path"]
        lang = fm["language"]
        src_file_node = f"file:{fp}"
        local_map: dict[str, tuple[str, str | None, bool, bool]] = {}
        wildcard_targets: list[str] = []

        for binding in fm.get("import_bindings", []):
            mod = str(binding.get("module") or "")
            level = int(binding.get("level") or 0)
            imp_name = binding.get("imported_name")
            local_name = str(binding.get("local_name") or "")
            is_default = bool(binding.get("is_default"))
            is_wildcard = bool(binding.get("is_wildcard"))

            if lang == "python":
                target_fp = _resolve_python_module(fp, mod, level, indexed_files_set, imp_name)
            elif lang in {"javascript", "typescript"}:
                target_fp = _resolve_jsts_module(fp, mod, indexed_files_set)
            elif lang == "java":
                target_fp = _resolve_java_module(mod, indexed_files_set)
            elif lang == "go":
                target_fp = _resolve_go_module(fp, mod, indexed_files_set)
            elif lang == "rust":
                target_fp = _resolve_rust_module(fp, mod, indexed_files_set)
            elif lang in {"c", "cpp"}:
                target_fp = _resolve_c_include(fp, mod, indexed_files_set)
            else:
                target_fp = None

            if not target_fp or target_fp == fp:
                continue

            add_edge(src_file_node, f"file:{target_fp}", "imports", mod or target_fp, "imported_module")

            if is_wildcard and local_name == "*":
                wildcard_targets.append(target_fp)
            elif local_name:
                local_map[local_name] = (target_fp, imp_name, is_default, is_wildcard)

        # Side-effect imports / bare module strings not already covered by bindings
        for mod in fm.get("imported_modules", []):
            if lang == "python":
                leading_dots = len(mod) - len(mod.lstrip("."))
                clean_mod = mod.lstrip(".")
                target_fp = _resolve_python_module(fp, clean_mod, leading_dots, indexed_files_set)
            elif lang in {"javascript", "typescript"}:
                target_fp = _resolve_jsts_module(fp, mod, indexed_files_set)
            elif lang == "java":
                target_fp = _resolve_java_module(mod, indexed_files_set)
            elif lang == "go":
                target_fp = _resolve_go_module(fp, mod, indexed_files_set)
            elif lang == "rust":
                target_fp = _resolve_rust_module(fp, mod, indexed_files_set)
            elif lang in {"c", "cpp"}:
                target_fp = _resolve_c_include(fp, mod, indexed_files_set)
            else:
                target_fp = None
            if target_fp and target_fp != fp:
                add_edge(src_file_node, f"file:{target_fp}", "imports", mod, "imported_module")

        resolved_bindings[fp] = local_map
        if wildcard_targets:
            fm["_wildcard_targets"] = wildcard_targets

    wildcard_by_file = {fm["file_path"]: fm.get("_wildcard_targets", []) for fm in files_meta}

    # Resolve call edges strictly via scope & explicit imports
    for ch in chunks:
        src = ch["chunk_id"]
        fp = ch["file_path"]
        sym_name = ch["symbol_name"]
        enclosing_class = sym_name.split(".")[0] if ch["symbol_type"] == "method" and "." in sym_name else None
        same_file = file_symbols.get(fp, {})
        bindings = resolved_bindings.get(fp, {})

        for raw_call in ch.get("calls", []):
            # 1. Enclosing class self.x / cls.x / this.x
            if enclosing_class and raw_call.startswith(("self.", "cls.", "this.")):
                attr = raw_call.split(".", 1)[1].split(".")[0]
                target_id = same_file.get(f"{enclosing_class}.{attr}")
                if target_id:
                    add_edge(src, target_id, "calls", raw_call, "self_method")
                continue

            parts = raw_call.split(".")
            head = parts[0]

            # 2. Bare symbol call (foo() or JSX <Component />)
            if len(parts) == 1:
                # 2a. Explicit same-file definition
                if head in same_file:
                    add_edge(src, same_file[head], "calls", raw_call, "same_file")
                    continue
                # 2b. Explicitly imported symbol from a resolved repo file
                if head in bindings:
                    target_fp, imp_name, is_default, _is_wc = bindings[head]
                    target_syms = file_symbols.get(target_fp, {})
                    dst = None
                    if imp_name and imp_name in target_syms:
                        dst = target_syms[imp_name]
                    elif is_default and target_fp in file_default_symbol:
                        dst = file_default_symbol[target_fp]
                    elif head in target_syms:
                        dst = target_syms[head]
                    if dst:
                        add_edge(src, dst, "calls", raw_call, "imported_symbol")
                    continue
                # 2c. Python `from mod import *` explicit wildcard target
                for wt in wildcard_by_file.get(fp, []):
                    target_syms = file_symbols.get(wt, {})
                    if head in target_syms:
                        add_edge(src, target_syms[head], "calls", raw_call, "imported_symbol")
                        break
                continue

            # 3. Dotted call (e.g., mod.helper(), ClassName.method(), obj.method())
            second = parts[1]
            # 3a. Same-file class method / static method
            if raw_call in same_file:
                add_edge(src, same_file[raw_call], "calls", raw_call, "same_file")
                continue
            pair_name = f"{head}.{second}"
            if pair_name in same_file:
                add_edge(src, same_file[pair_name], "calls", raw_call, "same_file")
                continue
            # 3b. Imported module or class attribute call
            if head in bindings:
                target_fp, imp_name, _is_default, is_wc = bindings[head]
                target_syms = file_symbols.get(target_fp, {})
                if second in target_syms:
                    add_edge(src, target_syms[second], "calls", raw_call, "imported_module_attr")
                elif imp_name and f"{imp_name}.{second}" in target_syms:
                    add_edge(src, target_syms[f"{imp_name}.{second}"], "calls", raw_call, "imported_symbol")
                elif is_wc and second in target_syms:
                    add_edge(src, target_syms[second], "calls", raw_call, "imported_module_attr")
                elif head in target_syms and second in target_syms:
                    add_edge(src, target_syms[second], "calls", raw_call, "imported_module_attr")
                continue

    return {"nodes": nodes, "edges": edges}


def handle_index(payload: dict[str, Any]) -> dict[str, Any]:
    """Incrementally index repository files (Python AST + optional preparsed JS/TS AST)."""
    t0 = time.monotonic()
    commit_sha = str(payload.get("commit_sha") or "HEAD")
    raw_files: dict[str, str] = payload.get("files") or {}
    preparsed_list: list[dict[str, Any]] = payload.get("preparsed_files") or []
    existing_hashes: dict[str, str] = payload.get("existing_hashes") or {}
    existing_chunks: list[dict[str, Any]] = payload.get("existing_chunks") or []
    existing_files_meta: list[dict[str, Any]] = payload.get("existing_files_meta") or []
    removed_explicit: set[str] = set(payload.get("removed_files") or [])
    ignored_folders = set(
        payload.get("ignored_folders")
        or [".git", ".venv", "venv", "__pycache__", "node_modules", "dist", "build"]
    )

    chunks_by_file: dict[str, list[dict[str, Any]]] = {}
    for ch in existing_chunks:
        chunks_by_file.setdefault(ch["file_path"], []).append(ch)
    meta_by_file: dict[str, dict[str, Any]] = {
        m["file_path"]: m for m in existing_files_meta if m.get("file_path")
    }
    preparsed_by_file: dict[str, dict[str, Any]] = {
        p["file_path"]: p for p in preparsed_list if p.get("file_path")
    }

    updated_files: list[str] = []
    unchanged_files: list[str] = []
    skipped_files: list[str] = []
    removed_files: list[str] = []
    new_hashes: dict[str, str] = {}
    files_meta: list[dict[str, Any]] = []
    all_chunks: list[dict[str, Any]] = []
    parse_errors: list[dict[str, str]] = []
    languages: Counter[str] = Counter()
    backends: Counter[str] = Counter()

    valid_paths: set[str] = set()
    all_input_paths = sorted(set(raw_files.keys()) | set(preparsed_by_file.keys()))

    for rel_path in all_input_paths:
        if rel_path in removed_explicit:
            continue
        parts = set(Path(rel_path).parts)
        if parts & ignored_folders:
            continue
        valid_paths.add(rel_path)

        # Case A: Preparsed file from Node (Tree-sitter WASM or @babel/parser fallback)
        if rel_path in preparsed_by_file:
            parsed = preparsed_by_file[rel_path]
            lang = str(parsed.get("language") or detect_language(rel_path))
            h = str(parsed.get("sha256") or sha256_text(raw_files.get(rel_path, "")))
            backend = str(parsed.get("parser_backend") or "tree-sitter")
            languages[lang] += 1
            backends[backend] += 1
            new_hashes[rel_path] = h

            err = parsed.get("parse_error")
            if err:
                parse_errors.append({"file_path": rel_path, "error": str(err)})
            file_chunks = parsed.get("chunks") or []
            all_chunks.extend(file_chunks)
            updated_files.append(rel_path)
            files_meta.append({
                "file_path": rel_path,
                "language": lang,
                "sha256": h,
                "line_count": int(parsed.get("line_count") or 0),
                "imported_modules": parsed.get("imported_modules") or [],
                "import_bindings": parsed.get("import_bindings") or [],
                "chunk_count": len(file_chunks),
                "parse_error": str(err) if err else None,
                "parser_backend": backend,
            })
            continue

        content = raw_files.get(rel_path, "")
        lang = detect_language(rel_path)
        languages[lang] += 1
        h = sha256_text(content)
        new_hashes[rel_path] = h

        # Reuse cached AST & import bindings when SHA-256 unchanged (incremental refresh)
        if (
            existing_hashes.get(rel_path) == h
            and rel_path in meta_by_file
            and meta_by_file[rel_path].get("import_bindings") is not None
            and (rel_path in chunks_by_file or meta_by_file[rel_path].get("chunk_count") == 0)
        ):
            unchanged_files.append(rel_path)
            skipped_files.append(rel_path)
            reused_chunks = chunks_by_file.get(rel_path, [])
            reused_meta = dict(meta_by_file[rel_path])
            reused_meta["sha256"] = h
            all_chunks.extend(reused_chunks)
            files_meta.append(reused_meta)
            backends[str(reused_meta.get("parser_backend") or "cached")] += 1
            if reused_meta.get("parse_error"):
                parse_errors.append({"file_path": rel_path, "error": str(reused_meta["parse_error"])})
            continue

        if lang != "python":
            skipped_files.append(rel_path)
            files_meta.append({
                "file_path": rel_path,
                "language": lang,
                "sha256": h,
                "line_count": len(content.splitlines()),
                "imported_modules": [],
                "import_bindings": [],
                "chunk_count": 0,
                "parse_error": None,
                "parser_backend": "none",
            })
            continue

        parsed = parse_python_source(rel_path, content, commit_sha)
        backends["python-stdlib-ast"] += 1
        if parsed["parse_error"]:
            parse_errors.append({"file_path": rel_path, "error": parsed["parse_error"]})
        all_chunks.extend(parsed["chunks"])
        updated_files.append(rel_path)
        files_meta.append({
            "file_path": rel_path,
            "language": "python",
            "sha256": h,
            "line_count": parsed["line_count"],
            "imported_modules": parsed["imported_modules"],
            "import_bindings": parsed["import_bindings"],
            "chunk_count": len(parsed["chunks"]),
            "parse_error": parsed["parse_error"],
            "parser_backend": "python-stdlib-ast",
        })

    for old_fp in sorted((set(existing_hashes.keys()) | removed_explicit) - valid_paths):
        removed_files.append(old_fp)

    graph = build_dependency_graph(files_meta, all_chunks)

    # Strip internal helper key before returning
    clean_files_meta = []
    for fm in files_meta:
        fm_copy = {k: v for k, v in fm.items() if not k.startswith("_")}
        clean_files_meta.append(fm_copy)

    total_functions = sum(
        1 for c in all_chunks if c["symbol_type"] in {"function", "async_function", "method"}
    )
    total_classes = sum(
        1 for c in all_chunks if c["symbol_type"] in {"class", "interface", "struct", "enum", "record"}
    )
    supported_files_count = sum(
        1 for fm in clean_files_meta if fm["language"] in SUPPORTED_CODE_LANGUAGES
    )
    parsed_files_count = sum(
        1
        for fm in clean_files_meta
        if fm["language"] in SUPPORTED_CODE_LANGUAGES and not fm.get("parse_error")
    )

    backend_labels = [k for k in sorted(backends.keys()) if k not in {"none", "cached"}]
    parser_summary = ", ".join(backend_labels) if backend_labels else "python-stdlib-ast"

    # Persist local vector index (FAISS CPU when installed, float32 dense cosine fallback otherwise)
    vector_index_summary: dict[str, Any] | None = None
    repo_id = str(payload.get("repository_id") or "").strip()
    index_dir = str(payload.get("index_dir") or "").strip()
    if repo_id and index_dir and SAFE_REPO_ID_RE.match(repo_id):
        try:
            vidx = LocalVectorIndex(index_dir, repo_id, dimension=VECTOR_DIM)
            vector_index_summary = vidx.sync_chunks(all_chunks)
        except Exception as exc:
            vector_index_summary = {
                "repository_id": repo_id,
                "error": str(exc),
                "faiss_available": FAISS_AVAILABLE,
                "vector_count": 0,
            }

    return {
        "commit_sha": commit_sha,
        "duration_ms": round((time.monotonic() - t0) * 1000, 1),
        "updated_files": updated_files,
        "unchanged_files": unchanged_files,
        "skipped_files": skipped_files,
        "removed_files": removed_files,
        "file_hashes": new_hashes,
        "files": clean_files_meta,
        "chunks": all_chunks,
        "graph": graph,
        "languages": dict(languages),
        "parse_errors": parse_errors,
        "parser_backends": backend_labels,
        "vector_index": vector_index_summary,
        "graph_backend": "networkx" if NETWORKX_AVAILABLE else "stdlib-bfs (networkx not installed in host)",
        "stats": {
            "total_files": len(clean_files_meta),
            "supported_files": supported_files_count,
            "parsed_files": parsed_files_count,
            "failed_files": len(parse_errors),
            "python_files": languages.get("python", 0),
            "total_chunks": len(all_chunks),
            "total_functions": total_functions,
            "total_classes": total_classes,
            "graph_nodes": len(graph["nodes"]),
            "graph_edges": len(graph["edges"]),
        },
        "parser_backend": parser_summary,
    }


def parse_diff_changed_lines(diff_text: str) -> dict[str, list[int]]:
    changed: dict[str, list[int]] = {}
    current_file: str | None = None
    new_line_no = 0
    for raw in diff_text.splitlines():
        fm = DIFF_FILE_RE.match(raw)
        if fm:
            cand = fm.group(1).strip()
            current_file = None if cand == "/dev/null" else cand
            if current_file:
                changed.setdefault(current_file, [])
            continue
        hm = DIFF_HUNK_RE.match(raw)
        if hm:
            new_line_no = int(hm.group(1))
            continue
        if current_file is None:
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            changed[current_file].append(new_line_no)
            new_line_no += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            changed[current_file].append(max(1, new_line_no))
        elif raw.startswith(" ") or raw == "":
            new_line_no += 1
    return changed


def tfidf_similarity(query: str, docs: list[str]) -> list[float]:
    q_tokens = [t.lower() for t in TOKEN_RE.findall(query)]
    if not q_tokens or not docs:
        return [0.0] * len(docs)
    doc_tokens_list = [[t.lower() for t in TOKEN_RE.findall(d)] for d in docs]
    n_docs = len(docs) + 1
    df: Counter[str] = Counter()
    for tks in [q_tokens] + doc_tokens_list:
        for tok in set(tks):
            df[tok] += 1

    def vec(tokens: list[str]) -> dict[str, float]:
        tf = Counter(tokens)
        return {k: (1 + math.log(v)) * math.log((n_docs + 1) / (df[k] + 1) + 1) for k, v in tf.items()}

    qv = vec(q_tokens)
    qn = math.sqrt(sum(v * v for v in qv.values())) or 1.0
    scores: list[float] = []
    for tks in doc_tokens_list:
        dv = vec(tks)
        dn = math.sqrt(sum(v * v for v in dv.values())) or 1.0
        dot = sum(val * dv.get(key, 0.0) for key, val in qv.items())
        scores.append(round(dot / (qn * dn), 4))
    return scores


def _graph_neighbors_bfs(
    graph: dict[str, Any],
    seed_ids: list[str],
    max_hops: int = 2,
) -> list[tuple[str, str, float]]:
    """Traverse call graph using NetworkX DiGraph when installed, else stdlib BFS."""
    if not seed_ids:
        return []

    results: list[tuple[str, str, float]] = []
    visited: set[str] = set(seed_ids)

    if NETWORKX_AVAILABLE:
        dg = nx.DiGraph()
        for node in graph.get("nodes", []):
            dg.add_node(node["id"])
        for edge in graph.get("edges", []):
            if edge.get("edge_type") == "calls":
                dg.add_edge(edge["source"], edge["target"])
        queue: deque[tuple[str, int]] = deque((sid, 0) for sid in seed_ids if sid in dg)
        while queue:
            curr, depth = queue.popleft()
            if depth >= max_hops:
                continue
            for nxt in dg.predecessors(curr):
                if nxt not in visited:
                    visited.add(nxt)
                    results.append((nxt, f"{depth + 1}-hop caller", round(1.0 - depth * 0.2, 3)))
                    queue.append((nxt, depth + 1))
            for nxt in dg.successors(curr):
                if nxt not in visited:
                    visited.add(nxt)
                    results.append((nxt, f"{depth + 1}-hop callee", round(0.9 - depth * 0.2, 3)))
                    queue.append((nxt, depth + 1))
        return results

    out_adj: dict[str, list[str]] = {}
    in_adj: dict[str, list[str]] = {}
    for edge in graph.get("edges", []):
        if edge.get("edge_type") == "calls":
            out_adj.setdefault(edge["source"], []).append(edge["target"])
            in_adj.setdefault(edge["target"], []).append(edge["source"])

    queue = deque((sid, 0) for sid in seed_ids)
    while queue:
        curr, depth = queue.popleft()
        if depth >= max_hops:
            continue
        for nxt in in_adj.get(curr, []):
            if nxt not in visited:
                visited.add(nxt)
                results.append((nxt, f"{depth + 1}-hop caller", round(1.0 - depth * 0.2, 3)))
                queue.append((nxt, depth + 1))
        for nxt in out_adj.get(curr, []):
            if nxt not in visited:
                visited.add(nxt)
                results.append((nxt, f"{depth + 1}-hop callee", round(0.9 - depth * 0.2, 3)))
                queue.append((nxt, depth + 1))
    return results


def retrieve_context(
    diff_text: str,
    chunks: list[dict[str, Any]],
    graph: dict[str, Any],
    strategy: str,
    max_tokens: int,
    repository_id: str | None = None,
    index_dir: str | None = None,
) -> dict[str, Any]:
    diff_tokens = count_tokens(diff_text)
    budget = max(0, max_tokens - diff_tokens - 160)
    chunk_map = {c["chunk_id"]: c for c in chunks}
    changed_map = parse_diff_changed_lines(diff_text)
    changed_files = set(changed_map.keys())

    # Identify seed chunks overlapping changed lines
    seed_ids: list[str] = []
    for ch in chunks:
        lines = changed_map.get(ch["file_path"])
        if lines and any(ch["start_line"] <= ln <= ch["end_line"] for ln in lines):
            seed_ids.append(ch["chunk_id"])
    if not seed_ids:
        for ch in chunks:
            if ch["file_path"] in changed_files:
                seed_ids.append(ch["chunk_id"])

    ranked: list[tuple[dict[str, Any], str, float, int | None]] = []
    seen: set[str] = set()
    graph_backend = "networkx" if NETWORKX_AVAILABLE else "stdlib-bfs (networkx not installed in host)"
    vector_backend = "unused"

    if strategy in {"graph", "combined"} and seed_ids:
        for nid, reason, score in _graph_neighbors_bfs(graph, seed_ids, max_hops=2):
            if nid in chunk_map and nid not in seen:
                ranked.append((chunk_map[nid], reason, score, None))
                seen.add(nid)
        for sid in seed_ids:
            if sid not in seen and sid in chunk_map:
                ranked.append((chunk_map[sid], "enclosing symbol", 0.85, None))
                seen.add(sid)

    if strategy in {"similarity", "combined"} and chunks:
        vector_hits: list[dict[str, Any]] = []
        used_persisted = False

        if repository_id and index_dir and SAFE_REPO_ID_RE.match(repository_id):
            try:
                vidx = LocalVectorIndex(index_dir, repository_id, dimension=VECTOR_DIM)
                if vidx.load():
                    excl = changed_files if strategy == "similarity" else set()
                    vector_hits = vidx.search(diff_text, top_k=12, exclude_files=excl)
                    vector_backend = vidx.backend
                    used_persisted = True
            except Exception:
                used_persisted = False

        if not used_persisted:
            # Real in-memory dense cosine vector search over L2-normalized 384-dim float32 vectors
            q_vec = embed_text_vector(diff_text, VECTOR_DIM)
            scored_pairs: list[tuple[dict[str, Any], float]] = []
            for ch in chunks:
                if strategy == "similarity" and ch["file_path"] in changed_files:
                    continue
                c_vec = embed_text_vector(_chunk_text_for_embedding(ch), VECTOR_DIM)
                sc = sum(a * b for a, b in zip(q_vec, c_vec))
                scored_pairs.append((ch, sc))
            scored_pairs.sort(key=lambda pair: pair[1], reverse=True)
            vector_backend = (
                "faiss-cpu (in-memory)"
                if FAISS_AVAILABLE
                else "local-dense-cosine (in-memory; no persisted index)"
            )
            for ch, sc in scored_pairs[:12]:
                vector_hits.append({
                    "chunk_id": ch["chunk_id"],
                    "embedding_id": None,
                    "score": round(sc, 4),
                })

        reason_prefix = "faiss similarity" if FAISS_AVAILABLE else "dense vector similarity"
        for hit in vector_hits:
            cid = hit["chunk_id"]
            score = float(hit["score"])
            if cid in seen or score <= 0.05 or cid not in chunk_map:
                continue
            ranked.append((chunk_map[cid], f"{reason_prefix} ({score:.2f})", score, hit.get("embedding_id")))
            seen.add(cid)

    selected: list[dict[str, Any]] = []
    used_retrieved = 0
    for ch, reason, score, embedding_id in ranked:
        tok = count_tokens(ch["code"]) + 18
        if used_retrieved + tok > budget:
            continue
        item: dict[str, Any] = {
            "chunk_id": ch["chunk_id"],
            "file_path": ch["file_path"],
            "symbol_name": ch["symbol_name"],
            "symbol_type": ch["symbol_type"],
            "start_line": ch["start_line"],
            "end_line": ch["end_line"],
            "reason": reason,
            "score": round(score, 3),
            "tokens": tok,
        }
        if embedding_id is not None:
            item["embedding_id"] = embedding_id
        selected.append(item)
        used_retrieved += tok

    return {
        "strategy": strategy,
        "max_tokens": max_tokens,
        "diff_tokens": diff_tokens,
        "retrieved_tokens": used_retrieved,
        "total_tokens": min(max_tokens, diff_tokens + used_retrieved + 140),
        "vector_backend": vector_backend,
        "graph_backend": graph_backend,
        "chunks": selected,
    }


def analyze_code_defects(
    files: dict[str, str],
    diff_text: str,
    chunks: list[dict[str, Any]],
    retrieved_chunk_ids: set[str],
    strategy: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run honest AST-based checks and cross-file call-graph signature checks."""
    changed_map = parse_diff_changed_lines(diff_text)
    target_files = list(changed_map.keys()) if changed_map else list(files.keys())
    raw_findings: list[dict[str, Any]] = []
    tool_status: list[dict[str, Any]] = []

    # Check if optional Ruff or Bandit binaries are available
    ruff_bin = shutil.which("ruff")
    bandit_bin = shutil.which("bandit")
    tool_status.append({"tool": "ruff", "available": bool(ruff_bin)})
    tool_status.append({"tool": "bandit", "available": bool(bandit_bin)})

    # Build function signature index for cross-file call mismatch checks
    fn_sigs: dict[str, dict[str, Any]] = {}
    for ch in chunks:
        if ch.get("symbol_type") in {"function", "async_function"} and ch.get("params"):
            fn_sigs[ch["symbol_name"]] = {
                "file_path": ch["file_path"],
                "line": ch["start_line"],
                "signature": ch["signature"],
                "params": ch["params"],
            }

    def add_finding(
        file_path: str,
        line: int,
        issue: str,
        description: str,
        reason: str,
        severity: str,
        confidence: float,
        evidence: str,
        defect_type: str,
        suggested_fix: str,
        source: str = "dev_ast_engine",
    ) -> None:
        raw_findings.append({
            "file": file_path,
            "line": max(1, int(line)),
            "issue": issue,
            "description": description,
            "reason": reason,
            "severity": severity,
            "confidence": round(min(0.99, max(0.05, confidence)), 3),
            "evidence": evidence.strip()[:220],
            "defect_type": defect_type,
            "suggested_fix": suggested_fix,
            "source": source,
        })

    # 1. Inspect changed lines in diff + full AST of modified files
    for fp in target_files:
        content = files.get(fp, "")
        if not content.strip():
            # Fallback: scan added (+) lines directly from the unified diff for unindexed/missing files
            cur_file: str | None = None
            cur_ln = 0
            for raw in diff_text.splitlines():
                gm = re.match(r"^diff --git a/.+ b/(.+)$", raw)
                if gm:
                    cand = gm.group(1).strip()
                    cur_file = None if cand == "/dev/null" else cand
                    continue
                pm = re.match(r"^\+\+\+\s+(?:b/)?(.+)$", raw)
                if pm:
                    cand = pm.group(1).strip()
                    cur_file = None if cand == "/dev/null" else cand
                    continue
                hm = DIFF_HUNK_RE.match(raw)
                if hm:
                    cur_ln = int(hm.group(1))
                    continue
                if cur_file != fp:
                    continue
                if raw.startswith("+") and not raw.startswith("+++"):
                    added_line = raw[1:].strip()
                    if added_line and not added_line.startswith(("#", "//", "/*", "*")):
                        if re.search(r"\b(?:execute|executemany|query)\s*\(", added_line, re.IGNORECASE) and (
                            re.search(r'\b[fF]("""|\'\'\'|"|\')(?:(?!\1).)*(?:SELECT|INSERT|UPDATE|DELETE)(?:(?!\1).)*\{', added_line, re.IGNORECASE)
                            or re.search(r"`[^`]*(?:SELECT|INSERT|UPDATE|DELETE)[^`]*\$\{", added_line, re.IGNORECASE)
                            or (re.search(r"\b(?:SELECT|INSERT|UPDATE|DELETE)\b", added_line, re.IGNORECASE) and re.search(r"['\"]\s*\+\s*[A-Za-z_]|[A-Za-z0-9_\)\]]\s*\+\s*['\"]", added_line))
                        ):
                            add_finding(fp, cur_ln, "SQL injection via unparameterized query construction", "Added diff line builds SQL dynamically inside an execute/query sink.", "Dynamic SQL construction lets untrusted input modify query syntax.", "critical", 0.95, added_line, "sql_injection", "Use parameterized placeholders (`?` or `%s`) and pass values separately.", "dev_ast_engine_diff")
                        if re.search(r"(?<![.\w])(?:eval|exec)\s*\(", added_line) and "ast.literal_eval" not in added_line:
                            add_finding(fp, cur_ln, "Unsafe eval()/exec() executes arbitrary code", "Added diff line calls eval() or exec() dynamically.", "Dynamic code execution enables arbitrary code injection.", "critical", 0.95, added_line, "code_injection", "Use ast.literal_eval() / JSON.parse() or an allowlist dispatch map.", "dev_ast_engine_diff")
                        if re.search(r"\bshell\s*=\s*True\b", added_line) and re.search(r"\b(?:subprocess|Popen|run|call|check_output|check_call)\b", added_line):
                            add_finding(fp, cur_ln, "subprocess invoked with shell=True", "Added diff line runs subprocess with shell=True.", "Shell execution exposes the process to command injection.", "high", 0.92, added_line, "command_injection", "Pass an argument list and set shell=False.", "dev_ast_engine_diff")
                        if re.match(r"^except\s*:\s*(?:#.*)?$", added_line):
                            add_finding(fp, cur_ln, "Bare except clause suppresses system exits", "Added diff line uses an untyped bare except: clause.", "Catches SystemExit and KeyboardInterrupt along with unexpected bugs.", "medium", 0.88, added_line, "exception_handling", "Catch a specific exception class and log or re-raise unexpected errors.", "dev_ast_engine_diff")
                        if re.search(r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,})\b", added_line) or (
                            re.search(r"""\b(?:password|passwd|api_?key|secret_?key|access_?token|private_?key)\s*[:=]\s*['"](?!changeme|example|placeholder|dummy|test|your[_-]|xxx|<)[^'"]{8,}['"]""", added_line, re.IGNORECASE)
                            and not re.search(r"\b(?:os\.getenv|os\.environ|process\.env)\b", added_line)
                        ):
                            add_finding(fp, cur_ln, "Hardcoded credential literal in source code", "Added diff line assigns a literal secret or API key value.", "Committed secrets risk disclosure via git history.", "critical", 0.93, added_line, "hardcoded_secret", "Load credentials from environment variables or a secret manager.", "dev_ast_engine_diff")
                    cur_ln += 1
                elif raw.startswith(" ") or raw == "":
                    cur_ln += 1
            continue
        if not fp.endswith(".py"):
            continue
        lines = content.splitlines()
        changed_lines = set(changed_map.get(fp, []))

        def line_relevant(ln: int) -> bool:
            return not changed_lines or any(abs(ln - cl) <= 3 for cl in changed_lines)

        try:
            tree = ast.parse(content, filename=fp)
        except SyntaxError as exc:
            add_finding(
                fp, exc.lineno or 1,
                "Python syntax error prevents parsing",
                f"ast.parse() failed with SyntaxError: {exc.msg}",
                "Modified code cannot be parsed or executed by the Python runtime.",
                "critical", 0.99,
                lines[(exc.lineno or 1) - 1] if lines and 1 <= (exc.lineno or 1) <= len(lines) else str(exc.msg),
                "syntax_error",
                "Fix the Python syntax error before merging.",
            )
            continue

        for node in ast.walk(tree):
            # Bare except
            if isinstance(node, ast.ExceptHandler) and node.type is None:
                ln = node.lineno
                if line_relevant(ln) and 1 <= ln <= len(lines):
                    add_finding(
                        fp, ln,
                        "Bare except clause suppresses system exits",
                        "An untyped except: catches KeyboardInterrupt, SystemExit, and unintended bugs.",
                        "Swallowing fatal signals hides crashes and makes debugging impossible.",
                        "medium", 0.84, lines[ln - 1],
                        "exception_handling",
                        "Catch a specific exception class (e.g., except ValueError as exc: or except Exception as exc:).",
                    )

            # Mutable default arguments
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for default in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                    if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                        ln = node.lineno
                        if line_relevant(ln) and 1 <= ln <= len(lines):
                            add_finding(
                                fp, ln,
                                "Mutable default argument shared across calls",
                                f"Function {node.name}() uses a mutable literal ({ast.unparse(default)}) as a default value.",
                                "Python evaluates default values once at definition time, causing state to leak across calls.",
                                "medium", 0.89, lines[ln - 1],
                                "mutable_default",
                                "Default to None and initialize a new list/dict/set inside the function body.",
                            )

            # Function calls: SQL injection, eval/exec, subprocess shell=True, yaml.load, open()
            if isinstance(node, ast.Call):
                ln = node.lineno
                if not line_relevant(ln) or not (1 <= ln <= len(lines)):
                    continue
                src_line = lines[ln - 1]
                fn_name = ""
                try:
                    fn_name = ast.unparse(node.func)
                except Exception:
                    continue

                if fn_name in {"eval", "exec"}:
                    add_finding(
                        fp, ln,
                        f"Unsafe {fn_name}() executes arbitrary code",
                        f"Calling {fn_name}() on dynamic expressions introduces remote code execution risk.",
                        "Untrusted input passed into dynamic evaluation compromises host security.",
                        "critical", 0.94, src_line,
                        "security_vulnerability",
                        "Use ast.literal_eval() for safe data parsing or an explicit allowlist dispatcher.",
                    )

                if fn_name.endswith("execute") and node.args:
                    first_arg = node.args[0]
                    if isinstance(first_arg, ast.JoinedStr):
                        add_finding(
                            fp, ln,
                            "Potential SQL injection via formatted query string",
                            "Query string uses an f-string directly inside execute().",
                            "Interpolating external values into SQL allows attackers to alter query logic.",
                            "critical", 0.95, src_line,
                            "security_vulnerability",
                            "Replace string interpolation with parameterized placeholders (?, %s) and a params tuple.",
                        )

                if fn_name.endswith(("Popen", "run", "call", "check_output")):
                    for kw in node.keywords:
                        if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                            add_finding(
                                fp, ln,
                                "subprocess invoked with shell=True",
                                f"{fn_name}() spawns a shell interpreter, enabling command injection.",
                                "Passing dynamic arguments through a shell risks arbitrary command execution.",
                                "high", 0.91, src_line,
                                "security_vulnerability",
                                "Pass arguments as a list and set shell=False.",
                            )

                if fn_name == "yaml.load" and not any(k.arg == "Loader" for k in node.keywords):
                    add_finding(
                        fp, ln,
                        "Unsafe yaml.load() without SafeLoader",
                        "Calling yaml.load() without Loader=SafeLoader allows arbitrary object deserialization.",
                        "Untrusted YAML input can instantiate arbitrary Python objects.",
                        "high", 0.90, src_line,
                        "security_vulnerability",
                        "Replace yaml.load(...) with yaml.safe_load(...).",
                    )

            # Unchecked dict.get(...).attr
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Call):
                if isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "get":
                    ln = node.lineno
                    if line_relevant(ln) and 1 <= ln <= len(lines):
                        add_finding(
                            fp, ln,
                            "Unchecked attribute access on Optional dict.get() result",
                            f"Result of .get() is dereferenced with .{node.attr} without verifying it is not None.",
                            "dict.get() returns None when the key is missing, causing AttributeError at runtime.",
                            "medium", 0.81, lines[ln - 1],
                            "null_handling",
                            "Guard against None or supply a safe default value (e.g., (d.get(k) or '').lower()).",
                        )

            # Hardcoded secret literals
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Name) and any(
                        tok in target.id.lower() for tok in ("password", "api_key", "secret_key", "access_token")
                    ):
                        if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str) and len(node.value.value) >= 8:
                            ln = node.lineno
                            if line_relevant(ln) and 1 <= ln <= len(lines):
                                add_finding(
                                    fp, ln,
                                    "Hardcoded credential literal in source code",
                                    f"Variable '{target.id}' is assigned a non-empty string literal.",
                                    "Committed secrets leak into git history and risk unauthorized access.",
                                    "critical", 0.93, lines[ln - 1],
                                    "security_vulnerability",
                                    "Load credentials from environment variables or a secret manager.",
                                )

        # Raw f-string SQL assigned to variable before execute()
        for ln_idx, raw_line in enumerate(lines, start=1):
            if not line_relevant(ln_idx):
                continue
            if re.search(r"""=\s*f['"]\s*(SELECT|INSERT|UPDATE|DELETE)\b""", raw_line, re.I):
                add_finding(
                    fp, ln_idx,
                    "SQL query constructed via f-string interpolation",
                    "A SQL statement is built with an f-string before execution.",
                    "Interpolating values into SQL risks injection attacks if inputs are untrusted.",
                    "critical", 0.92, raw_line,
                    "security_vulnerability",
                    "Use parameterized query placeholders instead of f-string interpolation.",
                )

    # 2. Cross-file signature mismatch check (ONLY available when graph/combined retrieval pulled caller!)
    if strategy in {"graph", "combined"}:
        # Check whether any changed file defined a function whose signature changed relative to callers
        for ch in chunks:
            if ch["chunk_id"] not in retrieved_chunk_ids and ch["file_path"] not in changed_map:
                continue
            fp = ch["file_path"]
            content = files.get(fp, "")
            if not content or not fp.endswith(".py"):
                continue
            try:
                tree = ast.parse(content, filename=fp)
            except SyntaxError:
                continue
            lines = content.splitlines()
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    try:
                        called_name = ast.unparse(node.func).split(".")[-1]
                    except Exception:
                        continue
                    sig_info = fn_sigs.get(called_name)
                    if not sig_info:
                        continue
                    # Only flag cross-file calls where either callee or caller was changed
                    if sig_info["file_path"] == fp:
                        continue
                    if sig_info["file_path"] not in changed_map and fp not in changed_map:
                        continue
                    params = sig_info["params"]
                    if params["has_vararg"] or params["has_kwarg"]:
                        continue
                    provided_pos = len(node.args)
                    provided_kw = {kw.arg for kw in node.keywords if kw.arg}
                    total_provided = provided_pos + len(provided_kw)
                    if total_provided < params["required_positional"]:
                        ln = node.lineno
                        if 1 <= ln <= len(lines):
                            add_finding(
                                fp, ln,
                                f"Cross-file call missing required argument(s) for {called_name}()",
                                (
                                    f"Call passes {total_provided} argument(s), but "
                                    f"{sig_info['file_path']}:{sig_info['line']} requires at least "
                                    f"{params['required_positional']}."
                                ),
                                "Changes to the callee signature broke this cross-file caller and will raise TypeError.",
                                "high", 0.91, lines[ln - 1],
                                "broken_dependency",
                                f"Update the call site to match `{sig_info['signature']}` or provide a default parameter.",
                            )
                    missing_kw = [k for k in params["required_kwonly"] if k not in provided_kw]
                    if missing_kw:
                        ln = node.lineno
                        if 1 <= ln <= len(lines):
                            add_finding(
                                fp, ln,
                                f"Missing required keyword argument(s) {missing_kw} for {called_name}()",
                                f"Caller omits required keyword-only parameters defined in {sig_info['file_path']}:{sig_info['line']}.",
                                "Calling without required keyword arguments raises TypeError at runtime.",
                                "high", 0.90, lines[ln - 1],
                                "broken_dependency",
                                f"Pass {', '.join(missing_kw)} explicitly or give them default values.",
                            )

    return raw_findings, tool_status


def filter_findings(
    raw_findings: list[dict[str, Any]],
    files: dict[str, str],
    diff_text: str,
    min_confidence: float,
    min_severity: str,
    require_evidence: bool = True,
    similarity_threshold: float = 0.72,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    min_rank = SEVERITY_RANK.get(min_severity, 1)
    ordered = sorted(
        raw_findings,
        key=lambda f: (SEVERITY_RANK.get(f["severity"], 1), f["confidence"]),
        reverse=True,
    )
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []

    for finding in ordered:
        if finding["confidence"] < min_confidence:
            dropped.append({**finding, "drop_reason": "below_confidence_threshold"})
            continue
        if SEVERITY_RANK.get(finding["severity"], 1) < min_rank:
            dropped.append({**finding, "drop_reason": "below_min_severity"})
            continue
        if require_evidence:
            needle = " ".join(finding["evidence"].split())
            haystack_file = " ".join(files.get(finding["file"], "").split())
            haystack_diff = " ".join(diff_text.split())
            if not needle or (needle not in haystack_file and needle not in haystack_diff):
                dropped.append({**finding, "drop_reason": "missing_code_evidence"})
                continue
        is_dup = False
        for existing in kept:
            if existing["file"] == finding["file"] and abs(existing["line"] - finding["line"]) <= 3:
                sim = difflib.SequenceMatcher(None, existing["issue"].lower(), finding["issue"].lower()).ratio()
                if sim >= similarity_threshold:
                    is_dup = True
                    break
        if is_dup:
            dropped.append({**finding, "drop_reason": "duplicate_finding"})
            continue
        kept.append(finding)

    return kept, dropped


def handle_review(payload: dict[str, Any]) -> dict[str, Any]:
    t0 = time.monotonic()
    files: dict[str, str] = payload.get("files") or {}
    diff_text: str = payload.get("diff") or ""
    chunks: list[dict[str, Any]] = payload.get("chunks") or []
    graph: dict[str, Any] = payload.get("graph") or {"nodes": [], "edges": []}
    strategy: str = payload.get("strategy") or "graph"
    max_tokens: int = int(payload.get("max_tokens") or 4096)
    min_confidence: float = float(payload.get("min_confidence") if payload.get("min_confidence") is not None else 0.65)
    min_severity: str = str(payload.get("min_severity") or "low")
    require_evidence: bool = bool(payload.get("require_evidence", True))

    repository_id: str | None = payload.get("repository_id")
    index_dir: str | None = payload.get("index_dir")

    context = retrieve_context(
        diff_text,
        chunks,
        graph,
        strategy,
        max_tokens,
        repository_id=str(repository_id) if repository_id else None,
        index_dir=str(index_dir) if index_dir else None,
    )
    retrieved_ids = {c["chunk_id"] for c in context["chunks"]}

    raw_findings, tool_status = analyze_code_defects(files, diff_text, chunks, retrieved_ids, strategy)
    kept, dropped = filter_findings(
        raw_findings, files, diff_text, min_confidence, min_severity, require_evidence
    )

    drop_summary: dict[str, int] = {}
    for d in dropped:
        r = d["drop_reason"]
        drop_summary[r] = drop_summary.get(r, 0) + 1

    provider = str(os.getenv("MODEL_PROVIDER") or "ast_only").strip().lower()
    if provider == "local_transformers":
        engine_label = "ast_only_fallback (Qwen2.5-Coder QLoRA adapter not attached to this container)"
    elif provider == "vllm":
        engine_label = "ast_only_fallback (optional vLLM endpoint not attached)"
    else:
        engine_label = "ast_only_engine (zero-cost deterministic AST; fine-tuned Qwen2.5-Coder not yet connected)"

    return {
        "engine_label": engine_label,
        "model_provider": provider,
        "strategy": strategy,
        "context": context,
        "raw_count": len(raw_findings),
        "kept_findings": kept,
        "dropped_findings": dropped,
        "drop_summary": drop_summary,
        "tool_status": tool_status,
        "latency_ms": round((time.monotonic() - t0) * 1000, 1),
    }


def handle_patch(payload: dict[str, Any]) -> dict[str, Any]:
    """Generate a minimal unified diff patch and statically validate Python syntax."""
    file_path = str(payload.get("file") or "unknown.py")
    original = str(payload.get("original_code") or "")
    finding = payload.get("finding") or {}
    target_line = int(finding.get("line") or 1)
    defect_type = str(finding.get("defect_type") or "")

    lines = original.splitlines(keepends=True)
    new_lines = list(lines)
    applied_rule = "manual_review_needed"
    explanation = "Automated rewrite rule did not match safely; inspect suggested fix manually."

    if 1 <= target_line <= len(new_lines):
        src = new_lines[target_line - 1]
        if defect_type == "exception_handling" and re.search(r"\bexcept\s*:", src):
            new_lines[target_line - 1] = re.sub(r"\bexcept\s*:", "except Exception:", src, count=1)
            applied_rule = "bare_except_to_exception"
            explanation = "Narrowed bare except: to except Exception: so KeyboardInterrupt and SystemExit propagate."
        elif defect_type == "mutable_default":
            updated = re.sub(r"=\s*\[\s*\]", "=None", src, count=1)
            if updated == src:
                updated = re.sub(r"=\s*\{\s*\}", "=None", src, count=1)
            if updated != src:
                new_lines[target_line - 1] = updated
                applied_rule = "mutable_default_to_none"
                explanation = "Replaced mutable literal default with None (add inside-body initialization if needed)."
        elif defect_type == "null_handling" and ".get(" in src:
            updated = re.sub(r"([A-Za-z_][A-Za-z0-9_]*\.get\([^)]+\))\.([A-Za-z_][A-Za-z0-9_]*)", r'(\1 or "").\2', src, count=1)
            if updated != src:
                new_lines[target_line - 1] = updated
                applied_rule = "optional_get_guard"
                explanation = "Added None-safe fallback before attribute access on dict.get()."
        elif defect_type == "security_vulnerability" and "yaml.load(" in src:
            new_lines[target_line - 1] = src.replace("yaml.load(", "yaml.safe_load(", 1)
            applied_rule = "yaml_safe_load"
            explanation = "Replaced unsafe yaml.load() with yaml.safe_load()."
        elif defect_type == "security_vulnerability" and "shell=True" in src:
            new_lines[target_line - 1] = src.replace("shell=True", "shell=False", 1)
            applied_rule = "disable_shell_true"
            explanation = "Disabled shell execution (shell=False); ensure command is passed as an argument list."
        elif defect_type == "security_vulnerability" and "execute(" in src and "f\"" in src:
            updated = re.sub(
                r'execute\(\s*f"([^"]*?)\{(\w+)\}([^"]*?)"\s*\)',
                r'execute("\1?\3", (\2,))',
                src,
                count=1,
            )
            if updated != src:
                new_lines[target_line - 1] = updated
                applied_rule = "parameterize_sql_query"
                explanation = "Converted f-string SQL query into parameterized placeholder execution."

    patched = "".join(new_lines)
    diff = "".join(
        difflib.unified_diff(
            lines, new_lines, fromfile=f"a/{file_path}", tofile=f"b/{file_path}", lineterm="\n"
        )
    )

    syntax_ok = True
    syntax_error = None
    if file_path.endswith(".py") and patched.strip():
        try:
            ast.parse(patched, filename=file_path)
        except SyntaxError as exc:
            syntax_ok = False
            syntax_error = f"Line {exc.lineno}: {exc.msg}"

    return {
        "file": file_path,
        "has_diff": bool(diff.strip()),
        "unified_diff": diff,
        "proposed_code": patched,
        "applied_rule": applied_rule,
        "explanation": explanation,
        "syntax_valid": syntax_ok,
        "syntax_error": syntax_error,
        "sandbox_mode": "static_ast_validation_only",
        "docker_available": bool(shutil.which("docker")),
    }


def handle_clean_dataset(payload: dict[str, Any]) -> dict[str, Any]:
    records: list[dict[str, Any]] = payload.get("records") or []
    min_chars = int(payload.get("min_comment_chars") or 20)
    seen_hashes: set[str] = set()
    kept: list[dict[str, Any]] = []
    stats = {
        "total": 0,
        "kept": 0,
        "dropped_short": 0,
        "dropped_vague": 0,
        "dropped_rude": 0,
        "dropped_duplicate": 0,
        "dropped_missing_code": 0,
    }

    for rec in records:
        stats["total"] += 1
        code = str(rec.get("patch") or rec.get("diff") or rec.get("code") or "").strip()
        comment = str(rec.get("comment") or rec.get("msg") or rec.get("reason") or "").strip()
        if not code:
            stats["dropped_missing_code"] += 1
            continue
        if len(comment) < min_chars:
            stats["dropped_short"] += 1
            continue
        if any(p.match(comment) for p in VAGUE_RE) or len(TOKEN_RE.findall(comment)) < 4:
            stats["dropped_vague"] += 1
            continue
        toks = {t.lower() for t in TOKEN_RE.findall(comment)}
        if toks & RUDE_TERMS:
            stats["dropped_rude"] += 1
            continue
        sig = sha256_text(comment.lower() + "::" + code[:300].lower())
        if sig in seen_hashes:
            stats["dropped_duplicate"] += 1
            continue
        seen_hashes.add(sig)
        kept.append({
            "file": str(rec.get("file") or rec.get("oldf") or "unknown.py"),
            "line": int(rec.get("line") or 1),
            "comment": comment,
            "patch": code,
            "severity": str(rec.get("severity") or "medium"),
        })
        stats["kept"] += 1

    split_idx = max(1, int(len(kept) * 0.8)) if kept else 0
    return {
        "stats": stats,
        "train_count": split_idx,
        "val_count": max(0, len(kept) - split_idx),
        "cleaned_records": kept[:100],
    }


def handle_vector_search(payload: dict[str, Any]) -> dict[str, Any]:
    """Load persisted local FAISS/vector index and run similarity + graph-neighbor search."""
    t0 = time.monotonic()
    repo_id = str(payload.get("repository_id") or "").strip()
    index_dir = str(payload.get("index_dir") or "").strip()
    query = str(payload.get("query") or "").strip()
    top_k = max(1, min(int(payload.get("top_k") or 8), 50))
    include_neighbors = bool(payload.get("include_graph_neighbors", True))
    graph = payload.get("graph") or {"nodes": [], "edges": []}

    if not repo_id or not index_dir:
        return {"error": "Missing repository_id or index_dir", "results": []}
    if not SAFE_REPO_ID_RE.match(repo_id):
        return {"error": "Invalid repository_id", "results": []}
    if not query:
        return {"error": "Query cannot be empty", "results": []}

    vidx = LocalVectorIndex(index_dir, repo_id, dimension=VECTOR_DIM)
    if not vidx.load():
        return {
            "error": "No persisted local vector index found for this repository. Re-index the repository first.",
            "backend": vidx.backend,
            "faiss_available": vidx.faiss_available,
            "results": [],
            "graph_neighbors": [],
        }

    hits = vidx.search(query, top_k=top_k)
    graph_neighbors: list[dict[str, Any]] = []
    graph_backend = "networkx" if NETWORKX_AVAILABLE else "stdlib-bfs (networkx not installed in host)"

    if include_neighbors and hits and graph.get("nodes"):
        node_map = {n["id"]: n for n in graph.get("nodes", [])}
        hit_ids = [h["chunk_id"] for h in hits]
        hit_set = set(hit_ids)
        for nid, reason, score in _graph_neighbors_bfs(graph, hit_ids[:5], max_hops=1):
            if nid in hit_set or nid not in node_map:
                continue
            node = node_map[nid]
            if node.get("type") == "file":
                continue
            graph_neighbors.append({
                "chunk_id": nid,
                "file_path": node.get("file_path", ""),
                "function_name": node.get("label", ""),
                "symbol_type": node.get("type", "symbol"),
                "start_line": int(node.get("start_line") or 1),
                "end_line": int(node.get("end_line") or 1),
                "reason": reason,
                "score": score,
            })
            if len(graph_neighbors) >= 8:
                break

    return {
        "repository_id": repo_id,
        "query": query,
        "backend": vidx.backend,
        "index_type": vidx.index_type,
        "graph_backend": graph_backend,
        "faiss_available": vidx.faiss_available,
        "networkx_available": NETWORKX_AVAILABLE,
        "tree_sitter_available": TREE_SITTER_AVAILABLE,
        "vector_count": len(vidx.ordered_ids),
        "dimension": vidx.dimension,
        "latency_ms": round((time.monotonic() - t0) * 1000, 2),
        "results": hits,
        "graph_neighbors": graph_neighbors,
    }


def handle_vector_stats(payload: dict[str, Any]) -> dict[str, Any]:
    """Return persisted local vector index summary and sample metadata entries."""
    repo_id = str(payload.get("repository_id") or "").strip()
    index_dir = str(payload.get("index_dir") or "").strip()
    if not repo_id or not index_dir or not SAFE_REPO_ID_RE.match(repo_id):
        return {"exists": False, "error": "Invalid repository_id or index_dir"}

    vidx = LocalVectorIndex(index_dir, repo_id, dimension=VECTOR_DIM)
    exists = vidx.load()
    if not exists:
        return {"exists": False, "repository_id": repo_id, "backend": vidx.backend}

    sample = [vidx.entries_by_chunk[cid] for cid in list(vidx.entries_by_chunk.keys())[:5]]
    return {
        "exists": True,
        **vidx.summary(),
        "sample_metadata": sample,
    }


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "Missing command argument"}))
        sys.exit(1)
    cmd = sys.argv[1]
    raw = sys.stdin.read()
    payload = json.loads(raw) if raw.strip() else {}

    handlers = {
        "index": handle_index,
        "review": handle_review,
        "patch": handle_patch,
        "clean_dataset": handle_clean_dataset,
        "vector_search": handle_vector_search,
        "vector_stats": handle_vector_stats,
    }
    handler = handlers.get(cmd)
    if handler is None:
        print(json.dumps({"error": f"Unknown command: {cmd}"}))
        sys.exit(1)

    result = handler(payload)
    print(json.dumps(result))


if __name__ == "__main__":
    main()
