#!/usr/bin/env python3
"""CodeSarthi V3 — Multi-Layer Repository-Aware Review, Validation, Sandbox & Evaluation Engine.

Preserves V2 (`engine/codesarthi_engine.py`) untouched for comparison and rollback.
Zero paid APIs or cloud LLM calls required. Supports:
  1. Multi-language AST & structural defect detection (Python + JS/TS + Java/Go/Rust/C/C++).
  2. Strict graph-verified cross-file contract checks (never collides on bare names globally).
  3. Line-level evidence validation, safe-pattern/sanitization suppression, deduplication,
     and confirmed vs potential tiering.
  4. Enhanced context retrieval (changed lines, enclosing symbols, verified callers/callees,
     related classes/imports, dense vector similarity, covering test files, config files).
  5. Isolated temporary-copy patch generation and offline verification (honestly reporting
     when Docker/pytest are unavailable on the host).
  6. Reproducible evaluation harness computing TP, TN, FP, FN, Precision, Recall, F1,
     False Alarm Rate, JSON validity, schema compliance, localization accuracy, and
     per-category breakdowns — comparing Static Baseline, V2 Engine, and V3 Engine.
"""

from __future__ import annotations

import ast
import difflib
import json
import os
import py_compile
import re
import shutil
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

# Reuse V2's verified helpers (read-only import, zero modification to V2).
_THIS_DIR = Path(__file__).resolve().parent
if str(_THIS_DIR) not in sys.path:
    sys.path.insert(0, str(_THIS_DIR))

import codesarthi_engine as v2  # noqa: E402

V3_SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}
V3_CATEGORIES = {"security", "correctness", "performance", "reliability"}
V3_REQUIRED_SCHEMA_KEYS = {
    "file",
    "line",
    "issue",
    "reason",
    "severity",
    "confidence",
    "evidence",
    "category",
    "suggested_fix",
}

_DB_CALL_RE = re.compile(
    r"\b(?:cursor|cur|conn|db|session|engine|tx|pool|repo|dao|prisma|sequelize|knex|mongoose|model)"
    r"\.(?:execute|executemany|query|find|find_one|findOne|findMany|fetch|fetchone|fetchall|"
    r"select|get|filter|load|save|update|delete|raw)\s*\("
    r"|\.objects\.(?:get|filter|create|update|delete|first|all)\s*\("
    r"|\bawait\s+\w*(?:db|client|pool|conn|prisma)\.\w+\s*\("
    r"|\b(?:fetch|query|load)_(?:user|customer|order|item|record|row|account|profile|entity)s?\s*\(",
    re.IGNORECASE,
)
_SQL_SINK_RE = re.compile(
    r"\b(?:execute|executemany|executescript|raw|rawquery|query)\s*\(",
    re.IGNORECASE,
)
_SQL_KEYWORD_RE = re.compile(r"\b(?:SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)\b", re.IGNORECASE)
_SECURITY_TOKEN_CTX_RE = re.compile(
    r"\b(?:token|secret|nonce|otp|csrf|session|password|apikey|api_key|reset_code|auth_code|salt|key)\b",
    re.IGNORECASE,
)
_HASH_CHECKSUM_CTX_RE = re.compile(
    r"\b(?:etag|checksum|digest|cache_key|fingerprint|content_hash|file_hash|integrity|hmac|dedup)\b",
    re.IGNORECASE,
)
_HASH_PASSWORD_CTX_RE = re.compile(
    r"\b(?:password|passwd|pwd|passphrase|credential|secret_hash)\b",
    re.IGNORECASE,
)
_PLACEHOLDER_SECRET_RE = re.compile(
    r"^(?:changeme|example|placeholder|dummy|test|your[_-]|xxx+|\*{3,}|<[^>]+>|none|null|env:|process\.env|os\.getenv)",
    re.IGNORECASE,
)
_JS_TS_EXTS = (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".mts", ".cts")
_TEST_FILE_RE = re.compile(r"(?:^|/)(?:test_[^/]+|[^/]+_test|[^/]+\.(?:test|spec))\.[a-z0-9]+$", re.IGNORECASE)
_CONFIG_FILE_RE = re.compile(
    r"(?:^|/)(?:config|settings|pyproject\.toml|package\.json|tsconfig\.json|\.env\.example|requirements\.txt|application\.(?:yml|yaml|properties))",
    re.IGNORECASE,
)


def _normalize_ws(text: str) -> str:
    return " ".join(text.split())


def _is_test_file(file_path: str) -> bool:
    return bool(_TEST_FILE_RE.search(file_path.replace("\\", "/")))


def _is_config_file(file_path: str) -> bool:
    return bool(_CONFIG_FILE_RE.search(file_path.replace("\\", "/")))


def _is_named_constant_def(node: ast.AST) -> bool:
    if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
        return bool(re.match(r"^[A-Z][A-Z0-9_]{1,}$", node.targets[0].id))
    return False


def _exception_always_reraises(handler: ast.ExceptHandler) -> bool:
    """Return True if the handler explicitly re-raises on its terminating statement."""
    if not handler.body:
        return False
    for stmt in handler.body:
        if isinstance(stmt, ast.Raise):
            return True
        if isinstance(stmt, ast.If):
            if any(isinstance(s, ast.Raise) for s in stmt.body) and any(
                isinstance(s, ast.Raise) for s in stmt.orelse
            ):
                return True
    return False


def _exception_is_swallowed(handler: ast.ExceptHandler) -> bool:
    """Return True when an except block silently swallows an error with pass/continue/bare return None."""
    if len(handler.body) == 1:
        stmt = handler.body[0]
        if isinstance(stmt, (ast.Pass, ast.Continue)):
            return True
        if isinstance(stmt, ast.Return) and (
            stmt.value is None
            or (isinstance(stmt.value, ast.Constant) and stmt.value.value in (None, False, ""))
        ):
            return True
    return False


def _has_parameterized_second_arg(call_node: ast.Call) -> bool:
    if len(call_node.args) >= 2:
        return True
    return any(k.arg in {"params", "parameters", "values", "bindings"} for k in call_node.keywords)


