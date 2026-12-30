"""Targeted v2 curated synthetic examples addressing first 14-example evaluation errors.

PROVENANCE NOTICE:
  - Every example in this module is an **original, synthetic teaching example**
    (`source = "codesarthi_curated_v2_targeted"`, `is_synthetic = True`, `CC0-1.0`).
  - These examples are **NOT** real-world security disclosures or production PR findings.
  - None of these examples are copied from or derived from `data/prepared/test.jsonl`.
  - File paths are intentionally distinct from the frozen 14-example test set.

Targeted failure modes from evaluation #1:
  1. Missed N+1 database query detection inside loops
  2. False positive for legitimate constant reuse/assignments
  3. False positive for normal return statements
  4. Misclassifying narrow `except ValueError` (and similar) as broad exception handling
  5. Misclassifying plain input normalization as SQL injection
  6. Misclassifying SHA-256 ETag/digest/checksum generation as a security vulnerability
"""

from __future__ import annotations

from typing import Any


def _pos(
    category: str,
    weakness_tag: str,
    file_path: str,
    line: int,
                 "reason": reason,
                "severity": severity,
                "confidence": round(confidence, 2),
                "evidence": evidence,
            }
        ],
    }


def _neg(
    category: str,
    weakness_tag: str,
    file_path: str,
    diff: str,
    note: str,
    context: str = "",
) -> dict[str, Any]:
    return {
        "category": category,
        "weakness_tag": weakness_tag,
        "label": "negative",
        "source": "codesarthi_curated_v2_targeted",
        "license": "CC0-1.0 (project-authored synthetic teaching example)",
        "is_synthetic": True,
        "file_path": file_path,
        "context": context,
        "diff": diff,
        "findings": [],
        "negative_rationale": note,
    }


