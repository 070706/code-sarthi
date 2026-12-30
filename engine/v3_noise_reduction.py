#!/usr/bin/env python3
"""CodeSarthi Task 6: Evidence-Backed, Severity-Aware Noise Reduction Engine.

Strictly additive module (does not modify engine/codesarthi_v3.py, datasets,
frozen test.jsonl, or existing evaluation reports).

Addresses verified gaps found in the Task 6 audit of V3's validate_findings_v3()
and legacy src/filtering/noise_filter.py:
  1. Strict line-window evidence validation (closes the diff-fallback loophole).
  2. Post-filter semantic false-positive guards for:
       - Unsupported security claims without a real sink / attack path
       - Safe sanitization & parameterized queries
       - Narrow exception handlers, explicit re-raises, and contextual logging
         (while preserving genuine skipped-rollback / bare / swallowed handlers)
       - Legitimate named UPPER_CASE constants, trivial literals & normal returns
         (while keeping unexplained magic numbers)
       - SHA-256 / BLAKE2 checksums & ETags vs insecure password hashing
  3. Multi-signal duplicate & overlap detection:
       - Issue text similarity
       - Matching normalized evidence snippet on nearby/overlapping lines
       - Overlapping line spans within the same defect family
  4. Severity-aware calibrated confidence gating (selected on validation.jsonl
     ONLY — never on the frozen test set):
       - Preserves verified high/critical-severity findings backed by real
         line evidence and a confirmed sink/defect pattern.
       - Never solves false positives by blindly raising a single global cutoff.
"""

from __future__ import annotations

import ast
import difflib
import json
import re
import sys
from dataclasses import asdict, dataclass
from typing import Any

SEVERITY_RANK = {"low": 1, "medium": 2, "high": 3, "critical": 4}

# ---------------- Domain Regexes ----------------

_SQL_CLAIM_RE = re.compile(r"\b(?:sql\s*injection|sqli|unparameterized\s+query|sql\s+query)\b", re.IGNORECASE)
_CMDI_CLAIM_RE = re.compile(r"\b(?:command\s*injection|os\.system|shell\s*injection|rce)\b", re.IGNORECASE)
_XSS_CLAIM_RE = re.compile(r"\b(?:xss|cross[- ]site\s*scripting|innerhtml|dangerouslysetinnerhtml)\b", re.IGNORECASE)
_PATH_CLAIM_RE = re.compile(r"\b(?:path\s*traversal|directory\s*traversal|lfi|arbitrary\s*file)\b", re.IGNORECASE)
_DESER_CLAIM_RE = re.compile(r"\b(?:deserializ\w*|arbitrary\s*code\s*exec\w*|code\s*inject\w*|pickle|unsafe\s*yaml|new\s+Function|(?<![A-Za-z0-9_])eval\s*\()", re.IGNORECASE)
_CRYPTO_CLAIM_RE = re.compile(
    r"\b(?:weak\s*(?:hash|crypto|cryptograph\w*)|insecure\s*(?:hash|crypto|digest)|sha[- ]?256|sha[- ]?1|md5|fast\s*hash|unsalted)\b",
    re.IGNORECASE,
)
_GENERAL_SEC_CLAIM_RE = re.compile(
    r"\b(?:security\s*vulnerab\w*|inject\w*|exploit\w*|attack\w*|ssrf|csrf|idor|arbitrary\s*code|remote\s*code|privilege\s*escalat\w*)\b",
    re.IGNORECASE,
)
_EXC_BROAD_CLAIM_RE = re.compile(
    r"\b(?:bare\s*except(?:ion)?|broad\s*except(?:ion)?|overbroad\s*except(?:ion)?|swallow(?:ed|s|ing)?\s*(?:broad\s*)?except(?:ion)?|silent(?:ly)?\s*(?:catch|swallow)|catch[- ]all|generic\s*except(?:ion)?|empty\s*except(?:ion)?|unhandled\s*except(?:ion)?)\b",
    re.IGNORECASE,
)
_EXC_ROLLBACK_SKIP_RE = re.compile(
    r"\b(?:rollback|transaction|abort(?:ed)?|skip(?:ped|s)?\s+rollback|partial\s+commit)\b",
    re.IGNORECASE,
)
_MAGIC_NUM_CLAIM_RE = re.compile(r"\b(?:magic\s*number|unexplained\s*(?:literal|constant|number)|hardcoded\s*number)\b", re.IGNORECASE)
_NORMAL_RETURN_CLAIM_RE = re.compile(r"\b(?:normal\s*return|unnecessary\s*return|redundant\s*return|bare\s*return|suspicious\s*return)\b", re.IGNORECASE)