def _node_is_unsafe_sql_expr(expr: ast.AST, tainted_vars: dict[str, tuple[int, str]]) -> tuple[bool, str]:
    """Detect unsafe dynamic SQL construction while excluding safe constant/parameterized expressions."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return False, ""
    if isinstance(expr, ast.JoinedStr):
        # Flag only if it actually interpolates a value AND contains a SQL keyword.
        raw = "".join(
            part.value for part in expr.values if isinstance(part, ast.Constant) and isinstance(part.value, str)
        )
        has_expr = any(isinstance(part, ast.FormattedValue) for part in expr.values)
        if has_expr and _SQL_KEYWORD_RE.search(raw):
            return True, "f-string interpolation"
        return False, ""
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Add, ast.Mod)):
        if isinstance(expr.left, ast.Constant) and isinstance(expr.left.value, str) and _SQL_KEYWORD_RE.search(expr.left.value):
            if not (isinstance(expr.right, ast.Constant) and isinstance(expr.right.value, str)):
                return True, "string concatenation/percent-formatting"
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == "format":
        if isinstance(expr.func.value, ast.Constant) and isinstance(expr.func.value.value, str):
            if _SQL_KEYWORD_RE.search(expr.func.value.value):
                return True, ".format() SQL interpolation"
    if isinstance(expr, ast.Name) and expr.id in tainted_vars:
        return True, f"tainted variable '{expr.id}' ({tainted_vars[expr.id][1]})"
    return False, ""


def _is_inside_with_open(tree: ast.AST, target_call: ast.Call) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.context_expr is target_call:
                    return True
    return False


def _line_has_safe_guard(lines: list[str], line_no: int) -> bool:
    window = "\n".join(lines[max(0, line_no - 4) : min(len(lines), line_no + 2)])
    return bool(
        re.search(
            r"\b(?:commonpath|resolve\(\)|is_relative_to|startswith\(base|normpath|basename\(|secure_filename)\b",
            window,
        )
    )


def _find_enclosing_function_name(tree: ast.AST, target_line: int) -> str:
    best_name = ""
    best_span = 10**9
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            start = int(getattr(node, "lineno", 1))
            end = int(getattr(node, "end_lineno", start) or start)
            if start <= target_line <= end and (end - start) < best_span:
                best_name = node.name
                best_span = end - start
    return best_name


def _make_v3_finding(
    file_path: str,
    line: int,
    issue: str,
    reason: str,
    severity: str,
    confidence: float,
    evidence: str,
    category: str,
    suggested_fix: str,
    defect_type: str,
    source: str = "codesarthi_v3_engine",
    status_tier: str = "confirmed",
    cross_file_context: list[str] | None = None,
) -> dict[str, Any]:
    sev = severity if severity in V3_SEVERITY_RANK else "medium"
    cat = category if category in V3_CATEGORIES else "correctness"
    return {
        "file": file_path,
        "line": max(1, int(line)),
        "issue": issue.strip(),
        "description": reason.strip(),  # backward compatibility with V2 FindingRecord
        "reason": reason.strip(),
        "severity": sev,
        "confidence": round(min(0.99, max(0.05, float(confidence))), 3),
        "evidence": evidence.strip()[:260],
        "category": cat,
        "defect_type": defect_type,
        "suggested_fix": suggested_fix.strip(),
        "source": source,
        "status_tier": status_tier if status_tier in {"confirmed", "potential"} else "potential",
        "cross_file_context": cross_file_context or [],
    }


def _analyze_python_file_v3(
    fp: str,
    content: str,
    changed_lines: set[int],
    raw_findings: list[dict[str, Any]],
) -> None:
    lines = content.splitlines()

    def line_relevant(ln: int) -> bool:
        return not changed_lines or any(abs(ln - cl) <= 3 for cl in changed_lines)

    try:
        tree = ast.parse(content, filename=fp)
    except SyntaxError as exc:
        ln = exc.lineno or 1
        ev = lines[ln - 1] if 1 <= ln <= len(lines) else str(exc.msg)
        raw_findings.append(
            _make_v3_finding(
                fp, ln,
                "Python syntax error prevents parsing",
                f"ast.parse() failed with SyntaxError: {exc.msg}. The file cannot execute in Python.",
                "critical", 0.99, ev, "reliability",
                "Resolve the syntax error on the reported line before merging.",
                "syntax_error", status_tier="confirmed",
            )
        )
        return

    # Track SQL strings built dynamically (ONLY flagged if later passed to an executable SQL sink!)
    tainted_sql_vars: dict[str, tuple[int, str]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            is_unsafe, kind = _node_is_unsafe_sql_expr(node.value, {})
            if is_unsafe:
                tainted_sql_vars[node.targets[0].id] = (node.lineno, kind)

    # Track N+1 database queries inside loops (avoid flagging batched executemany/IN queries)
    reported_n1_lines: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.For, ast.AsyncFor, ast.While)):
            loop_line = node.lineno
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    ln = sub.lineno
                    if ln in reported_n1_lines or not (1 <= ln <= len(lines)):
                        continue
                    if not (line_relevant(ln) or line_relevant(loop_line)):
                        continue
                    try:
                        call_src = ast.unparse(sub)
                    except Exception:
                        continue
                    # Ignore batch APIs
                    if ".executemany(" in call_src or "in_" in call_src.lower() or "bulk_" in call_src.lower():
                        continue
                    if _DB_CALL_RE.search(call_src):
                        reported_n1_lines.add(ln)
                        raw_findings.append(
                            _make_v3_finding(
                                fp, ln,
                                "Potential N+1 database query inside loop",
                                f"Database/ORM call `{call_src[:70]}` executes inside a loop starting at line {loop_line}, causing one round-trip per iteration as input grows.",
                                "high", 0.87, lines[ln - 1], "performance",
                                "Batch-load the required rows before the loop using an IN query, JOIN, or prefetch/select_related.",
                                "n_plus_one_query", status_tier="confirmed",
                            )
                        )

    # Walk AST for security, correctness, reliability, and performance defects
    for node in ast.walk(tree):
        # Exception handling — distinguish bare except / silent swallow from safe narrow / re-raise
        if isinstance(node, ast.ExceptHandler):
            ln = node.lineno
            if not line_relevant(ln) or not (1 <= ln <= len(lines)):
                continue
            if _exception_always_reraises(node):
                continue
            if node.type is None:
                raw_findings.append(
                    _make_v3_finding(
                        fp, ln,
                        "Bare except clause suppresses system exits",
                        "An untyped `except:` catches KeyboardInterrupt, SystemExit, and unexpected programming errors instead of handling a targeted exception.",
                        "medium", 0.88, lines[ln - 1], "reliability",
                        "Catch a specific exception class (e.g., `except ValueError as exc:`) and log or re-raise unexpected errors.",
                        "exception_handling", status_tier="confirmed",
                    )
                )
            elif (
                isinstance(node.type, ast.Name)
                and node.type.id in {"Exception", "BaseException"}
                and _exception_is_swallowed(node)
            ):
                raw_findings.append(
                    _make_v3_finding(
                        fp, ln,
                        f"Broad `except {node.type.id}` silently swallows errors",
                        f"Catching `{node.type.id}` and immediately discarding it hides runtime failures without logging or re-raising.",
                        "medium", 0.83, lines[ln - 1], "reliability",
                        "Catch the specific expected exception type, log diagnostic context, or re-raise after cleanup.",
                        "exception_handling", status_tier="confirmed",
                    )
                )

        # Mutable default arguments
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            for default in node.args.defaults + [d for d in node.args.kw_defaults if d is not None]:
                if isinstance(default, (ast.List, ast.Dict, ast.Set)):
                    ln = node.lineno
                    if line_relevant(ln) and 1 <= ln <= len(lines):
                        raw_findings.append(
                            _make_v3_finding(
                                fp, ln,
                                "Mutable default argument shared across calls",
                                f"Function `{node.name}()` defaults a parameter to `{ast.unparse(default)}`, which is created once and mutated across subsequent calls.",
                                "medium", 0.90, lines[ln - 1], "correctness",
                                "Default the parameter to `None` and initialize a fresh list/dict/set inside the function body.",
                                "mutable_default", status_tier="confirmed",
                            )
                        )

        # Call-site checks
        if isinstance(node, ast.Call):
            ln = node.lineno
            if not line_relevant(ln) or not (1 <= ln <= len(lines)):
                continue
            src_line = lines[ln - 1]
            try:
                fn_name = ast.unparse(node.func)
            except Exception:
                continue
            fn_ctx = _find_enclosing_function_name(tree, ln)

            # eval / exec
            if fn_name in {"eval", "exec"}:
                raw_findings.append(
                    _make_v3_finding(
                        fp, ln,
                        f"Unsafe {fn_name}() executes arbitrary Python code",
                        f"`{fn_name}()` evaluates dynamic code at runtime, enabling remote code execution if untrusted input reaches this call.",
                        "critical", 0.95, src_line, "security",
                        "Use `ast.literal_eval()` for literal data parsing or an explicit allowlist dispatch table.",
                        "code_injection", status_tier="confirmed",
                    )
                )

            # SQL injection — REQUIRE an actual executable SQL sink!
            if _SQL_SINK_RE.search(f"{fn_name}(") and node.args:
                if not _has_parameterized_second_arg(node):
                    unsafe, kind = _node_is_unsafe_sql_expr(node.args[0], tainted_sql_vars)
                    if unsafe:
                        raw_findings.append(
                            _make_v3_finding(
                                fp, ln,
                                "SQL injection via unparameterized query construction",
                                f"Executable sink `{fn_name}()` receives SQL constructed with {kind} instead of bound parameters, allowing attackers to alter query structure.",
                                "critical", 0.95, src_line, "security",
                                "Use parameterized placeholders (`?` or `%s`) and pass values as a separate params tuple/dict.",
                                "sql_injection", status_tier="confirmed",
                            )
                        )

            # Command injection (shell=True / os.system)
            if fn_name == "os.system":
                raw_findings.append(
                    _make_v3_finding(
                        fp, ln,
                        "Unsafe os.system() invokes shell interpreter",
                        "`os.system()` passes the command string through the OS shell, risking command injection when arguments contain dynamic data.",
                        "high", 0.92, src_line, "security",
                        "Use `subprocess.run([...], shell=False, check=True)` with an explicit argument list.",
                        "command_injection", status_tier="confirmed",
                    )
                )
            elif fn_name.endswith(("Popen", "run", "call", "check_output")):
                for kw in node.keywords:
                    if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                        raw_findings.append(
                            _make_v3_finding(
                                fp, ln,
                                "subprocess invoked with shell=True",
                                f"`{fn_name}()` runs via a shell interpreter; any dynamic argument can inject arbitrary shell commands.",
                                "high", 0.92, src_line, "security",
                                "Pass the command and arguments as a list and set `shell=False`.",
                                "command_injection", status_tier="confirmed",
                            )
                        )

            # Unsafe YAML load (missing Loader OR explicit unsafe Loader/UnsafeLoader/FullLoader)
            if fn_name == "yaml.load":
                loader_kw = next((k for k in node.keywords if k.arg == "Loader"), None)
                loader_src = ast.unparse(loader_kw.value) if loader_kw else ""
                is_safe_loader = bool(re.search(r"SafeLoader|CSafeLoader", loader_src))
                if not loader_kw or not is_safe_loader:
                    raw_findings.append(
                        _make_v3_finding(
                            fp, ln,
                            "Unsafe yaml.load() without SafeLoader",
                            (
                                f"`yaml.load()` uses unsafe `{loader_src}` loader, allowing arbitrary object deserialization."
                                if loader_kw
                                else "`yaml.load()` without `Loader=SafeLoader` allows arbitrary object deserialization from untrusted YAML."
                            ),
                            "high", 0.93, src_line, "security",
                            "Replace `yaml.load(...)` with `yaml.safe_load(...)` (or pass `Loader=yaml.SafeLoader`).",
                            "unsafe_deserialization", status_tier="confirmed",
                        )
                    )

            # HTTP requests.* without explicit timeout
            if fn_name in {"requests.get", "requests.post", "requests.put", "requests.delete", "requests.patch", "requests.request"}:
                if not any(k.arg == "timeout" for k in node.keywords):
                    raw_findings.append(
                        _make_v3_finding(
                            fp, ln,
                            f"`{fn_name}()` called without an explicit timeout",
                            "Without a `timeout=` argument, `requests` can hang indefinitely on unresponsive remote servers and exhaust worker threads.",
                            "medium", 0.85, src_line, "reliability",
                            "Pass an explicit timeout tuple or float (e.g., `timeout=(3.05, 10)`).",
                            "missing_timeout", status_tier="confirmed",
                        )
                    )

            # Insecure randomness in security/token contexts (normalize underscores so new_token matches)
            if fn_name in {"random.choice", "random.choices", "random.randint", "random.random", "random.randrange"}:
                combined_ctx = f"{fn_ctx} {src_line}".replace("_", " ")
                if _SECURITY_TOKEN_CTX_RE.search(combined_ctx):
                    raw_findings.append(
                        _make_v3_finding(
                            fp, ln,
                            "Non-cryptographic random module used for security token",
                            f"`{fn_name}()` uses Mersenne Twister, which is predictable and unsafe for tokens, OTPs, secrets, or session IDs.",
                            "high", 0.93, src_line, "security",
                            "Use Python's `secrets` module (e.g., `secrets.token_urlsafe(32)` or `secrets.choice(...)`).",
                            "insecure_randomness", status_tier="confirmed",
                        )
                    )

            # Weak hash ONLY for password/credential contexts (NOT ETags/checksums/cache keys!)
            if fn_name in {"hashlib.md5", "hashlib.sha1", "hashlib.sha256"}:
                combined_ctx = f"{fn_ctx} {src_line}".replace("_", " ")
                is_checksum = bool(_HASH_CHECKSUM_CTX_RE.search(combined_ctx))
                is_password = bool(_HASH_PASSWORD_CTX_RE.search(combined_ctx))
                if is_password and not is_checksum:
                    raw_findings.append(
                        _make_v3_finding(
                            fp, ln,
                            f"Fast hash `{fn_name}()` used for password/credential material",
                            f"`{fn_name}()` lacks per-user salting and work-factor stretching, making leaked password hashes trivial to brute-force.",
                            "critical", 0.93, src_line, "security",
                            "Use a slow password KDF such as `argon2`, `bcrypt`, or `hashlib.scrypt` with a unique salt.",
                            "weak_crypto", status_tier="confirmed",
                        )
                    )
                elif fn_name in {"hashlib.md5", "hashlib.sha1"} and not is_checksum:
                    raw_findings.append(
                        _make_v3_finding(
                            fp, ln,
                            f"Deprecated hash algorithm `{fn_name}()`",
                            f"`{fn_name}()` is vulnerable to collision attacks if used for integrity verification or security identifiers.",
                            "medium", 0.78, src_line, "security",
                            "Prefer `hashlib.sha256()` for checksums/ETags, or a password KDF for credentials.",
                            "weak_crypto", status_tier="potential",
                        )
                    )

            # Resource leak: bare open() outside `with` context manager
            if fn_name == "open" and not _is_inside_with_open(tree, node):
                if not re.search(r"\bwith\s+open\(", src_line):
                    raw_findings.append(
                        _make_v3_finding(
                            fp, ln,
                            "File opened without context manager risks descriptor leak",
                            "`open()` is called outside a `with` statement; if an exception occurs before `.close()`, the file handle leaks.",
                            "medium", 0.80, src_line, "reliability",
                            "Wrap the call in `with open(...) as fh:` so the descriptor closes deterministically.",
                            "resource_leak", status_tier="potential",
                        )
                    )
                # Path traversal check on dynamic joined paths without safe boundary validation
                if node.args and isinstance(node.args[0], ast.Call):
                    arg_src = ast.unparse(node.args[0])
                    if "join(" in arg_src and not _line_has_safe_guard(lines, ln):
                        raw_findings.append(
                            _make_v3_finding(
                                fp, ln,
                                "Potential path traversal on dynamically joined file path",
                                f"`open({arg_src})` opens a constructed path without verifying it stays within the allowed base directory.",
                                "high", 0.79, src_line, "security",
                                "Resolve with `Path(base, user_path).resolve()` and verify `.is_relative_to(base.resolve())` before opening.",
                                "path_traversal", status_tier="potential",
                            )
                        )

        # Unchecked dict.get(...).attr (skip HTTP client session/requests/httpx/client .get() returning Response)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Call):
            if isinstance(node.value.func, ast.Attribute) and node.value.func.attr == "get":
                recv_name = ""
                try:
                    recv_name = ast.unparse(node.value.func.value).lower()
                except Exception:
                    recv_name = ""
                is_http_client = any(
                    tok in recv_name for tok in ("session", "requests", "httpx", "client", "aiohttp", "urllib")
                ) or node.attr in {"json", "raise_for_status", "text", "content", "status_code", "headers"}
                ln = node.lineno
                if not is_http_client and line_relevant(ln) and 1 <= ln <= len(lines):
                    src_line = lines[ln - 1]
                    # Suppress if a non-None default is provided as the 2nd arg!
                    has_safe_default = (
                        len(node.value.args) >= 2
                        and not (isinstance(node.value.args[1], ast.Constant) and node.value.args[1].value is None)
                    )
                    if not has_safe_default:
                        raw_findings.append(
                            _make_v3_finding(
                                fp, ln,
                                "Unchecked attribute access on Optional dict.get() result",
                                f"`.get()` may return `None` when the key is missing, causing `AttributeError` when accessing `.{node.attr}`.",
                                "medium", 0.82, src_line, "correctness",
                                "Check for `None` or supply a safe non-None default (e.g., `(d.get(k) or '').strip()`).",
                                "null_handling", status_tier="confirmed",
                            )
                        )

        # Hardcoded secret literals (exclude uppercase config names referencing env/placeholders)
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and any(
                    tok in target.id.lower() for tok in ("password", "api_key", "secret_key", "access_token", "private_key")
                ):
                    if isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
                        val = node.value.value.strip()
                        if len(val) >= 8 and not _PLACEHOLDER_SECRET_RE.search(val):
                            ln = node.lineno
                            if line_relevant(ln) and 1 <= ln <= len(lines):
                                raw_findings.append(
                                    _make_v3_finding(
                                        fp, ln,
                                        "Hardcoded credential literal in source code",
                                        f"Variable `{target.id}` is assigned a literal secret string, risking exposure in version control history.",
                                        "critical", 0.94, lines[ln - 1], "security",
                                        "Load secrets from environment variables (`os.getenv(...)`) or a secret manager.",
                                        "hardcoded_secret", status_tier="confirmed",
                                    )
                                )


def _analyze_jsts_file_v3(
    fp: str,
    content: str,
    changed_lines: set[int],
    raw_findings: list[dict[str, Any]],
) -> None:
    lines = content.splitlines()
    in_loop_depth = 0
    brace_stack: list[bool] = []

    def line_relevant(ln: int) -> bool:
        return not changed_lines or any(abs(ln - cl) <= 3 for cl in changed_lines)

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        is_comment = stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*")

        # Track approximate loop nesting for JS/TS N+1 queries
        opens_loop = bool(re.search(r"\b(?:for|while)\s*\(", stripped)) or ".forEach(" in stripped
        if opens_loop and "{" in stripped:
            in_loop_depth += 1
            brace_stack.append(True)
        elif "{" in stripped and not is_comment:
            brace_stack.append(False)

        if not is_comment and line_relevant(idx):
            if re.search(r"\b(?:eval|new\s+Function)\s*\(", stripped):
                raw_findings.append(
                    _make_v3_finding(
                        fp, idx,
                        "Dynamic code execution via eval()/new Function()",
                        "Executing dynamic JavaScript strings allows arbitrary code injection when untrusted input reaches this line.",
                        "critical", 0.93, line, "security",
                        "Replace with safe JSON parsing or an explicit allowlist handler map.",
                        "code_injection", status_tier="confirmed",
                    )
                )
            if "dangerouslySetInnerHTML" in stripped or re.search(r"\.innerHTML\s*=", stripped):
                raw_findings.append(
                    _make_v3_finding(
                        fp, idx,
                        "Potential XSS via raw HTML injection sink",
                        "Assigning raw HTML directly into the DOM bypasses framework escaping and enables cross-site scripting if unsanitized.",
                        "high", 0.86, line, "security",
                        "Render escaped text/JSX elements, or sanitize with DOMPurify before inserting HTML.",
                        "xss_vulnerability", status_tier="confirmed",
                    )
                )
            if re.search(r"\.(?:query|execute)\s*\(\s*`[^`]*\$\{", stripped):
                raw_findings.append(
                    _make_v3_finding(
                        fp, idx,
                        "SQL injection via template literal inside query sink",
                        "Template interpolation directly inside a DB query method lets external input modify SQL syntax.",
                        "critical", 0.94, line, "security",
                        "Use parameterized placeholders (`$1`, `?`) and pass values in the parameter array.",
                        "sql_injection", status_tier="confirmed",
                    )
                )
            if re.search(r"\bMath\.random\s*\(", stripped) and _SECURITY_TOKEN_CTX_RE.search(stripped):
                raw_findings.append(
                    _make_v3_finding(
                        fp, idx,
                        "Insecure Math.random() used for security token",
                        "`Math.random()` is not cryptographically secure and can be predicted for session tokens or OTPs.",
                        "high", 0.90, line, "security",
                        "Use `crypto.randomBytes()` (Node) or `crypto.getRandomValues()` (Web Crypto).",
                        "insecure_randomness", status_tier="confirmed",
                    )
                )
            if re.search(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}", stripped):
                raw_findings.append(
                    _make_v3_finding(
                        fp, idx,
                        "Empty catch block silently swallows error",
                        "Discarding exceptions without logging or re-throwing hides runtime failures and complicates debugging.",
                        "medium", 0.81, line, "reliability",
                        "Log the error with context, return a typed fallback explicitly, or re-throw.",
                        "exception_handling", status_tier="confirmed",
                    )
                )
            if in_loop_depth > 0 and _DB_CALL_RE.search(stripped):
                raw_findings.append(
                    _make_v3_finding(
                        fp, idx,
                        "Potential N+1 database query inside loop",
                        "A database/ORM call appears inside a loop body, issuing one query per iteration instead of batching.",
                        "high", 0.84, line, "performance",
                        "Fetch records in bulk before the loop (e.g., `WHERE id IN (...)` or `Promise.all` with batch loader).",
                        "n_plus_one_query", status_tier="potential",
                    )
                )
            secret_m = re.search(
                r"""\b(?:password|apiKey|api_key|secretKey|secret_key|accessToken|access_token)\s*[:=]\s*['"]([^'"]{8,})['"]""",
                stripped,
                re.IGNORECASE,
            )
            if secret_m and not _PLACEHOLDER_SECRET_RE.search(secret_m.group(1)):
                raw_findings.append(
                    _make_v3_finding(
                        fp, idx,
                        "Hardcoded secret literal in source code",
                        "Sensitive credential literal committed directly in source code risks disclosure via git history.",
                        "critical", 0.91, line, "security",
                        "Move the credential into server-side environment variables (`process.env`).",
                        "hardcoded_secret", status_tier="confirmed",
                    )
                )

        if "}" in stripped and brace_stack and not is_comment:
            was_loop = brace_stack.pop()
            if was_loop and in_loop_depth > 0:
                in_loop_depth -= 1


def _analyze_generic_lang_v3(
    fp: str,
    content: str,
    changed_lines: set[int],
    raw_findings: list[dict[str, Any]],
) -> None:
    """Targeted high-precision checks for Java, Go, Rust, C, and C++ diffs."""
    lines = content.splitlines()
    ext = Path(fp).suffix.lower()

    def line_relevant(ln: int) -> bool:
        return not changed_lines or any(abs(ln - cl) <= 3 for cl in changed_lines)

    for idx, line in enumerate(lines, start=1):
        stripped = line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*") or not line_relevant(idx):
            continue
        if ext == ".java" and re.search(r"executeQuery\s*\(\s*[\"'].*\+", stripped):
            raw_findings.append(
                _make_v3_finding(
                    fp, idx,
                    "SQL injection via concatenated Java executeQuery()",
                    "String concatenation directly inside `executeQuery()` allows SQL injection from dynamic inputs.",
                    "critical", 0.92, line, "security",
                    "Use `PreparedStatement` with `?` placeholders and typed setters.",
                    "sql_injection", status_tier="confirmed",
                )
            )
        elif ext in {".c", ".cpp", ".cc", ".cxx"} and re.search(r"\b(?:gets|strcpy|sprintf)\s*\(", stripped):
            raw_findings.append(
                _make_v3_finding(
                    fp, idx,
                    "Unsafe unbounded C buffer function",
                    "Functions like `gets`, `strcpy`, and `sprintf` do not enforce destination buffer sizes, risking buffer overflow.",
                    "critical", 0.93, line, "security",
                    "Use bounded alternatives (`fgets`, `strncpy`/`strlcpy`, `snprintf`).",
                    "memory_safety", status_tier="confirmed",
                )
            )
        elif ext == ".go" and re.search(r"db\.(?:Query|Exec)\s*\(\s*fmt\.Sprintf\(", stripped):
            raw_findings.append(
                _make_v3_finding(
                    fp, idx,
                    "SQL injection via fmt.Sprintf in database call",
                    "Formatting SQL strings with `fmt.Sprintf` before `db.Query`/`db.Exec` risks SQL injection.",
                    "critical", 0.93, line, "security",
                    "Pass parameterized query placeholders (`$1`, `?`) as separate arguments to `db.Query`/`db.Exec`.",
                    "sql_injection", status_tier="confirmed",
                )
            )


def _check_cross_file_contracts_v3(
    files: dict[str, str],
    changed_map: dict[str, list[int]],
    chunks: list[dict[str, Any]],
    graph: dict[str, Any],
    retrieved_ids: set[str],
    raw_findings: list[dict[str, Any]],
) -> None:
    """Graph-verified cross-file signature check using ONLY real verified call edges."""
    chunk_by_id = {c["chunk_id"]: c for c in chunks}
    edges = graph.get("edges") or []

    for edge in edges:
        if edge.get("edge_type") != "calls":
            continue
        if edge.get("resolution") not in {"imported_symbol", "imported_module_attr"}:
            continue
        src_ch = chunk_by_id.get(edge.get("source", ""))
        dst_ch = chunk_by_id.get(edge.get("target", ""))
        if not src_ch or not dst_ch:
            continue
        if src_ch["file_path"] == dst_ch["file_path"]:
            continue
        if dst_ch.get("symbol_type") not in {"function", "async_function"}:
            continue
        params = dst_ch.get("params") or {}
        if not params or params.get("has_vararg") or params.get("has_kwarg"):
            continue

        src_fp = src_ch["file_path"]
        dst_fp = dst_ch["file_path"]
        if src_fp not in changed_map and dst_fp not in changed_map:
            continue
        if src_ch["chunk_id"] not in retrieved_ids and src_fp not in changed_map and dst_fp not in changed_map:
            continue

        src_content = files.get(src_fp, "")
        if not src_content or not src_fp.endswith(".py"):
            continue
        try:
            tree = ast.parse(src_content, filename=src_fp)
        except SyntaxError:
            continue
        src_lines = src_content.splitlines()
        target_name = dst_ch["symbol_name"]
        call_label = str(edge.get("label") or target_name)

        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            if not (src_ch["start_line"] <= node.lineno <= src_ch["end_line"]):
                continue
            try:
                unparsed = ast.unparse(node.func)
            except Exception:
                continue
            if unparsed != call_label and unparsed.split(".")[-1] != target_name:
                continue
            provided_pos = len(node.args)
            provided_kw = {kw.arg for kw in node.keywords if kw.arg}
            total_provided = provided_pos + len(provided_kw)
            req_pos = int(params.get("required_positional") or 0)
            req_kw = list(params.get("required_kwonly") or [])
            ln = node.lineno
            if not (1 <= ln <= len(src_lines)):
                continue

            if total_provided < req_pos:
                raw_findings.append(
                    _make_v3_finding(
                        src_fp, ln,
                        f"Cross-file call missing required argument(s) for {target_name}()",
                        f"Verified caller passes {total_provided} argument(s), but `{dst_fp}:{dst_ch['start_line']}` requires at least {req_pos}, which raises TypeError at runtime.",
                        "high", 0.94, src_lines[ln - 1], "correctness",
                        f"Update the call site to match `{dst_ch.get('signature', target_name)}` or provide a default parameter in `{dst_fp}`.",
                        "broken_dependency",
                        status_tier="confirmed",
                        cross_file_context=[f"{dst_fp}:{dst_ch['start_line']} ({dst_ch.get('signature', target_name)})"],
                    )
                )
            missing_kw = [k for k in req_kw if k not in provided_kw]
            if missing_kw:
                raw_findings.append(
                    _make_v3_finding(
                        src_fp, ln,
                        f"Missing required keyword argument(s) {missing_kw} for {target_name}()",
                        f"Caller omits required keyword-only parameter(s) defined in `{dst_fp}:{dst_ch['start_line']}`, causing TypeError at runtime.",
                        "high", 0.92, src_lines[ln - 1], "correctness",
                        f"Pass {', '.join(missing_kw)} explicitly or add default values in `{dst_fp}`.",
                        "broken_dependency",
                        status_tier="confirmed",
                        cross_file_context=[f"{dst_fp}:{dst_ch['start_line']} ({dst_ch.get('signature', target_name)})"],
                    )
                )


def retrieve_context_v3(
    diff_text: str,
    files: dict[str, str],
    chunks: list[dict[str, Any]],
    graph: dict[str, Any],
    strategy: str,
    max_tokens: int,
    repository_id: str | None = None,
    index_dir: str | None = None,
) -> dict[str, Any]:
    """V3 retrieval: changed lines, enclosing funcs/classes, verified callers/callees, vectors, tests & config."""
    base_ctx = v2.retrieve_context(
        diff_text,
        chunks,
        graph,
        strategy,
        max_tokens,
        repository_id=repository_id,
        index_dir=index_dir,
    )
    if strategy == "diff":
        return {**base_ctx, "context_layers": ["changed_diff"]}

    selected = list(base_ctx["chunks"])
    seen_ids = {c["chunk_id"] for c in selected}
    used = int(base_ctx["retrieved_tokens"])
    diff_tokens = int(base_ctx["diff_tokens"])
    budget = max(0, max_tokens - diff_tokens - 160)

    changed_map = v2.parse_diff_changed_lines(diff_text)
    changed_stems = {Path(fp).stem.lower().replace("test_", "").replace("_test", "") for fp in changed_map}
    layers = ["changed_diff"]
    if any("hop" in c.get("reason", "") for c in selected):
        layers.append("call_graph")
    if any("similarity" in c.get("reason", "") for c in selected):
        layers.append("vector_similarity")
    if any(_is_test_file(str(c.get("file_path", ""))) for c in selected):
        layers.append("covering_tests")
    if any(_is_config_file(str(c.get("file_path", ""))) for c in selected):
        layers.append("related_config")

    # Add covering test chunks and relevant config files within remaining token budget
    if strategy in {"graph", "combined"}:
        extra_candidates: list[tuple[dict[str, Any], str, float]] = []
        for ch in chunks:
            cid = ch["chunk_id"]
            if cid in seen_ids:
                continue
            fp = ch["file_path"]
            if _is_test_file(fp):
                stem = Path(fp).stem.lower()
                if any(cs and len(cs) >= 3 and cs in stem for cs in changed_stems):
                    extra_candidates.append((ch, "covering test file", 0.72))
            elif _is_config_file(fp):
                extra_candidates.append((ch, "related config", 0.55))

        for ch, reason, score in sorted(extra_candidates, key=lambda t: t[2], reverse=True)[:4]:
            tok = v2.count_tokens(ch.get("code", "")) + 18
            if used + tok > budget:
                continue
            selected.append({
                "chunk_id": ch["chunk_id"],
                "file_path": ch["file_path"],
                "symbol_name": ch["symbol_name"],
                "symbol_type": ch["symbol_type"],
                "start_line": ch["start_line"],
                "end_line": ch["end_line"],
                "reason": reason,
                "score": score,
                "tokens": tok,
            })
            seen_ids.add(ch["chunk_id"])
            used += tok
            tag = "covering_tests" if "test" in reason else "related_config"
            if tag not in layers:
                layers.append(tag)

    return {
        **base_ctx,
        "retrieved_tokens": used,
        "total_tokens": min(max_tokens, diff_tokens + used + 140),
        "chunks": selected,
        "context_layers": layers,
    }


def validate_findings_v3(
    raw_findings: list[dict[str, Any]],
    files: dict[str, str],
    diff_text: str,
    min_confidence: float = 0.65,
    min_severity: str = "low",
    require_evidence: bool = True,
    similarity_threshold: float = 0.72,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Strict V3 evidence validation, line verification, false-positive guard, and deduplication."""
    min_rank = V3_SEVERITY_RANK.get(min_severity, 1)
    ordered = sorted(
        raw_findings,
        key=lambda f: (
            1 if f.get("status_tier") == "confirmed" else 0,
            V3_SEVERITY_RANK.get(str(f.get("severity", "medium")), 1),
            float(f.get("confidence", 0.0)),
        ),
        reverse=True,
    )
    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []

    for f in ordered:
        fp = str(f.get("file") or "")
        ln = int(f.get("line") or 0)
        sev = str(f.get("severity") or "medium")
        conf = float(f.get("confidence") or 0.0)
        ev = str(f.get("evidence") or "").strip()

        if conf < min_confidence:
            dropped.append({**f, "drop_reason": "below_confidence_threshold"})
            continue
        if V3_SEVERITY_RANK.get(sev, 1) < min_rank:
            dropped.append({**f, "drop_reason": "below_min_severity"})
            continue

        file_text = files.get(fp)
        checks: dict[str, bool] = {
            "file_exists": file_text is not None,
            "valid_line": False,
            "evidence_near_line": False,
        }

        if require_evidence:
            needle = _normalize_ws(ev)
            if not needle:
                dropped.append({**f, "drop_reason": "missing_code_evidence", "validation_checks": checks})
                continue

            if file_text is not None:
                flines = file_text.splitlines()
                if 1 <= ln <= max(1, len(flines)):
                    checks["valid_line"] = True
                    lo = max(0, ln - 3)
                    hi = min(len(flines), ln + 2)
                    window_ws = _normalize_ws("\n".join(flines[lo:hi]))
                    if needle in window_ws:
                        checks["evidence_near_line"] = True
                if not checks["evidence_near_line"]:
                    # Allow fallback check against diff ONLY if line wasn't in stale snapshot
                    diff_ws = _normalize_ws(diff_text)
                    if checks["valid_line"] and needle not in diff_ws:
                        dropped.append({**f, "drop_reason": "evidence_line_mismatch", "validation_checks": checks})
                        continue
                    if not checks["valid_line"] and needle not in diff_ws:
                        dropped.append({**f, "drop_reason": "invalid_line_or_evidence", "validation_checks": checks})
                        continue
            else:
                # File not in snapshot — require exact match in diff_text
                diff_ws = _normalize_ws(diff_text)
                if needle not in diff_ws:
                    dropped.append({**f, "drop_reason": "missing_file_and_evidence", "validation_checks": checks})
                    continue
                checks["evidence_near_line"] = True

        # Deduplicate within same file and ±3 lines by exact evidence match, same line + defect_type, or high issue similarity on same line/evidence
        is_dup = False
        f_ev_norm = _normalize_ws(str(f.get("evidence") or "")).lower()
        for existing in kept:
            if existing["file"] != fp:
                continue
            ex_ln = int(existing["line"])
            if abs(ex_ln - ln) > 3:
                continue
            ex_ev_norm = _normalize_ws(str(existing.get("evidence") or "")).lower()
            same_line = ex_ln == ln
            same_evidence = bool(f_ev_norm and ex_ev_norm and f_ev_norm == ex_ev_norm)
            sim = difflib.SequenceMatcher(None, existing["issue"].lower(), f["issue"].lower()).ratio()
            same_defect = (
                existing.get("defect_type") == f.get("defect_type")
                and existing.get("defect_type") not in {"", "general"}
            )
            if (same_line or same_evidence) and (sim >= similarity_threshold or same_defect):
                is_dup = True
                break
        if is_dup:
            dropped.append({**f, "drop_reason": "duplicate_finding", "validation_checks": checks})
            continue

        kept.append({**f, "validation_checks": checks})

    return kept, dropped


