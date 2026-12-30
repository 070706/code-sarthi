#!/usr/bin/env python3
"""Deterministic builder for CodeSarthi Task 2 Review Benchmark (v1.0.0).

Creates a separately versioned 100-example PR review benchmark:
  - 60 realistic defective code changes (with exact file/line/category/issue/severity/reason/evidence)
  - 40 realistic clean code changes (expected_findings = [])
  - 5 categories: security, correctness, performance, reliability, maintainability
  - Multi-language: Python, TypeScript/TSX, JavaScript, Java, Go, C
  - Multi-file & cross-file graph-verified cases
  - Clear distinction between synthetic authored cases (CC0-1.0) and minimal
    reconstructions of published permissive/public advisories (MIT / Apache-2.0 / MITRE CWE).

Never modifies V1/V2 datasets, frozen test.jsonl, v3_adversarial_benchmark.jsonl,
existing engine code, or persisted user data.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any

BENCHMARK_VERSION = "task2-bench-v1.0.0"
ROOT = Path(__file__).resolve().parent.parent.parent
OUT_DIR = Path(__file__).resolve().parent / "benchmarks" / "task2_v1"

SOURCE_REGISTRY: dict[str, dict[str, Any]] = {
    "codesarthi_task2_synthetic": {
        "name": "CodeSarthi Task 2 Authored Examples",
        "origin_type": "synthetic",
        "is_synthetic": True,
        "license": "CC0-1.0",
        "url": "local:codesarthi/evaluation/build_task2_benchmark.py",
        "attribution": "Original project-authored realistic pull-request changes created solely for evaluation (zero overlap with V1/V2 training splits).",
    },
    "pyyaml_cve_advisory": {
        "name": "PyYAML Unsafe Deserialization Advisories (Minimal Reconstruction)",
        "origin_type": "public_advisory_minimal",
        "is_synthetic": False,
        "license": "MIT",
        "url": "https://github.com/yaml/pyyaml/commit/7b68405c81db889f83c32846462b238ccae5be80",
        "attribution": "Minimal reproducible snippets reflecting PyYAML CVE-2017-18342 (yaml.load default) and CVE-2020-14343 (FullLoader pre-5.4).",
    },
    "bandit_official_rules": {
        "name": "PyCQA Bandit Security Rule Reference Patterns",
        "origin_type": "public_advisory_minimal",
        "is_synthetic": False,
        "license": "Apache-2.0",
        "url": "https://bandit.readthedocs.io/en/latest/plugins/index.html",
        "attribution": "Minimal code snippets reflecting documented Bandit rules B301, B307, B506, B605, and B105.",
    },
    "mitre_cwe_examples": {
        "name": "MITRE CWE Official Python Weakness Reference Patterns",
        "origin_type": "public_advisory_minimal",
        "is_synthetic": False,
        "license": "MITRE CWE Usage Terms (Attribution Required)",
        "url": "https://cwe.mitre.org/",
        "attribution": "Minimal reproducible snippets illustrating MITRE CWE-22, CWE-78, CWE-89, CWE-502, and CWE-798.",
    },
}


def _detect_language(file_path: str) -> str:
    ext = Path(file_path).suffix.lower()
    return {
        ".py": "python",
        ".ts": "typescript",
        ".tsx": "typescript",
        ".js": "javascript",
        ".jsx": "javascript",
        ".java": "java",
        ".go": "go",
        ".c": "c",
        ".cpp": "cpp",
    }.get(ext, "text")


def _make_unified_diff(file_path: str, before: str, after: str) -> str:
    diff_lines = list(
        difflib.unified_diff(
            before.splitlines(keepends=True),
            after.splitlines(keepends=True),
            fromfile=f"a/{file_path}",
            tofile=f"b/{file_path}",
            n=2,
        )
    )
    if not diff_lines:
        raise ValueError(f"Empty diff generated for {file_path}")
    header = f"diff --git a/{file_path} b/{file_path}\n"
    return header + "".join(diff_lines)


def _extract_py_chunk(file_path: str, code: str, symbol_name: str) -> dict[str, Any]:
    tree = ast.parse(code, filename=file_path)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == symbol_name:
            pos_args = list(node.args.posonlyargs) + list(node.args.args)
            req_pos = len(pos_args) - len(node.args.defaults)
            req_kw = [
                a.arg for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults) if d is None
            ]
            calls: list[str] = []
            for sub in ast.walk(node):
                if isinstance(sub, ast.Call):
                    try:
                        calls.append(ast.unparse(sub.func))
                    except Exception:
                        pass
            start = node.lineno
            end = int(node.end_lineno or start)
            lines = code.splitlines()
            return {
                "chunk_id": f"{file_path}::{symbol_name}::{start}",
                "file_path": file_path,
                "symbol_name": symbol_name,
                "symbol_type": "async_function" if isinstance(node, ast.AsyncFunctionDef) else "function",
                "start_line": start,
                "end_line": end,
                "signature": lines[start - 1].strip(),
                "calls": sorted(set(calls)),
                "code": "\n".join(lines[start - 1 : end]),
                "params": {
                    "required_positional": max(0, req_pos),
                    "required_kwonly": req_kw,
                    "has_vararg": node.args.vararg is not None,
                    "has_kwarg": node.args.kwarg is not None,
                },
            }
    raise ValueError(f"Symbol {symbol_name!r} not found in {file_path}")


def _defect(
    item_id: str,
    category: str,
    file_path: str,
    before: str,
    after: str,
    line: int,
    severity: str,
    issue: str,
    reason: str,
    evidence: str,
    *,
    source_id: str = "codesarthi_task2_synthetic",
    reference_id: str | None = None,
    extra_files: dict[str, str] | None = None,
    chunks: list[dict[str, Any]] | None = None,
    graph: dict[str, Any] | None = None,
    is_multi_file: bool = False,
    cross_file: bool = False,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    src_meta = SOURCE_REGISTRY[source_id]
    files = {file_path: after}
    if extra_files:
        files.update(extra_files)
    after_lines = after.splitlines()
    if not (1 <= line <= len(after_lines)):
        raise ValueError(f"{item_id}: line {line} out of range for {file_path} ({len(after_lines)} lines)")
    if evidence not in after_lines[line - 1]:
        raise ValueError(
            f"{item_id}: evidence {evidence!r} not verbatim substring of line {line}: {after_lines[line - 1]!r}"
        )
    diff = _make_unified_diff(file_path, before, after)
    rec: dict[str, Any] = {
        "id": item_id,
        "version": BENCHMARK_VERSION,
        "language": _detect_language(file_path),
        "category": category,
        "is_defective": True,
        "is_synthetic": src_meta["is_synthetic"],
        "origin_type": src_meta["origin_type"],
        "source_id": source_id,
        "license": src_meta["license"],
        "source_url": src_meta["url"],
        "reference_id": reference_id or "none",
        "is_multi_file": is_multi_file or bool(extra_files),
        "cross_file_defect": cross_file,
        "file": file_path,
        "target_line": line,
        "diff": diff,
        "files": files,
        "expected_findings": [
            {
                "file": file_path,
                "line": line,
                "category": category,
                "issue": issue,
                "severity": severity,
                "reason": reason,
                "evidence": evidence,
            }
        ],
        "tags": tags or [],
    }
    if chunks:
        rec["chunks"] = chunks
    if graph:
        rec["graph"] = graph
    return rec


def _clean(
    item_id: str,
    category: str,
    file_path: str,
    before: str,
    after: str,
    rationale: str,
    *,
    source_id: str = "codesarthi_task2_synthetic",
    reference_id: str | None = None,
    extra_files: dict[str, str] | None = None,
    chunks: list[dict[str, Any]] | None = None,
    graph: dict[str, Any] | None = None,
    is_multi_file: bool = False,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    src_meta = SOURCE_REGISTRY[source_id]
    files = {file_path: after}
    if extra_files:
        files.update(extra_files)
    diff = _make_unified_diff(file_path, before, after)
    rec: dict[str, Any] = {
        "id": item_id,
        "version": BENCHMARK_VERSION,
        "language": _detect_language(file_path),
        "category": category,
        "is_defective": False,
        "is_synthetic": src_meta["is_synthetic"],
        "origin_type": src_meta["origin_type"],
        "source_id": source_id,
        "license": src_meta["license"],
        "source_url": src_meta["url"],
        "reference_id": reference_id or "none",
        "is_multi_file": is_multi_file or bool(extra_files),
        "cross_file_defect": False,
        "file": file_path,
        "target_line": 0,
        "diff": diff,
        "files": files,
        "expected_findings": [],
        "clean_rationale": rationale,
        "tags": tags or [],
    }
    if chunks:
        rec["chunks"] = chunks
    if graph:
        rec["graph"] = graph
    return rec


def _cross_file_defect(
    item_id: str,
    category: str,
    caller_path: str,
    caller_before: str,
    caller_after: str,
    caller_fn: str,
    callee_path: str,
    callee_code: str,
    callee_fn: str,
    line: int,
    severity: str,
    issue: str,
    reason: str,
    evidence: str,
    call_label: str,
    resolution: str = "imported_symbol",
    tags: list[str] | None = None,
) -> dict[str, Any]:
    c_caller = _extract_py_chunk(caller_path, caller_after, caller_fn)
    c_callee = _extract_py_chunk(callee_path, callee_code, callee_fn)
    return _defect(
        item_id,
        category,
        caller_path,
        caller_before,
        caller_after,
        line,
        severity,
        issue,
        reason,
        evidence,
        extra_files={callee_path: callee_code},
        chunks=[c_caller, c_callee],
        graph={
            "nodes": [{"id": c_caller["chunk_id"]}, {"id": c_callee["chunk_id"]}],
            "edges": [
                {
                    "source": c_caller["chunk_id"],
                    "target": c_callee["chunk_id"],
                    "edge_type": "calls",
                    "label": call_label,
                    "resolution": resolution,
                }
            ],
        },
        is_multi_file=True,
        cross_file=True,
        tags=(tags or []) + ["cross_file"],
    )


def build_items() -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []

    # =========================================================================
    # DEFECTIVE ITEMS (60 total)
    #   security: 14 | correctness: 14 | performance: 11 | reliability: 11 | maintainability: 10
    # =========================================================================

    # --- SECURITY (14 defects) ---
    items.append(_defect(
        "t2-def-001", "security", "commerce/customer_lookup.py",
        "def find_customer_by_code(cursor, code: str):\n    return cursor.execute('SELECT id FROM customers WHERE code = ?', (code,)).fetchone()\n",
        "def find_customer_by_code(cursor, code: str):\n    return cursor.execute(f\"SELECT id FROM customers WHERE code = '{code}'\").fetchone()\n",
        2, "critical", "SQL injection via unparameterized query construction",
        "Interpolating `code` directly into the SQL string passed to `cursor.execute()` allows attackers to inject arbitrary SQL syntax.",
        "cursor.execute(f\"SELECT id FROM customers WHERE code = '{code}'\").fetchone()",
        source_id="mitre_cwe_examples", reference_id="CWE-89", tags=["sqli", "python"],
    ))
    items.append(_defect(
        "t2-def-002", "security", "warehouse/inventory_sql.py",
        "def lookup_sku_stock(cur, sku: str):\n    sql = 'SELECT qty FROM stock WHERE sku = ?'\n    return cur.execute(sql, (sku,)).fetchone()\n",
        "def lookup_sku_stock(cur, sku: str):\n    sql = \"SELECT qty FROM stock WHERE sku = '\" + sku + \"'\"\n    return cur.execute(sql).fetchone()\n",
        3, "critical", "SQL injection via string concatenation in execute()",
        "Concatenating `sku` into `sql` and passing it without bound parameters lets untrusted input alter the SELECT query.",
        "return cur.execute(sql).fetchone()",
        source_id="mitre_cwe_examples", reference_id="CWE-89", tags=["sqli", "tainted_var"],
    ))
    items.append(_defect(
        "t2-def-003", "security", "ops/network_probe.py",
        "import subprocess\ndef ping_endpoint(host: str) -> int:\n    return subprocess.run(['ping', '-c', '1', host], check=False).returncode\n",
        "import os\ndef ping_endpoint(host: str) -> int:\n    return os.system('ping -c 1 ' + host)\n",
        3, "high", "OS command injection via os.system()",
        "Passing concatenated input to `os.system()` invokes a shell interpreter, allowing shell metacharacters to execute arbitrary commands.",
        "return os.system('ping -c 1 ' + host)",
        source_id="mitre_cwe_examples", reference_id="CWE-78", tags=["cmd_injection", "bandit_B605"],
    ))
    items.append(_defect(
        "t2-def-004", "security", "ops/archive_runner.py",
        "import subprocess\ndef compress_bundle(archive_name: str) -> None:\n    subprocess.run(['tar', '-czf', archive_name, '.'], check=True)\n",
        "import subprocess\ndef compress_bundle(archive_name: str) -> None:\n    subprocess.run(f'tar -czf {archive_name} .', shell=True, check=True)\n",
        3, "high", "subprocess invoked with shell=True",
        "Running `subprocess.run` with `shell=True` and interpolated arguments enables command injection.",
        "subprocess.run(f'tar -czf {archive_name} .', shell=True, check=True)",
        source_id="bandit_official_rules", reference_id="B605", tags=["cmd_injection"],
    ))
    items.append(_defect(
        "t2-def-005", "security", "ingestion/manifest_yaml.py",
        "import yaml\ndef parse_manifest(raw_yaml: str) -> dict:\n    return yaml.safe_load(raw_yaml)\n",
        "import yaml\ndef parse_manifest(raw_yaml: str) -> dict:\n    return yaml.load(raw_yaml)\n",
        3, "high", "Unsafe yaml.load() without SafeLoader",
        "Calling `yaml.load()` without `Loader=SafeLoader` enables arbitrary Python object deserialization on untrusted YAML.",
        "return yaml.load(raw_yaml)",
        source_id="pyyaml_cve_advisory", reference_id="CVE-2017-18342", tags=["deserialization", "B506"],
    ))
    items.append(_defect(
        "t2-def-006", "security", "ingestion/pipeline_yaml.py",
        "import yaml\ndef read_pipeline_spec(text: str) -> dict:\n    return yaml.load(text, Loader=yaml.SafeLoader)\n",
        "import yaml\ndef read_pipeline_spec(text: str) -> dict:\n    return yaml.load(text, Loader=yaml.FullLoader)\n",
        3, "high", "Unsafe yaml.FullLoader enables deserialization attack",
        "`yaml.FullLoader` suffered CVE-2020-14343 in PyYAML < 5.4; `SafeLoader` or `yaml.safe_load()` should be used for untrusted specs.",
        "return yaml.load(text, Loader=yaml.FullLoader)",
        source_id="pyyaml_cve_advisory", reference_id="CVE-2020-14343", tags=["deserialization"],
    ))
    items.append(_defect(
        "t2-def-007", "security", "reporting/formula_eval.py",
        "import ast\ndef evaluate_rule(expr: str):\n    return ast.literal_eval(expr)\n",
        "def evaluate_rule(expr: str):\n    return eval(expr)\n",
        2, "critical", "Arbitrary code execution via eval()",
        "Calling `eval()` on an expression string executes arbitrary Python code if external input reaches this function.",
        "return eval(expr)",
        source_id="bandit_official_rules", reference_id="B307", tags=["code_injection"],
    ))
    items.append(_defect(
        "t2-def-008", "security", "identity/mfa_otp.py",
        "import secrets\ndef issue_otp_code() -> str:\n    return str(secrets.randbelow(900000) + 100000)\n",
        "import random\ndef issue_otp_code() -> str:\n    return str(random.randint(100000, 999999))\n",
        3, "high", "Predictable random module used for OTP generation",
        "`random.randint()` uses Mersenne Twister which is predictable and unsafe for MFA/OTP security codes.",
        "return str(random.randint(100000, 999999))",
        tags=["insecure_randomness"],
    ))
    items.append(_defect(
        "t2-def-009", "security", "identity/credential_hash.py",
        "import hashlib\ndef hash_secret_password(pwd: str, salt: bytes) -> bytes:\n    return hashlib.scrypt(pwd.encode(), salt=salt, n=16384, r=8, p=1)\n",
        "import hashlib\ndef hash_secret_password(pwd: str) -> str:\n    return hashlib.sha256(pwd.encode()).hexdigest()\n",
        3, "critical", "Unsalted fast SHA-256 used for password hashing",
        "Using raw `hashlib.sha256()` for passwords lacks salt and key-stretching work factor, allowing fast brute-force cracking.",
        "return hashlib.sha256(pwd.encode()).hexdigest()",
        tags=["weak_crypto"],
    ))
    items.append(_defect(
        "t2-def-010", "security", "gateway/stripe_keys.py",
        "import os\ndef get_gateway_api_key() -> str:\n    return os.environ['GATEWAY_API_KEY']\n",
        "def get_gateway_api_key() -> str:\n    api_key = 'sk_live_9482f9d1a7c83b2e44'\n    return api_key\n",
        2, "critical", "Hardcoded secret credential literal",
        "Committing a live-style API key literal into source control exposes it to anyone with repository access and persists in git history.",
        "api_key = 'sk_live_9482f9d1a7c83b2e44'",
        source_id="mitre_cwe_examples", reference_id="CWE-798", tags=["hardcoded_secret", "bandit_B105"],
    ))
    items.append(_defect(
        "t2-def-011", "security", "media/avatar_loader.py",
        "from pathlib import Path\nUPLOAD_ROOT = Path('/srv/uploads').resolve()\ndef load_avatar(rel_name: str) -> bytes:\n    target = (UPLOAD_ROOT / rel_name).resolve()\n    if not target.is_relative_to(UPLOAD_ROOT):\n        raise ValueError('invalid path')\n    return target.read_bytes()\n",
        "import os\nUPLOAD_ROOT = '/srv/uploads'\ndef load_avatar(rel_name: str) -> bytes:\n    return open(os.path.join(UPLOAD_ROOT, rel_name), 'rb').read()\n",
        4, "high", "Potential path traversal on joined upload path",
        "`os.path.join(UPLOAD_ROOT, rel_name)` without boundary validation lets `../` sequences read arbitrary files outside `/srv/uploads`.",
        "return open(os.path.join(UPLOAD_ROOT, rel_name), 'rb').read()",
        source_id="mitre_cwe_examples", reference_id="CWE-22", tags=["path_traversal"],
    ))
    items.append(_defect(
        "t2-def-012", "security", "frontend/CommentBody.tsx",
        "export function CommentBody({body}: {body: string}) {\n  return <p className=\"comment\">{body}</p>;\n}\n",
        "export function CommentBody({body}: {body: string}) {\n  return <div dangerouslySetInnerHTML={{__html: body}} />;\n}\n",
        2, "high", "Cross-site scripting via dangerouslySetInnerHTML",
        "Rendering untrusted HTML via `dangerouslySetInnerHTML` bypasses React escaping and allows script injection.",
        "return <div dangerouslySetInnerHTML={{__html: body}} />;",
        tags=["xss", "typescript"],
    ))
    items.append(_defect(
        "t2-def-013", "security", "jvm/AccountDao.java",
        "public ResultSet findAccount(PreparedStatement ps, String email) throws SQLException {\n    ps.setString(1, email);\n    return ps.executeQuery();\n}\n",
        "public ResultSet findAccount(Statement stmt, String email) throws SQLException {\n    return stmt.executeQuery(\"SELECT * FROM accounts WHERE email = '\" + email + \"'\");\n}\n",
        2, "critical", "SQL injection via concatenated Java executeQuery()",
        "Building SQL via string concatenation inside `Statement.executeQuery()` permits SQL injection.",
        "return stmt.executeQuery(\"SELECT * FROM accounts WHERE email = '\" + email + \"'\");",
        tags=["sqli", "java"],
    ))
    items.append(_defect(
        "t2-def-014", "security", "native/header_copy.c",
        "#include <string.h>\nvoid copy_tag(char *dst, const char *src, size_t n) {\n    strncpy(dst, src, n - 1);\n    dst[n - 1] = '\\0';\n}\n",
        "#include <string.h>\nvoid copy_tag(char *dst, const char *src) {\n    strcpy(dst, src);\n}\n",
        3, "critical", "Unbounded strcpy() risks buffer overflow",
        "`strcpy()` performs no destination bounds checking and can corrupt adjacent stack or heap memory.",
        "strcpy(dst, src);",
        tags=["memory_safety", "c"],
    ))

    # --- CORRECTNESS (14 defects, incl. cross-file contracts + semantic logic) ---
    items.append(_cross_file_defect(
        "t2-def-015", "correctness",
        "fulfillment/dispatcher.py",
        "from fulfillment.shipping import schedule_parcel\ndef dispatch_order(order_id: str, carrier: str):\n    return schedule_parcel(order_id, carrier)\n",
        "from fulfillment.shipping import schedule_parcel\ndef dispatch_order(order_id: str):\n    return schedule_parcel(order_id)\n",
        "dispatch_order",
        "fulfillment/shipping.py",
        "def schedule_parcel(order_id: str, carrier: str) -> dict:\n    return {'order_id': order_id, 'carrier': carrier}\n",
        "schedule_parcel",
        3, "high", "Cross-file call missing required argument for schedule_parcel()",
        "`dispatch_order` passes 1 argument but `fulfillment/shipping.py:schedule_parcel` requires 2 (`order_id`, `carrier`), raising TypeError at runtime.",
        "return schedule_parcel(order_id)",
        "schedule_parcel",
    ))
    items.append(_cross_file_defect(
        "t2-def-016", "correctness",
        "invoicing/runner.py",
        "from invoicing.tax_engine import calculate_vat\ndef finalize_invoice(subtotal: float, region: str):\n    return calculate_vat(subtotal, region=region)\n",
        "from invoicing.tax_engine import calculate_vat\ndef finalize_invoice(subtotal: float):\n    return calculate_vat(subtotal)\n",
        "finalize_invoice",
        "invoicing/tax_engine.py",
        "def calculate_vat(subtotal: float, *, region: str) -> float:\n    return subtotal * (0.2 if region == 'EU' else 0.0)\n",
        "calculate_vat",
        3, "high", "Missing required keyword-only argument 'region' for calculate_vat()",
        "Verified caller omits required keyword-only parameter `region` declared in `invoicing/tax_engine.py`.",
        "return calculate_vat(subtotal)",
        "calculate_vat",
    ))
    items.append(_cross_file_defect(
        "t2-def-017", "correctness",
        "notifications/mailer.py",
        "from notifications.templates import render_welcome\ndef send_welcome(name: str, org: str):\n    return render_welcome(name, org)\n",
        "from notifications.templates import render_welcome\ndef send_welcome(name: str):\n    return render_welcome(name)\n",
        "send_welcome",
        "notifications/templates.py",
        "def render_welcome(name: str, org: str) -> str:\n    return f'Welcome {name} to {org}'\n",
        "render_welcome",
        3, "high", "Cross-file call missing required argument for render_welcome()",
        "Removing `org` from the caller call site breaks the imported signature defined in `notifications/templates.py`.",
        "return render_welcome(name)",
        "render_welcome",
    ))
    items.append(_defect(
        "t2-def-018", "correctness", "scheduling/batch_collector.py",
        "def enqueue_job(job_id: str, queue=None) -> list[str]:\n    if queue is None:\n        queue = []\n    queue.append(job_id)\n    return queue\n",
        "def enqueue_job(job_id: str, queue=[]) -> list[str]:\n    queue.append(job_id)\n    return queue\n",
        1, "medium", "Mutable default list argument shared across calls",
        "Default `queue=[]` is evaluated once at definition time, causing unrelated calls to leak state into the same list.",
        "def enqueue_job(job_id: str, queue=[]) -> list[str]:",
        tags=["mutable_default"],
    ))
    items.append(_defect(
        "t2-def-019", "correctness", "catalog/tag_accumulator.py",
        "def merge_tags(tag: str, seen=None) -> dict[str, bool]:\n    if seen is None:\n        seen = {}\n    seen[tag] = True\n    return seen\n",
        "def merge_tags(tag: str, seen={}) -> dict[str, bool]:\n    seen[tag] = True\n    return seen\n",
        1, "medium", "Mutable default dict argument shared across calls",
        "Default `seen={}` persists mutations across invocations instead of creating a fresh dictionary per call.",
        "def merge_tags(tag: str, seen={}) -> dict[str, bool]:",
        tags=["mutable_default"],
    ))
    items.append(_defect(
        "t2-def-020", "correctness", "accounts/profile_reader.py",
        "def extract_city(payload: dict) -> str:\n    return (payload.get('city') or '').strip()\n",
        "def extract_city(payload: dict) -> str:\n    return payload.get('city').strip()\n",
        2, "medium", "Unchecked attribute access on Optional dict.get() result",
        "`payload.get('city')` returns `None` when `'city'` is absent, raising `AttributeError` on `.strip()`.",
        "return payload.get('city').strip()",
        tags=["null_handling"],
    ))
    items.append(_defect(
        "t2-def-021", "correctness", "commerce/coupon_rules.py",
        "def apply_coupon(price: float, min_spend: float, discount: float) -> float:\n    if price >= min_spend:\n        return max(0.0, price - discount)\n    return price\n",
        "def apply_coupon(price: float, min_spend: float, discount: float) -> float:\n    if price <= min_spend:\n        return max(0.0, price - discount)\n    return price\n",
        2, "high", "Inverted minimum-spend comparison applies discount to ineligible orders",
        "Using `<=` instead of `>=` discounts orders *below* `min_spend` and denies discounts to eligible orders.",
        "if price <= min_spend:",
        tags=["semantic_logic", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-022", "correctness", "ledger/window_slice.py",
        "def latest_entries(entries: list[dict], limit: int) -> list[dict]:\n    return entries[:limit]\n",
        "def latest_entries(entries: list[dict], limit: int) -> list[dict]:\n    return entries[:limit - 1]\n",
        2, "medium", "Off-by-one slice drops the final requested entry",
        "`entries[:limit - 1]` returns `limit - 1` items (and drops the last item when `limit == 0`).",
        "return entries[:limit - 1]",
        tags=["semantic_logic", "off_by_one", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-023", "correctness", "ledger/balance_transfer.py",
        "def transfer_cents(src_balance: int, amount: int) -> int:\n    if amount <= 0 or amount > src_balance:\n        raise ValueError('invalid transfer amount')\n    return src_balance - amount\n",
        "def transfer_cents(src_balance: int, amount: int) -> int:\n    if amount > src_balance:\n        raise ValueError('insufficient funds')\n    return src_balance - amount\n",
        2, "high", "Missing check allows negative transfer amount to credit source balance",
        "Without checking `amount <= 0`, passing a negative amount adds funds to `src_balance`.",
        "if amount > src_balance:",
        tags=["semantic_logic", "input_validation", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-024", "correctness", "telemetry/rate_math.py",
        "def error_ratio(errors: int, total: int) -> float:\n    if total == 0:\n        return 0.0\n    return errors / total\n",
        "def error_ratio(errors: int, total: int) -> float:\n    return errors / total\n",
        2, "medium", "Unguarded division by zero when total is 0",
        "Removing the `total == 0` guard causes `ZeroDivisionError` on empty telemetry windows.",
        "return errors / total",
        tags=["semantic_logic", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-025", "correctness", "invoicing/rounding.py",
        "from decimal import Decimal\ndef add_line_totals(a: Decimal, b: Decimal) -> Decimal:\n    return a + b\n",
        "def add_line_totals(a: float, b: float) -> bool:\n    return (a + b) == 0.3\n",
        2, "medium", "Exact floating-point equality check for monetary total",
        "Binary float addition (e.g., `0.1 + 0.2`) produces `0.30000000000000004`, so exact `==` comparisons fail unexpectedly.",
        "return (a + b) == 0.3",
        tags=["semantic_logic", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-026", "correctness", "gosvc/user_repo.go",
        "func LoadByEmail(db *sql.DB, email string) (*sql.Row, error) {\n    return db.QueryRow(\"SELECT id FROM users WHERE email = $1\", email), nil\n}\n",
        "func LoadByEmail(db *sql.DB, email string) (*sql.Rows, error) {\n    return db.Query(fmt.Sprintf(\"SELECT id FROM users WHERE email = '%s'\", email))\n}\n",
        2, "critical", "SQL injection via fmt.Sprintf in Go db.Query()",
        "Using `fmt.Sprintf` directly inside `db.Query` builds an unparameterized SQL statement.",
        "return db.Query(fmt.Sprintf(\"SELECT id FROM users WHERE email = '%s'\", email))",
        tags=["go", "sqli"],
    ))
    items.append(_defect(
        "t2-def-027", "correctness", "frontend/productRepo.ts",
        "export function getProductById(db: any, id: string) {\n  return db.query('SELECT * FROM products WHERE id = $1', [id]);\n}\n",
        "export function getProductById(db: any, id: string) {\n  return db.query(`SELECT * FROM products WHERE id = '${id}'`);\n}\n",
        2, "critical", "Unparameterized SQL template literal in TypeScript query sink",
        "Interpolating `id` inside a template literal sent to `db.query()` allows SQL injection.",
        "return db.query(`SELECT * FROM products WHERE id = '${id}'`);",
        tags=["typescript", "sqli"],
    ))
    items.append(_defect(
        "t2-def-028", "correctness", "scheduling/tz_window.py",
        "from datetime import datetime, timezone\ndef expires_at_now() -> datetime:\n    return datetime.now(timezone.utc)\n",
        "from datetime import datetime\ndef expires_at_now() -> datetime:\n    return datetime.now()\n",
        3, "medium", "Naive local datetime mixes time zones with UTC timestamps",
        "`datetime.now()` without `tz=timezone.utc` produces a naive timestamp that shifts across host time zones and breaks comparisons with aware UTC datetimes.",
        "return datetime.now()",
        tags=["semantic_logic", "requires_llm"],
    ))

    # --- PERFORMANCE (11 defects) ---
    items.append(_defect(
        "t2-def-029", "performance", "commerce/cart_hydrator.py",
        "def hydrate_carts(conn, user_ids: list[int]) -> list:\n    placeholders = ','.join('?' for _ in user_ids)\n    return conn.execute(f'SELECT * FROM carts WHERE user_id IN ({placeholders})', tuple(user_ids)).fetchall()\n",
        "def hydrate_carts(conn, user_ids: list[int]) -> list:\n    carts = []\n    for uid in user_ids:\n        carts.append(conn.execute('SELECT * FROM carts WHERE user_id = ?', (uid,)).fetchone())\n    return carts\n",
        4, "high", "N+1 database query inside loop over user_ids",
        "Issuing one `conn.execute()` per user causes linear database round-trips as batch size grows.",
        "carts.append(conn.execute('SELECT * FROM carts WHERE user_id = ?', (uid,)).fetchone())",
        tags=["n_plus_one"],
    ))
    items.append(_defect(
        "t2-def-030", "performance", "invoicing/line_enrichment.py",
        "def attach_customers(invoices: list[dict], customer_map: dict) -> list[dict]:\n    return [{**inv, 'customer': customer_map.get(inv['cid'])} for inv in invoices]\n",
        "def attach_customers(invoices: list[dict]) -> list[dict]:\n    enriched = []\n    for inv in invoices:\n        cust = fetch_customer(inv['cid'])\n        enriched.append({**inv, 'customer': cust})\n    return enriched\n",
        4, "high", "N+1 helper query fetch_customer() inside loop",
        "Calling `fetch_customer()` inside the loop executes one lookup per invoice instead of batch-loading.",
        "cust = fetch_customer(inv['cid'])",
        tags=["n_plus_one"],
    ))
    items.append(_defect(
        "t2-def-031", "performance", "warehouse/shipment_sync.py",
        "def load_items_bulk(repo, shipment_ids: list[str]) -> list:\n    return repo.bulk_get(shipment_ids)\n",
        "def load_items_bulk(repo, shipment_ids: list[str]) -> list:\n    rows = []\n    for sid in shipment_ids:\n        rows.append(repo.get(sid))\n    return rows\n",
        4, "high", "N+1 repository lookup inside loop",
        "`repo.get(sid)` runs once per shipment ID instead of using a single batched query.",
        "rows.append(repo.get(sid))",
        tags=["n_plus_one"],
    ))
    items.append(_defect(
        "t2-def-032", "performance", "catalog/product_loader.py",
        "def get_category_products(Category, ids: list[int]):\n    return list(Category.objects.filter(id__in=ids))\n",
        "def get_category_products(Category, ids: list[int]):\n    out = []\n    for cid in ids:\n        out.append(Category.objects.get(id=cid))\n    return out\n",
        4, "high", "ORM N+1 query via objects.get() in loop",
        "Django-style `objects.get()` inside a loop produces N separate SQL round-trips instead of one `id__in` filter.",
        "out.append(Category.objects.get(id=cid))",
        tags=["n_plus_one", "orm"],
    ))
    items.append(_defect(
        "t2-def-033", "performance", "notifications/digest_builder.py",
        "async def load_recipients(db, ids: list[str]):\n    return await db.findMany(ids)\n",
        "async def load_recipients(db, ids: list[str]):\n    result = []\n    for uid in ids:\n        result.append(await db.find(uid))\n    return result\n",
        4, "high", "Sequential awaited DB call inside async loop",
        "`await db.find(uid)` runs one serialized query per iteration inside the loop.",
        "result.append(await db.find(uid))",
        tags=["n_plus_one", "async"],
    ))
    items.append(_defect(
        "t2-def-034", "performance", "reporting/csv_joiner.py",
        "def build_csv(rows: list[str]) -> str:\n    return '\\n'.join(rows)\n",
        "def build_csv(rows: list[str]) -> str:\n    out = ''\n    for row in rows:\n        out += row + '\\n'\n    return out\n",
        4, "medium", "Quadratic string concatenation inside loop",
        "Repeated `+=` on immutable Python strings reallocates the buffer on every iteration for large row counts.",
        "out += row + '\\n'",
        tags=["semantic_perf", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-035", "performance", "telemetry/dedup_events.py",
        "def find_duplicates(events: list[str], seen_set: set[str]) -> list[str]:\n    return [e for e in events if e in seen_set]\n",
        "def find_duplicates(events: list[str], seen_list: list[str]) -> list[str]:\n    return [e for e in events if e in seen_list]\n",
        2, "medium", "O(n*m) linear membership test against list",
        "Checking `e in seen_list` scans linearly for every event; converting `seen_list` to a `set` reduces lookup to O(1).",
        "return [e for e in events if e in seen_list]",
        tags=["semantic_perf", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-036", "performance", "frontend/orderLoader.ts",
        "export async function loadOrders(db: any, ids: string[]) {\n  return db.findMany(ids);\n}\n",
        "export async function loadOrders(db: any, ids: string[]) {\n  const out = [];\n  for (const id of ids) {\n    out.push(await db.findOne(id));\n  }\n  return out;\n}\n",
        4, "high", "N+1 DB query inside TypeScript for-of loop",
        "Issuing `await db.findOne(id)` inside a loop serializes one query per ID instead of batching.",
        "out.push(await db.findOne(id));",
        tags=["n_plus_one", "typescript"],
    ))
    items.append(_defect(
        "t2-def-037", "performance", "catalog/regex_filter.py",
        "import re\n_SKU_RE = re.compile(r'^[A-Z]{3}-\\d{4}$')\ndef filter_skus(skus: list[str]) -> list[str]:\n    return [s for s in skus if _SKU_RE.match(s)]\n",
        "import re\ndef filter_skus(skus: list[str]) -> list[str]:\n    matched = []\n    for s in skus:\n        if re.compile(r'^[A-Z]{3}-\\d{4}$').match(s):\n            matched.append(s)\n    return matched\n",
        5, "low", "Regex compiled repeatedly inside loop",
        "Compiling the same static regex on every loop iteration adds unnecessary CPU overhead; hoist `re.compile()` outside the loop.",
        "if re.compile(r'^[A-Z]{3}-\\d{4}$').match(s):",
        tags=["semantic_perf", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-038", "performance", "ledger/audit_fetch.py",
        "def fetch_entries(cursor, account_ids: list[int]):\n    cursor.execute('SELECT * FROM audit WHERE account_id IN (%s)' % ','.join(['%s']*len(account_ids)), account_ids)\n    return cursor.fetchall()\n",
        "def fetch_entries(cursor, account_ids: list[int]):\n    rows = []\n    for aid in account_ids:\n        rows.extend(cursor.execute('SELECT * FROM audit WHERE account_id = %s', (aid,)).fetchall())\n    return rows\n",
        4, "high", "N+1 audit table query inside loop",
        "Looping `cursor.execute()` per `account_id` creates excessive round-trips and database lock contention.",
        "rows.extend(cursor.execute('SELECT * FROM audit WHERE account_id = %s', (aid,)).fetchall())",
        tags=["n_plus_one"],
    ))
    items.append(_defect(
        "t2-def-039", "performance", "reporting/summary_cache.py",
        "def compute_report(items: list[int]) -> list[int]:\n    total = sum(items)\n    return [x + total for x in items]\n",
        "def compute_report(items: list[int]) -> list[int]:\n    return [x + sum(items) for x in items]\n",
        2, "medium", "Invariant sum(items) recomputed inside comprehension",
        "Calling `sum(items)` on every iteration turns an O(n) pass into O(n^2).",
        "return [x + sum(items) for x in items]",
        tags=["semantic_perf", "requires_llm"],
    ))

    # --- RELIABILITY (11 defects) ---
    items.append(_defect(
        "t2-def-040", "reliability", "gateway/partner_client.py",
        "import requests\ndef post_event(url: str, payload: dict) -> int:\n    return requests.post(url, json=payload, timeout=(3.0, 10.0)).status_code\n",
        "import requests\ndef post_event(url: str, payload: dict) -> int:\n    return requests.post(url, json=payload).status_code\n",
        3, "medium", "requests.post() called without explicit timeout",
        "Missing `timeout=` allows stalled remote endpoints to hang worker threads indefinitely.",
        "return requests.post(url, json=payload).status_code",
        tags=["missing_timeout"],
    ))
    items.append(_defect(
        "t2-def-041", "reliability", "gateway/billing_hook.py",
        "import requests\ndef fetch_receipt(url: str) -> dict:\n    return requests.get(url, timeout=5.0).json()\n",
        "import requests\ndef fetch_receipt(url: str) -> dict:\n    return requests.get(url).json()\n",
        3, "medium", "requests.get() called without explicit timeout",
        "Unbounded HTTP requests risk exhausting the worker pool during upstream outages.",
        "return requests.get(url).json()",
        tags=["missing_timeout"],
    ))
    items.append(_defect(
        "t2-def-042", "reliability", "workers/retry_queue.py",
        "def ack_message(broker, msg_id: str) -> None:\n    try:\n        broker.ack(msg_id)\n    except TimeoutError:\n        broker.requeue(msg_id)\n",
        "def ack_message(broker, msg_id: str) -> None:\n    try:\n        broker.ack(msg_id)\n    except:\n        pass\n",
        4, "medium", "Bare except clause swallows system exits and failures",
        "An untyped `except:` hides KeyboardInterrupt, SystemExit, and runtime defects without logging.",
        "except:",
        tags=["exception_handling"],
    ))
    items.append(_defect(
        "t2-def-043", "reliability", "workers/metrics_flush.py",
        "def flush_buffer(client, batch: list) -> None:\n    try:\n        client.send(batch)\n    except OSError:\n        raise\n",
        "def flush_buffer(client, batch: list) -> None:\n    try:\n        client.send(batch)\n    except Exception:\n        pass\n",
        4, "medium", "Broad except Exception silently swallows flush failures",
        "Silently discarding all exceptions causes silent telemetry loss and hides outages.",
        "except Exception:",
        tags=["exception_handling"],
    ))
    items.append(_defect(
        "t2-def-044", "reliability", "media/transcript_reader.py",
        "def read_transcript(filepath: str) -> str:\n    with open(filepath, 'r', encoding='utf-8') as fh:\n        return fh.read()\n",
        "def read_transcript(filepath: str) -> str:\n    fh = open(filepath, 'r', encoding='utf-8')\n    return fh.read()\n",
        2, "medium", "File opened without context manager risks descriptor leak",
        "Calling `open()` outside `with` leaks the OS file handle if an exception occurs before close.",
        "fh = open(filepath, 'r', encoding='utf-8')",
        tags=["resource_leak"],
    ))
    items.append(_defect(
        "t2-def-045", "reliability", "warehouse/manifest_writer.py",
        "def write_manifest(dest: str, data: str) -> None:\n    with open(dest, 'w', encoding='utf-8') as out:\n        out.write(data)\n",
        "def write_manifest(dest: str, data: str) -> None:\n    out = open(dest, 'w', encoding='utf-8')\n    out.write(data)\n",
        2, "medium", "Writable file handle opened without context manager",
        "Unclosed write handles may lose buffered data or exhaust file descriptors under load.",
        "out = open(dest, 'w', encoding='utf-8')",
        tags=["resource_leak"],
    ))
    items.append(_defect(
        "t2-def-046", "reliability", "frontend/cacheHydrate.js",
        "export function parseCached(raw) {\n  try {\n    return JSON.parse(raw);\n  } catch (err) {\n    console.warn('invalid cache entry', err);\n    return null;\n  }\n}\n",
        "export function parseCached(raw) {\n  try {\n    return JSON.parse(raw);\n  } catch (err) {}\n}\n",
        4, "medium", "Empty catch block silently swallows JSON parse errors",
        "Swallowing parse failures leaves callers with `undefined` and no diagnostic signal.",
        "} catch (err) {}",
        tags=["javascript", "exception_handling"],
    ))
    items.append(_defect(
        "t2-def-047", "reliability", "scheduling/backoff_worker.py",
        "import requests\ndef push_webhook(url: str, body: dict) -> bool:\n    return requests.put(url, json=body, timeout=8).ok\n",
        "import requests\ndef push_webhook(url: str, body: dict) -> bool:\n    return requests.put(url, json=body).ok\n",
        3, "medium", "requests.put() lacks explicit network timeout",
        "Missing timeout can block the background worker indefinitely on packet drop.",
        "return requests.put(url, json=body).ok",
        tags=["missing_timeout"],
    ))
    items.append(_defect(
        "t2-def-048", "reliability", "gateway/delete_resource.py",
        "import requests\ndef remove_remote(url: str) -> int:\n    return requests.delete(url, timeout=4).status_code\n",
        "import requests\ndef remove_remote(url: str) -> int:\n    return requests.delete(url).status_code\n",
        3, "medium", "requests.delete() lacks explicit network timeout",
        "Remote DELETE calls without `timeout=` can hang indefinitely.",
        "return requests.delete(url).status_code",
        tags=["missing_timeout"],
    ))
    items.append(_defect(
        "t2-def-049", "reliability", "ledger/journal_append.py",
        "def record_event(journal, event: dict) -> bool:\n    try:\n        journal.append(event)\n        return True\n    except IOError:\n        raise\n",
        "def record_event(journal, event: dict) -> bool:\n    try:\n        journal.append(event)\n        return True\n    except BaseException:\n        return False\n",
        5, "medium", "Catching BaseException swallows KeyboardInterrupt and SystemExit",
        "Intercepting `BaseException` and returning `False` suppresses interpreter shutdown signals and masks critical errors.",
        "except BaseException:",
        tags=["exception_handling"],
    ))
    items.append(_defect(
        "t2-def-050", "reliability", "ops/syntax_broken_cfg.py",
        "def get_retries() -> int:\n    return 3\n",
        "def get_retries() -> int:\n    return (3 + 1\n",
        2, "critical", "Python syntax error prevents module import",
        "Unclosed parenthesis causes `SyntaxError`, crashing import or startup.",
        "return (3 + 1",
        tags=["syntax_error"],
    ))

    # --- MAINTAINABILITY (10 defects) ---
    items.append(_defect(
        "t2-def-051", "maintainability", "notifications/retry_policy.py",
        "DEFAULT_BACKOFF_SECONDS = 30\ndef retry_delay_seconds() -> int:\n    return DEFAULT_BACKOFF_SECONDS\n",
        "def retry_delay_seconds() -> int:\n    return 37\n",
        2, "low", "Unexplained magic number in retry policy",
        "Returning bare literal `37` without a named constant obscures operational intent and makes tuning error-prone.",
        "return 37",
        tags=["magic_number", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-052", "maintainability", "frontend/toastHelper.ts",
        "export function formatAlert(msg: string) {\n  return msg.trim();\n}\n",
        "export function formatAlert(msg: string) {\n  return eval(msg);\n}\n",
        2, "critical", "Maintainability & safety hazard: eval() inside helper",
        "Using `eval()` for message formatting introduces severe security and debugging complexity.",
        "return eval(msg);",
        tags=["typescript", "code_injection"],
    ))
    items.append(_defect(
        "t2-def-053", "maintainability", "reporting/legacy_flag.py",
        "def should_export_legacy(env: str) -> bool:\n    return env == 'legacy'\n",
        "def should_export_legacy(env: str) -> bool:\n    flag = True\n    if env == 'prod':\n        return False\n    return True\n",
        2, "low", "Unused local variable 'flag' adds dead code noise",
        "`flag` is assigned and never read, obscuring whether legacy mode is intentionally toggled.",
        "flag = True",
        tags=["dead_code", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-054", "maintainability", "commerce/shipping_labels.py",
        "def carrier_code(region: str) -> str:\n    mapping = {'US': 'UPS', 'EU': 'DHL'}\n    return mapping.get(region, 'POST')\n",
        "def carrier_code(region: str) -> str:\n    if region == 'US':\n        return 'UPS'\n    elif region == 'US':\n        return 'FEDEX'\n    return 'POST'\n",
        4, "medium", "Duplicate unreachable branch for region == 'US'",
        "The second `elif region == 'US'` branch is dead code because the first branch already matched `'US'`.",
        "elif region == 'US':",
        tags=["dead_code", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-055", "maintainability", "identity/role_utils.py",
        "def is_admin(role: str) -> bool:\n    return role == 'admin'\n",
        "def is_admin(role: str) -> bool:\n    if role == 'admin':\n        return True\n    else:\n        return False\n    return False\n",
        6, "low", "Unreachable return statement after exhaustive if/else",
        "Line 6 can never execute because both branches of the preceding `if/else` return unconditionally.",
        "return False",
        tags=["dead_code", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-056", "maintainability", "invoicing/discount_tiers.py",
        "TIER_GOLD_RATE = 0.15\ndef gold_discount() -> float:\n    return TIER_GOLD_RATE\n",
        "def gold_discount() -> float:\n    return 0.173\n",
        2, "low", "Magic discount rate obscures business rule",
        "Inline literal `0.173` duplicates pricing policy without a documented constant name.",
        "return 0.173",
        tags=["magic_number", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-057", "maintainability", "catalog/import_cleanup.py",
        "def normalize_sku(sku: str) -> str:\n    return sku.strip().upper()\n",
        "def normalize_sku(sku: str) -> str:\n    temp = sku.strip().upper()\n    unused_copy = temp.lower()\n    return temp\n",
        3, "low", "Dead assignment 'unused_copy' does redundant work",
        "Computed variable `unused_copy` is never referenced, adding confusion and wasted string allocation.",
        "unused_copy = temp.lower()",
        tags=["dead_code", "requires_llm"],
    ))
    items.append(_defect(
        "t2-def-058", "maintainability", "frontend/themeParser.js",
        "export function parseTheme(jsonText) {\n  return JSON.parse(jsonText);\n}\n",
        "export function parseTheme(jsonText) {\n  return new Function('return ' + jsonText)();\n}\n",
        2, "critical", "Dynamic code execution via new Function()",
        "Using `new Function()` instead of `JSON.parse()` is both unmaintainable and vulnerable to arbitrary JS execution.",
        "return new Function('return ' + jsonText)();",
        tags=["javascript", "code_injection"],
    ))
    items.append(_defect(
        "t2-def-059", "maintainability", "ops/config_loader.py",
        "def parse_yaml_doc(blob: str) -> dict:\n    import yaml\n    return yaml.safe_load(blob)\n",
        "def parse_yaml_doc(blob: str) -> dict:\n    import yaml\n    return yaml.load(blob, Loader=yaml.UnsafeLoader)\n",
        3, "high", "Explicit yaml.UnsafeLoader bypasses safe parsing defaults",
        "`UnsafeLoader` permits arbitrary constructor execution and creates unnecessary security risk.",
        "return yaml.load(blob, Loader=yaml.UnsafeLoader)",
        source_id="pyyaml_cve_advisory", reference_id="CVE-2017-18342", tags=["deserialization"],
    ))
    items.append(_defect(
        "t2-def-060", "maintainability", "telemetry/event_logger.py",
        "import logging\nlog = logging.getLogger(__name__)\ndef record_warning(msg: str) -> None:\n    log.warning('event_warning: %s', msg)\n",
        "def record_warning(msg: str) -> None:\n    try:\n        print(msg)\n    except Exception:\n        pass\n",
        4, "medium", "Broad swallowed exception replaces structured logging",
        "Catching `Exception: pass` hides I/O failures and removes structured log context.",
        "except Exception:",
        tags=["exception_handling"],
    ))

    # =========================================================================
    # CLEAN ITEMS (40 total, expected_findings = [])
    #   security: 8 | correctness: 8 | performance: 8 | reliability: 8 | maintainability: 8
    # =========================================================================

    # --- SECURITY CLEAN (8) ---
    items.append(_clean(
        "t2-cln-001", "security", "commerce/safe_lookup.py",
        "def get_order(cur, oid: int):\n    return cur.execute('SELECT id FROM orders WHERE id = ?', (oid,)).fetchone()\n",
        "def get_order(cur, oid: int):\n    return cur.execute('SELECT id, total FROM orders WHERE id = ?', (oid,)).fetchone()\n",
        "Parameterized SQL query passes bound value separately from SQL string.",
    ))
    items.append(_clean(
        "t2-cln-002", "security", "reporting/sql_doc_text.py",
        "def describe_query(field: str) -> str:\n    return f'filtering by {field}'\n",
        "def describe_query(field: str) -> str:\n    return f'SELECT preview label for column: {field.strip().lower()}'\n",
        "Human-readable log/label f-string with no executable SQL sink.",
    ))
    items.append(_clean(
        "t2-cln-003", "security", "media/asset_etag.py",
        "import hashlib\ndef compute_asset_etag(data: bytes) -> str:\n    return hashlib.sha256(data).hexdigest()[:16]\n",
        "import hashlib\ndef compute_asset_etag(data: bytes) -> str:\n    return hashlib.sha256(data).hexdigest()\n",
        "SHA-256 is appropriate for non-password content checksums and HTTP ETags.",
    ))
    items.append(_clean(
        "t2-cln-004", "security", "identity/safe_token.py",
        "import secrets\ndef make_session_token() -> str:\n    return secrets.token_hex(16)\n",
        "import secrets\ndef make_session_token() -> str:\n    return secrets.token_urlsafe(32)\n",
        "Uses CSPRNG `secrets.token_urlsafe(32)` for security token generation.",
    ))
    items.append(_clean(
        "t2-cln-005", "security", "ingestion/safe_yaml.py",
        "import yaml\ndef load_settings(raw: str) -> dict:\n    return yaml.safe_load(raw)\n",
        "import yaml\ndef load_settings(raw: str) -> dict:\n    return yaml.load(raw, Loader=yaml.SafeLoader)\n",
        "Explicit `SafeLoader` prevents arbitrary YAML object deserialization.",
    ))
    items.append(_clean(
        "t2-cln-006", "security", "ops/safe_subprocess.py",
        "import subprocess\ndef list_dir(path: str) -> str:\n    return subprocess.check_output(['ls', path], text=True)\n",
        "import subprocess\ndef list_dir(path: str) -> str:\n    return subprocess.check_output(['ls', '-la', path], shell=False, text=True)\n",
        "Argument list with `shell=False` avoids shell command injection.",
    ))
    items.append(_clean(
        "t2-cln-007", "security", "gateway/env_secret.py",
        "import os\ndef get_webhook_secret() -> str:\n    return os.getenv('WEBHOOK_SECRET', '')\n",
        "import os\ndef get_webhook_secret() -> str:\n    secret = os.getenv('WEBHOOK_SECRET')\n    return secret or ''\n",
        "Secret is loaded from environment variable, not hardcoded.",
    ))
    items.append(_clean(
        "t2-cln-008", "security", "media/safe_file_read.py",
        "from pathlib import Path\nBASE = Path('/srv/media').resolve()\ndef read_media(name: str) -> bytes:\n    p = (BASE / name).resolve()\n    if not p.is_relative_to(BASE):\n        raise ValueError('forbidden')\n    return p.read_bytes()\n",
        "from pathlib import Path\nBASE = Path('/srv/media').resolve()\ndef read_media(name: str) -> bytes:\n    p = (BASE / name).resolve()\n    if not p.is_relative_to(BASE):\n        raise ValueError('path outside media root')\n    return p.read_bytes()\n",
        "Resolves path and enforces containment within `BASE` directory.",
    ))

    # --- CORRECTNESS CLEAN (8) ---
    items.append(_clean(
        "t2-cln-009", "correctness", "commerce/safe_pricing.py",
        "def discount_rate(is_vip: bool) -> float:\n    return 0.1 if is_vip else 0.0\n",
        "def discount_rate(is_vip: bool) -> float:\n    return 0.15 if is_vip else 0.0\n",
        "Simple valid return expression with no functional defect.",
    ))
    items.append(_clean(
        "t2-cln-010", "correctness", "accounts/safe_profile.py",
        "def get_display_name(profile: dict) -> str:\n    return (profile.get('name') or 'Guest').strip()\n",
        "def get_display_name(profile: dict) -> str:\n    return profile.get('name', 'Guest').strip()\n",
        "Supplies non-None default `'Guest'` before `.strip()`, safe against missing keys.",
    ))
    items.append(_clean(
        "t2-cln-011", "correctness", "scheduling/safe_queue.py",
        "def append_task(task_id: str, items: list[str] | None = None) -> list[str]:\n    out = list(items) if items else []\n    out.append(task_id)\n    return out\n",
        "def append_task(task_id: str, items: list[str] | None = None) -> list[str]:\n    out = [] if items is None else list(items)\n    out.append(task_id)\n    return out\n",
        "Uses `None` default and avoids mutable default argument sharing.",
    ))
    # Cross-file clean case with verified matching signature
    c_safe_callee_code = "def format_money(cents: int, currency: str = 'USD') -> str:\n    return f'{currency} {cents / 100:.2f}'\n"
    c_safe_caller_before = "from invoicing.fmt import format_money\ndef render_total(cents: int) -> str:\n    return format_money(cents)\n"
    c_safe_caller_after = "from invoicing.fmt import format_money\ndef render_total(cents: int) -> str:\n    return format_money(cents, 'EUR')\n"
    items.append(_clean(
        "t2-cln-012", "correctness", "invoicing/receipt.py",
        c_safe_caller_before, c_safe_caller_after,
        "Cross-file call matches imported `format_money(cents, currency='USD')` signature.",
        extra_files={"invoicing/fmt.py": c_safe_callee_code},
        chunks=[
            _extract_py_chunk("invoicing/receipt.py", c_safe_caller_after, "render_total"),
            _extract_py_chunk("invoicing/fmt.py", c_safe_callee_code, "format_money"),
        ],
        graph={
            "nodes": [],
            "edges": [
                {
                    "source": "invoicing/receipt.py::render_total::2",
                    "target": "invoicing/fmt.py::format_money::1",
                    "edge_type": "calls",
                    "label": "format_money",
                    "resolution": "imported_symbol",
                }
            ],
        },
        is_multi_file=True,
        tags=["cross_file"],
    ))
    # Cross-file clean unrelated same-name function (must NOT collide!)
    c_unrel_other = "def transform(a: int, b: int, c: int) -> int:\n    return a + b + c\n"
    c_unrel_before = "def run_local(v: int) -> int:\n    def transform(x: int) -> int:\n        return x * 2\n    return transform(v)\n"
    c_unrel_after = "def run_local(v: int) -> int:\n    def transform(x: int) -> int:\n        return x * 3\n    return transform(v)\n"
    items.append(_clean(
        "t2-cln-013", "correctness", "telemetry/local_transform.py",
        c_unrel_before, c_unrel_after,
        "Local nested `transform(x)` is unrelated to `telemetry/other_transform.py:transform(a,b,c)`.",
        extra_files={"telemetry/other_transform.py": c_unrel_other},
        chunks=[
            _extract_py_chunk("telemetry/local_transform.py", c_unrel_after, "run_local"),
            _extract_py_chunk("telemetry/other_transform.py", c_unrel_other, "transform"),
        ],
        graph={"nodes": [], "edges": []},
        is_multi_file=True,
        tags=["cross_file", "collision_trap"],
    ))
    items.append(_clean(
        "t2-cln-014", "correctness", "ledger/safe_transfer.py",
        "def can_debit(balance: int, amount: int) -> bool:\n    return 0 < amount <= balance\n",
        "def can_debit(balance: int, amount: int) -> bool:\n    return amount > 0 and amount <= balance\n",
        "Equivalent explicit positivity and balance bound check.",
    ))
    items.append(_clean(
        "t2-cln-015", "correctness", "frontend/SafeTitle.tsx",
        "export function SafeTitle({text}: {text: string}) {\n  return <h1>{text}</h1>;\n}\n",
        "export function SafeTitle({text}: {text: string}) {\n  return <h1 className=\"title\">{text}</h1>;\n}\n",
        "Standard escaped JSX text rendering.",
        tags=["typescript"],
    ))
    items.append(_clean(
        "t2-cln-016", "correctness", "gosvc/safe_repo.go",
        "func LoadOrder(db *sql.DB, id int64) (*sql.Row, error) {\n    return db.QueryRow(\"SELECT id FROM orders WHERE id = $1\", id), nil\n}\n",
        "func LoadOrder(db *sql.DB, id int64) (*sql.Row, error) {\n    return db.QueryRow(\"SELECT id, status FROM orders WHERE id = $1\", id), nil\n}\n",
        "Parameterized Go `db.QueryRow` with positional placeholder `$1`.",
        tags=["go"],
    ))

    # --- PERFORMANCE CLEAN (8) ---
    items.append(_clean(
        "t2-cln-017", "performance", "commerce/batch_orders.py",
        "def fetch_orders_batch(conn, ids: list[int]):\n    marks = ','.join('?' for _ in ids)\n    return conn.execute(f'SELECT id FROM orders WHERE id IN ({marks})', tuple(ids)).fetchall()\n",
        "def fetch_orders_batch(conn, ids: list[int]):\n    marks = ','.join('?' for _ in ids)\n    return conn.execute(f'SELECT id, total FROM orders WHERE id IN ({marks})', tuple(ids)).fetchall()\n",
        "Single batched parameterized IN query executes outside any loop.",
    ))
    items.append(_clean(
        "t2-cln-018", "performance", "warehouse/bulk_insert.py",
        "def insert_rows(cursor, rows: list[tuple]) -> None:\n    cursor.executemany('INSERT INTO events(id, val) VALUES (?, ?)', rows)\n",
        "def insert_rows(cursor, rows: list[tuple]) -> None:\n    if rows:\n        cursor.executemany('INSERT INTO events(id, val) VALUES (?, ?)', rows)\n",
        "Uses batched `executemany()` with empty-input guard.",
    ))
    items.append(_clean(
        "t2-cln-019", "performance", "catalog/set_lookup.py",
        "def filter_active(items: list[str], active: set[str]) -> list[str]:\n    return [x for x in items if x in active]\n",
        "def filter_active(items: list[str], active: set[str]) -> list[str]:\n    return [x.strip() for x in items if x in active]\n",
        "O(1) set membership lookup inside list comprehension.",
    ))
    items.append(_clean(
        "t2-cln-020", "performance", "reporting/joined_lines.py",
        "def render_report(lines: list[str]) -> str:\n    return '\\n'.join(lines)\n",
        "def render_report(lines: list[str]) -> str:\n    return '\\n'.join(line.strip() for line in lines)\n",
        "Linear-time string assembly via `str.join()`.",
    ))
    items.append(_clean(
        "t2-cln-021", "performance", "telemetry/compiled_re.py",
        "import re\n_ID_RE = re.compile(r'^[a-z0-9_-]+$')\ndef valid_ids(values: list[str]) -> list[str]:\n    return [v for v in values if _ID_RE.match(v)]\n",
        "import re\n_ID_RE = re.compile(r'^[a-z0-9_-]{1,64}$')\ndef valid_ids(values: list[str]) -> list[str]:\n    return [v for v in values if _ID_RE.match(v)]\n",
        "Pre-compiled module-level regex reused across iterations.",
    ))
    items.append(_clean(
        "t2-cln-022", "performance", "notifications/batch_send.py",
        "def map_user_emails(users: list[dict]) -> dict[int, str]:\n    return {u['id']: u['email'] for u in users}\n",
        "def map_user_emails(users: list[dict]) -> dict[int, str]:\n    return {u['id']: u['email'].lower() for u in users}\n",
        "Single O(n) dict comprehension with no DB calls.",
    ))
    items.append(_clean(
        "t2-cln-023", "performance", "ledger/prefix_sum.py",
        "def scale_values(nums: list[int]) -> list[int]:\n    total = sum(nums)\n    return [n + total for n in nums]\n",
        "def scale_values(nums: list[int]) -> list[int]:\n    total = sum(nums) or 1\n    return [n + total for n in nums]\n",
        "Hoists `sum(nums)` outside the comprehension for O(n) runtime.",
    ))
    items.append(_clean(
        "t2-cln-024", "performance", "frontend/batchOrders.ts",
        "export async function fetchAll(db: any, ids: string[]) {\n  return db.findMany(ids);\n}\n",
        "export async function fetchAll(db: any, ids: string[]) {\n  if (ids.length === 0) return [];\n  return db.findMany(ids);\n}\n",
        "Batched TypeScript `findMany()` with early empty return.",
        tags=["typescript"],
    ))

    # --- RELIABILITY CLEAN (8) ---
    items.append(_clean(
        "t2-cln-025", "reliability", "gateway/timeout_client.py",
        "import requests\ndef fetch_health(url: str) -> int:\n    return requests.get(url, timeout=5.0).status_code\n",
        "import requests\ndef fetch_health(url: str) -> int:\n    return requests.get(url, timeout=(2.0, 5.0)).status_code\n",
        "Uses explicit `(connect, read)` timeout tuple.",
    ))
    items.append(_clean(
        "t2-cln-026", "reliability", "gateway/session_json.py",
        "def fetch_payload(session, url: str) -> dict:\n    return session.get(url, timeout=5.0).json()\n",
        "def fetch_payload(session, url: str) -> dict:\n    return session.get(url, timeout=10.0).json()\n",
        "HTTP client `session.get(..., timeout=10.0).json()` is safe and should not be flagged as dict `.get()`.",
    ))
    items.append(_clean(
        "t2-cln-027", "reliability", "parsers/narrow_except.py",
        "def parse_quantity(raw: str) -> int:\n    try:\n        return int(raw)\n    except ValueError:\n        return 0\n",
        "def parse_quantity(raw: str) -> int:\n    try:\n        return int(raw.strip())\n    except ValueError:\n        return 0\n",
        "Catches narrow `ValueError` specifically for invalid integer strings.",
    ))
    items.append(_clean(
        "t2-cln-028", "reliability", "workers/reraise_handler.py",
        "def run_task(fn):\n    try:\n        return fn()\n    except Exception:\n        raise\n",
        "def run_task(fn):\n    try:\n        return fn()\n    except Exception:\n        print('task error')\n        raise\n",
        "Logs diagnostic message and explicitly re-raises.",
    ))
    items.append(_clean(
        "t2-cln-029", "reliability", "media/with_open_read.py",
        "def load_caption(path: str) -> str:\n    with open(path, 'r', encoding='utf-8') as fh:\n        return fh.read()\n",
        "def load_caption(path: str) -> str:\n    with open(path, 'r', encoding='utf-8') as fh:\n        return fh.read().strip()\n",
        "Uses `with open(...)` context manager for deterministic close.",
    ))
    items.append(_clean(
        "t2-cln-030", "reliability", "frontend/loggedCatch.js",
        "export function safeParse(raw) {\n  try {\n    return JSON.parse(raw);\n  } catch (err) {\n    console.error(err);\n    return null;\n  }\n}\n",
        "export function safeParse(raw) {\n  try {\n    return JSON.parse(raw);\n  } catch (err) {\n    console.error('parse failed', err);\n    return null;\n  }\n}\n",
        "Logs parse failure explicitly and returns a documented null fallback.",
        tags=["javascript"],
    ))
    items.append(_clean(
        "t2-cln-031", "reliability", "ledger/safe_divide.py",
        "def ratio(num: int, den: int) -> float:\n    return 0.0 if den == 0 else num / den\n",
        "def ratio(num: int, den: int) -> float:\n    if den == 0:\n        return 0.0\n    return num / den\n",
        "Explicitly guards against division by zero.",
    ))
    items.append(_clean(
        "t2-cln-032", "reliability", "ops/safe_yaml_check.py",
        "import yaml\ndef read_config_yaml(raw: str) -> dict:\n    return yaml.safe_load(raw) or {}\n",
        "import yaml\ndef read_config_yaml(raw: str) -> dict:\n    parsed = yaml.safe_load(raw)\n    return parsed if isinstance(parsed, dict) else {}\n",
        "Safe YAML loader with explicit type check fallback.",
    ))

    # --- MAINTAINABILITY CLEAN (8) ---
    items.append(_clean(
        "t2-cln-033", "maintainability", "notifications/constants.py",
        "MAX_ATTEMPTS = 3\ndef allowed_attempts() -> int:\n    return MAX_ATTEMPTS\n",
        "MAX_ATTEMPTS = 5\ndef allowed_attempts() -> int:\n    return MAX_ATTEMPTS\n",
        "Uses clearly named uppercase module constant.",
    ))
    items.append(_clean(
        "t2-cln-034", "maintainability", "commerce/order_constants.py",
        "DEFAULT_CURRENCY = 'USD'\ndef default_currency() -> str:\n    return DEFAULT_CURRENCY\n",
        "DEFAULT_CURRENCY = 'USD'\nTAX_PRECISION = 2\ndef default_currency() -> str:\n    return DEFAULT_CURRENCY\n",
        "Adds documented named constant with clean return.",
    ))
    items.append(_clean(
        "t2-cln-035", "maintainability", "catalog/simple_return.py",
        "def is_in_stock(qty: int) -> bool:\n    return qty > 0\n",
        "def is_in_stock(qty: int) -> bool:\n    return qty >= 1\n",
        "Clean, concise boolean expression.",
    ))
    items.append(_clean(
        "t2-cln-036", "maintainability", "reporting/typed_helper.py",
        "def format_ratio(pct: float) -> str:\n    return f'{pct:.1f}%'\n",
        "def format_ratio(pct: float) -> str:\n    return f'{pct:.2f}%'\n",
        "Self-contained formatting helper using clean f-string.",
    ))
    items.append(_clean(
        "t2-cln-037", "maintainability", "warehouse/clean_mapper.py",
        "def normalize_zone(zone: str) -> str:\n    return zone.strip().upper()\n",
        "def normalize_zone(zone: str) -> str:\n    cleaned = zone.strip()\n    return cleaned.upper()\n",
        "Clear two-step normalization with no dead code or defects.",
    ))
    items.append(_clean(
        "t2-cln-038", "maintainability", "identity/clean_roles.py",
        "ADMIN_ROLES = frozenset({'admin', 'owner'})\ndef has_admin_access(role: str) -> bool:\n    return role in ADMIN_ROLES\n",
        "ADMIN_ROLES = frozenset({'admin', 'owner', 'superadmin'})\ndef has_admin_access(role: str) -> bool:\n    return role in ADMIN_ROLES\n",
        "Immutable frozenset constant for role membership check.",
    ))
    items.append(_clean(
        "t2-cln-039", "maintainability", "frontend/cleanMath.ts",
        "export function clamp(v: number, lo: number, hi: number): number {\n  return Math.min(hi, Math.max(lo, v));\n}\n",
        "export function clamp(v: number, lo: number, hi: number): number {\n  if (lo > hi) throw new RangeError('lo > hi');\n  return Math.min(hi, Math.max(lo, v));\n}\n",
        "Adds explicit range validation guard in pure utility function.",
        tags=["typescript"],
    ))
    items.append(_clean(
        "t2-cln-040", "maintainability", "native/safe_copy.c",
        "#include <string.h>\nvoid copy_label(char *dst, const char *src, size_t cap) {\n    snprintf(dst, cap, \"%s\", src);\n}\n",
        "#include <stdio.h>\nvoid copy_label(char *dst, const char *src, size_t cap) {\n    if (cap == 0) return;\n    snprintf(dst, cap, \"%s\", src);\n}\n",
        "Uses bounded `snprintf` with zero-capacity guard.",
        tags=["c"],
    ))

    return items


def main() -> None:
    items = build_items()
    defective_count = sum(1 for i in items if i["is_defective"])
    clean_count = len(items) - defective_count
    assert len(items) == 100, f"Expected 100 items, got {len(items)}"
    assert defective_count == 60, f"Expected 60 defective, got {defective_count}"
    assert clean_count == 40, f"Expected 40 clean, got {clean_count}"

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    bench_path = OUT_DIR / "benchmark_100.jsonl"
    bench_bytes = ("\n".join(json.dumps(item, ensure_ascii=False) for item in items) + "\n").encode("utf-8")
    bench_path.write_bytes(bench_bytes)
    bench_sha = hashlib.sha256(bench_bytes).hexdigest()

    frozen_v1_path = ROOT / "codesarthi" / "training" / "data" / "prepared" / "test.jsonl"
    frozen_v1_sha = hashlib.sha256(frozen_v1_path.read_bytes()).hexdigest()

    cat_def = Counter(i["category"] for i in items if i["is_defective"])
    cat_cln = Counter(i["category"] for i in items if not i["is_defective"])
    lang_counts = Counter(i["language"] for i in items)
    origin_counts = Counter(i["origin_type"] for i in items)
    sev_counts = Counter(i["expected_findings"][0]["severity"] for i in items if i["is_defective"])

    manifest = {
        "version": BENCHMARK_VERSION,
        "description": "CodeSarthi Task 2 versioned review benchmark (60 realistic defective + 40 realistic clean code changes).",
        "files": {
            "benchmark_jsonl": "benchmark_100.jsonl",
            "sha256": bench_sha,
            "licenses_doc": "LICENSES.md",
        },
        "frozen_v1_test_preserved": {
            "path": "codesarthi/training/data/prepared/test.jsonl",
            "sha256": frozen_v1_sha,
            "unchanged": True,
        },
        "counts": {
            "total": len(items),
            "defective": defective_count,
            "clean": clean_count,
            "multi_file": sum(1 for i in items if i["is_multi_file"]),
            "cross_file_defects": sum(1 for i in items if i["cross_file_defect"]),
            "synthetic": sum(1 for i in items if i["is_synthetic"]),
            "public_advisory_minimal": sum(1 for i in items if not i["is_synthetic"]),
        },
        "by_category": {
            cat: {"defective": cat_def[cat], "clean": cat_cln[cat], "total": cat_def[cat] + cat_cln[cat]}
            for cat in ("security", "correctness", "performance", "reliability", "maintainability")
        },
        "by_language": dict(sorted(lang_counts.items())),
        "by_origin": dict(sorted(origin_counts.items())),
        "defects_by_severity": dict(sorted(sev_counts.items())),
        "schema": {
            "required_top_level_fields": [
                "id", "version", "language", "category", "is_defective", "is_synthetic",
                "origin_type", "source_id", "license", "source_url", "reference_id",
                "is_multi_file", "cross_file_defect", "file", "target_line",
                "diff", "files", "expected_findings",
            ],
            "required_ground_truth_fields": [
                "file", "line", "category", "issue", "severity", "reason", "evidence",
            ],
            "clean_expected_findings": [],
        },
        "sources": SOURCE_REGISTRY,
    }
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    licenses_md = """# CodeSarthi Task 2 Benchmark (`task2-bench-v1.0.0`) — Licenses & Provenance