_SQL_SINK_RE = re.compile(
    r"\b(?:execute|executemany|executescript|executeQuery|executeUpdate|rawquery|rawQuery|db\.Query|db\.Exec|cursor\.execute|conn\.execute|\.raw\s*\(|\.query\s*\()",
    re.IGNORECASE,
)
_CMDI_SINK_RE = re.compile(
    r"\b(?:os\.system|os\.popen|subprocess\.(?:run|Popen|call|check_output|check_call)|execSync|child_process\.exec|Runtime\.getRuntime\(\)\.exec|exec\.Command)\b",
)
_XSS_SINK_RE = re.compile(
    r"\b(?:innerHTML|outerHTML|document\.write|dangerouslySetInnerHTML|v-html|\|\s*safe|Markup\s*\(|render_template_string)\b",
)
_PATH_SINK_RE = re.compile(
    r"\b(?:open\s*\(|read_bytes|read_text|write_bytes|write_text|send_file|sendFile|fs\.readFile|fs\.writeFile|os\.path\.join|Path\s*\(|/\s*[a-zA-Z_])",
)
_DESER_SINK_RE = re.compile(
    r"(?:pickle\.loads?|marshal\.loads?|shelve\.open|yaml\.(?:load|unsafe_load|FullLoader)|(?<![A-Za-z0-9_])eval\s*\(|(?<![A-Za-z0-9_])exec\s*\(|\bnew\s+Function\s*\(|unserialize|ObjectInputStream)",
)
_SAFE_DESER_RE = re.compile(r"\b(?:ast\.literal_eval|json\.loads?|yaml\.safe_load|SafeLoader)\b")
_SAFE_SANITIZE_HTML_RE = re.compile(r"\b(?:DOMPurify\.sanitize|bleach\.clean|html\.escape|markupsafe\.escape|escapeHtml|sanitizeHtml|textContent)\b")
_SAFE_PATH_GUARD_RE = re.compile(r"\b(?:is_relative_to|relative_to|commonpath|basename|secure_filename)\b")
_SAFE_SQL_PLACEHOLDER_RE = re.compile(r"(?:\?|%s|\$\d+|:\w+)")
_SAFE_DYNAMIC_IN_PLACEHOLDERS_RE = re.compile(
    r"['\"],\s*['\"]\.join\(\s*(?:['\"](?:\?|%s)['\"]\s+for\s+|\[['\"](?:\?|%s)['\"]\]\s*\*)",
)
_NORMALIZE_ONLY_RE = re.compile(r"\.\s*(?:strip|lower|upper|title|casefold|replace)\s*\(")

_HASH_CHECKSUM_CTX_RE = re.compile(
    r"\b(?:etag|e-tag|checksum|digest|cache_key|cachekey|fingerprint|content_hash|file_hash|body_hash|integrity|hmac|dedup|artifact_hash|blob_hash|sha256sum|asset_hash)\b",
    re.IGNORECASE,
)
_HASH_PASSWORD_CTX_RE = re.compile(
    r"\b(?:password|passwd|pwd|passphrase|credential|secret_hash|user_secret|pin_hash|hash_password|check_password|verify_password)\b",
    re.IGNORECASE,
)
_SAFE_KDF_RE = re.compile(
    r"\b(?:pbkdf2|scrypt|argon2|bcrypt|hashlib\.pbkdf2_hmac|hashlib\.scrypt|check_password_hash|generate_password_hash)\b",
    re.IGNORECASE,
)
_FAST_HASH_RE = re.compile(r"\b(?:hashlib\.(?:md5|sha1|sha256|sha512)|createHash\(\s*['\"](?:md5|sha1|sha256)['\"]|MessageDigest\.getInstance)\b")
_WEAK_HASH_ALWAYS_RE = re.compile(r"\b(?:hashlib\.(?:md5|sha1)|createHash\(\s*['\"](?:md5|sha1)['\"])\b")
_STRONG_NON_PW_HASH_RE = re.compile(r"\b(?:hashlib\.(?:sha256|sha512|blake2b|blake2s)|createHash\(\s*['\"](?:sha256|sha512)['\"])\b")

_UPPER_CONST_ASSIGN_RE = re.compile(r"^\s*(?:final\s+|static\s+final\s+|const\s+|export\s+const\s+)?[A-Z][A-Z0-9_]{1,}\s*(?::[^=]+)?=\s*")
_TRIVIAL_NUMBERS = {"0", "1", "-1", "2", "10", "100", "0.0", "1.0", "100.0"}