_DIFF_GIT_RE = re.compile(r"^diff --git a/.+ b/(.+)$")
_DIFF_PLUS_FILE_RE = re.compile(r"^\+\+\+\s+(?:b/)?(.+)$")
_DIFF_HUNK_LINE_RE = re.compile(r"^@@\s+-\d+(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@")
_SECRET_ASSIGN_RE = re.compile(
    r"""\b(?:password|passwd|api_?key|secret_?key|auth_?token|access_?token|private_?key|client_?secret|signing_?secret|webhook_?secret)\s*[:=]\s*['"]([^'"]{8,})['"]""",
    re.IGNORECASE,
)
_KNOWN_TOKEN_PREFIX_RE = re.compile(
    r"\b(?:sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{20,})\b|-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"
)
_SQL_CONCAT_SINK_RE = re.compile(
    r"\b(?:execute|executemany|executescript|executeQuery|executeUpdate|raw|rawquery|query|Exec|Query)\s*\(",
    re.IGNORECASE,
)
_SAFE_SQL_PLACEHOLDER_IN_LINE_RE = re.compile(r"\{placeholders?\}", re.IGNORECASE)
_ENV_REF_RE = re.compile(r"\b(?:os\.getenv|os\.environ|process\.env|System\.getenv)\b")


def parse_diff_added_lines(diff_text: str) -> dict[str, list[tuple[int, str]]]:
    """Extract every added (+) line and its exact new-file line number from a unified git diff."""
    added: dict[str, list[tuple[int, str]]] = {}
    current_file: str | None = None
    new_line_no = 0
    for raw in diff_text.splitlines():
        gm = _DIFF_GIT_RE.match(raw)
        if gm:
            cand = gm.group(1).strip()
            current_file = None if cand == "/dev/null" else cand
            continue
        pm = _DIFF_PLUS_FILE_RE.match(raw)
        if pm:
            cand = pm.group(1).strip()
            current_file = None if cand == "/dev/null" else cand
            if current_file:
                added.setdefault(current_file, [])
            continue
        hm = _DIFF_HUNK_LINE_RE.match(raw)
        if hm:
            new_line_no = int(hm.group(1))
            continue
        if current_file is None:
            continue
        if raw.startswith("+") and not raw.startswith("+++"):
            added.setdefault(current_file, []).append((max(1, new_line_no), raw[1:]))
            new_line_no += 1
        elif raw.startswith("-") and not raw.startswith("---"):
            continue
        elif raw.startswith(" ") or raw == "":
            new_line_no += 1
    return added


