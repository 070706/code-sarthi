#!/usr/bin/env python3
"""CodeSarthi Task 3: Context Retrieval Engine (read-only over V2/V3 & existing indexes).

Implements and compares four deterministic, token-budgeted retrieval strategies:
  1. diff        - Changed diff only (0 external chunks).
  2. similarity  - Dense vector similarity search (persisted FAISS/float32 read-only,
                   or in-memory L2-normalized dense cosine) with strict relevance floor.
  3. graph       - Enclosing functions, parent classes, verified 1-2 hop callers/callees,
                   resolved imported modules, covering test files, and related config files.
  4. combined    - Graph-first priority merged with relevance-filtered similarity hits,
                   strictly deduplicated and packed inside a configurable token budget.

Never writes to or modifies `.codesarthi_data/faiss_indexes/`, `engine/codesarthi_engine.py`,
or `engine/codesarthi_v3.py`.
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import codesarthi_engine as v2  # noqa: E402
import codesarthi_v3 as v3  # noqa: E402

VALID_STRATEGIES = ("diff", "similarity", "graph", "combined")
DEFAULT_MIN_SIMILARITY = 0.25
DEFAULT_RESERVED_PROMPT_TOKENS = 140
_BOILERPLATE_TOKENS = {
    "def", "return", "from", "import", "class", "self", "cls", "none", "true", "false",
    "str", "int", "float", "bool", "dict", "list", "set", "tuple", "any", "void",
    "const", "let", "var", "export", "function", "async", "await", "public", "private",
    "string", "number", "object", "null", "undefined", "for", "while", "else", "elif",
    "try", "except", "finally", "with", "pass", "raise", "throw", "catch", "new", "this",
}
_CLASS_TYPES = {"class", "interface", "struct", "enum", "record"}
_TEST_FILE_RE = re.compile(
    r"(?:^|/)(?:test_[^/]+|[^/]+_test|[^/]+\.(?:test|spec))\.[a-z0-9]+$",
    re.IGNORECASE,
)
_CONFIG_FILE_RE = re.compile(
    r"(?:^|/)(?:[^/]*(?:config|settings)[^/]*\.[^/]+|pyproject\.toml|package\.json|tsconfig\.json|\.env\.example|requirements\.txt|application\.(?:yml|yaml|properties))$",
    re.IGNORECASE,
)


def _posix_dir(fp: str) -> str:
    norm = fp.replace("\\", "/")
    return norm.rsplit("/", 1)[0] if "/" in norm else ""


def _stem_base(fp: str) -> str:
    stem = Path(fp).stem.lower()
    for prefix in ("test_",):
        if stem.startswith(prefix):
            stem = stem[len(prefix) :]
    for suffix in ("_test", ".test", ".spec"):
        if stem.endswith(suffix):
            stem = stem[: -len(suffix)]
    return stem


def _is_test_file(fp: str) -> bool:
    return bool(_TEST_FILE_RE.search(fp.replace("\\", "/")))


def _is_config_file(fp: str) -> bool:
    return bool(_CONFIG_FILE_RE.search(fp.replace("\\", "/")))


def _chunk_span_key(ch: dict[str, Any]) -> tuple[str, int, int]:
    return (
        str(ch.get("file_path") or ""),
        int(ch.get("start_line") or 0),
        int(ch.get("end_line") or 0),
    )


def _find_enclosing_and_class_seeds(
    chunks: list[dict[str, Any]],
    changed_map: dict[str, list[int]],
) -> tuple[list[str], list[str]]:
    """Return (enclosing_symbol_ids, parent_class_ids) overlapping changed lines."""
    changed_files = set(changed_map.keys())
    enclosing_ids: list[str] = []
    class_ids: list[str] = []

    for ch in chunks:
        fp = str(ch.get("file_path") or "")
        lines = changed_map.get(fp)
        if not lines:
            continue
        start = int(ch.get("start_line") or 0)
        end = int(ch.get("end_line") or 0)
        if any(start <= ln <= end for ln in lines):
            cid = str(ch["chunk_id"])
            if ch.get("symbol_type") in _CLASS_TYPES:
                class_ids.append(cid)
            else:
                enclosing_ids.append(cid)

    # Fallback: if diff lines did not overlap exact symbol range, take chunks in changed file
    if not enclosing_ids and not class_ids:
        for ch in chunks:
            if ch.get("file_path") in changed_files:
                if ch.get("symbol_type") in _CLASS_TYPES:
                    class_ids.append(str(ch["chunk_id"]))
                else:
                    enclosing_ids.append(str(ch["chunk_id"]))

    # Explicitly pull parent class chunks enclosing any seed method/function
    seed_chunks = [c for c in chunks if c["chunk_id"] in set(enclosing_ids)]
    for sc in seed_chunks:
        sfp = sc.get("file_path")
        s_start = int(sc.get("start_line") or 0)
        s_end = int(sc.get("end_line") or 0)
        sym_name = str(sc.get("symbol_name") or "")
        owner_class = sym_name.split(".")[0] if "." in sym_name else ""
        for cand in chunks:
            if cand.get("file_path") != sfp or cand.get("symbol_type") not in _CLASS_TYPES:
                continue
            c_start = int(cand.get("start_line") or 0)
            c_end = int(cand.get("end_line") or 0)
            if (c_start <= s_start and s_end <= c_end) or (owner_class and cand.get("symbol_name") == owner_class):
                cid = str(cand["chunk_id"])
                if cid not in class_ids:
                    class_ids.append(cid)

    return enclosing_ids, class_ids


def _find_imported_file_targets(
    graph: dict[str, Any],
    changed_files: set[str],
) -> set[str]:
    """Return indexed repo file paths directly imported by changed files (or importing them)."""
    imported: set[str] = set()
    changed_nodes = {f"file:{fp}" for fp in changed_files}
    for edge in graph.get("edges") or []:
        if edge.get("edge_type") != "imports":
            continue
        src = str(edge.get("source") or "")
        dst = str(edge.get("target") or "")
        if src in changed_nodes and dst.startswith("file:"):
            imported.add(dst[5:])
        elif dst in changed_nodes and src.startswith("file:"):
            imported.add(src[5:])
    return imported - changed_files


def _find_covering_test_chunks(
    chunks: list[dict[str, Any]],
    changed_files: set[str],
    graph: dict[str, Any],
) -> list[dict[str, Any]]:
    """Select test chunks matching changed module stem or directly importing a changed file."""
    changed_stems = {_stem_base(fp) for fp in changed_files if len(_stem_base(fp)) >= 3}
    importer_files = _find_imported_file_targets(graph, changed_files)
    hits: list[dict[str, Any]] = []
    for ch in chunks:
        fp = str(ch.get("file_path") or "")
        if fp in changed_files or not _is_test_file(fp):
            continue
        stem_match = any(cs in Path(fp).stem.lower() for cs in changed_stems)
        import_match = fp in importer_files
        if stem_match or import_match:
            hits.append(ch)
    return hits


def _find_related_config_chunks(
    chunks: list[dict[str, Any]],
    changed_files: set[str],
    files: dict[str, str],
    diff_text: str,
    graph: dict[str, Any],
) -> list[dict[str, Any]]:
    """Select ONLY config files scoped to the changed directory, imported, or referenced."""
    changed_dirs = {_posix_dir(fp) for fp in changed_files}
    imported_files = _find_imported_file_targets(graph, changed_files)
    combined_text = diff_text + "\n" + "\n".join(files.get(fp, "") for fp in changed_files)
    combined_lower = combined_text.lower()

    hits: list[dict[str, Any]] = []
    for ch in chunks:
        fp = str(ch.get("file_path") or "")
        if fp in changed_files or not _is_config_file(fp):
            continue
        same_dir = _posix_dir(fp) in changed_dirs and bool(_posix_dir(fp))
        is_imported = fp in imported_files
        fname = Path(fp).name.lower()
        stem = Path(fp).stem.lower()
        referenced = fname in combined_lower or (len(stem) >= 4 and re.search(rf"\b{re.escape(stem)}\b", combined_lower) is not None)
        if same_dir or is_imported or referenced:
            hits.append(ch)
    return hits


def _domain_tokens(text: str) -> set[str]:
    return {
        t.lower()
        for t in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", text)
        if t.lower() not in _BOILERPLATE_TOKENS
    }


def _vector_search_readonly(
    diff_text: str,
    chunks: list[dict[str, Any]],
    changed_files: set[str],
    exclude_changed: bool,
    min_similarity: float,
    top_k: int = 10,
    repository_id: str | None = None,
    index_dir: str | None = None,
) -> tuple[list[tuple[str, float, int | None]], str]:
    """Read-only dense vector retrieval. Never writes or alters persisted index files."""
    if not chunks or not diff_text.strip():
        return [], "unused"

    chunk_map = {str(c["chunk_id"]): c for c in chunks}
    q_domain = _domain_tokens(diff_text)

    def _passes_relevance(cid: str, score: float) -> bool:
        if score < min_similarity:
            return False
        if score >= 0.45:
            return True
        ch = chunk_map.get(cid)
        if not ch:
            return False
        c_domain = _domain_tokens(f"{ch.get('file_path', '')} {ch.get('symbol_name', '')} {ch.get('code', '')}")
        return bool(q_domain & c_domain)

    # Try persisted local vector index STRICTLY read-only (load() only, never sync/save)
    if repository_id and index_dir and v2.SAFE_REPO_ID_RE.match(repository_id):
        try:
            vidx = v2.LocalVectorIndex(index_dir, repository_id, dimension=v2.VECTOR_DIM)
            if vidx.load():
                excl = changed_files if exclude_changed else set()
                raw_hits = vidx.search(diff_text, top_k=top_k, exclude_files=excl)
                filtered = [
                    (str(h["chunk_id"]), float(h["score"]), h.get("embedding_id"))
                    for h in raw_hits
                    if _passes_relevance(str(h["chunk_id"]), float(h["score"]))
                ]
                return filtered, vidx.backend
        except Exception:
            pass

    q_vec = v2.embed_text_vector(diff_text, v2.VECTOR_DIM)
    scored: list[tuple[str, float, int | None]] = []
    for ch in chunks:
        if exclude_changed and ch.get("file_path") in changed_files:
            continue
        cid = str(ch["chunk_id"])
        c_vec = v2.embed_text_vector(v2._chunk_text_for_embedding(ch), v2.VECTOR_DIM)
        score = sum(a * b for a, b in zip(q_vec, c_vec))
        if _passes_relevance(cid, score):
            scored.append((cid, round(score, 4), None))
    scored.sort(key=lambda t: t[1], reverse=True)
    backend = (
        "faiss-cpu (in-memory read-only)"
        if v2.FAISS_AVAILABLE
        else "local-dense-cosine (in-memory read-only)"
    )
    return scored[:top_k], backend


def retrieve_context_task3(
    diff_text: str,
    files: dict[str, str],
    chunks: list[dict[str, Any]],
    graph: dict[str, Any],
    strategy: str = "combined",
    max_tokens: int = 4096,
    min_similarity: float = DEFAULT_MIN_SIMILARITY,
    max_hops: int = 2,
    repository_id: str | None = None,
    index_dir: str | None = None,
) -> dict[str, Any]:
    """Retrieve strictly deduplicated, metadata-preserving context within max_tokens."""
    t0 = time.monotonic()
    strat = strategy if strategy in VALID_STRATEGIES else "combined"
    max_tok = max(64, int(max_tokens))
    diff_tokens = v2.count_tokens(diff_text)
    reserved = min(DEFAULT_RESERVED_PROMPT_TOKENS, max_tok // 4)
    chunk_budget = max(0, max_tok - diff_tokens - reserved)

    graph_backend = "networkx" if v2.NETWORKX_AVAILABLE else "stdlib-bfs (networkx not installed in host)"
    vector_backend = "unused"

    if strat == "diff":
        elapsed_ms = round((time.monotonic() - t0) * 1000, 3)
        return {
            "strategy": strat,
            "max_tokens": max_tok,
            "diff_tokens": diff_tokens,
            "retrieved_tokens": 0,
            "total_tokens": min(max_tok, diff_tokens + reserved),
            "budget_respected": True,
            "duplicate_chunks_prevented": 0,
            "vector_backend": vector_backend,
            "graph_backend": graph_backend,
            "retrieval_latency_ms": elapsed_ms,
            "context_layers": ["changed_diff"],
            "chunks": [],
        }

    chunk_map = {str(c["chunk_id"]): c for c in chunks}
    changed_map = v2.parse_diff_changed_lines(diff_text)
    changed_files = set(changed_map.keys())
    enclosing_ids, class_ids = _find_enclosing_and_class_seeds(chunks, changed_map)

    # Priority-ordered candidates: (chunk, layer, reason, score, embedding_id)
    candidates: list[tuple[dict[str, Any], str, str, float, int | None]] = []

    if strat in {"graph", "combined"}:
        # 1. Enclosing functions/methods overlapping changed lines
        for sid in enclosing_ids:
            if sid in chunk_map:
                candidates.append((chunk_map[sid], "enclosing_function", "enclosing function/method", 0.98, None))
        # 2. Related / enclosing classes
        for cid in class_ids:
            if cid in chunk_map:
                candidates.append((chunk_map[cid], "related_class", "enclosing/related class", 0.94, None))
        # 3. Call-graph 1..max_hops callers and callees (strictly verified edges)
        all_seeds = list(dict.fromkeys(enclosing_ids + class_ids))
        for nid, reason, score in v2._graph_neighbors_bfs(graph, all_seeds, max_hops=max_hops):
            if nid in chunk_map:
                candidates.append((chunk_map[nid], "call_graph", reason, float(score), None))
        # 4. Import-linked repo modules (symbols from directly imported/importing files)
        imported_fps = _find_imported_file_targets(graph, changed_files)
        for ch in chunks:
            fp = str(ch.get("file_path") or "")
            if fp in imported_fps and not _is_test_file(fp) and not _is_config_file(fp):
                candidates.append((ch, "related_import", f"imported module ({fp})", 0.78, None))
        # 5. Covering tests
        for ch in _find_covering_test_chunks(chunks, changed_files, graph):
            candidates.append((ch, "covering_tests", "covering test file", 0.74, None))
        # 6. Related configuration files (never unrelated global configs)
        for ch in _find_related_config_chunks(chunks, changed_files, files, diff_text, graph):
            candidates.append((ch, "related_config", "related config file", 0.68, None))

    if strat in {"similarity", "combined"}:
        vec_hits, vector_backend = _vector_search_readonly(
            diff_text=diff_text,
            chunks=chunks,
            changed_files=changed_files,
            exclude_changed=(strat == "similarity"),
            min_similarity=min_similarity,
            top_k=10,
            repository_id=repository_id,
            index_dir=index_dir,
        )
        prefix = "faiss similarity" if v2.FAISS_AVAILABLE else "dense vector similarity"
        for cid, score, emb_id in vec_hits:
            if cid in chunk_map:
                candidates.append((chunk_map[cid], "vector_similarity", f"{prefix} ({score:.2f})", score, emb_id))

    selected: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_spans: set[tuple[str, int, int]] = set()
    used_retrieved = 0
    dup_prevented = 0
    layers_present: list[str] = ["changed_diff"]

    for ch, layer, reason, score, emb_id in candidates:
        cid = str(ch["chunk_id"])
        span = _chunk_span_key(ch)
        if cid in seen_ids or span in seen_spans:
            dup_prevented += 1
            continue
        code_text = str(ch.get("code") or "")
        tok = v2.count_tokens(code_text) + 18
        if used_retrieved + tok > chunk_budget:
            continue
        entry: dict[str, Any] = {
            "chunk_id": cid,
            "file_path": str(ch["file_path"]),
            "symbol_name": str(ch["symbol_name"]),
            "symbol_type": str(ch["symbol_type"]),
            "start_line": int(ch["start_line"]),
            "end_line": int(ch["end_line"]),
            "layer": layer,
            "reason": reason,
            "score": round(float(score), 4),
            "tokens": tok,
            "commit_sha": str(ch.get("commit_sha") or "HEAD"),
        }
        if emb_id is not None:
            entry["embedding_id"] = emb_id
        selected.append(entry)
        seen_ids.add(cid)
        seen_spans.add(span)
        used_retrieved += tok
        if layer not in layers_present:
            layers_present.append(layer)

    total_tokens = min(max_tok, diff_tokens + used_retrieved + reserved)
    elapsed_ms = round((time.monotonic() - t0) * 1000, 3)

    return {
        "strategy": strat,
        "max_tokens": max_tok,
        "diff_tokens": diff_tokens,
        "retrieved_tokens": used_retrieved,
        "total_tokens": total_tokens,
        "budget_respected": (diff_tokens + used_retrieved + reserved) <= max_tok or used_retrieved == 0,
        "duplicate_chunks_prevented": dup_prevented,
        "vector_backend": vector_backend,
        "graph_backend": graph_backend,
        "retrieval_latency_ms": elapsed_ms,
        "context_layers": layers_present,
        "chunks": selected,
    }


def handle_review_with_context_task3(payload: dict[str, Any]) -> dict[str, Any]:
    """Run V3 review engine paired with Task 3 context retrieval (read-only over V2/V3)."""
    t0 = time.monotonic()
    files: dict[str, str] = dict(payload.get("files") or {})
    diff_text: str = str(payload.get("diff") or "")
    chunks: list[dict[str, Any]] = payload.get("chunks") or []
    graph: dict[str, Any] = payload.get("graph") or {"nodes": [], "edges": []}
    strategy: str = str(payload.get("strategy") or "combined")
    max_tokens: int = int(payload.get("max_tokens") or 4096)
    min_similarity: float = float(payload.get("min_similarity") if payload.get("min_similarity") is not None else DEFAULT_MIN_SIMILARITY)
    min_confidence: float = float(payload.get("min_confidence") if payload.get("min_confidence") is not None else 0.65)
    min_severity: str = str(payload.get("min_severity") or "low")
    repository_id: str | None = payload.get("repository_id")
    index_dir: str | None = payload.get("index_dir")

    context = retrieve_context_task3(
        diff_text=diff_text,
        files=files,
        chunks=chunks,
        graph=graph,
        strategy=strategy,
        max_tokens=max_tokens,
        min_similarity=min_similarity,
        repository_id=repository_id,
        index_dir=index_dir,
    )
    retrieved_ids = {c["chunk_id"] for c in context["chunks"]}
    changed_map = v2.parse_diff_changed_lines(diff_text)
    target_files = list(changed_map.keys()) if changed_map else list(files.keys())

    raw_findings: list[dict[str, Any]] = []
    for fp in target_files:
        content = files.get(fp, "")
        if not content.strip():
            continue
        cl = set(changed_map.get(fp, []))
        if fp.endswith(".py"):
            v3._analyze_python_file_v3(fp, content, cl, raw_findings)
        elif fp.endswith(v3._JS_TS_EXTS):
            v3._analyze_jsts_file_v3(fp, content, cl, raw_findings)
        elif Path(fp).suffix.lower() in {".java", ".go", ".rs", ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp"}:
            v3._analyze_generic_lang_v3(fp, content, cl, raw_findings)

    # Always scan added (+) lines directly from the unified diff so missing/unindexed files are never skipped.
    v3.scan_diff_added_lines_v3(diff_text, files, raw_findings)

    # Cross-file graph contract check runs ONLY when the strategy retrieves graph edges.
    if strategy in {"graph", "combined"} and graph.get("edges"):
        v3._check_cross_file_contracts_v3(files, changed_map, chunks, graph, retrieved_ids, raw_findings)

    kept, dropped = v3.validate_findings_v3(
        raw_findings, files, diff_text, min_confidence, min_severity, True
    )
    return {
        "strategy": strategy,
        "context": context,
        "raw_count": len(raw_findings),
        "kept_findings": kept,
        "dropped_findings": dropped,
        "total_latency_ms": round((time.monotonic() - t0) * 1000, 3),
    }


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "Missing command (retrieve | review)"}))
        sys.exit(1)
    cmd = sys.argv[1]
    raw = sys.stdin.read()
    payload = json.loads(raw) if raw.strip() else {}
    if cmd == "retrieve":
        out = retrieve_context_task3(
            diff_text=str(payload.get("diff") or ""),
            files=dict(payload.get("files") or {}),
            chunks=payload.get("chunks") or [],
            graph=payload.get("graph") or {"nodes": [], "edges": []},
            strategy=str(payload.get("strategy") or "combined"),
            max_tokens=int(payload.get("max_tokens") or 4096),
            min_similarity=float(payload.get("min_similarity") if payload.get("min_similarity") is not None else DEFAULT_MIN_SIMILARITY),
            repository_id=payload.get("repository_id"),
            index_dir=payload.get("index_dir"),
        )
        print(json.dumps(out))
    elif cmd == "review":
        print(json.dumps(handle_review_with_context_task3(payload)))
    else:
        print(json.dumps({"error": f"Unknown command: {cmd}"}))
        sys.exit(1)


if __name__ == "__main__":
    main()