def get_v2_targeted_examples() -> list[dict[str, Any]]:
    """Return 36 curated synthetic examples (15 positive defects, 21 hard negatives)."""
    return [
        # ==================== 1. N+1 DATABASE QUERIES (5 pos + 2 neg) ====================
        _pos(
            "performance_issue",
            "n_plus_one_query",
            "services/shipment_export.py",
            4,
            "N+1 database SELECT executes inside shipment loop",
            "Running `cursor.execute('SELECT ... WHERE id = %s', (item.address_id,))` once per shipment issues N+1 round trips as the batch grows. Collect `address_ids` and execute a single batched `WHERE id IN (...)` query before the loop, then map results by ID.",
            "medium",
            0.94,
            "cursor.execute('SELECT city, postal_code FROM addresses WHERE id = %s', (item.address_id,))",
            "diff --git a/services/shipment_export.py b/services/shipment_export.py\n"
            "--- a/services/shipment_export.py\n"
            "+++ b/services/shipment_export.py\n"
            "@@ -1,6 +1,8 @@\n"
            " def build_manifest(cursor, shipments: list) -> list[dict]:\n"
            "     rows = []\n"
            "     for item in shipments:\n"
            "+        cursor.execute('SELECT city, postal_code FROM addresses WHERE id = %s', (item.address_id,))\n"
            "+        addr = cursor.fetchone()\n"
            "+        rows.append({'shipment': item.id, 'city': addr[0] if addr else ''})\n"
            "     return rows\n",
        ),
        _pos(
            "performance_issue",
            "n_plus_one_query",
            "api/ticket_listing.py",
            4,
            "N+1 ORM query loads author per ticket inside loop",
            "Calling `session.query(User).filter_by(id=ticket.author_id).first()` inside the loop executes one SQL query per ticket. Eager-load authors with `selectinload`/`joinedload` or prefetch all needed `User` rows in one `IN` query.",
            "medium",
            0.95,
            "author = session.query(User).filter_by(id=ticket.author_id).first()",
            "diff --git a/api/ticket_listing.py b/api/ticket_listing.py\n"
            "--- a/api/ticket_listing.py\n"
            "+++ b/api/ticket_listing.py\n"
            "@@ -1,6 +1,7 @@\n"
            " def serialize_tickets(session, tickets: list) -> list[dict]:\n"
            "     payload = []\n"
            "     for ticket in tickets:\n"
            "+        author = session.query(User).filter_by(id=ticket.author_id).first()\n"
            "+        payload.append({'id': ticket.id, 'author': author.name if author else 'unknown'})\n"
            "     return payload\n",
        ),
        _pos(
            "performance_issue",
            "n_plus_one_query",
            "reports/team_roster.py",
            3,
            "N+1 database lookup executed inside list comprehension",
            "`[session.get(Department, member.dept_id) for member in members]` hides an N+1 query inside a comprehension: each member triggers a separate primary-key lookup if not already in the session identity map. Prefetch distinct `dept_id` values in one batch query first.",
            "medium",
            0.91,
            "depts = [session.get(Department, member.dept_id) for member in members]",
            "diff --git a/reports/team_roster.py b/reports/team_roster.py\n"
            "--- a/reports/team_roster.py\n"
            "+++ b/reports/team_roster.py\n"
            "@@ -1,4 +1,5 @@\n"
            " def list_member_departments(session, members: list) -> list[str]:\n"
            "+    depts = [session.get(Department, member.dept_id) for member in members]\n"
            "+    return [d.name for d in depts if d is not None]\n",
        ),
        _pos(
            "performance_issue",
            "n_plus_one_query",
            "services/comment_feed.py",
            4,
            "Nested loop triggers multiplicative database queries",
            "Calling `comment_repo.list_by_post(post.id)` inside the loop over `posts` produces N+1 database queries (and scales worse if reactions are also queried per comment). Fetch comments in one query keyed by `post_id` via `WHERE post_id IN (...)`.",
            "medium",
            0.93,
            "comments = comment_repo.list_by_post(post.id)",
            "diff --git a/services/comment_feed.py b/services/comment_feed.py\n"
            "--- a/services/comment_feed.py\n"
            "+++ b/services/comment_feed.py\n"
            "@@ -1,6 +1,7 @@\n"
            " def attach_comments(posts: list, comment_repo) -> list[dict]:\n"
            "     feed = []\n"
            "     for post in posts:\n"
            "+        comments = comment_repo.list_by_post(post.id)\n"
            "+        feed.append({'post_id': post.id, 'count': len(comments)})\n"
            "     return feed\n",
            context="File: repositories/comment_repo.py (callee)\ndef list_by_post(self, post_id: int) -> list[dict]:\n    self.cursor.execute('SELECT id, body FROM comments WHERE post_id = %s', (post_id,))\n    return self.cursor.fetchall()\n",
        ),
        _pos(
            "performance_issue",
            "n_plus_one_query",
            "billing/usage_summary.py",
            4,
            "N+1 helper query executes per tenant inside loop",
            "Context shows `load_plan(tenant_id)` performs a SQL SELECT query. Calling it once per tenant in `for tenant in tenants:` creates N+1 queries. Add a bulk `load_plans(tenant_ids)` helper using a single query and look up each tenant in a dict.",
            "medium",
            0.94,
            "plan = load_plan(conn, tenant.id)",
            "diff --git a/billing/usage_summary.py b/billing/usage_summary.py\n"
            "--- a/billing/usage_summary.py\n"
            "+++ b/billing/usage_summary.py\n"
            "@@ -1,6 +1,7 @@\n"
            " def summarize_tenants(conn, tenants: list) -> list[dict]:\n"
            "     results = []\n"
            "     for tenant in tenants:\n"
            "+        plan = load_plan(conn, tenant.id)\n"
            "+        results.append({'tenant': tenant.id, 'tier': plan['tier']})\n"
            "     return results\n",
            context="File: billing/plan_store.py (callee)\ndef load_plan(conn, tenant_id: str) -> dict:\n    row = conn.execute('SELECT tier FROM plans WHERE tenant_id = ?', (tenant_id,)).fetchone()\n    return {'tier': row[0] if row else 'free'}\n",
        ),
        _neg(
            "false_positive_rejection",
            "n_plus_one_query",
            "services/batched_shipments.py",
            "diff --git a/services/batched_shipments.py b/services/batched_shipments.py\n"
            "--- a/services/batched_shipments.py\n"
            "+++ b/services/batched_shipments.py\n"
            "@@ -1,9 +1,10 @@\n"
            " def build_manifest(cursor, shipments: list) -> list[dict]:\n"
            "+    ids = list({s.address_id for s in shipments})\n"
            "+    if not ids:\n"
            "+        return []\n"
            "+    placeholders = ','.join(['%s'] * len(ids))\n"
            "+    cursor.execute(f'SELECT id, city FROM addresses WHERE id IN ({placeholders})', tuple(ids))\n"
            "+    addr_map = {row[0]: row[1] for row in cursor.fetchall()}\n"
            "+    return [{'shipment': s.id, 'city': addr_map.get(s.address_id, '')} for s in shipments]\n",
            "Single batched IN query with bound placeholders and in-memory dict lookup; NOT N+1 and NOT SQL injection.",
        ),
        _neg(
            "false_positive_rejection",
            "n_plus_one_query",
            "api/prefetched_tickets.py",
            "diff --git a/api/prefetched_tickets.py b/api/prefetched_tickets.py\n"
            "--- a/api/prefetched_tickets.py\n"
            "+++ b/api/prefetched_tickets.py\n"
            "@@ -1,6 +1,7 @@\n"
            " def serialize_tickets(tickets: list, authors_by_id: dict[int, str]) -> list[dict]:\n"
            "     payload = []\n"
            "     for ticket in tickets:\n"
            "+        name = authors_by_id.get(ticket.author_id, 'unknown')\n"
            "+        payload.append({'id': ticket.id, 'author': name})\n"
            "     return payload\n",
            "Performs O(1) in-memory dict lookup inside loop with zero database calls; clean code.",
        ),

        # ==================== 2. LEGITIMATE CONSTANT REUSE (1 pos + 4 neg) ====================
        _pos(
            "code_quality",
            "constant_reuse",
            "clients/backoff_cfg.py",
            3,
            "Hardcoded magic retry limit duplicated inline",
            "Literal `3` and `120` appear inline without named constants, making timeout/retry tuning harder to audit consistently across callers. Define `MAX_RETRIES = 3` and `RETRY_TIMEOUT_SECONDS = 120`.",
            "low",
            0.79,
            "if attempt >= 3 or elapsed >= 120:",
            "diff --git a/clients/backoff_cfg.py b/clients/backoff_cfg.py\n"
            "--- a/clients/backoff_cfg.py\n"
            "+++ b/clients/backoff_cfg.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def should_stop(attempt: int, elapsed: float) -> bool:\n"
            "+    if attempt >= 3 or elapsed >= 120:\n"
            "         return True\n"
            "     return False\n",
        ),
        _neg(
            "false_positive_rejection",
            "constant_reuse",
            "config/rate_limits.py",
            "diff --git a/config/rate_limits.py b/config/rate_limits.py\n"
            "--- a/config/rate_limits.py\n"
            "+++ b/config/rate_limits.py\n"
            "@@ -1,4 +1,4 @@\n"
            "+REQUESTS_PER_MINUTE = 60\n"
            "+BURST_LIMIT = REQUESTS_PER_MINUTE * 2\n"
            "+DEFAULT_WINDOW_SECONDS = 60\n",
            "Reusing a named constant to derive another constant is clean and maintainable; do NOT flag.",
        ),
        _neg(
            "false_positive_rejection",
            "constant_reuse",
            "config/http_defaults.py",
            "diff --git a/config/http_defaults.py b/config/http_defaults.py\n"
            "--- a/config/http_defaults.py\n"
            "+++ b/config/http_defaults.py\n"
            "@@ -1,4 +1,4 @@\n"
            "+DEFAULT_CONNECT_TIMEOUT_S = 5.0\n"
            "+DEFAULT_READ_TIMEOUT_S = 15.0\n"
            "+WEBHOOK_TIMEOUT_S = DEFAULT_READ_TIMEOUT_S\n",
            "Explicit constant alias gives semantic clarity with zero defect; do NOT flag.",
        ),
        _neg(
            "false_positive_rejection",
            "constant_reuse",
            "config/storage_limits.py",
            "diff --git a/config/storage_limits.py b/config/storage_limits.py\n"
            "--- a/config/storage_limits.py\n"
            "+++ b/config/storage_limits.py\n"
            "@@ -1,3 +1,3 @@\n"
            "+BYTES_PER_MB = 1024 * 1024\n"
            "+MAX_UPLOAD_BYTES = 10 * BYTES_PER_MB\n",
            "Named unit constant prevents magic numbers and documents upload limits clearly.",
        ),
        _neg(
            "false_positive_rejection",
            "constant_reuse",
            "config/feature_defaults.py",
            "diff --git a/config/feature_defaults.py b/config/feature_defaults.py\n"
            "--- a/config/feature_defaults.py\n"
            "+++ b/config/feature_defaults.py\n"
            "@@ -1,5 +1,5 @@\n"
            "+DEFAULT_PAGE_SIZE = 25\n"
            "+MAX_PAGE_SIZE = 100\n"
            "+\n"
            "+def clamp_page_size(size: int) -> int:\n"
            "+    return max(1, min(size, MAX_PAGE_SIZE))\n",
            "Legitimate constant definition and reuse inside clamp helper; no issue exists.",
        ),

        # ==================== 3. NORMAL RETURN STATEMENTS (1 pos + 4 neg) ====================
        _pos(
            "code_quality",
            "normal_return",
            "services/status_mapper.py",
            4,
            "Unreachable return statement follows unconditional return",
            "The second `return 'unknown'` is dead code because the line immediately above unconditionally returns `'active'`. Remove the unreachable return.",
            "low",
            0.94,
            "return 'unknown'",
            "diff --git a/services/status_mapper.py b/services/status_mapper.py\n"
            "--- a/services/status_mapper.py\n"
            "+++ b/services/status_mapper.py\n"
            "@@ -1,5 +1,5 @@\n"
            " def map_state(code: int) -> str:\n"
            "     if code == 1:\n"
            "         return 'active'\n"
            "+        return 'unknown'\n"
            "     return 'inactive'\n",
        ),
        _neg(
            "false_positive_rejection",
            "normal_return",
            "services/display_name.py",
            "diff --git a/services/display_name.py b/services/display_name.py\n"
            "--- a/services/display_name.py\n"
            "+++ b/services/display_name.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def format_label(name: str) -> str:\n"
            "     cleaned = name.strip()\n"
            "     if not cleaned:\n"
            "+        return 'Anonymous'\n"
            "     return cleaned.title()\n",
            "Clean early guard return handles empty strings properly; do NOT flag return statement.",
        ),
        _neg(
            "false_positive_rejection",
            "normal_return",
            "services/totals.py",
            "diff --git a/services/totals.py b/services/totals.py\n"
            "--- a/services/totals.py\n"
            "+++ b/services/totals.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def calculate_subtotal(prices: list[float], tax: float) -> float:\n"
            "     subtotal = sum(prices)\n"
            "+    return round(subtotal + tax, 2)\n",
            "Standard return of a computed float value; no bug or code quality issue.",
        ),
        _neg(
            "false_positive_rejection",
            "normal_return",
            "cache/mem_lookup.py",
            "diff --git a/cache/mem_lookup.py b/cache/mem_lookup.py\n"
            "--- a/cache/mem_lookup.py\n"
            "+++ b/cache/mem_lookup.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def get_cached_value(store: dict[str, str], key: str) -> str | None:\n"
            "     if key not in store:\n"
            "+        return None\n"
            "     return store[key]\n",
            "Explicit `return None` matches the annotated `str | None` return contract; completely valid.",
        ),
        _neg(
            "false_positive_rejection",
            "normal_return",
            "utils/pair_builder.py",
            "diff --git a/utils/pair_builder.py b/utils/pair_builder.py\n"
            "--- a/utils/pair_builder.py\n"
            "+++ b/utils/pair_builder.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def split_host_port(host: str, port: int) -> dict[str, object]:\n"
            "+    return {'host': host, 'port': port}\n",
            "Normal dictionary return statement; do NOT flag.",
        ),

        # ==================== 4. NARROW VS BROAD EXCEPTION HANDLING (3 pos + 4 neg) ====================
        _pos(
            "error_handling",
            "exception_narrow_vs_broad",
            "workers/event_consumer.py",
            5,
            "Bare except clause catches SystemExit and KeyboardInterrupt",
            "A bare `except:` intercepts `BaseException` subclasses including `KeyboardInterrupt` and `SystemExit`, preventing clean shutdown and hiding unexpected bugs. Catch specific exceptions (e.g. `except (ValueError, KeyError) as exc:`).",
            "high",
            0.96,
            "except:",
            "diff --git a/workers/event_consumer.py b/workers/event_consumer.py\n"
            "--- a/workers/event_consumer.py\n"
            "+++ b/workers/event_consumer.py\n"
            "@@ -1,6 +1,7 @@\n"
            " def handle_event(handler, event: dict) -> bool:\n"
            "     try:\n"
            "         handler.process(event)\n"
            "         return True\n"
            "+    except:\n"
            "+        return False\n",
        ),
        _pos(
            "error_handling",
            "exception_narrow_vs_broad",
            "repositories/profile_store.py",
            4,
            "Broad except Exception silently swallows database failures",
            "Catching `Exception` and doing `pass` hides connection drops, SQL syntax errors, and constraint violations without logging or re-raising. Catch only expected exceptions and log or propagate unexpected failures.",
            "medium",
            0.93,
            "except Exception:\n+        pass",
            "diff --git a/repositories/profile_store.py b/repositories/profile_store.py\n"
            "--- a/repositories/profile_store.py\n"
            "+++ b/repositories/profile_store.py\n"
            "@@ -1,6 +1,6 @@\n"
            " def update_bio(conn, user_id: int, bio: str) -> None:\n"
            "     try:\n"
            "         conn.execute('UPDATE profiles SET bio = ? WHERE user_id = ?', (bio, user_id))\n"
            "+    except Exception:\n"
            "+        pass\n",
        ),
        _pos(
            "error_handling",
            "exception_narrow_vs_broad",
            "workers/batch_runner.py",
            4,
            "Catching BaseException traps interpreter shutdown signals",
            "`except BaseException:` catches `KeyboardInterrupt`, `SystemExit`, and `GeneratorExit`. Use a narrower domain exception class instead.",
            "high",
            0.96,
            "except BaseException:",
            "diff --git a/workers/batch_runner.py b/workers/batch_runner.py\n"
            "--- a/workers/batch_runner.py\n"
            "+++ b/workers/batch_runner.py\n"
            "@@ -1,5 +1,6 @@\n"
            " def run_item(task) -> str:\n"
            "     try:\n"
            "         return task.execute()\n"
            "+    except BaseException:\n"
            "+        return 'skipped'\n",
        ),
        _neg(
            "false_positive_rejection",
            "exception_narrow_vs_broad",
            "utils/int_parser.py",
            "diff --git a/utils/int_parser.py b/utils/int_parser.py\n"
            "--- a/utils/int_parser.py\n"
            "+++ b/utils/int_parser.py\n"
            "@@ -1,6 +1,6 @@\n"
            " def parse_port(raw: str, default: int = 8080) -> int:\n"
            "     try:\n"
            "         return int(raw.strip())\n"
            "+    except ValueError:\n"
            "+        return default\n",
            "Narrow `except ValueError:` is the exact expected exception from `int()`; NOT broad exception handling.",
        ),
        _neg(
            "false_positive_rejection",
            "exception_narrow_vs_broad",
            "utils/env_reader.py",
            "diff --git a/utils/env_reader.py b/utils/env_reader.py\n"
            "--- a/utils/env_reader.py\n"
            "+++ b/utils/env_reader.py\n"
            "@@ -1,5 +1,5 @@\n"
            " def read_required_flag(cfg: dict[str, str], name: str) -> str:\n"
            "     try:\n"
            "         return cfg[name]\n"
            "+    except KeyError as exc:\n"
            "+        raise ValueError(f'Missing configuration key: {name}') from exc\n",
            "Catches specific `KeyError` and chains a clearer `ValueError` with `from exc`; clean error handling.",
        ),
        _neg(
            "false_positive_rejection",
            "exception_narrow_vs_broad",
            "io/settings_reader.py",
            "diff --git a/io/settings_reader.py b/io/settings_reader.py\n"
            "--- a/io/settings_reader.py\n"
            "+++ b/io/settings_reader.py\n"
            "@@ -1,7 +1,7 @@\n"
            " def load_settings(path: Path) -> dict:\n"
            "     try:\n"
            "         return json.loads(path.read_text(encoding='utf-8'))\n"
            "+    except (OSError, json.JSONDecodeError) as exc:\n"
            "+        logger.warning('Could not read %s: %s', path, exc)\n"
            "+        return {}\n",
            "Catches only narrow expected I/O and JSON exceptions and logs the error before returning fallback.",
        ),
        _neg(
            "false_positive_rejection",
            "exception_narrow_vs_broad",
            "clients/rpc_call.py",
            "diff --git a/clients/rpc_call.py b/clients/rpc_call.py\n"
            "--- a/clients/rpc_call.py\n"
            "+++ b/clients/rpc_call.py\n"
            "@@ -1,6 +1,6 @@\n"
            " def ping_service(client) -> bool:\n"
            "     try:\n"
            "         return bool(client.ping(timeout=2.0))\n"
            "+    except TimeoutError as exc:\n"
            "+        raise RuntimeError('Service timed out') from exc\n",
            "Specific `TimeoutError` catch preserves traceback via `from exc`; NOT broad exception handling.",
        ),

        # ==================== 5. SQL INJECTION VS NORMALIZATION / PARAM SQL (3 pos + 4 neg) ====================
        _pos(
            "security_vulnerability",
            "sql_vs_normalization",
            "repositories/customer_search.py",
            2,
            "SQL injection via f-string interpolation in WHERE clause",
            "Interpolating `name` directly into the SQL query allows an attacker to inject arbitrary SQL syntax. Pass bound parameters: `cursor.execute('SELECT id, name FROM customers WHERE name = %s', (name,))`.",
            "high",
            0.98,
            "cursor.execute(f\"SELECT id, name FROM customers WHERE name = '{name}'\")",
            "diff --git a/repositories/customer_search.py b/repositories/customer_search.py\n"
            "--- a/repositories/customer_search.py\n"
            "+++ b/repositories/customer_search.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def find_customer(cursor, name: str):\n"
            "+    cursor.execute(f\"SELECT id, name FROM customers WHERE name = '{name}'\")\n"
            "     return cursor.fetchall()\n",
        ),
        _pos(
            "security_vulnerability",
            "sql_vs_normalization",
            "repositories/session_purge.py",
            2,
            "SQL injection via percent formatting in DELETE statement",
            "Using Python `%` string formatting (`... % token`) substitutes untrusted text straight into SQL rather than binding a parameter. Use `cursor.execute('DELETE FROM sessions WHERE token = %s', (token,))`.",
            "high",
            0.97,
            "cursor.execute(\"DELETE FROM sessions WHERE token = '%s'\" % token)",
            "diff --git a/repositories/session_purge.py b/repositories/session_purge.py\n"
            "--- a/repositories/session_purge.py\n"
            "+++ b/repositories/session_purge.py\n"
            "@@ -1,2 +1,2 @@\n"
            " def revoke_session(cursor, token: str) -> None:\n"
            "+    cursor.execute(\"DELETE FROM sessions WHERE token = '%s'\" % token)\n",
        ),
        _pos(
            "security_vulnerability",
            "sql_vs_normalization",
            "repositories/article_lookup.py",
            2,
            "SQL injection via string concatenation in LIKE query",
            "Concatenating `keyword` into a SQL `LIKE` query allows injection of quotes or UNION clauses. Use parameterized binding: `cursor.execute('SELECT id FROM articles WHERE title LIKE %s', (f'%{keyword}%',))`.",
            "high",
            0.97,
            "sql = \"SELECT id FROM articles WHERE title LIKE '%\" + keyword + \"%'\"",
            "diff --git a/repositories/article_lookup.py b/repositories/article_lookup.py\n"
            "--- a/repositories/article_lookup.py\n"
            "+++ b/repositories/article_lookup.py\n"
            "@@ -1,3 +1,4 @@\n"
            " def search_articles(cursor, keyword: str):\n"
            "+    sql = \"SELECT id FROM articles WHERE title LIKE '%\" + keyword + \"%'\"\n"
            "+    cursor.execute(sql)\n"
            "     return cursor.fetchall()\n",
        ),
        _neg(
            "false_positive_rejection",
            "sql_vs_normalization",
            "utils/input_normalizer.py",
            "diff --git a/utils/input_normalizer.py b/utils/input_normalizer.py\n"
            "--- a/utils/input_normalizer.py\n"
            "+++ b/utils/input_normalizer.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def normalize_email(raw: object) -> str:\n"
            "+    if not isinstance(raw, str):\n"
            "+        return ''\n"
            "+    return raw.strip().lower()\n",
            "Plain string type-check and whitespace/case normalization with zero SQL or DB call; NOT SQL injection.",
        ),
        _neg(
            "false_positive_rejection",
            "sql_vs_normalization",
            "utils/slug_normalizer.py",
            "diff --git a/utils/slug_normalizer.py b/utils/slug_normalizer.py\n"
            "--- a/utils/slug_normalizer.py\n"
            "+++ b/utils/slug_normalizer.py\n"
            "@@ -1,4 +1,4 @@\n"
            " def normalize_filter_term(params: dict) -> str:\n"
            "+    value = params.get('q')\n"
            "+    return value.strip().casefold() if isinstance(value, str) else ''\n",
            "Safe input normalization returning a string; no database query or injection attack path exists.",
        ),
        _neg(
            "false_positive_rejection",
            "sql_vs_normalization",
            "repositories/safe_customer_search.py",
            "diff --git a/repositories/safe_customer_search.py b/repositories/safe_customer_search.py\n"
            "--- a/repositories/safe_customer_search.py\n"
            "+++ b/repositories/safe_customer_search.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def find_customer(cursor, name: str):\n"
            "+    cursor.execute('SELECT id, name FROM customers WHERE name = :name', {'name': name})\n"
            "     return cursor.fetchall()\n",
            "Uses named parameterized SQL binding safely; do NOT flag SQL injection.",
        ),
        _neg(
            "false_positive_rejection",
            "sql_vs_normalization",
            "repositories/safe_article_filter.py",
            "diff --git a/repositories/safe_article_filter.py b/repositories/safe_article_filter.py\n"
            "--- a/repositories/safe_article_filter.py\n"
            "+++ b/repositories/safe_article_filter.py\n"
            "@@ -1,3 +1,3 @@\n"
            " def search_articles(cursor, keyword: str):\n"
            "+    cursor.execute('SELECT id FROM articles WHERE title LIKE %s', (f'%{keyword}%',))\n"
            "     return cursor.fetchall()\n",
            "The f-string builds only the bound parameter tuple value, NOT the SQL statement itself; safe parameterized query.",
        ),

        # ==================== 6. SHA-256 ETAG/DIGEST VS WEAK PASSWORD HASH (2 pos + 3 neg) ====================
        _pos(
            "security_vulnerability",
            "sha256_etag_vs_password",
            "auth/account_passwords.py",
            3,
            "Unsalted SHA-256 used for password hashing",
            "Fast general-purpose hashes like unsalted SHA-256 allow rapid offline brute-force and rainbow-table attacks on passwords. Use a slow salted password KDF such as `hashlib.scrypt()` or `argon2`.",
            "high",
            0.95,
            "return hashlib.sha256(password.encode('utf-8')).hexdigest()",
            "diff --git a/auth/account_passwords.py b/auth/account_passwords.py\n"
            "--- a/auth/account_passwords.py\n"
            "+++ b/auth/account_passwords.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import hashlib\n"
            " def store_password_hash(password: str) -> str:\n"
            "+    return hashlib.sha256(password.encode('utf-8')).hexdigest()\n",
        ),
        _pos(
            "security_vulnerability",
            "sha256_etag_vs_password",
            "auth/legacy_cred.py",
            3,
            "MD5 digest used to verify user passwords",
            "MD5 is cryptographically broken and extremely fast to crack for password storage. Migrate to `hashlib.scrypt()` or `argon2` with per-user random salts.",
            "high",
            0.96,
            "return hashlib.md5(raw_password.encode('utf-8')).hexdigest()",
            "diff --git a/auth/legacy_cred.py b/auth/legacy_cred.py\n"
            "--- a/auth/legacy_cred.py\n"
            "+++ b/auth/legacy_cred.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import hashlib\n"
            " def legacy_hash(raw_password: str) -> str:\n"
            "+    return hashlib.md5(raw_password.encode('utf-8')).hexdigest()\n",
        ),
        _neg(
            "false_positive_rejection",
            "sha256_etag_vs_password",
            "http/etag_builder.py",
            "diff --git a/http/etag_builder.py b/http/etag_builder.py\n"
            "--- a/http/etag_builder.py\n"
            "+++ b/http/etag_builder.py\n"
            "@@ -1,4 +1,4 @@\n"
            " import hashlib\n"
            " def compute_etag(body: bytes) -> str:\n"
            "+    digest = hashlib.sha256(body).hexdigest()\n"
            "+    return f'\"{digest}\"'\n",
            "SHA-256 is appropriate and safe for HTTP ETag content fingerprinting (not password hashing); do NOT flag.",
        ),
        _neg(
            "false_positive_rejection",
            "sha256_etag_vs_password",
            "utils/file_integrity.py",
            "diff --git a/utils/file_integrity.py b/utils/file_integrity.py\n"
            "--- a/utils/file_integrity.py\n"
            "+++ b/utils/file_integrity.py\n"
            "@@ -1,7 +1,7 @@\n"
            " import hashlib\n"
            " def sha256_file(path: Path) -> str:\n"
            "+    h = hashlib.sha256()\n"
            "+    with path.open('rb') as fh:\n"
            "+        for chunk in iter(lambda: fh.read(65536), b''):\n"
            "+            h.update(chunk)\n"
            "+    return h.hexdigest()\n",
            "Streaming SHA-256 checksum for file integrity verification is standard and safe; do NOT flag.",
        ),
        _neg(
            "false_positive_rejection",
            "sha256_etag_vs_password",
            "cache/request_key.py",
            "diff --git a/cache/request_key.py b/cache/request_key.py\n"
            "--- a/cache/request_key.py\n"
            "+++ b/cache/request_key.py\n"
            "@@ -1,3 +1,3 @@\n"
            " import hashlib\n"
            " def cache_key(url: str, query: str) -> str:\n"
            "+    return hashlib.sha256(f'{url}?{query}'.encode('utf-8')).hexdigest()\n",
            "SHA-256 for deterministic cache key generation has no password or attack path; do NOT flag.",
        ),
    ]