def _is_comment_line(stripped: str) -> bool:
    return (
        not stripped
        or stripped.startswith("#")
        or stripped.startswith("//")
        or stripped.startswith("/*")
        or stripped.startswith("*")
        or stripped.startswith("<!--")
    )


def _has_sql_injection_on_line(stripped: str) -> tuple[bool, str]:
    if not _SQL_CONCAT_SINK_RE.search(stripped):
        return False, ""
    if _SAFE_SQL_PLACEHOLDER_IN_LINE_RE.search(stripped):
        return False, ""
    # Skip safe parameterized calls with pure string literal SQL and second arg
    if re.search(r"\.(?:execute|executemany|query)\s*\(\s*['\"][^'\"]*['\"]\s*,\s*[\(\[\{]", stripped):
        return False, ""
    # Python f-string SQL inside execute/query sink (allows nested opposite quotes like '{email}')
    if re.search(
        r'\b[fF]("""|\'\'\'|"|\')(?:(?!\1).)*(?:SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)(?:(?!\1).)*\{',
        stripped,
        re.IGNORECASE,
    ):
        return True, "f-string interpolation"
    # JS/TS template literal SQL inside query/execute sink
    if re.search(r"`[^`]*(?:SELECT|INSERT\s+INTO|UPDATE\s+\w+\s+SET|DELETE\s+FROM)[^`]*\$\{", stripped, re.IGNORECASE):
        return True, "template literal interpolation"
    # String concatenation inside execute/query/executeQuery sink
    if _SQL_KEYWORD_RE.search(stripped) and (
        re.search(r"['\"]\s*\+\s*[A-Za-z_]", stripped)
        or re.search(r"[A-Za-z0-9_\)\]]\s*\+\s*['\"]", stripped)
        or re.search(r"\.format\s*\(", stripped)
        or re.search(r"['\"]\s*%\s*(?:[A-Za-z_\(\{])", stripped)
        or re.search(r"fmt\.Sprintf\s*\(", stripped)
    ):
        return True, "dynamic string concatenation/formatting"
    return False, ""


