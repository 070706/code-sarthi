"""Curated original CodeSarthi seed examples for QLoRA schema alignment and smoke training.

IMPORTANT PROVENANCE NOTICE:
  - Every example in this file is an **original, curated/synthetic teaching example**
    authored specifically for CodeSarthi (`source = "codesarthi_curated_seed"`).
  - These examples are **NOT** claimed to be real-world CVE disclosures or production PRs.
  - For full fine-tuning beyond schema/behavior alignment, combine this seed bank with real,
    permissively licensed public datasets (see `training/README.md` for verified sources and
    licenses: Microsoft CodeReviewer [CC BY 4.0], BigCode CommitPackFT [MIT], BugsInPy [MIT]).
"""

from __future__ import annotations

from typing import Any


def _pos(
    category: str,
    file_path: str,
    line: int,
    issue: str,
    reason: str,
    severity: str,
    confidence: float,
    evidence: str,
    diff: str,
    context: str = "",
) -> dict[str, Any]:
    return {
        "category": category,
        "label": "positive",
        "source": "codesarthi_curated_seed",
        "license": "Original project-authored example (CC0-1.0)",
        "is_synthetic": True,
        "file_path": file_path,
        "context": context,
        "diff": diff,
        "findings": [
            {
                "file": file_path,
                "line": line,
                "issue": issue,
                "reason": reason,
                "severity": severity,
                "confidence": round(confidence, 2),
                "evidence": evidence,
            }
        ],
    }


def _neg(
    category: str,
    file_path: str,
    diff: str,
    note: str,
    context: str = "",
) -> dict[str, Any]:
    return {
        "category": category,
        "label": "negative",
        "source": "codesarthi_curated_seed",
        "license": "Original project-authored example (CC0-1.0)",
        "is_synthetic": True,
        "file_path": file_path,
        "context": context,
        "diff": diff,
        "findings": [],
        "negative_rationale": note,
    }


