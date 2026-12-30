"""Task 1: FAISS CPU local vector store for CodeChunk indexing and similarity search.

Zero external vector database service required. Uses `faiss-cpu` (`IndexIDMap2(IndexFlatIP)`
with L2-normalized float32 embeddings for exact cosine similarity) and persists indexes and
JSON metadata locally to disk for fast reloads across backend restarts.

Security note: Metadata is serialized strictly as JSON (never pickle), and `repository_id`
is validated to prevent path traversal inside `index_dir`.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
from array import array
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from loguru import logger

from src.review.schemas import CodeChunk

try:
    import faiss  # type: ignore
    import numpy as np  # type: ignore

    _HAS_FAISS = True
except ImportError:  # pragma: no cover
    faiss = None  # type: ignore[assignment]
    np = None  # type: ignore[assignment]
    _HAS_FAISS = False

try:
    from sentence_transformers import SentenceTransformer

    _HAS_ST = True
except ImportError:  # pragma: no cover
    SentenceTransformer = None  # type: ignore[assignment]
    _HAS_ST = False


_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CAMEL_SPLIT_RE = re.compile(r"([a-z0-9])([A-Z])")
_SAFE_REPO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _chunk_embedding_id(repository_id: str, chunk_id: str) -> int:
    """Map (repository_id, chunk_id) deterministically to a positive 62-bit int64 FAISS ID."""
    digest = hashlib.sha256(f"{repository_id}:{chunk_id}".encode("utf-8")).digest()
    val = int.from_bytes(digest[:8], byteorder="big", signed=False) & ((1 << 62) - 1)
    return val or 1


def _deterministic_hash_embed(text: str, dim: int = 384) -> list[float]:
    """Compute an L2-normalized deterministic feature-hashed vector (identifier splits + bigrams)."""
    vec = [0.0] * dim
    if not text:
        return vec
    expanded = _CAMEL_SPLIT_RE.sub(r"\1 \2", text)
    raw_tokens = _TOKEN_RE.findall(expanded)
    features: list[str] = []
    lower_tokens: list[str] = []
    for tok in raw_tokens[:1200]:
        low = tok.lower()
        if len(low) <= 1:
            continue
        features.append(low)
        lower_tokens.append(low)
        if "_" in low:
            for part in low.split("_"):
                if len(part) >= 2:
                    features.append(part)
                    lower_tokens.append(part)
    for i in range(min(len(lower_tokens) - 1, 250)):
        features.append(f"{lower_tokens[i]}::{lower_tokens[i + 1]}")
    if not features:
        return vec

    counts = Counter(features)
    for feat, count in counts.items():
        weight = 1.0 + math.log(count)
        h = hashlib.blake2b(feat.encode("utf-8", errors="replace"), digest_size=8).digest()
        val = int.from_bytes(h, "little", signed=False)
        idx = val % dim
        sign = 1.0 if ((val >> 32) & 1) == 0 else -1.0
        vec[idx] += sign * weight
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine_dot(a: Sequence[float], b: Sequence[float]) -> float:
    return float(sum(x * y for x, y in zip(a, b)))


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, target)


class FAISSVectorStore:
    """Persistent local vector store powered by FAISS CPU (`IndexIDMap2(IndexFlatIP)`).

    Stores full chunk metadata (`repository_id`, `file_path`, `function_name`, `start_line`,
    `end_line`, `embedding_id`) as strict JSON alongside the FAISS `.index` binary so indexes
    survive restarts and support incremental updates without a paid vector database service.
    """

    def __init__(
        self,
        index_dir: str | Path = ".codesarthi/faiss_indexes",
        repository_id: str = "default",
        embedding_model: str = "BAAI/bge-small-en-v1.5",
        vector_size: int = 384,
        use_hash_fallback: bool = True,
        auto_load: bool = True,
    ) -> None:
        if not _SAFE_REPO_ID_RE.match(repository_id):
            raise ValueError(f"Invalid repository_id: {repository_id!r}")
        self.repository_id = repository_id
        self.index_dir = Path(index_dir).resolve()
        self.index_dir.mkdir(parents=True, exist_ok=True)

        self.embedding_model_name = embedding_model
        self.vector_size = int(vector_size)
        self.use_hash_fallback = use_hash_fallback
        self._embedder: SentenceTransformer | None = None

        self.faiss_available = _HAS_FAISS
        self.backend = (
            "faiss-cpu (IndexIDMap2+IndexFlatIP)"
            if _HAS_FAISS
            else "local-dense-cosine (faiss-cpu not installed)"
        )
        self.index_type = "IndexIDMap2(IndexFlatIP)" if _HAS_FAISS else "FlatIP-float32-binary"

        self.index_path = (self.index_dir / f"{repository_id}.index").resolve()
        self.bin_path = (self.index_dir / f"{repository_id}.vectors.f32").resolve()
        self.meta_path = (self.index_dir / f"{repository_id}.meta.json").resolve()
        for path in (self.index_path, self.bin_path, self.meta_path):
            if not str(path).startswith(str(self.index_dir) + os.sep):
                raise ValueError("Resolved FAISS path escapes index_dir")

        if not use_hash_fallback and _HAS_ST:
            try:
                self._embedder = SentenceTransformer(embedding_model)
                self.vector_size = int(self._embedder.get_sentence_embedding_dimension())
            except Exception as exc:
                logger.warning("Could not load {} ({}); using deterministic hash embedder.", embedding_model, exc)

        self._faiss_index: Any = None
        self._vectors_by_id: dict[int, list[float]] = {}
        self._metadata_by_chunk: dict[str, dict[str, Any]] = {}
        self._chunks_by_id: dict[str, CodeChunk] = {}
        self._id_to_chunk: dict[int, str] = {}
        self._ordered_ids: list[int] = []
        self.updated_at: str | None = None

        if not _HAS_FAISS:
            logger.warning("faiss-cpu not installed; using persistent float32 dense cosine backend.")
        if auto_load and self.meta_path.exists():
            self.load()

    def _ensure_faiss_index(self) -> Any:
        if self._faiss_index is None:
            self._faiss_index = faiss.IndexIDMap2(faiss.IndexFlatIP(self.vector_size))
        return self._faiss_index

    def _embed_texts(self, texts: list[str]) -> list[list[float]]:
        if self._embedder is not None:
            vectors = self._embedder.encode(texts, normalize_embeddings=True)
            return [v.tolist() for v in vectors]
        return [_deterministic_hash_embed(text, dim=self.vector_size) for text in texts]

    @staticmethod
    def _chunk_to_text(chunk: CodeChunk) -> str:
        imports_text = "\n".join(chunk.imports[:10])
        calls_text = ", ".join(chunk.calls[:20])
        return (
            f"File: {chunk.file_path}\n"
            f"Symbol: {chunk.symbol_name} ({chunk.symbol_type.value})\n"
            f"Signature: {chunk.signature}\n"
            f"Docstring: {chunk.docstring}\n"
            f"Imports:\n{imports_text}\n"
            f"Calls: {calls_text}\n"
            f"Code:\n{chunk.code}"
        )

    @classmethod
    def _content_hash(cls, chunk: CodeChunk) -> str:
        return hashlib.sha256(cls._chunk_to_text(chunk).encode("utf-8", errors="replace")).hexdigest()

    def _build_metadata_entry(self, chunk: CodeChunk, embedding_id: int, content_hash: str) -> dict[str, Any]:
        return {
            "embedding_id": embedding_id,
            "repository_id": self.repository_id,
            "chunk_id": chunk.chunk_id,
            "file_path": chunk.file_path,
            "function_name": chunk.symbol_name,
            "symbol_type": chunk.symbol_type.value,
            "start_line": chunk.start_line,
            "end_line": chunk.end_line,
            "commit_hash": chunk.commit_hash,
            "content_sha256": content_hash,
            "vector_dim": self.vector_size,
            "chunk": chunk.model_dump(mode="json"),
        }

    def save(self) -> None:
        """Atomically persist FAISS index (or float32 vectors) and JSON metadata to disk."""
        ts = _utc_now_iso()
        self.updated_at = ts
        entries = [
            self._metadata_by_chunk[self._id_to_chunk[eid]]
            for eid in self._ordered_ids
            if eid in self._id_to_chunk and self._id_to_chunk[eid] in self._metadata_by_chunk
        ]

        if _HAS_FAISS:
            idx = self._ensure_faiss_index()
            tmp_idx = self.index_path.with_suffix(".index.tmp")
            faiss.write_index(idx, str(tmp_idx))
            os.replace(tmp_idx, self.index_path)
            active_file = self.index_path.name
        else:
            flat = array("f")
            for eid in self._ordered_ids:
                vec = self._vectors_by_id.get(eid)
                if vec is not None and len(vec) == self.vector_size:
                    flat.extend(vec)
            if sys.byteorder != "little":
                flat.byteswap()
            _atomic_write_bytes(self.bin_path, flat.tobytes())
            active_file = self.bin_path.name

        meta_payload = {
            "schema_version": 1,
            "repository_id": self.repository_id,
            "backend": self.backend,
            "index_type": self.index_type,
            "faiss_available": self.faiss_available,
            "dimension": self.vector_size,
            "vector_count": len(entries),
            "index_file": active_file,
            "updated_at": ts,
            "entries": entries,
        }
        _atomic_write_bytes(self.meta_path, json.dumps(meta_payload, indent=2).encode("utf-8"))

    def load(self) -> bool:
        """Reload persisted FAISS index and strict JSON metadata from disk."""
        if not self.meta_path.exists():
            return False
        try:
            meta = json.loads(self.meta_path.read_text(encoding="utf-8"))
        except Exception as exc:
            logger.warning("Failed to parse FAISS metadata {}: {}", self.meta_path, exc)
            return False
        if int(meta.get("dimension") or self.vector_size) != self.vector_size:
            logger.warning("Dimension mismatch in {}; skipping load.", self.meta_path)
            return False

        self._metadata_by_chunk.clear()
        self._chunks_by_id.clear()
        self._id_to_chunk.clear()
        self._ordered_ids.clear()
        self._vectors_by_id.clear()
        self.updated_at = meta.get("updated_at")

        for ent in meta.get("entries", []):
            cid = str(ent.get("chunk_id") or "")
            eid = int(ent.get("embedding_id") or 0)
            raw_chunk = ent.get("chunk")
            if not cid or eid <= 0 or not raw_chunk:
                continue
            chunk = CodeChunk.model_validate(raw_chunk)
            self._metadata_by_chunk[cid] = ent
            self._chunks_by_id[cid] = chunk
            self._id_to_chunk[eid] = cid
            self._ordered_ids.append(eid)

        if _HAS_FAISS and self.index_path.exists():
            self._faiss_index = faiss.read_index(str(self.index_path))
            return True

        if self.bin_path.exists():
            raw = self.bin_path.read_bytes()
            arr = array("f")
            arr.frombytes(raw)
            if sys.byteorder != "little":
                arr.byteswap()
            if len(arr) != len(self._ordered_ids) * self.vector_size:
                return False
            for idx, eid in enumerate(self._ordered_ids):
                start = idx * self.vector_size
                self._vectors_by_id[eid] = arr[start : start + self.vector_size].tolist()
            return True

        return False

    def upsert_chunks(self, chunks: Iterable[CodeChunk], persist: bool = True) -> dict[str, int]:
        """Incrementally add new chunks or re-embed modified chunks; skip unchanged ones."""
        chunk_list = list(chunks)
        if not chunk_list:
            return {"added": 0, "updated": 0, "reused": 0}

        to_embed: list[tuple[CodeChunk, int, str, bool]] = []
        used_ids = set(self._id_to_chunk.keys())
        reused = 0
        added = 0
        updated = 0

        for chunk in chunk_list:
            cid = chunk.chunk_id
            chash = self._content_hash(chunk)
            existing = self._metadata_by_chunk.get(cid)
            if existing and existing.get("content_sha256") == chash:
                eid = int(existing["embedding_id"])
                self._metadata_by_chunk[cid] = self._build_metadata_entry(chunk, eid, chash)
                self._chunks_by_id[cid] = chunk
                reused += 1
                continue
            if existing:
                eid = int(existing["embedding_id"])
                to_embed.append((chunk, eid, chash, True))
                updated += 1
            else:
                eid = _chunk_embedding_id(self.repository_id, cid)
                while eid in used_ids:
                    eid += 1
                used_ids.add(eid)
                to_embed.append((chunk, eid, chash, False))
                added += 1

        if to_embed:
            vectors = self._embed_texts([self._chunk_to_text(item[0]) for item in to_embed])
            remove_ids = [eid for _, eid, _, is_upd in to_embed if is_upd]
            add_ids = [eid for _, eid, _, _ in to_embed]

            if _HAS_FAISS:
                idx = self._ensure_faiss_index()
                if remove_ids:
                    idx.remove_ids(np.asarray(remove_ids, dtype=np.int64))
                mat = np.asarray(vectors, dtype=np.float32)
                faiss.normalize_L2(mat)
                idx.add_with_ids(mat, np.asarray(add_ids, dtype=np.int64))
            else:
                for eid, vec in zip(add_ids, vectors):
                    self._vectors_by_id[eid] = vec

            for (chunk, eid, chash, is_upd) in to_embed:
                self._metadata_by_chunk[chunk.chunk_id] = self._build_metadata_entry(chunk, eid, chash)
                self._chunks_by_id[chunk.chunk_id] = chunk
                self._id_to_chunk[eid] = chunk.chunk_id
                if not is_upd:
                    self._ordered_ids.append(eid)

        if persist:
            self.save()
        logger.debug(
            "FAISS upsert for '{}': added={}, updated={}, reused={}",
            self.repository_id,
            added,
            updated,
            reused,
        )
        return {"added": added, "updated": updated, "reused": reused}

    def delete_file(self, file_path: str, persist: bool = True) -> int:
        """Remove all vectors and metadata entries belonging to ``file_path``."""
        remove_cids = [cid for cid, ent in self._metadata_by_chunk.items() if ent.get("file_path") == file_path]
        if not remove_cids:
            return 0
        remove_eids = [int(self._metadata_by_chunk[cid]["embedding_id"]) for cid in remove_cids]

        if _HAS_FAISS and self._faiss_index is not None:
            self._faiss_index.remove_ids(np.asarray(remove_eids, dtype=np.int64))
        for eid in remove_eids:
            self._vectors_by_id.pop(eid, None)
            self._id_to_chunk.pop(eid, None)
        eid_set = set(remove_eids)
        self._ordered_ids = [eid for eid in self._ordered_ids if eid not in eid_set]
        for cid in remove_cids:
            self._metadata_by_chunk.pop(cid, None)
            self._chunks_by_id.pop(cid, None)

        if persist:
            self.save()
        return len(remove_cids)

    def sync_chunks(self, chunks: Iterable[CodeChunk]) -> dict[str, int]:
        """Synchronize the entire repository chunk set incrementally and remove deleted chunks."""
        chunk_list = list(chunks)
        incoming_ids = {c.chunk_id for c in chunk_list}
        stale_cids = [cid for cid in list(self._metadata_by_chunk.keys()) if cid not in incoming_ids]
        removed_eids = [int(self._metadata_by_chunk[cid]["embedding_id"]) for cid in stale_cids]

        if removed_eids:
            if _HAS_FAISS and self._faiss_index is not None:
                self._faiss_index.remove_ids(np.asarray(removed_eids, dtype=np.int64))
            eid_set = set(removed_eids)
            self._ordered_ids = [eid for eid in self._ordered_ids if eid not in eid_set]
            for eid in removed_eids:
                self._vectors_by_id.pop(eid, None)
                self._id_to_chunk.pop(eid, None)
            for cid in stale_cids:
                self._metadata_by_chunk.pop(cid, None)
                self._chunks_by_id.pop(cid, None)

        counts = self.upsert_chunks(chunk_list, persist=True)
        counts["removed"] = len(stale_cids)
        counts["total"] = len(self._ordered_ids)
        return counts

    def search(
        self,
        query: str,
        top_k: int = 8,
        exclude_files: set[str] | None = None,
    ) -> list[tuple[CodeChunk, float]]:
        """Return top-k semantically similar CodeChunks with cosine similarity scores."""
        return [(chunk, score) for chunk, score, _meta in self.search_with_metadata(query, top_k, exclude_files)]

    def search_with_metadata(
        self,
        query: str,
        top_k: int = 8,
        exclude_files: set[str] | None = None,
    ) -> list[tuple[CodeChunk, float, dict[str, Any]]]:
        """Return top-k matches along with stored metadata (`embedding_id`, `repository_id`, lines)."""
        if not query.strip() or not self._ordered_ids:
            return []
        query_vector = self._embed_texts([query])[0]
        excluded = exclude_files or set()
        limit = max(1, int(top_k))

        raw_hits: list[tuple[int, float]] = []
        if _HAS_FAISS and self._faiss_index is not None and self._faiss_index.ntotal > 0:
            q_mat = np.asarray([query_vector], dtype=np.float32)
            faiss.normalize_L2(q_mat)
            fetch_k = min(int(self._faiss_index.ntotal), max(limit * 3, limit))
            scores, ids = self._faiss_index.search(q_mat, fetch_k)
            for sc, eid in zip(scores[0].tolist(), ids[0].tolist()):
                if eid > 0:
                    raw_hits.append((int(eid), float(sc)))
        else:
            for eid in self._ordered_ids:
                vec = self._vectors_by_id.get(eid)
                if vec is None:
                    continue
                raw_hits.append((eid, _cosine_dot(query_vector, vec)))
            raw_hits.sort(key=lambda pair: pair[1], reverse=True)

        results: list[tuple[CodeChunk, float, dict[str, Any]]] = []
        for eid, score in raw_hits:
            cid = self._id_to_chunk.get(eid)
            if not cid:
                continue
            chunk = self._chunks_by_id.get(cid)
            ent = self._metadata_by_chunk.get(cid)
            if chunk is None or ent is None or chunk.file_path in excluded:
                continue
            meta = {
                "embedding_id": ent["embedding_id"],
                "repository_id": ent["repository_id"],
                "file_path": ent["file_path"],
                "function_name": ent["function_name"],
                "start_line": ent["start_line"],
                "end_line": ent["end_line"],
                "chunk_id": ent["chunk_id"],
            }
            results.append((chunk, round(score, 4), meta))
            if len(results) >= limit:
                break
        return results

    def stats(self) -> dict[str, Any]:
        return {
            "repository_id": self.repository_id,
            "backend": self.backend,
            "index_type": self.index_type,
            "faiss_available": self.faiss_available,
            "dimension": self.vector_size,
            "vector_count": len(self._ordered_ids),
            "index_path": str(self.index_path if _HAS_FAISS else self.bin_path),
            "meta_path": str(self.meta_path),
            "updated_at": self.updated_at,
        }


# Backwards-compatible alias
VectorStore = FAISSVectorStore