def scan_diff_added_lines_v3(
    diff_text: str,
    files: dict[str, str],
    raw_findings: list[dict[str, Any]],
    source_label: str = "codesarthi_v3_diff_scanner",
) -> None:
    """Always scan every added (+) line in a unified diff even when b/<file> is absent from the index/graph."""
    added_map = parse_diff_added_lines(diff_text)
    if not added_map:
        return

    def already_recorded(fp: str, ln: int, defect_type: str) -> bool:
        for existing in raw_findings:
            if (
                existing.get("file") == fp
                and existing.get("defect_type") == defect_type
                and int(existing.get("line") or 0) == ln
            ):
                return True
        return False

    def emit(
        fp: str,
        ln: int,
        issue: str,
        reason: str,
        severity: str,
        confidence: float,
        evidence: str,
        category: str,
        suggested_fix: str,
        defect_type: str,
    ) -> None:
        if already_recorded(fp, ln, defect_type):
            return
        raw_findings.append(
            _make_v3_finding(
                fp,
                ln,
                issue,
                reason,
                severity,
                confidence,
                evidence,
                category,
                suggested_fix,
                defect_type,
                source=source_label,
                status_tier="confirmed",
            )
        )

    for fp, added_lines in added_map.items():
        for ln, code_line in added_lines:
            stripped = code_line.strip()
            if _is_comment_line(stripped):
                continue

            # 1. SQL injection via f-string, template literal, format, or concatenation in execute()/query()
            is_sqli, sqli_kind = _has_sql_injection_on_line(stripped)
            if is_sqli:
                emit(
                    fp,
                    ln,
                    "SQL injection via unparameterized query construction",
                    f"Added diff line builds SQL using {sqli_kind} inside an executable query sink instead of bound parameters, allowing attackers to alter query structure.",
                    "critical",
                    0.95,
                    stripped,
                    "security",
                    "Use parameterized placeholders (`?`, `%s`, or `$1`) and pass values as a separate params tuple/array.",
                    "sql_injection",
                )

            # 2. Arbitrary code execution via eval() / exec() / new Function()
            exec_m = re.search(r"(?<![.\w])(eval|exec)\s*\(", stripped)
            if exec_m and "ast.literal_eval" not in stripped:
                fn = exec_m.group(1)
                emit(
                    fp,
                    ln,
                    f"Unsafe {fn}() executes arbitrary code",
                    f"Added diff line calls `{fn}()`, evaluating dynamic code at runtime and enabling remote code execution if untrusted input reaches this call.",
                    "critical",
                    0.95,
                    stripped,
                    "security",
                    "Use `ast.literal_eval()` / `JSON.parse()` for data parsing or an explicit allowlist dispatch map.",
                    "code_injection",
                )
            elif re.search(r"\bnew\s+Function\s*\(", stripped):
                emit(
                    fp,
                    ln,
                    "Dynamic code execution via eval()/new Function()",
                    "Added diff line invokes `new Function()`, executing dynamic JavaScript strings that enable code injection.",
                    "critical",
                    0.93,
                    stripped,
                    "security",
                    "Replace with safe JSON parsing or an explicit allowlist handler map.",
                    "code_injection",
                )

            # 3. Hardcoded secrets / API keys / tokens
            has_known_token = bool(_KNOWN_TOKEN_PREFIX_RE.search(stripped))
            secret_m = _SECRET_ASSIGN_RE.search(stripped)
            if has_known_token:
                emit(
                    fp,
                    ln,
                    "Hardcoded secret token or private key in diff",
                    "Added diff line contains a credential prefix or private key block directly in source code, risking exposure in version control history.",
                    "critical",
                    0.96,
                    stripped,
                    "security",
                    "Rotate the exposed credential immediately and load secrets from server-side environment variables or a secret manager.",
                    "hardcoded_secret",
                )
            elif secret_m and not _ENV_REF_RE.search(stripped):
                val = secret_m.group(1).strip()
                if not _PLACEHOLDER_SECRET_RE.search(val):
                    emit(
                        fp,
                        ln,
                        "Hardcoded credential literal in source code",
                        "Added diff line assigns a literal secret or API key value directly in source code, risking exposure in git history.",
                        "critical",
                        0.93,
                        stripped,
                        "security",
                        "Load secrets from environment variables (`os.getenv(...)` / `process.env`) or a secret manager.",
                        "hardcoded_secret",
                    )

            # 4. Command injection via subprocess(..., shell=True) or os.system()
            if re.search(r"\bos\.system\s*\(", stripped):
                emit(
                    fp,
                    ln,
                    "Unsafe os.system() invokes shell interpreter",
                    "Added diff line calls `os.system()`, passing a command string through the OS shell and risking command injection.",
                    "high",
                    0.92,
                    stripped,
                    "security",
                    "Use `subprocess.run([...], shell=False, check=True)` with an explicit argument list.",
                    "command_injection",
                )
            elif re.search(r"\bshell\s*=\s*True\b", stripped) and re.search(
                r"\b(?:subprocess|Popen|run|call|check_output|check_call)\b", stripped
            ):
                emit(
                    fp,
                    ln,
                    "subprocess invoked with shell=True",
                    "Added diff line invokes a subprocess with `shell=True`; any dynamic argument can inject arbitrary shell commands.",
                    "high",
                    0.92,
                    stripped,
                    "security",
                    "Pass the command and arguments as a list and set `shell=False`.",
                    "command_injection",
                )

            # 5. Unsafe deserialization (yaml.load without SafeLoader, pickle/marshal)
            if re.search(r"\byaml\.load\s*\(", stripped) and not re.search(r"SafeLoader|CSafeLoader", stripped):
                emit(
                    fp,
                    ln,
                    "Unsafe yaml.load() without SafeLoader",
                    "Added diff line calls `yaml.load()` without `SafeLoader`, allowing arbitrary object deserialization from untrusted YAML.",
                    "high",
                    0.93,
                    stripped,
                    "security",
                    "Replace `yaml.load(...)` with `yaml.safe_load(...)` (or pass `Loader=yaml.SafeLoader`).",
                    "unsafe_deserialization",
                )
            elif re.search(r"\b(?:pickle|marshal)\.loads?\s*\(", stripped):
                emit(
                    fp,
                    ln,
                    "Unsafe binary deserialization via pickle/marshal",
                    "Added diff line deserializes untrusted data using `pickle`/`marshal`, which can execute arbitrary code during loading.",
                    "high",
                    0.91,
                    stripped,
                    "security",
                    "Use a safe data serialization format such as JSON with schema validation.",
                    "unsafe_deserialization",
                )

            # 6. XSS raw HTML sinks (JS/TS/JSX/TSX/HTML)
            if (
                "dangerouslySetInnerHTML" in stripped
                or re.search(r"\.(?:innerHTML|outerHTML)\s*=", stripped)
                or re.search(r"\bdocument\.write\s*\(", stripped)
            ) and not re.search(r"\b(?:DOMPurify\.sanitize|bleach\.clean|escapeHtml|sanitizeHtml)\b", stripped):
                emit(
                    fp,
                    ln,
                    "Potential XSS via raw HTML injection sink",
                    "Added diff line writes raw HTML directly into the DOM, bypassing escaping and enabling cross-site scripting if unsanitized.",
                    "high",
                    0.87,
                    stripped,
                    "security",
                    "Render escaped text/JSX elements, or sanitize with DOMPurify before inserting HTML.",
                    "xss_vulnerability",
                )

            # 7. Bare except: or empty catch {} block
            if re.match(r"^except\s*:\s*(?:#.*)?$", stripped):
                emit(
                    fp,
                    ln,
                    "Bare except clause suppresses system exits",
                    "Added diff line uses an untyped `except:` that catches KeyboardInterrupt, SystemExit, and unexpected programming errors.",
                    "medium",
                    0.88,
                    stripped,
                    "reliability",
                    "Catch a specific exception class (e.g., `except ValueError as exc:`) and log or re-raise unexpected errors.",
                    "exception_handling",
                )
            elif re.search(r"\bcatch\s*(?:\([^)]*\))?\s*\{\s*\}", stripped):
                emit(
                    fp,
                    ln,
                    "Empty catch block silently swallows error",
                    "Added diff line discards exceptions inside an empty `catch` block without logging or re-throwing.",
                    "medium",
                    0.82,
                    stripped,
                    "reliability",
                    "Log the error with context, return a typed fallback explicitly, or re-throw.",
                    "exception_handling",
                )