_DEFECT_FAMILY_MAP: list[tuple[str, re.Pattern[str]]] = [
    ("sqli", _SQL_CLAIM_RE),
    ("cmdi", _CMDI_CLAIM_RE),
    ("xss", _XSS_CLAIM_RE),
    ("path_traversal", _PATH_CLAIM_RE),
    ("deserialization", _DESER_CLAIM_RE),
    ("weak_crypto", _CRYPTO_CLAIM_RE),
    ("exception_handling", re.compile(r"\b(?:except|exception|error\s*handl|swallow|catch)\b", re.IGNORECASE)),
    ("n_plus_one", re.compile(r"\b(?:n\+1|query\s+inside\s+loop|queries\s+in\s+(?:a\s+)?loop)\b", re.IGNORECASE)),
    ("mutable_default", re.compile(r"\bmutable\s+default\b", re.IGNORECASE)),
    ("null_deref", re.compile(r"\b(?:none|null|optional|dict\.get)\b", re.IGNORECASE)),
    ("resource_leak", re.compile(r"\b(?:resource\s+leak|unclosed|context\s+manager|with\s+open)\b", re.IGNORECASE)),
    ("magic_number", _MAGIC_NUM_CLAIM_RE),
    ("insecure_randomness", re.compile(r"\b(?:random\.|predictable\s+random|insecure\s+random|weak\s+prng)\b", re.IGNORECASE)),
]


@dataclass(frozen=True)
class NoiseReductionConfig:
    # Severity-aware thresholds (calibrated ONLY on validation.jsonl)
    min_confidence_low: float = 0.72
    min_confidence_medium: float = 0.62
    min_confidence_high: float = 0.55
    high_severity_verified_floor: float = 0.45
    min_severity: str = "low"
    require_evidence: bool = True
    evidence_line_window: int = 2
    issue_similarity_threshold: float = 0.68
    line_proximity_window: int = 3
    max_comments_per_pr: int = 25
    enable_semantic_guards: bool = True
    preserve_verified_high_severity: bool = True

    def threshold_for(self, severity: str) -> float:
        sev = severity.lower().strip()
        if sev in {"high", "critical"}:
            return self.min_confidence_high
        if sev == "medium":
            return self.min_confidence_medium
        return self.min_confidence_low


def _normalize_ws(text: str) -> str:
    return " ".join(text.split())


def _issue_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a.lower().strip(), b.lower().strip()).ratio()


def _infer_defect_family(finding: dict[str, Any]) -> str:
    dtype = str(finding.get("defect_type") or "").strip().lower()
    if dtype and dtype not in {"general", "unknown", "code_quality", "security_vulnerability"}:
        return dtype
    blob = f"{finding.get('issue', '')} {finding.get('reason', '')}"
    for family, pat in _DEFECT_FAMILY_MAP:
        if pat.search(blob):
            return family
    return dtype or "general"


def _line_window(file_text: str, line: int, radius: int) -> tuple[str, str]:
    lines = file_text.splitlines()
    if not lines:
        return "", ""
    idx = max(0, min(len(lines) - 1, line - 1))
    exact = lines[idx]
    lo = max(0, idx - radius)
    hi = min(len(lines), idx + radius + 1)
    return exact, "\n".join(lines[lo:hi])


def _enclosing_python_context(file_text: str, target_line: int) -> tuple[ast.FunctionDef | ast.AsyncFunctionDef | None, ast.ExceptHandler | None, ast.AST | None]:
    try:
        tree = ast.parse(file_text)
    except SyntaxError:
        return None, None, None
    enclosing_fn: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    enclosing_exc: ast.ExceptHandler | None = None
    for node in ast.walk(tree):
        lineno = getattr(node, "lineno", None)
        end_lineno = getattr(node, "end_lineno", lineno)
        if lineno is None or end_lineno is None:
            continue
        if lineno <= target_line <= end_lineno:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if enclosing_fn is None or (end_lineno - lineno) < (enclosing_fn.end_lineno - enclosing_fn.lineno):  # type: ignore[operator]
                    enclosing_fn = node
            elif isinstance(node, ast.ExceptHandler):
                if enclosing_exc is None or (end_lineno - lineno) < (enclosing_exc.end_lineno - enclosing_exc.lineno):  # type: ignore[operator]
                    enclosing_exc = node
    return enclosing_fn, enclosing_exc, tree


def _handler_explicitly_reraises(handler: ast.ExceptHandler) -> bool:
    for stmt in handler.body:
        if isinstance(stmt, ast.Raise):
            return True
        if isinstance(stmt, ast.If):
            if any(isinstance(s, ast.Raise) for s in stmt.body) and any(
                isinstance(s, ast.Raise) for s in stmt.orelse
            ):
                return True
    return False


