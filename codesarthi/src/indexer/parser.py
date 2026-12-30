"""Task 1: Tree-sitter Python AST parser extracting symbols, imports, calls, and line ranges.

Falls back cleanly to Python's stdlib ``ast`` module if native tree-sitter grammars
are unavailable in the local environment, preserving the identical CodeChunk schema.
"""

from __future__ import annotations

import ast
import hashlib
import subprocess
from pathlib import Path
from typing import Iterable

from loguru import logger

from src.review.schemas import CodeChunk, SymbolType

try:
    import tree_sitter_python as tspython
    from tree_sitter import Language, Node, Parser

    _HAS_TREE_SITTER = True
except ImportError:  # pragma: no cover - optional native binding fallback
    Language = None  # type: ignore[assignment]
    Node = None  # type: ignore[assignment]
    Parser = None  # type: ignore[assignment]
    tspython = None  # type: ignore[assignment]
    _HAS_TREE_SITTER = False


def compute_file_hash(content: str) -> str:
    """Return a SHA-256 hex digest for content-based change detection."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def get_git_commit_hash(repo_path: Path) -> str:
    """Resolve current HEAD commit SHA, returning 'uncommitted' outside git repos."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_path), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        return result.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return "uncommitted"


class PythonASTParser:
    """Extracts functions, methods, classes, imports, and call links from Python files."""

    def __init__(self, ignored_folders: Iterable[str] | None = None) -> None:
        self.ignored_folders = set(
            ignored_folders
            or {
                ".git",
                ".venv",
                "venv",
                "__pycache__",
                "node_modules",
                "dist",
                "build",
                "migrations",
            }
        )
        self._parser: Parser | None = None
        if _HAS_TREE_SITTER:
            try:
                py_language = Language(tspython.language())
                self._parser = Parser(py_language)
            except TypeError:
                # Compatibility with tree-sitter 0.21 constructor signature
                parser = Parser()
                parser.set_language(Language(tspython.language()))
                self._parser = parser
            except Exception as exc:  # pragma: no cover
                logger.warning("Tree-sitter initialization failed ({}); using stdlib ast fallback.", exc)
                self._parser = None

    @property
    def backend(self) -> str:
        """Name of the active parser backend."""
        return "tree-sitter" if self._parser is not None else "stdlib-ast"

    def parse_file(
        self,
        file_path: str | Path,
        repo_root: str | Path | None = None,
        commit_hash: str = "HEAD",
        source_code: str | None = None,
    ) -> list[CodeChunk]:
        """Parse a single Python file into structured CodeChunk objects."""
        path = Path(file_path)
        if source_code is None:
            source_code = path.read_text(encoding="utf-8", errors="replace")

        if repo_root is not None:
            try:
                rel_path = path.resolve().relative_to(Path(repo_root).resolve()).as_posix()
            except ValueError:
                rel_path = path.as_posix()
        else:
            rel_path = path.as_posix()

        if self._parser is not None:
            chunks = self._parse_with_tree_sitter(source_code, rel_path, commit_hash)
            if chunks:
                return chunks
        return self._parse_with_stdlib_ast(source_code, rel_path, commit_hash)

    def parse_repository(
        self,
        repo_root: str | Path,
        commit_hash: str | None = None,
    ) -> list[CodeChunk]:
        """Walk repository and parse all non-ignored Python source files."""
        root = Path(repo_root).resolve()
        resolved_commit = commit_hash or get_git_commit_hash(root)
        all_chunks: list[CodeChunk] = []

        for py_file in sorted(root.rglob("*.py")):
            if self._is_ignored(py_file, root):
                continue
            try:
                chunks = self.parse_file(py_file, repo_root=root, commit_hash=resolved_commit)
                all_chunks.extend(chunks)
            except OSError as exc:
                logger.warning("Skipping unreadable file {}: {}", py_file, exc)

        logger.info(
            "Parsed {} Python chunks from {} using {} backend.",
            len(all_chunks),
            root,
            self.backend,
        )
        return all_chunks

    def _is_ignored(self, file_path: Path, root: Path) -> bool:
        try:
            parts = file_path.relative_to(root).parts
        except ValueError:
            parts = file_path.parts
        return any(part in self.ignored_folders for part in parts)

    def _parse_with_tree_sitter(
        self,
        source_code: str,
        rel_path: str,
        commit_hash: str,
    ) -> list[CodeChunk]:
        assert self._parser is not None
        source_bytes = source_code.encode("utf-8")
        tree = self._parser.parse(source_bytes)
        root_node = tree.root_node

        imports = self._ts_extract_imports(root_node, source_bytes)
        lines = source_code.splitlines()
        chunks: list[CodeChunk] = []

        def node_text(node: Node) -> str:
            return source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")

        def collect_calls(node: Node) -> list[str]:
            found: list[str] = []
            stack = [node]
            while stack:
                current = stack.pop()
                if current.type == "call":
                    fn_node = current.child_by_field_name("function")
                    if fn_node is not None:
                        call_name = node_text(fn_node).strip()
                        if call_name and call_name not in found:
                            found.append(call_name)
                stack.extend(reversed(current.children))
            return sorted(found)

        def extract_docstring(block_node: Node | None) -> str:
            if block_node is None or not block_node.children:
                return ""
            for child in block_node.children:
                if child.type == "expression_statement" and child.children:
                    expr = child.children[0]
                    if expr.type == "string":
                        return node_text(expr).strip().strip("\"'")
                    break
                if child.type != "comment":
                    break
            return ""

        def build_chunk(
            node: Node,
            symbol_name: str,
            symbol_type: SymbolType,
        ) -> CodeChunk:
            start_line = node.start_point[0] + 1
            end_line = node.end_point[0] + 1
            snippet = "\n".join(lines[start_line - 1 : end_line])
            signature = lines[start_line - 1].strip() if 0 <= start_line - 1 < len(lines) else ""
            body_node = node.child_by_field_name("body")
            return CodeChunk(
                chunk_id=f"{rel_path}::{symbol_name}::{start_line}",
                file_path=rel_path,
                start_line=start_line,
                end_line=max(end_line, start_line),
                commit_hash=commit_hash,
                symbol_name=symbol_name,
                symbol_type=symbol_type,
                imports=list(imports),
                calls=collect_calls(node),
                signature=signature,
                docstring=extract_docstring(body_node),
                code=snippet,
            )

        def visit_node(node: Node, class_prefix: str | None = None) -> None:
            actual = node
            if node.type == "decorated_definition":
                for child in node.children:
                    if child.type in {"function_definition", "class_definition"}:
                        actual = child
                        break

            if actual.type == "class_definition":
                name_node = actual.child_by_field_name("name")
                class_name = node_text(name_node) if name_node else "AnonymousClass"
                chunks.append(build_chunk(node, class_name, SymbolType.CLASS))
                body_node = actual.child_by_field_name("body")
                if body_node is not None:
                    for member in body_node.children:
                        visit_node(member, class_prefix=class_name)
                return

            if actual.type == "function_definition":
                name_node = actual.child_by_field_name("name")
                fn_name = node_text(name_node) if name_node else "anonymous_fn"
                is_async = node_text(actual).lstrip().startswith("async ")
                if class_prefix:
                    qualified = f"{class_prefix}.{fn_name}"
                    sym_type = SymbolType.METHOD
                else:
                    qualified = fn_name
                    sym_type = SymbolType.ASYNC_FUNCTION if is_async else SymbolType.FUNCTION
                chunks.append(build_chunk(node, qualified, sym_type))
                return

            for child in node.children:
                visit_node(child, class_prefix=class_prefix)

        for top_level in root_node.children:
            visit_node(top_level)

        if not chunks and source_code.strip():
            chunks.append(
                CodeChunk(
                    chunk_id=f"{rel_path}::<module>::1",
                    file_path=rel_path,
                    start_line=1,
                    end_line=max(len(lines), 1),
                    commit_hash=commit_hash,
                    symbol_name="<module>",
                    symbol_type=SymbolType.MODULE,
                    imports=list(imports),
                    calls=collect_calls(root_node),
                    signature=lines[0].strip() if lines else "",
                    docstring="",
                    code=source_code,
                )
            )
        return chunks

    def _ts_extract_imports(self, root_node: Node, source_bytes: bytes) -> list[str]:
        imports: list[str] = []
        for child in root_node.children:
            if child.type in {"import_statement", "import_from_statement"}:
                text = source_bytes[child.start_byte : child.end_byte].decode("utf-8", errors="replace").strip()
                if text and text not in imports:
                    imports.append(text)
        return imports

    def _parse_with_stdlib_ast(
        self,
        source_code: str,
        rel_path: str,
        commit_hash: str,
    ) -> list[CodeChunk]:
        lines = source_code.splitlines()
        try:
            tree = ast.parse(source_code, filename=rel_path)
        except SyntaxError as exc:
            logger.warning("SyntaxError in {}:{}: {}", rel_path, exc.lineno, exc.msg)
            return []

        imports: list[str] = []
        for node in tree.body:
            if isinstance(node, ast.Import):
                names = ", ".join(alias.name for alias in node.names)
                imports.append(f"import {names}")
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                prefix = "." * node.level + module
                names = ", ".join(alias.name for alias in node.names)
                imports.append(f"from {prefix} import {names}")

        def collect_calls(target: ast.AST) -> list[str]:
            calls: set[str] = set()
            for sub in ast.walk(target):
                if isinstance(sub, ast.Call):
                    try:
                        calls.add(ast.unparse(sub.func))
                    except Exception:
                        continue
            return sorted(calls)

        def make_chunk(node: ast.AST, name: str, sym_type: SymbolType) -> CodeChunk:
            start_line = getattr(node, "lineno", 1)
            end_line = getattr(node, "end_lineno", start_line) or start_line
            snippet = "\n".join(lines[start_line - 1 : end_line])
            signature = lines[start_line - 1].strip() if 0 <= start_line - 1 < len(lines) else ""
            doc = ast.get_docstring(node) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)) else ""
            return CodeChunk(
                chunk_id=f"{rel_path}::{name}::{start_line}",
                file_path=rel_path,
                start_line=start_line,
                end_line=max(end_line, start_line),
                commit_hash=commit_hash,
                symbol_name=name,
                symbol_type=sym_type,
                imports=list(imports),
                calls=collect_calls(node),
                signature=signature,
                docstring=(doc or "").strip(),
                code=snippet,
            )

        chunks: list[CodeChunk] = []
        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                chunks.append(make_chunk(node, node.name, SymbolType.CLASS))
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        chunks.append(make_chunk(item, f"{node.name}.{item.name}", SymbolType.METHOD))
            elif isinstance(node, ast.AsyncFunctionDef):
                chunks.append(make_chunk(node, node.name, SymbolType.ASYNC_FUNCTION))
            elif isinstance(node, ast.FunctionDef):
                chunks.append(make_chunk(node, node.name, SymbolType.FUNCTION))

        if not chunks and source_code.strip():
            chunks.append(make_chunk(tree, "<module>", SymbolType.MODULE))
        return chunks