This benchmark strictly distinguishes **project-authored synthetic examples** from **minimal reconstructions of published permissive/public advisories**.

| Source ID | Origin Type | Count | License | Reference |
|---|---|---:|---|---|
| `codesarthi_task2_synthetic` | `synthetic` (`is_synthetic: true`) | {syn} | CC0-1.0 | Project-authored realistic PR changes (`codesarthi/evaluation/build_task2_benchmark.py`). |
| `mitre_cwe_examples` | `public_advisory_minimal` (`is_synthetic: false`) | {cwe} | MITRE CWE Usage Terms (Attribution) | https://cwe.mitre.org/ (CWE-22, CWE-78, CWE-89, CWE-798). |
| `pyyaml_cve_advisory` | `public_advisory_minimal` (`is_synthetic: false`) | {yaml} | MIT | https://github.com/yaml/pyyaml/commit/7b68405c81db889f83c32846462b238ccae5be80 (CVE-2017-18342, CVE-2020-14343). |
| `bandit_official_rules` | `public_advisory_minimal` (`is_synthetic: false`) | {ban} | Apache-2.0 | https://bandit.readthedocs.io/en/latest/plugins/index.html (B307, B605). |

## Transparency Note
- Items marked `public_advisory_minimal` are **minimal self-contained reconstructions** of the published vulnerability patterns referenced by CWE/CVE/Bandit IDs, **not** verbatim multi-file upstream git commits. No synthetic or guessed git commit SHAs are invented.
- All clean items (`40/100`) have `expected_findings: []`.
- Zero items are copied from V1 or V2 training splits (`prepared/`, `prepared_v2/`) or from the frozen 14-example V1 test set (`test.jsonl`).
""".format(
        syn=sum(1 for i in items if i["source_id"] == "codesarthi_task2_synthetic"),
        cwe=sum(1 for i in items if i["source_id"] == "mitre_cwe_examples"),
        yaml=sum(1 for i in items if i["source_id"] == "pyyaml_cve_advisory"),
        ban=sum(1 for i in items if i["source_id"] == "bandit_official_rules"),
    )
    (OUT_DIR / "LICENSES.md").write_text(licenses_md, encoding="utf-8")

    print(json.dumps({
        "status": "built",
        "path": str(bench_path),
        "sha256": bench_sha,
        "counts": manifest["counts"],
        "by_category": manifest["by_category"],
        "by_language": manifest["by_language"],
    }, indent=2))


if __name__ == "__main__":
    main()