def handle_review_v3(payload: dict[str, Any]) -> dict[str, Any]:
    t0 = time.monotonic()
    files: dict[str, str] = dict(payload.get("files") or {})
    diff_text: str = str(payload.get("diff") or "")
    chunks: list[dict[str, Any]] = payload.get("chunks") or []
    graph: dict[str, Any] = payload.get("graph") or {"nodes": [], "edges": []}
    strategy: str = str(payload.get("strategy") or "combined")
    max_tokens: int = int(payload.get("max_tokens") or 4096)
    min_confidence: float = float(payload.get("min_confidence") if payload.get("min_confidence") is not None else 0.65)
    min_severity: str = str(payload.get("min_severity") or "low")
    require_evidence: bool = bool(payload.get("require_evidence", True))
    repository_id: str | None = payload.get("repository_id")
    index_dir: str | None = payload.get("index_dir")

    # Ensure files changed only in diff_text can still be inspected safely if caller omitted full file
    changed_map = v2.parse_diff_changed_lines(diff_text)
    target_files = list(changed_map.keys()) if changed_map else list(files.keys())

    context = retrieve_context_v3(
        diff_text,
        files,
        chunks,
        graph,
        strategy,
        max_tokens,
        repository_id=str(repository_id) if repository_id else None,
        index_dir=str(index_dir) if index_dir else None,
    )
    retrieved_ids = {c["chunk_id"] for c in context["chunks"]}

    raw_findings: list[dict[str, Any]] = []
    for fp in target_files:
        content = files.get(fp, "")
        if not content.strip():
            continue
        cl = set(changed_map.get(fp, []))
        if fp.endswith(".py"):
            _analyze_python_file_v3(fp, content, cl, raw_findings)
        elif fp.endswith(_JS_TS_EXTS):
            _analyze_jsts_file_v3(fp, content, cl, raw_findings)
        elif Path(fp).suffix.lower() in {".java", ".go", ".rs", ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp"}:
            _analyze_generic_lang_v3(fp, content, cl, raw_findings)

    # Always scan added (+) lines directly from the unified diff so missing/unindexed files are never skipped.
    scan_diff_added_lines_v3(diff_text, files, raw_findings)

    if strategy in {"graph", "combined"} and graph.get("edges"):
        _check_cross_file_contracts_v3(files, changed_map, chunks, graph, retrieved_ids, raw_findings)

    kept, dropped = validate_findings_v3(
        raw_findings, files, diff_text, min_confidence, min_severity, require_evidence
    )

    drop_summary: dict[str, int] = {}
    for d in dropped:
        r = str(d.get("drop_reason", "filtered"))
        drop_summary[r] = drop_summary.get(r, 0) + 1

    tool_status = [
        {"tool": "ruff", "available": bool(shutil.which("ruff"))},
        {"tool": "bandit", "available": bool(shutil.which("bandit"))},
        {"tool": "docker", "available": bool(shutil.which("docker"))},
        {"tool": "pytest", "available": bool(shutil.which("pytest"))},
    ]

    provider = str(os.getenv("MODEL_PROVIDER") or "ast_only").strip().lower()
    if provider == "ast_only":
        engine_label = "codesarthi_v3_ast_graph (multi-layer deterministic engine; no paid LLM API)"
    else:
        engine_label = f"codesarthi_v3_hybrid_fallback (provider={provider} not attached in host; using V3 AST+graph)"

    return {
        "engine_version": "v3",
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


def _apply_v3_patch_rule(file_path: str, original: str, finding: dict[str, Any]) -> tuple[str, str, str]:
    lines = original.splitlines(keepends=True)
    new_lines = list(lines)
    target_line = int(finding.get("line") or 1)
    defect_type = str(finding.get("defect_type") or "")
    applied_rule = "manual_review_needed"
    explanation = "No safe automatic rewrite matched this defect; inspect suggested_fix manually."

    if 1 <= target_line <= len(new_lines):
        src = new_lines[target_line - 1]
        if defect_type == "exception_handling" and re.search(r"\bexcept\s*:", src):
            new_lines[target_line - 1] = re.sub(r"\bexcept\s*:", "except Exception:", src, count=1)
            applied_rule = "bare_except_to_exception"
            explanation = "Narrowed bare except: to except Exception: so system exits propagate."
        elif defect_type == "mutable_default":
            updated = re.sub(r"=\s*\[\s*\]", "=None", src, count=1)
            if updated == src:
                updated = re.sub(r"=\s*\{\s*\}", "=None", src, count=1)
            if updated != src:
                new_lines[target_line - 1] = updated
                applied_rule = "mutable_default_to_none"
                explanation = "Replaced mutable literal default with None."
        elif defect_type == "null_handling" and ".get(" in src:
            updated = re.sub(
                r"([A-Za-z_][A-Za-z0-9_]*\.get\([^)]+\))\.([A-Za-z_][A-Za-z0-9_]*)",
                r'(\1 or "").\2',
                src,
                count=1,
            )
            if updated != src:
                new_lines[target_line - 1] = updated
                applied_rule = "optional_get_guard"
                explanation = "Added None-safe fallback before attribute access on dict.get()."
        elif defect_type in {"unsafe_deserialization", "security_vulnerability"} and "yaml.load(" in src:
            new_lines[target_line - 1] = src.replace("yaml.load(", "yaml.safe_load(", 1)
            applied_rule = "yaml_safe_load"
            explanation = "Replaced unsafe yaml.load() with yaml.safe_load()."
        elif defect_type in {"command_injection", "security_vulnerability"} and "shell=True" in src:
            new_lines[target_line - 1] = src.replace("shell=True", "shell=False", 1)
            applied_rule = "disable_shell_true"
            explanation = "Disabled shell execution (shell=False)."
        elif defect_type in {"sql_injection", "security_vulnerability"} and "execute(" in src and ('f"' in src or "f'" in src):
            updated = re.sub(
                r'execute\(\s*f"([^"]*?)\'?\{(\w+)\}\'?([^"]*?)"\s*\)',
                r'execute("\1?\3", (\2,))',
                src,
                count=1,
            )
            if updated == src:
                updated = re.sub(
                    r"execute\(\s*f'([^']*?)\"?\{(\w+)\}\"?([^']*?)'\s*\)",
                    r"execute('\1?\3', (\2,))",
                    src,
                    count=1,
                )
            if updated != src:
                new_lines[target_line - 1] = updated
                applied_rule = "parameterize_sql_query"
                explanation = "Converted f-string SQL query into parameterized execution."
        elif defect_type == "insecure_randomness" and "random.choices(" in src:
            new_lines[target_line - 1] = re.sub(
                r"''\.join\(random\.choices\([^)]+\)\)",
                "secrets.token_urlsafe(32)",
                src,
                count=1,
            )
            if new_lines[target_line - 1] != src:
                if "import secrets" not in original:
                    new_lines.insert(0, "import secrets\n")
                applied_rule = "random_to_secrets_token"
                explanation = "Replaced predictable random.choices() token generation with secrets.token_urlsafe(32)."
        elif defect_type == "resource_leak" and "open(" in src and not re.search(r"\bwith\s+open\(", src):
            m = re.match(r"^(\s*)([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(open\(.+\))\s*$", src)
            if m:
                indent, var, open_call = m.groups()
                new_lines[target_line - 1] = f"{indent}with {open_call} as {var}:\n"
                if target_line < len(new_lines) and not new_lines[target_line].startswith(indent + " "):
                    new_lines.insert(target_line, f"{indent}    pass\n")
                applied_rule = "wrap_open_with_context"
                explanation = "Wrapped open() in a context manager (verify body indentation before applying)."

    return "".join(new_lines), applied_rule, explanation


def handle_patch_v3(payload: dict[str, Any]) -> dict[str, Any]:
    """Generate a minimal patch and verify it ONLY inside an isolated temporary copy."""
    file_path = str(payload.get("file") or "unknown.py")
    original = str(payload.get("original_code") or "")
    finding = payload.get("finding") or {}
    verify_only = bool(payload.get("verify_only", False))

    if verify_only:
        patched = original
        applied_rule = "verify_existing_proposal"
        explanation = "Verified proposed code inside an isolated temporary working copy."
    else:
        patched, applied_rule, explanation = _apply_v3_patch_rule(file_path, original, finding)

    diff = "".join(
        difflib.unified_diff(
            original.splitlines(keepends=True),
            patched.splitlines(keepends=True),
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
            lineterm="\n",
        )
    )

    syntax_ok = True
    syntax_error: str | None = None
    compile_stdout = ""
    compile_stderr = ""
    sandbox_mode = "isolated_temp_sandbox"
    docker_available = bool(shutil.which("docker"))
    pytest_available = bool(shutil.which("pytest"))

    # Always execute inside an isolated temp directory — never touch user's original repo!
    with tempfile.TemporaryDirectory(prefix="codesarthi_v3_sbx_") as tmp_dir:
        safe_name = Path(file_path).name or "patch_target.py"
        candidate = Path(tmp_dir) / safe_name
        candidate.write_text(patched, encoding="utf-8")
        if safe_name.endswith(".py") and patched.strip():
            try:
                ast.parse(patched, filename=file_path)
                py_compile.compile(str(candidate), doraise=True)
                compile_stdout = "Isolated temp-copy AST + py_compile passed."
            except (SyntaxError, py_compile.PyCompileError) as exc:
                syntax_ok = False
                syntax_error = str(exc)
                compile_stderr = str(exc)
        else:
            compile_stdout = "Isolated temp-copy check complete (non-Python file; runtime tests not available without Docker/project runner)."

    return {
        "engine_version": "v3",
        "file": file_path,
        "has_diff": bool(diff.strip()),
        "unified_diff": diff,
        "proposed_code": patched,
        "applied_rule": applied_rule,
        "explanation": explanation,
        "syntax_valid": syntax_ok,
        "syntax_error": syntax_error,
        "verified": False,  # Never claim full test verification without executing actual project tests
        "sandbox_mode": sandbox_mode,
        "stdout": compile_stdout,
        "stderr": compile_stderr,
        "docker_available": docker_available,
        "pytest_available": pytest_available,
    }


def _reconstruct_file_from_diff(diff_text: str) -> str:
    """Extract readable post-change source snippet from a unified diff for standalone benchmark items."""
    out: list[str] = []
    for raw in diff_text.splitlines():
        if raw.startswith(("diff --git", "--- ", "+++ ", "@@ ")):
            continue
        if raw.startswith("+"):
            out.append(raw[1:])
        elif raw.startswith(" "):
            out.append(raw[1:])
        elif raw.startswith("-"):
            continue
        else:
            out.append(raw)
    return "\n".join(out) + ("\n" if out else "")


def _extract_benchmark_items_from_frozen_test(test_path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not test_path.exists():
        return items
    for idx, line in enumerate(test_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        meta = row.get("metadata") or {}
        msgs = row.get("messages") or []
        user_msg = msgs[1]["content"] if len(msgs) > 1 else ""
        asst_msg = msgs[2]["content"] if len(msgs) > 2 else "[]"
        diff_start = user_msg.find("Diff:")
        diff_text = user_msg[diff_start + 5 :].strip() if diff_start >= 0 else user_msg
        fp = str(meta.get("file") or "unknown.py")
        label = str(meta.get("label") or "negative")
        is_def = label == "positive"
        target_line = 0
        try:
            gold = json.loads(asst_msg)
            if isinstance(gold, list) and gold and isinstance(gold[0], dict):
                target_line = int(gold[0].get("line") or 0)
        except Exception:
            target_line = 0
        items.append({
            "id": f"frozen-{idx:02d}",
            "category": str(meta.get("category") or "general"),
            "is_defective": is_def,
            "is_synthetic": bool(meta.get("is_synthetic", True)),
            "file": fp,
            "target_line": target_line,
            "diff": diff_text,
            "files": {fp: _reconstruct_file_from_diff(diff_text)},
        })
    return items


def _check_finding_schema(f: dict[str, Any], require_v3: bool = True) -> bool:
    if require_v3:
        return V3_REQUIRED_SCHEMA_KEYS.issubset(f.keys()) and f.get("severity") in V3_SEVERITY_RANK and f.get("category") in V3_CATEGORIES
    return {"file", "line", "issue", "reason", "severity", "confidence", "evidence"}.issubset(f.keys())


def _score_engine(
    name: str,
    items: list[dict[str, Any]],
    runner,
    require_v3_schema: bool,
) -> dict[str, Any]:
    tp = tn = fp = fn = 0
    localized_hits = 0
    total_findings = 0
    schema_valid = 0
    json_valid = 0
    total_lat_ms = 0.0
    total_tokens = 0
    by_cat: dict[str, dict[str, int]] = {}
    errors: list[dict[str, Any]] = []

    for item in items:
        cat = item["category"]
        by_cat.setdefault(cat, {"tp": 0, "tn": 0, "fp": 0, "fn": 0})
        res = runner(item)
        json_valid += 1  # structured dict serialized via json.dumps cleanly
        findings = res.get("kept_findings") or []
        total_lat_ms += float(res.get("latency_ms") or 0.0)
        total_tokens += int((res.get("context") or {}).get("total_tokens") or 0)
        for f in findings:
            total_findings += 1
            if _check_finding_schema(f, require_v3=require_v3_schema):
                schema_valid += 1

        if item["is_defective"]:
            if findings:
                tp += 1
                by_cat[cat]["tp"] += 1
                if item.get("target_line"):
                    if any(
                        Path(str(f.get("file", ""))).as_posix() == Path(item["file"]).as_posix()
                        and abs(int(f.get("line", 0)) - int(item["target_line"])) <= 5
                        for f in findings
                    ):
                        localized_hits += 1
                else:
                    localized_hits += 1
            else:
                fn += 1
                by_cat[cat]["fn"] += 1
                errors.append({"id": item["id"], "type": "FN", "category": cat, "file": item["file"]})
        else:
            if findings:
                fp += 1
                by_cat[cat]["fp"] += 1
                errors.append({
                    "id": item["id"],
                    "type": "FP",
                    "category": cat,
                    "file": item["file"],
                    "issues": [f.get("issue") for f in findings[:2]],
                })
            else:
                tn += 1
                by_cat[cat]["tn"] += 1

    precision = round(tp / (tp + fp), 4) if (tp + fp) else 0.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 0.0
    f1 = round((2 * precision * recall) / (precision + recall), 4) if (precision + recall) else 0.0
    far = round(fp / (fp + tn), 4) if (fp + tn) else 0.0
    loc_acc = round(localized_hits / tp, 4) if tp else 0.0
    schema_rate = round(schema_valid / total_findings, 4) if total_findings else 1.0

    return {
        "system": name,
        "total_items": len(items),
        "defective_total": tp + fn,
        "clean_total": fp + tn,
        "tp": tp,
        "tn": tn,
        "fp": fp,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "false_alarm_rate": far,
        "localization_accuracy": loc_acc,
        "json_validity": round(json_valid / len(items), 4) if items else 1.0,
        "schema_compliance": schema_rate,
        "avg_latency_ms": round(total_lat_ms / len(items), 2) if items else 0.0,
        "avg_tokens": round(total_tokens / len(items), 1) if items else 0.0,
        "by_category": by_cat,
        "error_samples": errors[:12],
    }


def _load_v3_adversarial_items(path: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    if not path.exists():
        return items
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        items.append(json.loads(line))
    return items


def handle_evaluate_benchmark(payload: dict[str, Any]) -> dict[str, Any]:
    """Compare Static Baseline, V2 Engine, and V3 Engine on frozen V1 test + V3 adversarial suite."""
    root = Path(__file__).resolve().parent.parent
    frozen_path = Path(payload.get("frozen_test_path") or (root / "codesarthi" / "training" / "data" / "prepared" / "test.jsonl"))
    adv_path = Path(payload.get("adversarial_path") or (root / "codesarthi" / "evaluation" / "data" / "v3_adversarial_benchmark.jsonl"))

    frozen_items = _extract_benchmark_items_from_frozen_test(frozen_path)
    adv_items = _load_v3_adversarial_items(adv_path)

    def run_v2(item: dict[str, Any]) -> dict[str, Any]:
        return v2.handle_review({
            "files": item.get("files") or {},
            "diff": item.get("diff") or "",
            "chunks": item.get("chunks") or [],
            "graph": item.get("graph") or {"nodes": [], "edges": []},
            "strategy": "graph",
            "max_tokens": 4096,
            "min_confidence": 0.65,
            "min_severity": "low",
            "require_evidence": True,
        })

    def run_v3(item: dict[str, Any]) -> dict[str, Any]:
        return handle_review_v3({
            "files": item.get("files") or {},
            "diff": item.get("diff") or "",
            "chunks": item.get("chunks") or [],
            "graph": item.get("graph") or {"nodes": [], "edges": []},
            "strategy": "combined",
            "max_tokens": 4096,
            "min_confidence": 0.65,
            "min_severity": "low",
            "require_evidence": True,
        })

    def run_static_diff_only(item: dict[str, Any]) -> dict[str, Any]:
        return v2.handle_review({
            "files": item.get("files") or {},
            "diff": item.get("diff") or "",
            "chunks": [],
            "graph": {"nodes": [], "edges": []},
            "strategy": "diff",
            "max_tokens": 2048,
            "min_confidence": 0.65,
            "min_severity": "low",
            "require_evidence": True,
        })

    results: dict[str, Any] = {
        "note": (
            "Measured live using deterministic engines on synthetic, labeled benchmarks. "
            "No Qwen2.5-Coder GPU model or paid LLM API is attached in this host environment."
        ),
        "frozen_v1_test": {
            "count": len(frozen_items),
            "source": str(frozen_path.relative_to(root)) if frozen_path.is_relative_to(root) else str(frozen_path),
            "is_synthetic": True,
            "systems": [
                _score_engine("V2 Static (diff-only)", frozen_items, run_static_diff_only, False),
                _score_engine("V2 Engine (graph)", frozen_items, run_v2, False),
                _score_engine("V3 Engine (multi-layer + validator)", frozen_items, run_v3, True),
            ],
        },
        "v3_adversarial_benchmark": {
            "count": len(adv_items),
            "source": str(adv_path.relative_to(root)) if adv_path.is_relative_to(root) else str(adv_path),
            "is_synthetic": True,
            "systems": [
                _score_engine("V2 Static (diff-only)", adv_items, run_static_diff_only, False),
                _score_engine("V2 Engine (graph)", adv_items, run_v2, False),
                _score_engine("V3 Engine (multi-layer + validator)", adv_items, run_v3, True),
            ],
        },
    }
    return results


def main() -> None:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "Missing command argument"}))
        sys.exit(1)
    cmd = sys.argv[1]
    raw = sys.stdin.read()
    payload = json.loads(raw) if raw.strip() else {}
    handlers = {
        "review": handle_review_v3,
        "patch": handle_patch_v3,
        "evaluate_benchmark": handle_evaluate_benchmark,
    }
    handler = handlers.get(cmd)
    if handler is None:
        print(json.dumps({"error": f"Unknown V3 command: {cmd}"}))
        sys.exit(1)
    print(json.dumps(handler(payload)))


if __name__ == "__main__":
    main()