def get_seed_examples() -> list[dict[str, Any]]:
    """Return 78 distinct curated examples covering all 10 CodeSarthi review categories."""
    examples: list[dict[str, Any]] = [
        # ==================== 1. BUG DETECTION (6 pos + 2 neg) ====================
        _pos(
            "bug_detection",
            "services/cart.py",
            1,
            "Mutable default list argument shared across calls",
            "Default list `items=[]` is created once at function definition time, so items appended in one call leak into subsequent calls. Use `items: list[str] | None = None` and initialize `items = [] if items is None else items` inside the function.",
            "medium",
            0.95,
            "def add_coupon(code: str, items: list[str] = []):",
            "diff --git a/services/cart.py b/services/cart.py\n"
            "--- a/services/cart.py\n"
            "+++ b/services/cart.py\n"
            "@@ -1,4 +1,5 @@\n"
            "+def add_coupon(code: str, items: list[str] = []):\n"
            "+    items.append(code.strip().upper())\n"
            "+    return items\n",
        ),
        _pos(
            "bug_detection",
            "workers/cleanup.py",
            3,
            "Mutating dictionary while iterating raises RuntimeError",
            "Deleting keys from `sessions` while iterating directly over `sessions.items()` raises `RuntimeError: dictionary changed size during iteration` in Python 3. Iterate over `list(sessions.items())` or build a new filtered dict.",
            "high",
            0.96,
            "for sid, expires in sessions.items():",
            "diff --git a/workers/cleanup.py b/workers/cleanup.py\n"
            "--- a/workers/cleanup.py\n"
            "+++ b/workers/cleanup.py\n"
            "@@ -1,5 +1,6 @@\n"
            " def prune_expired(sessions: dict[str, float], now: float) -> None:\n"
            "+    for sid, expires in sessions.items():\n"
            "+        if expires < now:\n"
            "+            del sessions[sid]\n",
        ),
        _pos(
            "bug_detection",
            "utils/pagination.py",
            2,
            "Off-by-one slice drops last page element",
            "Python slicing excludes the stop index, so `items[start:end - 1]` omits one item per page and returns an empty list when `page_size == 1`. Use `items[start:end]`.",
            "medium",
            0.91,
            "return items[start:end - 1]",
            "diff --git a/utils/pagination.py b/utils/pagination.py\n"
            "--- a/utils/pagination.py\n"
            "+++ b/utils/pagination.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def slice_page(items: list, page: int, page_size: int) -> list:\n"
            "     start = page * page_size\n"
            "     end = start + page_size\n"
            "+    return items[start:end - 1]\n",
        ),
        _pos(
            "bug_detection",
            "io/report_writer.py",
            2,
            "File handle opened without context manager leaks descriptor",
            "Opening `path` without a `with` statement leaves the file descriptor open if `json.dump()` raises an exception. Wrap it in `with open(path, 'w', encoding='utf-8') as handle:`.",
            "medium",
            0.88,
            "handle = open(path, 'w', encoding='utf-8')",
            "diff --git a/io/report_writer.py b/io/report_writer.py\n"
            "--- a/io/report_writer.py\n"
            "+++ b/io/report_writer.py\n"
            "@@ -1,4 +1,5 @@\n"
            " def write_report(path: str, payload: dict) -> None:\n"
            "+    handle = open(path, 'w', encoding='utf-8')\n"
            "+    json.dump(payload, handle)\n"
            "+    handle.close()\n",
        ),
        _pos(
            "bug_detection",
            "models/matrix.py",
            2,
            "Nested list multiplication aliases every row",
            "`[[0] * cols] * rows` repeats references to the exact same inner list, so mutating `grid[0][1]` updates every row. Use `[[0] * cols for _ in range(rows)]`.",
            "high",
            0.97,
            "grid = [[0] * cols] * rows",
            "diff --git a/models/matrix.py b/models/matrix.py\n"
            "--- a/models/matrix.py\n"
            "+++ b/models/matrix.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def empty_grid(rows: int, cols: int) -> list[list[int]]:\n"
            "+    grid = [[0] * cols] * rows\n"
            "     return grid\n",
        ),
        _pos(
            "bug_detection",
            "core/retry.py",
            5,
            "UnboundLocalError when loop finishes without assigning result",
            "If `attempts == 0` or every iteration fails to assign `response`, returning `response` raises `UnboundLocalError`. Initialize `response = None` or raise explicitly after exhausting attempts.",
            "medium",
            0.89,
            "return response",
            "diff --git a/core/retry.py b/core/retry.py\n"
            "--- a/core/retry.py\n"
            "+++ b/core/retry.py\n"
            "@@ -1,6 +1,7 @@\n"
            " def fetch_with_retry(fn, attempts: int):\n"
            "     for _ in range(attempts):\n"
            "+        candidate = fn()\n"
            "+        if candidate is not None:\n"
            "+            response = candidate\n"
            "+            break\n"
            "     return response\n",
        ),
        _neg(
            "bug_detection",
            "services/notes.py",
            "diff --git a/services/notes.py b/services/notes.py\n"
            "--- a/services/notes.py\n"
            "+++ b/services/notes.py\n"
            "@@ -1,4 +1,6 @@\n"
            "-def append_tag(tag: str, tags: list[str] = []):\n"
            "+def append_tag(tag: str, tags: list[str] | None = None):\n"
            "+    target = list(tags) if tags is not None else []\n"
            "+    target.append(tag.strip())\n"
            "+    return target\n",
            "Properly replaces mutable default argument with None sentinel and returns a fresh list.",
        ),
        _neg(
            "bug_detection",
            "io/export_csv.py",
            "diff --git a/io/export_csv.py b/io/export_csv.py\n"
            "--- a/io/export_csv.py\n"
            "+++ b/io/export_csv.py\n"
            "@@ -1,4 +1,5 @@\n"
            " def save_rows(path: str, rows: list[list[str]]) -> None:\n"
            "+    with open(path, 'w', encoding='utf-8', newline='') as fh:\n"
            "+        writer = csv.writer(fh)\n"
            "+        writer.writerows(rows)\n",
            "File descriptor is safely managed by a context manager with explicit encoding and newline handling.",
        ),

        # ==================== 2. LOGIC ERRORS (6 pos + 2 neg) ====================
        _pos(
            "logic_error",
            "billing/discounts.py",
            3,
            "Early return inside loop checks only first coupon",
            "Returning `False` inside the `else` branch exits the loop on the first non-matching coupon, so later valid coupons are never checked. Move `return False` outside the loop.",
            "high",
            0.94,
            "return False",
            "diff --git a/billing/discounts.py b/billing/discounts.py\n"
            "--- a/billing/discounts.py\n"
            "+++ b/billing/discounts.py\n"
            "@@ -1,5 +1,6 @@\n"
            " def has_active_coupon(coupons: list[dict], target: str) -> bool:\n"
            "     for coupon in coupons:\n"
            "         if coupon['code'] == target and coupon['active']:\n"
            "             return True\n"
            "+        else:\n"
            "+            return False\n",
        ),
        _pos(
            "logic_error",
            "auth/session_check.py",
            2,
            "Inverted expiration comparison rejects valid sessions",
            "A session is expired when `now >= expires_at`, not `now <= expires_at`. This change rejects active tokens and accepts expired ones.",
            "high",
            0.95,
            "return now <= expires_at",
            "diff --git a/auth/session_check.py b/auth/session_check.py\n"
            "--- a/auth/session_check.py\n"
            "+++ b/auth/session_check.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def is_expired(expires_at: float, now: float) -> bool:\n"
            "-    return now >= expires_at\n"
            "+    return now <= expires_at\n",
        ),
        _pos(
            "logic_error",
            "finance/reconcile.py",
            2,
            "Exact floating-point equality causes false mismatches",
            "Binary floating-point arithmetic can produce representation drift such as `0.1 + 0.2 != 0.3`. Use `math.isclose(actual, expected, rel_tol=0.0, abs_tol=1e-6)` or `Decimal` for monetary totals.",
            "medium",
            0.9,
            "return actual == expected",
            "diff --git a/finance/reconcile.py b/finance/reconcile.py\n"
            "--- a/finance/reconcile.py\n"
            "+++ b/finance/reconcile.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def totals_match(payments: list[float], invoice_total: float) -> bool:\n"
            "     actual = sum(payments)\n"
            "     expected = invoice_total\n"
            "+    return actual == expected\n",
        ),
        _pos(
            "logic_error",
            "permissions/roles.py",
            2,
            "Boolean operator precedence evaluates wrong access condition",
            "`and` binds tighter than `or`, so `user.is_active and user.role == 'admin' or user.role == 'editor'` grants access to inactive editors. Add parentheses: `user.is_active and (user.role == 'admin' or user.role == 'editor')`.",
            "high",
            0.93,
            "return user.is_active and user.role == 'admin' or user.role == 'editor'",
            "diff --git a/permissions/roles.py b/permissions/roles.py\n"
            "--- a/permissions/roles.py\n"
            "+++ b/permissions/roles.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def can_edit(user) -> bool:\n"
            "+    return user.is_active and user.role == 'admin' or user.role == 'editor'\n",
        ),
        _pos(
            "logic_error",
            "scheduling/window.py",
            2,
            "Incorrect `is` identity check used on integer values",
            "Python only interns small integers as an implementation detail; comparing arbitrary status codes or IDs with `is` can return `False` for equal integers. Use `==` instead.",
            "medium",
            0.92,
            "if status_code is 200:",
            "diff --git a/scheduling/window.py b/scheduling/window.py\n"
            "--- a/scheduling/window.py\n"
            "+++ b/scheduling/window.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def is_ok(status_code: int) -> bool:\n"
            "+    if status_code is 200:\n"
            "         return True\n"
            "     return False\n",
        ),
        _pos(
            "logic_error",
            "analytics/trends.py",
            3,
            "Growth rate divides by current value instead of baseline",
            "Percentage change relative to the previous period should divide `(current - previous)` by `previous`, not `current`.",
            "medium",
            0.89,
            "return ((current - previous) / current) * 100.0",
            "diff --git a/analytics/trends.py b/analytics/trends.py\n"
            "--- a/analytics/trends.py\n"
            "+++ b/analytics/trends.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def pct_change(previous: float, current: float) -> float:\n"
            "     if previous == 0:\n"
            "         return 0.0\n"
            "+    return ((current - previous) / current) * 100.0\n",
        ),
        _neg(
            "logic_error",
            "analytics/ratio.py",
            "diff --git a/analytics/ratio.py b/analytics/ratio.py\n"
            "--- a/analytics/ratio.py\n"
            "+++ b/analytics/ratio.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def safe_growth(previous: float, current: float) -> float:\n"
            "     if previous == 0:\n"
            "         return 0.0\n"
            "+    return ((current - previous) / previous) * 100.0\n",
            "Baseline guard and denominator are both correct.",
        ),
        _neg(
            "logic_error",
            "finance/compare.py",
            "diff --git a/finance/compare.py b/finance/compare.py\n"
            "--- a/finance/compare.py\n"
            "+++ b/finance/compare.py\n"
            "@@ -1,4 +1,4 @@\n"
            " from decimal import Decimal\n"
            " def balances_equal(a: Decimal, b: Decimal) -> bool:\n"
            "+    return a == b\n",
            "Using Decimal for exact financial equality is safe and idiomatic.",
        ),

        # ==================== 3. SECURITY VULNERABILITIES (7 pos + 2 neg) ====================
        _pos(
            "security_vulnerability",
            "db/users_repo.py",
            2,
            "SQL injection via f-string query interpolation",
            "Directly interpolating `email` into a SQL string allows attackers to alter query logic. Pass parameters separately using a placeholder: `cursor.execute('SELECT id FROM users WHERE email = %s', (email,))`.",
            "high",
            0.98,
            "cursor.execute(f\"SELECT id FROM users WHERE email = '{email}'\")",
            "diff --git a/db/users_repo.py b/db/users_repo.py\n"
            "--- a/db/users_repo.py\n"
            "+++ b/db/users_repo.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def find_by_email(cursor, email: str):\n"
            "+    cursor.execute(f\"SELECT id FROM users WHERE email = '{email}'\")\n"
            "     return cursor.fetchone()\n",
        ),
        _pos(
            "security_vulnerability",
            "ops/git_runner.py",
            2,
            "Command injection risk from subprocess with shell=True",
            "Passing an interpolated string with `shell=True` invokes a shell interpreter and lets metacharacters inside `branch` execute arbitrary commands. Pass an argument list with `shell=False`.",
            "high",
            0.97,
            "subprocess.run(f'git checkout {branch}', shell=True, check=True)",
            "diff --git a/ops/git_runner.py b/ops/git_runner.py\n"
            "--- a/ops/git_runner.py\n"
            "+++ b/ops/git_runner.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import subprocess\n"
            " def switch_branch(branch: str) -> None:\n"
            "+    subprocess.run(f'git checkout {branch}', shell=True, check=True)\n",
        ),
        _pos(
            "security_vulnerability",
            "parsers/expr.py",
            2,
            "Arbitrary code execution via eval() on untrusted input",
            "`eval()` executes arbitrary Python expressions including imports and OS calls. Use `ast.literal_eval()` for literals or a dedicated safe expression parser.",
            "high",
            0.98,
            "return eval(user_expr)",
            "diff --git a/parsers/expr.py b/parsers/expr.py\n"
            "--- a/parsers/expr.py\n"
            "+++ b/parsers/expr.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def compute(user_expr: str):\n"
            "+    return eval(user_expr)\n",
        ),
        _pos(
            "security_vulnerability",
            "cache/serializer.py",
            3,
            "Unsafe pickle deserialization enables code execution",
            "`pickle.loads()` executes arbitrary Python objects during deserialization of untrusted bytes. Use `json.loads()` for untrusted data or verify a cryptographic signature before unpickling.",
            "high",
            0.96,
            "return pickle.loads(raw_bytes)",
            "diff --git a/cache/serializer.py b/cache/serializer.py\n"
            "--- a/cache/serializer.py\n"
            "+++ b/cache/serializer.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import pickle\n"
            " def load_cached(raw_bytes: bytes):\n"
            "+    return pickle.loads(raw_bytes)\n",
        ),
        _pos(
            "security_vulnerability",
            "config/loader.py",
            3,
            "Unsafe yaml.load() allows arbitrary object instantiation",
            "PyYAML `yaml.load()` with an unsafe loader can construct arbitrary Python objects. Replace it with `yaml.safe_load(stream)`.",
            "high",
            0.96,
            "return yaml.load(content, Loader=yaml.Loader)",
            "diff --git a/config/loader.py b/config/loader.py\n"
            "--- a/config/loader.py\n"
            "+++ b/config/loader.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import yaml\n"
            " def read_config(content: str) -> dict:\n"
            "+    return yaml.load(content, Loader=yaml.Loader)\n",
        ),
        _pos(
            "security_vulnerability",
            "files/downloads.py",
            4,
            "Path traversal allows reading files outside base directory",
            "Joining an unvalidated `filename` with `BASE_DIR` permits values like `../../etc/passwd` or absolute paths to escape `BASE_DIR`. Resolve both paths and check `target.is_relative_to(BASE_DIR.resolve())`.",
            "high",
            0.94,
            "target = (BASE_DIR / filename).resolve()",
            "diff --git a/files/downloads.py b/files/downloads.py\n"
            "--- a/files/downloads.py\n"
            "+++ b/files/downloads.py\n"
            "@@ -1,5 +1,5 @@\n"
            " from pathlib import Path\n"
            " BASE_DIR = Path('/var/app/exports')\n"
            " def read_export(filename: str) -> bytes:\n"
            "+    target = (BASE_DIR / filename).resolve()\n"
            "+    return target.read_bytes()\n",
        ),
        _pos(
            "security_vulnerability",
            "auth/passwords.py",
            2,
            "Weak MD5 hash used for password storage",
            "MD5 is fast and collision-prone, making stored password hashes trivial to brute-force. Use a slow salted password-hashing function such as `hashlib.scrypt()` or `argon2`.",
            "high",
            0.95,
            "return hashlib.md5(password.encode('utf-8')).hexdigest()",
            "diff --git a/auth/passwords.py b/auth/passwords.py\n"
            "--- a/auth/passwords.py\n"
            "+++ b/auth/passwords.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import hashlib\n"
            " def hash_password(password: str) -> str:\n"
            "+    return hashlib.md5(password.encode('utf-8')).hexdigest()\n",
        ),
        _neg(
            "security_vulnerability",
            "files/safe_downloads.py",
            "diff --git a/files/safe_downloads.py b/files/safe_downloads.py\n"
            "--- a/files/safe_downloads.py\n"
            "+++ b/files/safe_downloads.py\n"
            "@@ -1,8 +1,9 @@\n"
            " from pathlib import Path\n"
            " BASE_DIR = Path('/var/app/exports').resolve()\n"
            " def read_export(filename: str) -> bytes:\n"
            "+    target = (BASE_DIR / filename).resolve()\n"
            "+    if not target.is_relative_to(BASE_DIR):\n"
            "+        raise ValueError('Invalid export path')\n"
            "+    return target.read_bytes()\n",
            "Canonicalized path is explicitly bounded inside BASE_DIR via is_relative_to.",
        ),
        _neg(
            "security_vulnerability",
            "auth/verify_token.py",
            "diff --git a/auth/verify_token.py b/auth/verify_token.py\n"
            "--- a/auth/verify_token.py\n"
            "+++ b/auth/verify_token.py\n"
            "@@ -1,4 +1,4 @@\n"
            " import hmac\n"
            " def signatures_match(expected: str, provided: str) -> bool:\n"
            "+    return hmac.compare_digest(expected, provided)\n",
            "Uses constant-time hmac.compare_digest instead of direct string equality.",
        ),

        # ==================== 4. PERFORMANCE ISSUES (5 pos + 2 neg) ====================
        _pos(
            "performance_issue",
            "services/matcher.py",
            3,
            "O(n*m) repeated list membership check inside loop",
            "Checking `item in allowed` against a `list` inside a loop performs a linear scan on every iteration. Convert `allowed_set = set(allowed)` before the loop for O(1) average lookup.",
            "medium",
            0.9,
            "return [item for item in items if item in allowed]",
            "diff --git a/services/matcher.py b/services/matcher.py\n"
            "--- a/services/matcher.py\n"
            "+++ b/services/matcher.py\n"
            "@@ -1,2 +1,3 @@\n"
            " def filter_allowed(items: list[str], allowed: list[str]) -> list[str]:\n"
            "+    return [item for item in items if item in allowed]\n",
        ),
        _pos(
            "performance_issue",
            "parsers/log_scan.py",
            3,
            "Regex recompiled on every log line inside loop",
            "Calling `re.compile()` inside the per-line loop wastes CPU rebuilding the pattern cache/check on every iteration. Hoist `pattern = re.compile(...)` to module scope or outside the loop.",
            "low",
            0.85,
            "pattern = re.compile(r'ERROR\\s+(\\d+)')",
            "diff --git a/parsers/log_scan.py b/parsers/log_scan.py\n"
            "--- a/parsers/log_scan.py\n"
            "+++ b/parsers/log_scan.py\n"
            "@@ -1,5 +1,6 @@\n"
            " def extract_errors(lines: list[str]) -> list[str]:\n"
            "     codes = []\n"
            "     for line in lines:\n"
            "+        pattern = re.compile(r'ERROR\\s+(\\d+)')\n"
            "+        match = pattern.search(line)\n"
            "+        if match:\n"
            "+            codes.append(match.group(1))\n"
            "     return codes\n",
        ),
        _pos(
            "performance_issue",
            "reports/render.py",
            3,
            "Repeated string concatenation in loop scales poorly",
            "Appending to an immutable `str` with `+=` inside a large loop can copy the accumulated buffer repeatedly. Collect fragments in a list and finish with `'\\n'.join(parts)`.",
            "low",
            0.82,
            "output += f'{row[0]},{row[1]}\\n'",
            "diff --git a/reports/render.py b/reports/render.py\n"
            "--- a/reports/render.py\n"
            "+++ b/reports/render.py\n"
            "@@ -1,5 +1,5 @@\n"
            " def to_csv_text(rows: list[tuple[str, str]]) -> str:\n"
            "     output = ''\n"
            "     for row in rows:\n"
            "+        output += f'{row[0]},{row[1]}\\n'\n"
            "     return output\n",
        ),
        _pos(
            "performance_issue",
            "repositories/orders.py",
            3,
            "N+1 database query executes inside order loop",
            "Calling `fetch_customer()` once per order issues N+1 database round trips as order count grows. Batch-load customer IDs in a single `WHERE id IN (...)` query before the loop.",
            "medium",
            0.91,
            "customer = fetch_customer(order.customer_id)",
            "diff --git a/repositories/orders.py b/repositories/orders.py\n"
            "--- a/repositories/orders.py\n"
            "+++ b/repositories/orders.py\n"
            "@@ -1,5 +1,6 @@\n"
            " def attach_customers(orders: list) -> list[dict]:\n"
            "     enriched = []\n"
            "     for order in orders:\n"
            "+        customer = fetch_customer(order.customer_id)\n"
            "+        enriched.append({'order': order.id, 'customer': customer['name']})\n"
            "     return enriched\n",
        ),
        _pos(
            "performance_issue",
            "io/line_counter.py",
            2,
            "Reads entire file into memory just to count lines",
            "`fh.read().splitlines()` loads the whole file into RAM before counting. Stream line-by-line with `sum(1 for _ in fh)` for constant memory usage.",
            "medium",
            0.88,
            "return len(fh.read().splitlines())",
            "diff --git a/io/line_counter.py b/io/line_counter.py\n"
            "--- a/io/line_counter.py\n"
            "+++ b/io/line_counter.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def count_lines(path: str) -> int:\n"
            "     with open(path, 'r', encoding='utf-8') as fh:\n"
            "+        return len(fh.read().splitlines())\n",
        ),
        _neg(
            "performance_issue",
            "services/fast_filter.py",
            "diff --git a/services/fast_filter.py b/services/fast_filter.py\n"
            "--- a/services/fast_filter.py\n"
            "+++ b/services/fast_filter.py\n"
            "@@ -1,3 +1,4 @@\n"
            " def filter_allowed(items: list[str], allowed: list[str]) -> list[str]:\n"
            "+    allowed_set = set(allowed)\n"
            "+    return [item for item in items if item in allowed_set]\n",
            "Converts lookup collection to a set once outside the comprehension.",
        ),
        _neg(
            "performance_issue",
            "io/stream_lines.py",
            "diff --git a/io/stream_lines.py b/io/stream_lines.py\n"
            "--- a/io/stream_lines.py\n"
            "+++ b/io/stream_lines.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def count_lines(path: str) -> int:\n"
            "     with open(path, 'r', encoding='utf-8') as fh:\n"
            "+        return sum(1 for _ in fh)\n",
            "Streams the file lazily without buffering the entire contents in memory.",
        ),

        # ==================== 5. CODE QUALITY (5 pos + 2 neg) ====================
        _pos(
            "code_quality",
            "utils/validators.py",
            5,
            "Unreachable code follows unconditional return statement",
            "`logger.info(...)` after `return True` can never execute. Remove the dead line or log before returning.",
            "low",
            0.94,
            "logger.info('validated token')",
            "diff --git a/utils/validators.py b/utils/validators.py\n"
            "--- a/utils/validators.py\n"
            "+++ b/utils/validators.py\n"
            "@@ -1,5 +1,6 @@\n"
            " def verify_format(token: str) -> bool:\n"
            "     if len(token) == 32:\n"
            "         return True\n"
            "+        logger.info('validated token')\n"
            "     return False\n",
        ),
        _pos(
            "code_quality",
            "core/settings.py",
            2,
            "Magic numeric timeout lacks descriptive constant",
            "`86400` seconds is harder to audit and reuse inline. Extract a named constant such as `SECONDS_PER_DAY = 86_400`.",
            "low",
            0.78,
            "expires_in = 86400",
            "diff --git a/core/settings.py b/core/settings.py\n"
            "--- a/core/settings.py\n"
            "+++ b/core/settings.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def default_ttl() -> int:\n"
            "+    expires_in = 86400\n"
            "     return expires_in\n",
        ),
        _pos(
            "code_quality",
            "services/metrics.py",
            2,
            "Function shadows built-in name `list`",
            "Naming the parameter `list` hides Python's built-in `list` type within the function scope and causes confusing `TypeError` failures if `list(...)` is called later. Rename to `values`.",
            "low",
            0.84,
            "def summarize(list):",
            "diff --git a/services/metrics.py b/services/metrics.py\n"
            "--- a/services/metrics.py\n"
            "+++ b/services/metrics.py\n"
            "@@ -1,3 +1,3 @@\n"
            "+def summarize(list):\n"
            "     total = sum(list)\n"
            "     return total\n",
        ),
        _pos(
            "code_quality",
            "api/serializers.py",
            4,
            "Inconsistent return types complicate caller handling",
            "Returning a `dict` on success and a raw `str` error message on failure forces every caller to run `isinstance()` checks. Raise a domain exception or return a consistent typed structure.",
            "medium",
            0.81,
            "return 'missing name'",
            "diff --git a/api/serializers.py b/api/serializers.py\n"
            "--- a/api/serializers.py\n"
            "+++ b/api/serializers.py\n"
            "@@ -1,5 +1,5 @@\n"
            " def serialize_user(user: dict):\n"
            "     if 'name' not in user:\n"
            "+        return 'missing name'\n"
            "     return {'displayName': user['name']}\n",
        ),
        _pos(
            "code_quality",
            "utils/dates.py",
            2,
            "Overbroad `from datetime import *` pollutes module namespace",
            "Wildcard imports obscure symbol origins and can silently shadow existing names. Import only the specific symbols needed (e.g., `from datetime import datetime, timezone`).",
            "low",
            0.8,
            "from datetime import *",
            "diff --git a/utils/dates.py b/utils/dates.py\n"
            "--- a/utils/dates.py\n"
            "+++ b/utils/dates.py\n"
            "@@ -1,2 +1,2 @@\n"
            "+from datetime import *\n"
            " def now_utc() -> datetime:\n"
            "     return datetime.now(timezone.utc)\n",
        ),
        _neg(
            "code_quality",
            "utils/clean_dates.py",
            "diff --git a/utils/clean_dates.py b/utils/clean_dates.py\n"
            "--- a/utils/clean_dates.py\n"
            "+++ b/utils/clean_dates.py\n"
            "@@ -1,3 +1,3 @@\n"
            " from datetime import datetime, timezone\n"
            " def now_utc() -> datetime:\n"
            "+    return datetime.now(timezone.utc)\n",
            "Explicit imports and timezone-aware UTC timestamp are clean and idiomatic.",
        ),
        _neg(
            "code_quality",
            "core/constants.py",
            "diff --git a/core/constants.py b/core/constants.py\n"
            "--- a/core/constants.py\n"
            "+++ b/core/constants.py\n"
            "@@ -1,2 +1,2 @@\n"
            "+SECONDS_PER_DAY = 86_400\n"
            "+DEFAULT_CACHE_TTL = SECONDS_PER_DAY\n",
            "Named constant improves clarity with no functional issue.",
        ),

        # ==================== 6. ERROR HANDLING (5 pos + 2 neg) ====================
        _pos(
            "error_handling",
            "workers/sync_job.py",
            4,
            "Bare except clause catches KeyboardInterrupt and SystemExit",
            "A bare `except:` catches `BaseException` subclasses including `KeyboardInterrupt` and `SystemExit`, preventing graceful shutdown and hiding programming errors. Catch specific exceptions such as `except OSError as exc:`.",
            "high",
            0.96,
            "except:",
            "diff --git a/workers/sync_job.py b/workers/sync_job.py\n"
            "--- a/workers/sync_job.py\n"
            "+++ b/workers/sync_job.py\n"
            "@@ -1,6 +1,6 @@\n"
            " def run_sync(client) -> bool:\n"
            "     try:\n"
            "         client.push()\n"
            "         return True\n"
            "+    except:\n"
            "+        return False\n",
        ),
        _pos(
            "error_handling",
            "storage/cache_io.py",
            4,
            "Exception silently swallowed without logging or fallback",
            "Using `except Exception: pass` masks permission errors, corrupt JSON, and bugs without any observability. Catch expected exceptions (`OSError`, `json.JSONDecodeError`) and log the failure.",
            "medium",
            0.93,
            "except Exception:\n+        pass",
            "diff --git a/storage/cache_io.py b/storage/cache_io.py\n"
            "--- a/storage/cache_io.py\n"
            "+++ b/storage/cache_io.py\n"
            "@@ -1,5 +1,5 @@\n"
            " def load_cache(path: str) -> dict:\n"
            "     try:\n"
            "         return json.loads(Path(path).read_text())\n"
            "+    except Exception:\n"
            "+        pass\n"
            "     return {}\n",
        ),
        _pos(
            "error_handling",
            "clients/http_api.py",
            4,
            "Re-raising loses original exception cause chain",
            "Raising `RuntimeError(...)` inside an `except` block without `from exc` discards causal context during debugging. Change to `raise RuntimeError('API fetch failed') from exc`.",
            "low",
            0.84,
            "raise RuntimeError('API fetch failed')",
            "diff --git a/clients/http_api.py b/clients/http_api.py\n"
            "--- a/clients/http_api.py\n"
            "+++ b/clients/http_api.py\n"
            "@@ -1,5 +1,5 @@\n"
            " def fetch_item(session, url: str) -> dict:\n"
            "     try:\n"
            "         return session.get(url, timeout=10).json()\n"
            "     except ValueError as exc:\n"
            "+        raise RuntimeError('API fetch failed')\n",
        ),
        _pos(
            "error_handling",
            "db/transaction.py",
            4,
            "Rollback skipped if unexpected exception escapes try block",
            "Calling `conn.rollback()` only after catching `ValueError` skips rollback on database driver errors or other exceptions, leaving the transaction aborted. Roll back on `Exception` and re-raise.",
            "high",
            0.9,
            "except ValueError:",
            "diff --git a/db/transaction.py b/db/transaction.py\n"
            "--- a/db/transaction.py\n"
            "+++ b/db/transaction.py\n"
            "@@ -1,6 +1,6 @@\n"
            " def transfer(conn, sql_a: str, sql_b: str) -> None:\n"
            "     try:\n"
            "         conn.execute(sql_a)\n"
            "         conn.execute(sql_b)\n"
            "         conn.commit()\n"
            "+    except ValueError:\n"
            "+        conn.rollback()\n",
        ),
        _pos(
            "error_handling",
            "clients/webhook_sender.py",
            2,
            "Outbound HTTP request omits explicit timeout",
            "`httpx.post()` or `requests.post()` without a timeout can block a worker indefinitely on a stalled peer. Pass `timeout=10.0`.",
            "medium",
            0.9,
            "return requests.post(url, json=payload)",
            "diff --git a/clients/webhook_sender.py b/clients/webhook_sender.py\n"
            "--- a/clients/webhook_sender.py\n"
            "+++ b/clients/webhook_sender.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import requests\n"
            " def send_hook(url: str, payload: dict):\n"
            "+    return requests.post(url, json=payload)\n",
        ),
        _neg(
            "error_handling",
            "clients/safe_http.py",
            "diff --git a/clients/safe_http.py b/clients/safe_http.py\n"
            "--- a/clients/safe_http.py\n"
            "+++ b/clients/safe_http.py\n"
            "@@ -1,6 +1,6 @@\n"
            " def fetch_item(session, url: str) -> dict:\n"
            "     try:\n"
            "         return session.get(url, timeout=10.0).json()\n"
            "     except ValueError as exc:\n"
            "+        raise RuntimeError('Invalid JSON payload') from exc\n",
            "Uses an explicit timeout, catches a specific exception, and preserves the cause chain.",
        ),
        _neg(
            "error_handling",
            "storage/safe_cache_io.py",
            "diff --git a/storage/safe_cache_io.py b/storage/safe_cache_io.py\n"
            "--- a/storage/safe_cache_io.py\n"
            "+++ b/storage/safe_cache_io.py\n"
            "@@ -1,6 +1,7 @@\n"
            " def load_cache(path: Path) -> dict:\n"
            "     try:\n"
            "         return json.loads(path.read_text(encoding='utf-8'))\n"
            "     except (OSError, json.JSONDecodeError) as exc:\n"
            "+        logger.warning('Cache read failed for %s: %s', path, exc)\n"
            "+        return {}\n",
            "Catches only expected I/O and decoding exceptions and logs before returning fallback.",
        ),

        # ==================== 7. INPUT VALIDATION (5 pos + 2 neg) ====================
        _pos(
            "input_validation",
            "api/search.py",
            2,
            "Unchecked dict.get() result dereferenced with .strip()",
            "`params.get('query')` returns `None` if the key is absent or explicitly `null`, causing `AttributeError: 'NoneType' object has no attribute 'strip'`. Default to empty string or check `if isinstance(raw, str)`.",
            "medium",
            0.94,
            "query = params.get('query').strip()",
            "diff --git a/api/search.py b/api/search.py\n"
            "--- a/api/search.py\n"
            "+++ b/api/search.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def normalize_query(params: dict) -> str:\n"
            "+    query = params.get('query').strip()\n"
            "     return query.lower()\n",
        ),
        _pos(
            "input_validation",
            "analytics/average.py",
            2,
            "Division by len(values) raises ZeroDivisionError on empty input",
            "Passing an empty list causes `ZeroDivisionError`. Guard with `if not values: return 0.0` (or raise `ValueError`).",
            "medium",
            0.95,
            "return sum(values) / len(values)",
            "diff --git a/analytics/average.py b/analytics/average.py\n"
            "--- a/analytics/average.py\n"
            "+++ b/analytics/average.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def mean(values: list[float]) -> float:\n"
            "+    return sum(values) / len(values)\n",
        ),
        _pos(
            "input_validation",
            "api/list_items.py",
            2,
            "Unbounded page limit allows excessive memory and DB load",
            "Directly passing client-supplied `limit` lets a caller request millions of rows or negative values. Validate `1 <= limit <= 100` (or clamp explicitly).",
            "medium",
            0.86,
            "limit = int(raw_limit)",
            "diff --git a/api/list_items.py b/api/list_items.py\n"
            "--- a/api/list_items.py\n"
            "+++ b/api/list_items.py\n"
            "@@ -1,3 +1,4 @@\n"
            " def fetch_page(repo, raw_limit: str):\n"
            "+    limit = int(raw_limit)\n"
            "+    return repo.list_rows(limit=limit)\n",
        ),
        _pos(
            "input_validation",
            "webhooks/validator.py",
            2,
            "Webhook URL lacks scheme allowlist before outbound fetch",
            "Accepting arbitrary URL strings allows non-HTTP schemes such as `file://` or unexpected hosts. Validate `urllib.parse.urlparse(url).scheme in {'https'}` and reject malformed inputs.",
            "high",
            0.88,
            "def register_webhook(url: str) -> str:",
            "diff --git a/webhooks/validator.py b/webhooks/validator.py\n"
            "--- a/webhooks/validator.py\n"
            "+++ b/webhooks/validator.py\n"
            "@@ -1,3 +1,3 @@\n"
            "+def register_webhook(url: str) -> str:\n"
            "     WEBHOOKS.append(url.strip())\n"
            "     return url.strip()\n",
        ),
        _pos(
            "input_validation",
            "auth/guards.py",
            2,
            "assert used for authorization check is stripped under python -O",
            "Python removes `assert` statements when executed with optimization flags (`-O`), bypassing the admin check completely. Replace with `if not user.is_admin: raise PermissionError(...)`.",
            "high",
            0.96,
            "assert user.is_admin, 'admin required'",
            "diff --git a/auth/guards.py b/auth/guards.py\n"
            "--- a/auth/guards.py\n"
            "+++ b/auth/guards.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def delete_org(user, org_id: str) -> None:\n"
            "+    assert user.is_admin, 'admin required'\n"
            "     org_store.delete(org_id)\n",
        ),
        _neg(
            "input_validation",
            "analytics/safe_average.py",
            "diff --git a/analytics/safe_average.py b/analytics/safe_average.py\n"
            "--- a/analytics/safe_average.py\n"
            "+++ b/analytics/safe_average.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def mean(values: list[float]) -> float:\n"
            "     if not values:\n"
            "         return 0.0\n"
            "+    return sum(values) / len(values)\n",
            "Empty list is explicitly guarded before dividing by len(values).",
        ),
        _neg(
            "input_validation",
            "api/safe_search.py",
            "diff --git a/api/safe_search.py b/api/safe_search.py\n"
            "--- a/api/safe_search.py\n"
            "+++ b/api/safe_search.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def normalize_query(params: dict) -> str:\n"
            "+    raw = params.get('query')\n"
            "+    return raw.strip().lower() if isinstance(raw, str) else ''\n",
            "Safely checks isinstance before calling strip().",
        ),

        # ==================== 8. FALSE-POSITIVE REJECTION (0 pos + 8 neg) ====================
        _neg(
            "false_positive_rejection",
            "db/param_query.py",
            "diff --git a/db/param_query.py b/db/param_query.py\n"
            "--- a/db/param_query.py\n"
            "+++ b/db/param_query.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def find_user(cursor, email: str):\n"
            "+    cursor.execute('SELECT id FROM users WHERE email = %s', (email,))\n"
            "     return cursor.fetchone()\n",
            "Parameterized SQL query passes user input safely as a bound tuple; do NOT flag SQL injection.",
        ),
        _neg(
            "false_positive_rejection",
            "ops/safe_git.py",
            "diff --git a/ops/safe_git.py b/ops/safe_git.py\n"
            "--- a/ops/safe_git.py\n"
            "+++ b/ops/safe_git.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import subprocess\n"
            " def switch_branch(branch: str) -> None:\n"
            "+    subprocess.run(['git', 'checkout', '--', branch], shell=False, check=True)\n",
            "Uses argument list, '--' option terminator, and shell=False; do NOT flag command injection.",
        ),
        _neg(
            "false_positive_rejection",
            "config/safe_yaml.py",
            "diff --git a/config/safe_yaml.py b/config/safe_yaml.py\n"
            "--- a/config/safe_yaml.py\n"
            "+++ b/config/safe_yaml.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import yaml\n"
            " def read_config(content: str) -> dict:\n"
            "+    return yaml.safe_load(content) or {}\n",
            "Uses yaml.safe_load which disables arbitrary object instantiation; not a vulnerability.",
        ),
        _neg(
            "false_positive_rejection",
            "parsers/safe_literal.py",
            "diff --git a/parsers/safe_literal.py b/parsers/safe_literal.py\n"
            "--- a/parsers/safe_literal.py\n"
            "+++ b/parsers/safe_literal.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import ast\n"
            " def parse_value(raw: str):\n"
            "+    return ast.literal_eval(raw)\n",
            "ast.literal_eval only evaluates Python literal structures, not arbitrary code.",
        ),
        _neg(
            "false_positive_rejection",
            "config/env_secret.py",
            "diff --git a/config/env_secret.py b/config/env_secret.py\n"
            "--- a/config/env_secret.py\n"
            "+++ b/config/env_secret.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import os\n"
            " def get_api_token() -> str:\n"
            "+    return os.environ.get('SERVICE_API_TOKEN', '')\n",
            "Reads token from environment variable rather than hardcoding a secret; do NOT flag.",
        ),
        _neg(
            "false_positive_rejection",
            "tests/test_math.py",
            "diff --git a/tests/test_math.py b/tests/test_math.py\n"
            "--- a/tests/test_math.py\n"
            "+++ b/tests/test_math.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def test_addition():\n"
            "+    assert 2 + 2 == 4\n",
            "Using assert inside a pytest test function is expected and correct; do NOT flag.",
        ),
        _neg(
            "false_positive_rejection",
            "db/allowlist_sql.py",
            "diff --git a/db/allowlist_sql.py b/db/allowlist_sql.py\n"
            "--- a/db/allowlist_sql.py\n"
            "+++ b/db/allowlist_sql.py\n"
            "@@ -1,5 +1,5 @@\n"
            " ALLOWED_SORT = {'created_at', 'name'}\n"
            " def list_users(cursor, sort_by: str):\n"
            "     if sort_by not in ALLOWED_SORT:\n"
            "         raise ValueError('Invalid sort column')\n"
            "+    cursor.execute(f'SELECT id, name FROM users ORDER BY {sort_by}')\n",
            "Column name is validated against a strict literal allowlist before interpolation; safe.",
        ),
        _neg(
            "false_positive_rejection",
            "utils/checksum.py",
            "diff --git a/utils/checksum.py b/utils/checksum.py\n"
            "--- a/utils/checksum.py\n"
            "+++ b/utils/checksum.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import hashlib\n"
            " def content_etag(data: bytes) -> str:\n"
            "+    return hashlib.sha256(data).hexdigest()\n",
            "SHA-256 is appropriate for non-password content digests/ETags; do NOT flag weak hashing.",
        ),

        # ==================== 9. EVIDENCE-BACKED CROSS-FILE REVIEW (6 pos + 2 neg) ====================
        _pos(
            "evidence_backed_review",
            "services/invoice.py",
            2,
            "Cross-file signature mismatch after tax_rate parameter rename",
            "Repository context shows `calculate_total(amount, rate)` in `billing/pricing.py` renamed `tax_rate` to `rate`. This call site still passes `tax_rate=` and will raise `TypeError: got an unexpected keyword argument 'tax_rate'`.",
            "high",
            0.96,
            "return calculate_total(amount, tax_rate=0.18)",
            "diff --git a/services/invoice.py b/services/invoice.py\n"
            "--- a/services/invoice.py\n"
            "+++ b/services/invoice.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def build_invoice(amount: float) -> float:\n"
            "+    return calculate_total(amount, tax_rate=0.18)\n",
            context="File: billing/pricing.py (callee)\ndef calculate_total(amount: float, rate: float) -> float:\n    return amount * (1.0 + rate)\n",
        ),
        _pos(
            "evidence_backed_review",
            "handlers/profile.py",
            2,
            "Caller dereferences nullable return value from get_user()",
            "In `repositories/users.py`, `get_user(uid)` explicitly returns `dict | None` when no user exists. Accessing `user['email']` without a `None` guard raises `TypeError` for unknown user IDs.",
            "high",
            0.92,
            "return user['email']",
            "diff --git a/handlers/profile.py b/handlers/profile.py\n"
            "--- a/handlers/profile.py\n"
            "+++ b/handlers/profile.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def user_email(uid: str) -> str:\n"
            "     user = get_user(uid)\n"
            "+    return user['email']\n",
            context="File: repositories/users.py (callee)\ndef get_user(uid: str) -> dict | None:\n    return STORE.get(uid)\n",
        ),
        _pos(
            "evidence_backed_review",
            "jobs/reminder.py",
            2,
            "Unit mismatch passes seconds where callee expects milliseconds",
            "`scheduler/timer.py` defines `schedule_delay(delay_ms: int)` in milliseconds. Passing `30` schedules a 30 ms delay instead of 30 seconds; pass `30_000`.",
            "medium",
            0.89,
            "schedule_delay(30)",
            "diff --git a/jobs/reminder.py b/jobs/reminder.py\n"
            "--- a/jobs/reminder.py\n"
            "+++ b/jobs/reminder.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def send_soon() -> None:\n"
            "+    schedule_delay(30)\n",
            context="File: scheduler/timer.py (callee)\ndef schedule_delay(delay_ms: int) -> None:\n    time.sleep(delay_ms / 1000.0)\n",
        ),
        _pos(
            "evidence_backed_review",
            "api/routes.py",
            1,
            "Stale import references renamed helper symbol",
            "Context shows `utils/tokens.py` defines `issue_token()`, not `create_token()`. Importing `create_token` raises `ImportError` at startup.",
            "high",
            0.97,
            "from utils.tokens import create_token",
            "diff --git a/api/routes.py b/api/routes.py\n"
            "--- a/api/routes.py\n"
            "+++ b/api/routes.py\n"
            "@@ -1,3 +1,3 @@\n"
            "+from utils.tokens import create_token\n"
            " def login(user_id: str) -> str:\n"
            "     return create_token(user_id)\n",
            context="File: utils/tokens.py\ndef issue_token(user_id: str) -> str:\n    return f'tok_{user_id}'\n",
        ),
        _pos(
            "evidence_backed_review",
            "services/checkout.py",
            2,
            "Missing required keyword-only argument `currency`",
            "`payments/gateway.py` declares `charge(amount_cents: int, *, currency: str)`. Calling `charge(amount_cents)` without `currency=` raises `TypeError`.",
            "high",
            0.96,
            "return charge(amount_cents)",
            "diff --git a/services/checkout.py b/services/checkout.py\n"
            "--- a/services/checkout.py\n"
            "+++ b/services/checkout.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def submit(amount_cents: int):\n"
            "+    return charge(amount_cents)\n",
            context="File: payments/gateway.py (callee)\ndef charge(amount_cents: int, *, currency: str) -> dict:\n    return {'amount': amount_cents, 'currency': currency}\n",
        ),
        _pos(
            "evidence_backed_review",
            "workers/notifier.py",
            2,
            "Async coroutine invoked without await drops notification silently",
            "`notifications/email.py` defines `async def send_email(...)`. Calling it synchronously returns an unawaited coroutine object instead of sending mail.",
            "high",
            0.95,
            "send_email(address, body)",
            "diff --git a/workers/notifier.py b/workers/notifier.py\n"
            "--- a/workers/notifier.py\n"
            "+++ b/workers/notifier.py\n"
            "@@ -1,2 +1,2 @@\n"
            " async def notify(address: str, body: str) -> None:\n"
            "+    send_email(address, body)\n",
            context="File: notifications/email.py (callee)\nasync def send_email(address: str, body: str) -> None:\n    await smtp.send(address, body)\n",
        ),
        _neg(
            "evidence_backed_review",
            "services/safe_invoice.py",
            "diff --git a/services/safe_invoice.py b/services/safe_invoice.py\n"
            "--- a/services/safe_invoice.py\n"
            "+++ b/services/safe_invoice.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def build_invoice(amount: float) -> float:\n"
            "+    return calculate_total(amount, rate=0.18)\n",
            "Keyword argument matches callee signature calculate_total(amount, rate).",
            context="File: billing/pricing.py (callee)\ndef calculate_total(amount: float, rate: float) -> float:\n    return amount * (1.0 + rate)\n",
        ),
        _neg(
            "evidence_backed_review",
            "handlers/safe_profile.py",
            "diff --git a/handlers/safe_profile.py b/handlers/safe_profile.py\n"
            "--- a/handlers/safe_profile.py\n"
            "+++ b/handlers/safe_profile.py\n"
            "@@ -1,4 +1,5 @@\n"
            " def user_email(uid: str) -> str | None:\n"
            "     user = get_user(uid)\n"
            "+    if user is None:\n"
            "+        return None\n"
            "+    return user['email']\n",
            "Correctly handles None return from get_user(uid) before indexing.",
            context="File: repositories/users.py (callee)\ndef get_user(uid: str) -> dict | None:\n    return STORE.get(uid)\n",
        ),

        # ==================== 10. CORRECTED CODE SUGGESTIONS (6 pos + 2 neg) ====================
        _pos(
            "corrected_code_suggestion",
            "utils/json_store.py",
            2,
            "Unchecked JSON decoding crashes on corrupt state file",
            "If the state file is truncated, `json.loads()` raises `JSONDecodeError`. Suggested fix: catch `json.JSONDecodeError` and return a fresh default dict:\n```python\ntry:\n    return json.loads(path.read_text(encoding='utf-8'))\nexcept (OSError, json.JSONDecodeError):\n    return {}\n```",
            "medium",
            0.9,
            "return json.loads(path.read_text(encoding='utf-8'))",
            "diff --git a/utils/json_store.py b/utils/json_store.py\n"
            "--- a/utils/json_store.py\n"
            "+++ b/utils/json_store.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def read_state(path: Path) -> dict:\n"
            "+    return json.loads(path.read_text(encoding='utf-8'))\n",
        ),
        _pos(
            "corrected_code_suggestion",
            "core/dedupe.py",
            2,
            "Order-destroying deduplication uses set()",
            "`list(set(items))` discards original insertion order. Suggested fix using `dict.fromkeys` preserves first-seen order in O(n):\n```python\ndef unique_items(items: list[str]) -> list[str]:\n    return list(dict.fromkeys(items))\n```",
            "low",
            0.85,
            "return list(set(items))",
            "diff --git a/core/dedupe.py b/core/dedupe.py\n"
            "--- a/core/dedupe.py\n"
            "+++ b/core/dedupe.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def unique_items(items: list[str]) -> list[str]:\n"
            "+    return list(set(items))\n",
        ),
        _pos(
            "corrected_code_suggestion",
            "security/tokens.py",
            2,
            "Non-cryptographic random module used for session token",
            "`random.choices()` uses Mersenne Twister, which is predictable and unsafe for secrets. Suggested fix:\n```python\nimport secrets\ndef new_token() -> str:\n    return secrets.token_urlsafe(32)\n```",
            "high",
            0.97,
            "return ''.join(random.choices(string.ascii_letters, k=32))",
            "diff --git a/security/tokens.py b/security/tokens.py\n"
            "--- a/security/tokens.py\n"
            "+++ b/security/tokens.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import random, string\n"
            " def new_token() -> str:\n"
            "+    return ''.join(random.choices(string.ascii_letters, k=32))\n",
        ),
        _pos(
            "corrected_code_suggestion",
            "io/temp_files.py",
            2,
            "Predictable temporary file path risks collision or symlink attack",
            "Writing to a fixed `/tmp/export.csv` path can collide across concurrent runs. Suggested fix:\n```python\nimport tempfile\nwith tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False, encoding='utf-8') as fh:\n    fh.write(data)\n```",
            "medium",
            0.91,
            "Path('/tmp/export.csv').write_text(data, encoding='utf-8')",
            "diff --git a/io/temp_files.py b/io/temp_files.py\n"
            "--- a/io/temp_files.py\n"
            "+++ b/io/temp_files.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def save_temp(data: str) -> None:\n"
            "+    Path('/tmp/export.csv').write_text(data, encoding='utf-8')\n",
        ),
        _pos(
            "corrected_code_suggestion",
            "utils/paths.py",
            2,
            "Manual string splitting breaks on nested filenames and extensions",
            "`filename.split('.')[1]` fails on files without dots (`IndexError`) or multiple dots (`archive.tar.gz`). Suggested fix:\n```python\nfrom pathlib import Path\ndef file_ext(filename: str) -> str:\n    return Path(filename).suffix.lstrip('.')\n```",
            "medium",
            0.89,
            "return filename.split('.')[1]",
            "diff --git a/utils/paths.py b/utils/paths.py\n"
            "--- a/utils/paths.py\n"
            "+++ b/utils/paths.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def file_ext(filename: str) -> str:\n"
            "+    return filename.split('.')[1]\n",
        ),
        _pos(
            "corrected_code_suggestion",
            "utils/merge.py",
            2,
            "Shallow dict update mutates caller's defaults dictionary",
            "`defaults.update(overrides)` mutates the shared `defaults` dictionary in place. Suggested fix:\n```python\ndef merge_config(defaults: dict, overrides: dict) -> dict:\n    return {**defaults, **overrides}\n```",
            "medium",
            0.92,
            "defaults.update(overrides)",
            "diff --git a/utils/merge.py b/utils/merge.py\n"
            "--- a/utils/merge.py\n"
            "+++ b/utils/merge.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def merge_config(defaults: dict, overrides: dict) -> dict:\n"
            "+    defaults.update(overrides)\n"
            "     return defaults\n",
        ),
        _neg(
            "corrected_code_suggestion",
            "security/safe_tokens.py",
            "diff --git a/security/safe_tokens.py b/security/safe_tokens.py\n"
            "--- a/security/safe_tokens.py\n"
            "+++ b/security/safe_tokens.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import secrets\n"
            " def new_token() -> str:\n"
            "+    return secrets.token_urlsafe(32)\n",
            "Uses CSPRNG secrets.token_urlsafe with sufficient entropy.",
        ),
        _neg(
            "corrected_code_suggestion",
            "utils/safe_merge.py",
            "diff --git a/utils/safe_merge.py b/utils/safe_merge.py\n"
            "--- a/utils/safe_merge.py\n"
            "+++ b/utils/safe_merge.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def merge_config(defaults: dict, overrides: dict) -> dict:\n"
            "+    return {**defaults, **overrides}\n",
            "Returns a new merged dictionary without mutating defaults.",
        ),
        # +1 extra clean false-positive-adjacent refactor to reach clean balanced set
        _neg(
            "false_positive_rejection",
            "utils/safe_dedupe.py",
            "diff --git a/utils/safe_dedupe.py b/utils/safe_dedupe.py\n"
            "--- a/utils/safe_dedupe.py\n"
            "+++ b/utils/safe_dedupe.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def unique_items(items: list[str]) -> list[str]:\n"
            "+    return list(dict.fromkeys(items))\n",
            "Preserves order and deduplicates cleanly in linear time.",
        ),
    ]
    return examples