def _handler_logs_with_context(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(handler):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr in {"exception", "error", "warning", "critical"}:
                return True
    return False


def _is_handler_narrow(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return False
    broad_names = {"Exception", "BaseException"}
    if isinstance(handler.type, ast.Name):
        return handler.type.id not in broad_names
    if isinstance(handler.type, ast.Tuple):
        names = [e.id for e in handler.type.elts if isinstance(e, ast.Name)]
        return bool(names) and all(n not in broad_names for n in names)
    return True


def _is_handler_swallowed(handler: ast.ExceptHandler) -> bool:
    if len(handler.body) == 1:
        stmt = handler.body[0]
        if isinstance(stmt, (ast.Pass, ast.Continue)):
            return True
        if isinstance(stmt, ast.Return) and (
            stmt.value is None
            or (
                isinstance(stmt.value, ast.Constant)
                and (stmt.value.value is None or stmt.value.value is False or stmt.value.value == "")
            )
        ):
            return True
    return False


def _collect_safe_placeholder_vars(tree: ast.AST, file_text: str) -> set[str]:
    """Identify local variable names assigned exclusively to safe SQL placeholder joins."""
    safe_vars: set[str] = set()
    lines = file_text.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            lineno = getattr(node, "lineno", 0)
            end_lineno = getattr(node, "end_lineno", lineno)
            if 1 <= lineno <= len(lines):
                assign_src = " ".join(lines[lineno - 1 : end_lineno])
                if _SAFE_DYNAMIC_IN_PLACEHOLDERS_RE.search(assign_src):
                    safe_vars.add(node.targets[0].id)
    return safe_vars


def _sql_call_is_parameterized(file_text: str, target_line: int, exact_line: str) -> bool:
    """Return True if the SQL execute call at target_line uses parameterized bindings safely."""
    try:
        tree = ast.parse(file_text)
    except SyntaxError:
        tree = None

    if tree is not None:
        safe_ph_vars = _collect_safe_placeholder_vars(tree, file_text)
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            lineno = getattr(node, "lineno", 0)
            end_lineno = getattr(node, "end_lineno", lineno)
            if not (lineno <= target_line <= end_lineno):
                continue
            if not isinstance(node.func, ast.Attribute):
                continue
            if node.func.attr not in {"execute", "executemany", "executescript", "raw", "query"}:
                continue
            has_params = len(node.args) >= 2 or any(
                k.arg in {"params", "parameters", "values", "bindings"} for k in node.keywords
            )
            if not has_params:
                continue
            # Ensure the query string itself isn't directly interpolating user data (except safe IN placeholder list)
            q_arg = node.args[0] if node.args else None
            if isinstance(q_arg, ast.Constant) and isinstance(q_arg.value, str):
                return True
            if isinstance(q_arg, ast.JoinedStr):
                fvals = [p for p in q_arg.values if isinstance(p, ast.FormattedValue)]
                if all(
                    isinstance(fv.value, ast.Name)
                    and ("placeholder" in fv.value.id.lower() or fv.value.id in safe_ph_vars)
                    for fv in fvals
                ):
                    return True
                return False
            if isinstance(q_arg, ast.Name):
                if q_arg.id in safe_ph_vars or _SAFE_DYNAMIC_IN_PLACEHOLDERS_RE.search(file_text):
                    return True
                return bool(_SAFE_SQL_PLACEHOLDER_RE.search(exact_line))
            return True

    # Non-Python regex fallback (JS/TS/Java/Go parameterized calls)
    if re.search(r"(?:execute|query|Query|Exec)\s*\([^)]*(?:\?|%s|\$\d+)[^)]*,\s*(?:\[|\(|\{)", exact_line):
        return True
    if re.search(r"(?:execute|query)\s*\([^,]+,\s*\[[^\]]+\]\s*\)", exact_line):
        return True
    return False


def _has_verified_security_sink(claim_text: str, window_text: str, exact_line: str, fn_text: str) -> tuple[bool, str | None]:
    """Check whether a security claim is backed by a concrete sink/attack path in source code."""
    combined_src = f"{exact_line}\n{window_text}"
    if _SQL_CLAIM_RE.search(claim_text):
        if not _SQL_SINK_RE.search(combined_src) and not _SQL_SINK_RE.search(fn_text):
            return False, "unsupported_security_claim"
        return True, None
    if _CMDI_CLAIM_RE.search(claim_text):
        if not _CMDI_SINK_RE.search(combined_src):
            return False, "unsupported_security_claim"
        if "shell=False" in exact_line and "os.system" not in exact_line and "os.popen" not in exact_line:
            return False, "safe_parameterized_or_sanitized"
        return True, None
    if _XSS_CLAIM_RE.search(claim_text):
        if not _XSS_SINK_RE.search(combined_src):
            return False, "unsupported_security_claim"
        if _SAFE_SANITIZE_HTML_RE.search(combined_src):
            return False, "safe_parameterized_or_sanitized"
        return True, None
    if _PATH_CLAIM_RE.search(claim_text):
        if not _PATH_SINK_RE.search(combined_src):
            return False, "unsupported_security_claim"
        if _SAFE_PATH_GUARD_RE.search(fn_text or window_text):
            return False, "safe_parameterized_or_sanitized"
        return True, None
    if _DESER_CLAIM_RE.search(claim_text):
        if _SAFE_DESER_RE.search(exact_line) and not _DESER_SINK_RE.search(exact_line):
            return False, "safe_parameterized_or_sanitized"
        if not _DESER_SINK_RE.search(combined_src):
            return False, "unsupported_security_claim"
        return True, None
    if _CRYPTO_CLAIM_RE.search(claim_text):
        if not _FAST_HASH_RE.search(combined_src):
            return False, "unsupported_security_claim"
        return True, None
    if _GENERAL_SEC_CLAIM_RE.search(claim_text):
        has_any_sink = any(
            pat.search(combined_src)
            for pat in (_SQL_SINK_RE, _CMDI_SINK_RE, _XSS_SINK_RE, _DESER_SINK_RE, _FAST_HASH_RE)
        )
        if not has_any_sink and not re.search(r"\b(?:secret|token|password|api_key|assert\b|chmod|0o777|verify=False|strcpy|gets|sprintf|is_relative_to|BASE_DIR)\b", combined_src):
            return False, "unsupported_security_claim"
    return True, None


def _is_verified_high_severity_pattern(finding: dict[str, Any], exact_line: str, window_text: str, file_text: str) -> bool:
    """Confirm whether a high/critical finding is backed by an objective dangerous sink/pattern."""
    claim = f"{finding.get('issue', '')} {finding.get('reason', '')}"
    src = f"{exact_line}\n{window_text}"
    if _SQL_SINK_RE.search(src) and _SQL_CLAIM_RE.search(claim) and not _sql_call_is_parameterized(file_text, int(finding.get("line") or 1), exact_line):
        return True
    if _CMDI_SINK_RE.search(src) and "shell=False" not in exact_line:
        return True
    if _XSS_SINK_RE.search(src) and not _SAFE_SANITIZE_HTML_RE.search(src):
        return True
    if _DESER_SINK_RE.search(src) and not _SAFE_DESER_RE.search(exact_line):
        return True
    if _HASH_PASSWORD_CTX_RE.search(src) and _FAST_HASH_RE.search(src) and not _SAFE_KDF_RE.search(src):
        return True
    if re.search(r"\b(?:strcpy|gets|sprintf)\s*\(", exact_line):
        return True
    if re.search(r"\bexcept\s*:", exact_line):
        return True
    if re.search(r"\bassert\s+\w+\.is_admin\b", exact_line):
        return True
    if re.search(r"\b(?:random\.choices|random\.randint)\b", exact_line) and re.search(r"\b(?:token|otp|secret|csrf|nonce)\b", src, re.IGNORECASE):
        return True
    if re.search(r"\b(?:verify\s*=\s*False|0o777)\b", exact_line):
        return True
    if re.search(r"\b(?:BASE_DIR|root_dir)\b", src) and _PATH_CLAIM_RE.search(claim) and not _SAFE_PATH_GUARD_RE.search(file_text):
        return True
    if finding.get("status_tier") == "confirmed" and bool(finding.get("defect_type")):
        return True
    return False


def _validate_evidence_at_line(
    finding: dict[str, Any],
    files: dict[str, str],
    diff_text: str,
    window: int,
) -> tuple[bool, str | None, dict[str, bool]]:
    fp = str(finding.get("file") or "")
    ln = int(finding.get("line") or 0)
    ev = str(finding.get("evidence") or "").strip()
    needle = _normalize_ws(ev)

    file_text = files.get(fp)
    checks = {
        "file_exists": file_text is not None,
        "evidence_non_empty": bool(needle) and len(needle) >= 2,
        "valid_line": False,
        "evidence_exact_line": False,
        "evidence_in_line_window": False,
    }
    if not checks["evidence_non_empty"]:
        return False, "missing_code_evidence", checks

    if file_text is not None:
        flines = file_text.splitlines()
        if not (1 <= ln <= len(flines)):
            return False, "invalid_line_number", checks
        checks["valid_line"] = True
        exact, win_text = _line_window(file_text, ln, window)
        if needle in _normalize_ws(exact):
            checks["evidence_exact_line"] = True
            checks["evidence_in_line_window"] = True
            return True, None, checks
        if needle in _normalize_ws(win_text):
            checks["evidence_in_line_window"] = True
            return True, None, checks
        # Strict: do NOT fall back to whole-file or diff-wide matching when file exists!
        return False, "evidence_line_mismatch", checks

    # File snapshot absent: require verbatim evidence inside diff_text hunk for that file.
    if diff_text and needle in _normalize_ws(diff_text):
        checks["evidence_in_line_window"] = True
        return True, None, checks
    return False, "missing_file_and_evidence", checks


def _run_semantic_guards(
    finding: dict[str, Any],
    file_text: str,
    diff_text: str,
) -> tuple[bool, str | None, dict[str, bool]]:
    ln = int(finding.get("line") or 1)
    ev = str(finding.get("evidence") or "")
    claim = f"{finding.get('issue', '')} {finding.get('reason', '')} {finding.get('defect_type', '')}"
    exact_line, window_text = _line_window(file_text, ln, 3) if file_text else (ev, ev)
    enclosing_fn, enclosing_exc, _ = _enclosing_python_context(file_text, ln) if file_text else (None, None, None)

    fn_text = ""
    if enclosing_fn is not None and file_text:
        flines = file_text.splitlines()
        fn_text = "\n".join(flines[enclosing_fn.lineno - 1 : enclosing_fn.end_lineno])
    else:
        fn_text = window_text

    guard_checks = {
        "has_supported_security_sink": True,
        "not_safe_parameterized_or_sanitized": True,
        "not_safe_exception_handling": True,
        "not_legitimate_constant_or_return": True,
        "not_safe_checksum_or_etag": True,
    }

    # 1. Checksums / ETags vs Password hashing (Requirement 9)
    if _CRYPTO_CLAIM_RE.search(claim):
        ctx = f"{fn_text}\n{window_text}\n{ev}"
        is_pw = bool(_HASH_PASSWORD_CTX_RE.search(ctx))
        is_checksum = bool(_HASH_CHECKSUM_CTX_RE.search(ctx))
        is_strong_non_pw = bool(_STRONG_NON_PW_HASH_RE.search(ctx))
        is_weak_always = bool(_WEAK_HASH_ALWAYS_RE.search(ctx))
        if _SAFE_KDF_RE.search(ctx):
            guard_checks["not_safe_checksum_or_etag"] = False
            return False, "safe_password_kdf", guard_checks
        if is_strong_non_pw and not is_pw and not is_weak_always:
            # SHA-256/SHA-512/BLAKE2 in checksum/ETag/cache_key/general non-password context
            if is_checksum or not _HASH_PASSWORD_CTX_RE.search(claim):
                guard_checks["not_safe_checksum_or_etag"] = False
                return False, "safe_checksum_or_etag_hash", guard_checks
        if is_checksum and not is_pw and not is_weak_always:
            guard_checks["not_safe_checksum_or_etag"] = False
            return False, "safe_checksum_or_etag_hash", guard_checks

    # 2. Safe parameterized queries & normalization-only false SQLi (Requirement 6)
    if _SQL_CLAIM_RE.search(claim):
        if _sql_call_is_parameterized(file_text, ln, exact_line):
            guard_checks["not_safe_parameterized_or_sanitized"] = False
            return False, "safe_parameterized_query", guard_checks
        if not _SQL_SINK_RE.search(f"{exact_line}\n{window_text}\n{fn_text}"):
            guard_checks["has_supported_security_sink"] = False
            if _NORMALIZE_ONLY_RE.search(exact_line):
                return False, "safe_input_normalization", guard_checks
            return False, "unsupported_security_claim", guard_checks

    # 3. Other security claims: require verified sink + no sanitization (Requirements 5 & 6)
    if _CMDI_CLAIM_RE.search(claim) or _XSS_CLAIM_RE.search(claim) or _PATH_CLAIM_RE.search(claim) or _DESER_CLAIM_RE.search(claim) or _GENERAL_SEC_CLAIM_RE.search(claim):
        ok_sec, sec_reason = _has_verified_security_sink(claim, window_text, exact_line, fn_text)
        if not ok_sec:
            if sec_reason == "safe_parameterized_or_sanitized":
                guard_checks["not_safe_parameterized_or_sanitized"] = False
            else:
                guard_checks["has_supported_security_sink"] = False
            return False, sec_reason, guard_checks

    # 4. Safe exception handling & explicit re-raises (Requirement 7)
    if _EXC_BROAD_CLAIM_RE.search(claim) and not _EXC_ROLLBACK_SKIP_RE.search(claim):
        if enclosing_exc is not None:
            if _handler_explicitly_reraises(enclosing_exc):
                guard_checks["not_safe_exception_handling"] = False
                return False, "safe_exception_reraise", guard_checks
            if _is_handler_narrow(enclosing_exc) and not _is_handler_swallowed(enclosing_exc):
                guard_checks["not_safe_exception_handling"] = False
                return False, "safe_narrow_exception_handler", guard_checks
            if _handler_logs_with_context(enclosing_exc) and enclosing_exc.type is not None and not _is_handler_swallowed(enclosing_exc):
                guard_checks["not_safe_exception_handling"] = False
                return False, "safe_logged_exception_handler", guard_checks
        else:
            # Regex fallback for non-Python or partial diff context
            if re.search(r"\bexcept\s+(?:[A-Z]\w*Error|\([A-Z]\w*Error)", exact_line):
                guard_checks["not_safe_exception_handling"] = False
                return False, "safe_narrow_exception_handler", guard_checks
            if re.search(r"\braise\b", window_text) and not re.search(r"\bexcept\s*:", exact_line):
                guard_checks["not_safe_exception_handling"] = False
                return False, "safe_exception_reraise", guard_checks

    # 5. Legitimate named constants vs unexplained magic numbers & normal returns (Requirement 8)
    if _MAGIC_NUM_CLAIM_RE.search(claim):
        if _UPPER_CONST_ASSIGN_RE.match(exact_line):
            guard_checks["not_legitimate_constant_or_return"] = False
            return False, "legitimate_named_constant", guard_checks
        if re.search(r"\bFinal\b", exact_line) and "=" in exact_line:
            guard_checks["not_legitimate_constant_or_return"] = False
            return False, "legitimate_named_constant", guard_checks
        # Reusing a named UPPER_CASE constant on this line without raw magic literal
        nums = [n for n in re.findall(r"(?<![A-Za-z0-9_])-?\d+(?:\.\d+)?(?![A-Za-z0-9_])", exact_line)]
        if re.search(r"\b[A-Z][A-Z0-9_]{2,}\b", exact_line) and not [n for n in nums if n not in _TRIVIAL_NUMBERS]:
            guard_checks["not_legitimate_constant_or_return"] = False
            return False, "legitimate_constant_reuse", guard_checks
        if nums and all(n in _TRIVIAL_NUMBERS for n in nums):
            guard_checks["not_legitimate_constant_or_return"] = False
            return False, "trivial_numeric_literal", guard_checks

    if _NORMAL_RETURN_CLAIM_RE.search(claim):
        if re.match(r"^\s*return\b", exact_line):
            guard_checks["not_legitimate_constant_or_return"] = False
            return False, "normal_return_false_positive", guard_checks

    # 6. Safe dict.get() default & HTTP client .get(url, timeout=...) vs Optional dict.get() deref
    if re.search(r"\boptional\s+dict\.get\(\)|\bdict\.get\(\)\s+result", claim, re.IGNORECASE):
        if re.search(r"\b(?:requests|httpx|session|http|client)\.get\s*\(", exact_line):
            guard_checks["not_safe_parameterized_or_sanitized"] = False
            return False, "safe_http_get_not_dict", guard_checks
        if re.search(r"\.get\(\s*['\"][^'\"]+['\"]\s*,\s*(?!None\b)[^)]+\)", exact_line):
            guard_checks["not_safe_parameterized_or_sanitized"] = False
            return False, "safe_dict_get_default", guard_checks

    # Check if the finding's OWN file/hunk shows sanitization for XSS (never bleed across files in multi-file diffs)
    if _XSS_CLAIM_RE.search(claim):
        own_scope = ""
        if file_text:
            own_scope = file_text
        elif diff_text:
            fp_target = str(finding.get("file") or "").replace("\\", "/")
            for part in diff_text.split("diff --git "):
                header_line = part.splitlines()[0] if part else ""
                if fp_target and (f"b/{fp_target}" in header_line or f"+++ b/{fp_target}" in part):
                    own_scope = part
                    break
        if own_scope and _SAFE_SANITIZE_HTML_RE.search(own_scope):
            guard_checks["not_safe_parameterized_or_sanitized"] = False
            return False, "safe_parameterized_or_sanitized", guard_checks

    return True, None, guard_checks


def _find_duplicate_match(
    candidate: dict[str, Any],
    kept: list[dict[str, Any]],
    cfg: NoiseReductionConfig,
) -> tuple[dict[str, Any], str] | None:
    fp = str(candidate.get("file") or "")
    ln = int(candidate.get("line") or 0)
    end_ln = int(candidate.get("end_line") or ln)
    ev_norm = _normalize_ws(str(candidate.get("evidence") or "")).lower()
    issue = str(candidate.get("issue") or "")
    family = _infer_defect_family(candidate)

    for existing in kept:
        if str(existing.get("file") or "") != fp:
            continue
        ex_ln = int(existing.get("line") or 0)
        ex_end = int(existing.get("end_line") or ex_ln)
        ex_ev_norm = _normalize_ws(str(existing.get("evidence") or "")).lower()
        ex_issue = str(existing.get("issue") or "")
        ex_family = _infer_defect_family(existing)

        spans_overlap = not (end_ln < ex_ln or ln > ex_end)
        near = abs(ex_ln - ln) <= cfg.line_proximity_window

        if near and _issue_similarity(ex_issue, issue) >= cfg.issue_similarity_threshold:
            return existing, "issue_similarity"
        if (spans_overlap or near) and ev_norm and ex_ev_norm and (ev_norm == ex_ev_norm):
            if family == ex_family or _issue_similarity(ex_issue, issue) >= 0.35 or "general" in {family, ex_family}:
                return existing, "identical_evidence_overlap"
        if spans_overlap and family == ex_family and family not in {"", "general"}:
            return existing, "overlapping_span_same_family"
        if near and family == ex_family and family not in {"", "general"}:
            return existing, "nearby_same_defect_family"
    return None


def reduce_noise_v3(
    raw_findings: list[dict[str, Any]],
    files: dict[str, str],
    diff_text: str = "",
    config: NoiseReductionConfig | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    """Apply strict line evidence validation, semantic guards, severity-aware gating, and dedup."""
    cfg = config or NoiseReductionConfig()
    min_rank = SEVERITY_RANK.get(cfg.min_severity, 1)

    # Order highest-quality findings first so dedup retains the strongest, best-evidenced record.
    ordered = sorted(
        raw_findings,
        key=lambda f: (
            1 if f.get("status_tier") == "confirmed" else 0,
            SEVERITY_RANK.get(str(f.get("severity", "medium")).lower(), 1),
            float(f.get("confidence", 0.0)),
            len(str(f.get("reason", ""))),
        ),
        reverse=True,
    )

    kept: list[dict[str, Any]] = []
    dropped: list[dict[str, Any]] = []
    drop_summary: dict[str, int] = {}
    stage_summary: dict[str, int] = {}
    high_severity_preserved_overrides = 0

    def _drop(item: dict[str, Any], reason: str, stage: str, checks: dict[str, Any], extra: dict[str, Any] | None = None) -> None:
        drop_summary[reason] = drop_summary.get(reason, 0) + 1
        stage_summary[stage] = stage_summary.get(stage, 0) + 1
        record = {**item, "drop_reason": reason, "drop_stage": stage, "noise_checks": checks}
        if extra:
            record.update(extra)
        dropped.append(record)

    for f in ordered:
        fp = str(f.get("file") or "")
        ln = int(f.get("line") or 0)
        sev = str(f.get("severity") or "medium").lower().strip()
        conf = float(f.get("confidence") or 0.0)
        file_text = files.get(fp, "")
        checks: dict[str, Any] = {}

        if SEVERITY_RANK.get(sev, 1) < min_rank:
            _drop(f, "below_min_severity", "severity_floor", checks)
            continue

        # Stage 1: Strict line-level evidence validation BEFORE confidence gating!
        if cfg.require_evidence:
            ev_ok, ev_reason, ev_checks = _validate_evidence_at_line(f, files, diff_text, cfg.evidence_line_window)
            checks.update(ev_checks)
            if not ev_ok:
                _drop(f, ev_reason or "missing_code_evidence", "evidence_validation", checks)
                continue

        # Stage 2: Semantic false-positive & sanitization guards BEFORE confidence gating!
        if cfg.enable_semantic_guards:
            sem_ok, sem_reason, sem_checks = _run_semantic_guards(f, file_text, diff_text)
            checks.update(sem_checks)
            if not sem_ok:
                _drop(f, sem_reason or "false_positive_guard", "semantic_guard", checks)
                continue

        # Stage 3: Severity-aware confidence gating (protects verified high/critical findings!)
        threshold = cfg.threshold_for(sev)
        confidence_override: str | None = None
        if conf < threshold:
            exact_line, win_text = _line_window(file_text, ln, 2) if file_text else (str(f.get("evidence") or ""), str(f.get("evidence") or ""))
            verified_high = (
                cfg.preserve_verified_high_severity
                and sev in {"high", "critical"}
                and checks.get("evidence_in_line_window", False)
                and conf >= cfg.high_severity_verified_floor
                and _is_verified_high_severity_pattern(f, exact_line, win_text, file_text)
            )
            if verified_high:
                confidence_override = "preserved_verified_high_severity"
                checks["verified_high_severity_override"] = True
                high_severity_preserved_overrides += 1
            else:
                _drop(f, "below_confidence_threshold", "confidence_gate", checks)
                continue

        # Stage 4: Multi-signal duplicate & overlap detection
        dup = _find_duplicate_match(f, kept, cfg)
        if dup is not None:
            existing, signal = dup
            _drop(
                f,
                "duplicate_finding",
                "deduplication",
                checks,
                extra={
                    "duplicate_of": {
                        "file": existing.get("file"),
                        "line": existing.get("line"),
                        "issue": existing.get("issue"),
                        "match_signal": signal,
                    }
                },
            )
            continue

        if len(kept) >= cfg.max_comments_per_pr:
            _drop(f, "max_comments_cap", "comment_cap", checks)
            continue

        kept_record = {**f, "noise_checks": checks, "defect_family": _infer_defect_family(f)}
        if confidence_override:
            kept_record["confidence_override"] = confidence_override
        kept.append(kept_record)

    summary = {
        "input_count": len(raw_findings),
        "kept_count": len(kept),
        "dropped_count": len(dropped),
        "drop_rate": round(len(dropped) / len(raw_findings), 4) if raw_findings else 0.0,
        "drop_summary": drop_summary,
        "stage_summary": stage_summary,
        "high_severity_preserved_overrides": high_severity_preserved_overrides,
        "config": asdict(cfg),
    }
    return kept, dropped, summary


def main() -> int:
    raw = sys.stdin.read().strip()
    payload = json.loads(raw) if raw else {}
    findings = payload.get("findings") or []
    files = payload.get("files") or {}
    diff_text = str(payload.get("diff") or "")
    cfg_raw = payload.get("config") or {}
    cfg = NoiseReductionConfig(**{k: v for k, v in cfg_raw.items() if k in NoiseReductionConfig.__dataclass_fields__})
    kept, dropped, summary = reduce_noise_v3(findings, files, diff_text, cfg)
    print(json.dumps({"kept_findings": kept, "dropped_findings": dropped, "summary": summary}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
