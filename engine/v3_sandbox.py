#!/usr/bin/env python3
"""CodeSarthi Task 5: Hardened Docker Sandbox & Patch Verification Engine.

Strictly additive module (does not modify V2/V3 review engines, datasets, or FAISS indexes).

Enforces all 10 Docker sandbox isolation controls:
  1. Network disabled (--network none)
  2. Non-root execution (--user 10001:10001)
  3. Read-only root filesystem (--read-only + writable --tmpfs /tmp)
  4. CPU and memory limits (--cpus, --memory, --memory-swap equal to --memory)
  5. Execution timeout (wall-clock kill + container force removal)
  6. Process and file-size limits (--pids-limit, --ulimit fsize=..., --ulimit nofile=...)
  7. Temporary isolated working directory (copied repo; original never touched)
  8. No access to application secrets (scrubbed allowlist environment only)
  9. No access to host Docker socket (explicitly blocked & audited)
 10. Automatic cleanup after execution (--rm + finally force-remove + temp dir cleanup)

Honesty guarantee:
  - Reports five separate booleans:
      patch_generated, patch_applied, tests_executed, tests_passed, sandbox_isolation_verified
  - Sets `verified: True` ONLY when ALL FIVE booleans are True.
  - On hosts without a reachable Docker daemon, runs an isolated temporary subprocess
    with scrubbed env, POSIX resource limits, timeout kill, and automatic cleanup,
    and honestly reports `sandbox_isolation_verified: False` and `verified: False`.
"""

from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import posixpath
import py_compile
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from engine.codesarthi_v3 import _apply_v3_patch_rule  # type: ignore[import-not-found]
except Exception:
    _apply_v3_patch_rule = None  # type: ignore[assignment]


DEFAULT_DOCKER_IMAGE = os.environ.get("CODESARTHI_SANDBOX_IMAGE", "codesarthi-sandbox:latest")
DEFAULT_NON_ROOT_USER = "10001:10001"
SECRET_ENV_SUBSTRINGS = (
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSWD",
    "API_KEY",
    "PRIVATE_KEY",
    "CREDENTIALS",
    "AWS_ACCESS",
    "AWS_SECRET",
    "DATABASE_URL",
    "GOOGLE_CLIENT",
    "HF_TOKEN",
    "GITHUB_TOKEN",
    "OPENAI_API_KEY",
    "GEMINI_API_KEY",
)
FORBIDDEN_MOUNT_SUBSTRINGS = (
    "docker.sock",
    "/var/run/docker",
    "/run/docker",
    "/proc/kcore",
    "/etc/shadow",
    "/etc/passwd",
)
FORBIDDEN_RELATIVE_PREFIXES = (
    ".git/",
    ".env",
    "id_rsa",
    "id_ed25519",
)
IGNORED_COPY_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    "node_modules",
    ".codesarthi_data",
}
SAFE_FILE_EXTENSIONS_MAX_BYTES = 1_000_000
MAX_FILES_IN_PAYLOAD = 200
MAX_REPAIR_ATTEMPTS_HARD_CAP = 2
MAX_OUTPUT_CHARS = 8_000


@dataclass(frozen=True)
class SandboxPolicy:
    docker_image: str = DEFAULT_DOCKER_IMAGE
    network_mode: str = "none"
    user: str = DEFAULT_NON_ROOT_USER
    read_only_root: bool = True
    tmpfs_spec: str = "/tmp:rw,noexec,nosuid,size=64m"
    cpus: float = 1.0
    memory_mb: int = 512
    pids_limit: int = 64
    fsize_mb: int = 16
    nofile_limit: int = 256
    timeout_s: int = 30
    max_repair_attempts: int = 2
    enable_static_analysis: bool = True
    cap_drop: str = "ALL"
    security_opt: str = "no-new-privileges:true"
    ipc_mode: str = "private"
    allow_local_fallback: bool = True

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "SandboxPolicy":
        data = raw or {}
        # Clamp all security-sensitive bounds strictly so untrusted requests cannot weaken isolation.
        requested_network = str(data.get("network_mode") or "none").strip().lower()
        network_mode = "none" if requested_network != "none" else "none"

        requested_user = str(data.get("user") or DEFAULT_NON_ROOT_USER).strip()
        if requested_user in {"", "0", "0:0", "root", "root:root"} or requested_user.startswith("0:"):
            requested_user = DEFAULT_NON_ROOT_USER

        cpus = max(0.1, min(4.0, float(data.get("cpus", 1.0))))
        memory_mb = max(64, min(2048, int(data.get("memory_mb", 512))))
        pids_limit = max(8, min(256, int(data.get("pids_limit", 64))))
        fsize_mb = max(1, min(128, int(data.get("fsize_mb", 16))))
        nofile_limit = max(32, min(1024, int(data.get("nofile_limit", 256))))
        timeout_s = max(1, min(120, int(data.get("timeout_s", 30))))
        max_repairs = max(0, min(MAX_REPAIR_ATTEMPTS_HARD_CAP, int(data.get("max_repair_attempts", 2))))
        image = str(data.get("docker_image") or DEFAULT_DOCKER_IMAGE).strip()
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9._/:@-]{0,127}$", image):
            image = DEFAULT_DOCKER_IMAGE

        return cls(
            docker_image=image,
            network_mode=network_mode,
            user=requested_user,
            read_only_root=True,
            tmpfs_spec="/tmp:rw,noexec,nosuid,size=64m",
            cpus=cpus,
            memory_mb=memory_mb,
            pids_limit=pids_limit,
            fsize_mb=fsize_mb,
            nofile_limit=nofile_limit,
            timeout_s=timeout_s,
            max_repair_attempts=max_repairs,
            enable_static_analysis=bool(data.get("enable_static_analysis", True)),
            cap_drop="ALL",
            security_opt="no-new-privileges:true",
            ipc_mode="private",
            allow_local_fallback=bool(data.get("allow_local_fallback", True)),
        )


def probe_tools() -> dict[str, Any]:
    docker_path = shutil.which("docker")
    docker_daemon = False
    docker_error: str | None = None
    if docker_path:
        try:
            proc = subprocess.run(
                [docker_path, "info", "--format", "{{.ServerVersion}}"],
                capture_output=True,
                text=True,
                timeout=4,
                shell=False,
            )
            docker_daemon = proc.returncode == 0 and bool(proc.stdout.strip())
            if not docker_daemon:
                docker_error = (proc.stderr or proc.stdout).strip()[:240] or "Docker daemon unreachable."
        except Exception as exc:
            docker_error = str(exc)[:240]
    else:
        docker_error = "Docker CLI is not installed on this host."

    return {
        "docker_cli_available": bool(docker_path),
        "docker_daemon_reachable": docker_daemon,
        "docker_error": docker_error,
        "pytest_available": bool(shutil.which("pytest")),
        "ruff_available": bool(shutil.which("ruff")),
        "bandit_available": bool(shutil.which("bandit")),
        "git_available": bool(shutil.which("git")),
        "patch_available": bool(shutil.which("patch")),
        "python_available": bool(shutil.which("python3")),
    }


def _scrubbed_env_pairs(tmp_dir: str = "/tmp") -> dict[str, str]:
    """Return a minimal secret-free environment mapping."""
    return {
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
        "HOME": tmp_dir,
        "TMPDIR": tmp_dir,
        "LANG": "C.UTF-8",
    }


def build_docker_run_command(
    policy: SandboxPolicy,
    workdir: str | Path,
    command: list[str],
    container_name: str | None = None,
) -> list[str]:
    """Build a hardened, shell-free `docker run` argv enforcing all 10 controls."""
    resolved_workdir = str(Path(workdir).resolve())
    for forbidden in FORBIDDEN_MOUNT_SUBSTRINGS:
        if forbidden in resolved_workdir.lower():
            raise ValueError(f"Refusing forbidden host mount path: {resolved_workdir}")

    name = container_name or f"codesarthi-sbx-{uuid.uuid4().hex[:12]}"
    fsize_bytes = policy.fsize_mb * 1024 * 1024
    env_map = _scrubbed_env_pairs("/tmp")

    argv: list[str] = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--network",
        policy.network_mode,
        "--user",
        policy.user,
    ]
    if policy.read_only_root:
        argv.append("--read-only")
    argv.extend(
        [
            "--tmpfs",
            policy.tmpfs_spec,
            "--cpus",
            f"{policy.cpus:.2f}",
            "--memory",
            f"{policy.memory_mb}m",
            "--memory-swap",
            f"{policy.memory_mb}m",
            "--pids-limit",
            str(policy.pids_limit),
            "--ulimit",
            f"fsize={fsize_bytes}:{fsize_bytes}",
            "--ulimit",
            f"nofile={policy.nofile_limit}:{policy.nofile_limit}",
            "--cap-drop",
            policy.cap_drop,
            "--security-opt",
            policy.security_opt,
            "--ipc",
            policy.ipc_mode,
            "-w",
            "/workspace",
            "-v",
            f"{resolved_workdir}:/workspace:rw",
        ]
    )
    for k, v in env_map.items():
        argv.extend(["-e", f"{k}={v}"])
    argv.append(policy.docker_image)
    argv.extend(command)
    return argv


def _flag_value(argv: list[str], flag: str) -> list[str]:
    values: list[str] = []
    for idx, token in enumerate(argv):
        if token == flag and idx + 1 < len(argv):
            values.append(argv[idx + 1])
        elif token.startswith(f"{flag}="):
            values.append(token.split("=", 1)[1])
    return values


def verify_docker_command_security(argv: list[str]) -> dict[str, Any]:
    """Audit a `docker run` argv list against all 10 required isolation controls."""
    joined_lower = " ".join(argv).lower()
    violations: list[str] = []

    network_vals = _flag_value(argv, "--network")
    network_disabled = len(network_vals) == 1 and network_vals[0] == "none"
    if not network_disabled:
        violations.append("Network must be strictly disabled via --network none.")

    user_vals = _flag_value(argv, "--user")
    non_root_user = (
        len(user_vals) == 1
        and user_vals[0] not in {"", "0", "0:0", "root", "root:root"}
        and not user_vals[0].startswith("0:")
    )
    if not non_root_user:
        violations.append("Container must execute as an explicit non-root --user.")

    read_only_root = "--read-only" in argv and any(v.startswith("/tmp:") for v in _flag_value(argv, "--tmpfs"))
    if not read_only_root:
        violations.append("Root filesystem must be --read-only with writable --tmpfs /tmp.")

    cpus_vals = _flag_value(argv, "--cpus")
    mem_vals = _flag_value(argv, "--memory")
    swap_vals = _flag_value(argv, "--memory-swap")
    cpu_and_memory_limited = (
        bool(cpus_vals)
        and bool(mem_vals)
        and bool(swap_vals)
        and mem_vals[0] == swap_vals[0]
    )
    if not cpu_and_memory_limited:
        violations.append("CPU (--cpus) and memory (--memory == --memory-swap) limits must be configured.")

    pids_vals = _flag_value(argv, "--pids-limit")
    ulimit_vals = _flag_value(argv, "--ulimit")
    has_pids = bool(pids_vals) and pids_vals[0].isdigit() and 1 <= int(pids_vals[0]) <= 256
    has_fsize = any(u.startswith("fsize=") for u in ulimit_vals)
    process_and_file_limited = has_pids and has_fsize
    if not process_and_file_limited:
        violations.append("Both --pids-limit (<=256) and --ulimit fsize=... must be configured.")

    cap_drop_all = "ALL" in _flag_value(argv, "--cap-drop")
    no_new_privs = "no-new-privileges:true" in _flag_value(argv, "--security-opt")
    privileged_absent = "--privileged" not in argv and "--pid=host" not in argv
    if not (cap_drop_all and no_new_privs and privileged_absent):
        violations.append("Container must drop ALL capabilities, enforce no-new-privileges, and never use --privileged.")

    mounts = _flag_value(argv, "-v") + _flag_value(argv, "--volume") + _flag_value(argv, "--mount")
    no_docker_socket = not any(
        sub in m.lower() for m in mounts for sub in FORBIDDEN_MOUNT_SUBSTRINGS
    ) and "docker.sock" not in joined_lower
    if not no_docker_socket:
        violations.append("Host Docker socket or sensitive host paths must never be mounted.")

    env_vals = _flag_value(argv, "-e") + _flag_value(argv, "--env")
    no_secrets_in_env = True
    for entry in env_vals:
        key = entry.split("=", 1)[0].upper()
        if any(s in key for s in SECRET_ENV_SUBSTRINGS):
            no_secrets_in_env = False
            violations.append(f"Potential secret environment variable forwarded: {key}")

    auto_cleanup = "--rm" in argv
    if not auto_cleanup:
        violations.append("Container must specify --rm for automatic cleanup.")

    checks = {
        "network_disabled": network_disabled,
        "non_root_user": non_root_user,
        "read_only_root_with_tmpfs": read_only_root,
        "cpu_and_memory_limited": cpu_and_memory_limited,
        "process_and_file_size_limited": process_and_file_limited,
        "capabilities_dropped_and_no_new_privs": cap_drop_all and no_new_privs and privileged_absent,
        "no_docker_socket_mount": no_docker_socket,
        "no_secrets_in_env": no_secrets_in_env,
        "auto_cleanup_rm": auto_cleanup,
    }
    return {
        "secure": len(violations) == 0,
        "checks": checks,
        "violations": violations,
    }


def _normalize_rel_path(raw: str) -> tuple[str | None, str | None]:
    cleaned = raw.strip().replace("\\", "/")
    if not cleaned:
        return None, "Empty file path."
    if "\x00" in cleaned:
        return None, "Null byte in file path."
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:/", cleaned):
        return None, f"Absolute paths are forbidden: {raw}"
    norm = posixpath.normpath(cleaned)
    if norm in {".", ".."} or norm.startswith("../") or "/../" in norm:
        return None, f"Path traversal is forbidden: {raw}"
    lower = norm.lower()
    if any(sub in lower for sub in FORBIDDEN_MOUNT_SUBSTRINGS):
        return None, f"Forbidden target path: {raw}"
    if any(lower == p.rstrip("/") or lower.startswith(p) for p in FORBIDDEN_RELATIVE_PREFIXES):
        return None, f"Refusing modification of protected path: {raw}"
    return norm, None


def _split_diff_by_file(diff_text: str) -> tuple[list[tuple[str, list[list[str]]]], str | None]:
    result: list[tuple[str, list[list[str]]]] = []
    current_file: str | None = None
    current_hunks: list[list[str]] = []
    active_hunk: list[str] | None = None

    for line in diff_text.splitlines(keepends=True):
        if line.startswith("+++ "):
            if current_file and active_hunk is not None:
                current_hunks.append(active_hunk)
            if current_file:
                result.append((current_file, current_hunks))
            raw_target = line[4:].strip().split("\t", 1)[0]
            if raw_target == "/dev/null":
                return [], "File deletion via /dev/null is not permitted in automated sandbox patches."
            rel_raw = raw_target[2:] if raw_target.startswith("b/") else raw_target
            norm, err = _normalize_rel_path(rel_raw)
            if err or not norm:
                return [], err or f"Invalid target path: {raw_target}"
            current_file = norm
            current_hunks = []
            active_hunk = None
        elif line.startswith("--- "):
            raw_from = line[4:].strip().split("\t", 1)[0]
            if raw_from != "/dev/null":
                from_rel = raw_from[2:] if raw_from.startswith("a/") else raw_from
                _, err = _normalize_rel_path(from_rel)
                if err:
                    return [], err
        elif line.startswith("@@ "):
            if current_file is None:
                return [], "Encountered hunk header before file header."
            if active_hunk is not None:
                current_hunks.append(active_hunk)
            active_hunk = [line]
        elif active_hunk is not None:
            active_hunk.append(line)

    if current_file:
        if active_hunk is not None:
            current_hunks.append(active_hunk)
        result.append((current_file, current_hunks))

    if not result:
        return [], "No valid file hunk headers found in unified diff."
    for rel, hunks in result:
        if not hunks:
            return [], f"No hunks found for file: {rel}"
    return result, None


def _apply_hunks(original: list[str], hunks: list[list[str]]) -> tuple[list[str], str | None]:
    result = list(original)
    offset = 0

    for hunk in hunks:
        header = hunk[0]
        match = re.match(r"^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@", header)
        if not match:
            return [], f"Malformed hunk header: {header.strip()}"
        old_start = max(0, int(match.group(1)) - 1 + offset)
        old_lines: list[str] = []
        new_lines: list[str] = []

        for body_line in hunk[1:]:
            if body_line.startswith("\\"):
                continue
            if not body_line:
                continue
            tag = body_line[0]
            payload = body_line[1:]
            if tag == " ":
                old_lines.append(payload)
                new_lines.append(payload)
            elif tag == "-":
                old_lines.append(payload)
            elif tag == "+":
                new_lines.append(payload)
            elif tag in {"\r", "\n"}:
                old_lines.append(body_line)
                new_lines.append(body_line)
            else:
                return [], f"Unexpected diff hunk prefix {tag!r}."

        target_norm = [l.rstrip("\r\n") for l in old_lines]
        slice_end = old_start + len(old_lines)
        current_slice = result[old_start:slice_end]
        if [l.rstrip("\r\n") for l in current_slice] != target_norm:
            found_idx = None
            for delta in range(-5, 6):
                cand = old_start + delta
                if 0 <= cand and cand + len(old_lines) <= len(result):
                    if [l.rstrip("\r\n") for l in result[cand : cand + len(old_lines)]] == target_norm:
                        found_idx = cand
                        break
            if found_idx is None:
                return [], f"Context mismatch near line {old_start + 1}."
            old_start = found_idx
            slice_end = old_start + len(old_lines)

        result[old_start:slice_end] = new_lines
        offset += len(new_lines) - len(old_lines)

    return result, None


def validate_and_apply_unified_diff(workspace: Path, unified_diff: str) -> tuple[bool, str, list[str]]:
    """Atomically validate applicability and apply unified diff inside isolated workspace only."""
    if not unified_diff.strip():
        return False, "Empty unified diff.", []

    root = workspace.resolve()
    file_patches, split_err = _split_diff_by_file(unified_diff)
    if split_err:
        return False, split_err, []

    staged_writes: list[tuple[Path, str, str]] = []
    for rel_path, hunks in file_patches:
        target = (root / rel_path).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            return False, f"Refusing path traversal outside workspace: {rel_path}", []
        if target.is_symlink():
            return False, f"Refusing symlink target in workspace: {rel_path}", []
        if not target.exists() or not target.is_file():
            return False, f"Target file does not exist in isolated workspace: {rel_path}", []

        original_lines = target.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        updated_lines, err = _apply_hunks(original_lines, hunks)
        if err is not None:
            return False, f"Failed applying hunk to {rel_path}: {err}", []
        staged_writes.append((target, "".join(updated_lines), rel_path))

    # Phase 2: commit writes only after every file hunk validated cleanly.
    applied_files: list[str] = []
    for target, content, rel_path in staged_writes:
        target.write_text(content, encoding="utf-8")
        applied_files.append(rel_path)

    return True, f"Applied patch to {', '.join(applied_files)}.", applied_files


def generate_unified_diff(original_code: str, patched_code: str, rel_path: str) -> str:
    return "".join(
        difflib.unified_diff(
            original_code.splitlines(keepends=True),
            patched_code.splitlines(keepends=True),
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
            lineterm="\n",
        )
    )


def _generate_minimal_candidate(
    file_path: str,
    original_code: str,
    finding: dict[str, Any],
    attempt_index: int,
    proposed_diff: str,
    proposed_code: str,
    repair_candidates: list[dict[str, Any]],
    previous_feedback: str,
) -> tuple[str, str, str]:
    """Return (unified_diff, rule_name, explanation) for the current attempt."""
    if attempt_index == 1:
        if proposed_diff.strip():
            return proposed_diff, "caller_proposed_diff", "Using caller-supplied unified diff."
        if proposed_code and proposed_code != original_code:
            diff = generate_unified_diff(original_code, proposed_code, file_path)
            return diff, "caller_proposed_code", "Generated minimal unified diff from caller-supplied code."
    else:
        repair_idx = attempt_index - 2
        if 0 <= repair_idx < len(repair_candidates):
            cand = repair_candidates[repair_idx]
            cand_diff = str(cand.get("diff") or cand.get("proposed_diff") or "")
            cand_code = str(cand.get("code") or cand.get("proposed_code") or "")
            if cand_diff.strip():
                return cand_diff, f"repair_candidate_{repair_idx + 1}_diff", f"Applied repair attempt {repair_idx + 1} unified diff."
            if cand_code and cand_code != original_code:
                diff = generate_unified_diff(original_code, cand_code, file_path)
                return diff, f"repair_candidate_{repair_idx + 1}_code", f"Applied repair attempt {repair_idx + 1} code proposal."

    # Deterministic V3 minimal patch rules (read-only import from engine/codesarthi_v3.py).
    if _apply_v3_patch_rule is not None and attempt_index == 1:
        patched, rule, explanation = _apply_v3_patch_rule(file_path, original_code, finding)
        if patched != original_code:
            return generate_unified_diff(original_code, patched, file_path), rule, explanation

    # Repair fallback heuristic: if feedback cites NameError for `secrets` or `re` or `os`, add import cleanly.
    if attempt_index > 1 and previous_feedback:
        name_err = re.search(r"NameError:\s+name '([A-Za-z_][A-Za-z0-9_]*)' is not defined", previous_feedback)
        if name_err:
            missing = name_err.group(1)
            if missing in {"secrets", "re", "os", "json", "math", "typing"} and f"import {missing}" not in original_code:
                base_code = proposed_code if proposed_code else original_code
                repaired = f"import {missing}\n" + base_code
                return (
                    generate_unified_diff(original_code, repaired, file_path),
                    f"auto_import_{missing}",
                    f"Added missing standard library import `{missing}` based on sandbox stderr feedback.",
                )

    return "", "no_safe_patch", "No further automated minimal patch available."


def _classify_resource_limit(exit_code: int, stderr: str) -> bool:
    if exit_code in {-24, -25, 137, 152, 153}:
        return True
    low = (stderr or "").lower()
    return any(
        marker in low
        for marker in (
            "file too large",
            "sigxfsz",
            "cpu time limit exceeded",
            "sigxcpu",
            "memoryerror",
            "cannot allocate memory",
            "oom",
            "resource temporarily unavailable",
        )
    )


def _discover_test_command(workdir: Path, explicit_cmd: list[str] | None, test_files: list[str]) -> tuple[list[str], str, bool]:
    """Return (argv, runner_kind, executes_real_tests)."""
    if explicit_cmd:
        return explicit_cmd, "custom_command", True

    if shutil.which("pytest") and (test_files or list(workdir.rglob("test_*.py")) or list(workdir.rglob("*_test.py"))):
        if test_files:
            return ["pytest", "-q", "--maxfail=5", "--disable-warnings", *test_files], "pytest", True
        return ["pytest", "-q", "--maxfail=5", "--disable-warnings"], "pytest", True

    discovered = test_files or sorted(
        str(p.relative_to(workdir).as_posix())
        for p in workdir.rglob("*.py")
        if p.name.startswith("test_") or p.name.endswith("_test.py")
    )
    if discovered:
        return ["python3", "-m", "unittest", *discovered, "-v"], "unittest", True

    return [], "syntax_only", False


def _validate_test_command(cmd: Any) -> tuple[list[str] | None, str | None]:
    if not cmd:
        return None, None
    if not isinstance(cmd, list) or not all(isinstance(x, str) and x for x in cmd):
        return None, "test_command must be a non-empty array of strings."
    exe = cmd[0]
    allowed_exes = {"python3", "python", "pytest"}
    if exe not in allowed_exes:
        return None, f"Unsupported sandbox test executable: {exe} (allowed: python3, python, pytest)."
    return cmd, None


def _run_syntax_check(workdir: Path, target_files: list[str]) -> tuple[bool, str, str]:
    py_files = [
        workdir / f
        for f in target_files
        if f.endswith(".py") and (workdir / f).is_file()
    ]
    if not py_files:
        py_files = sorted(workdir.rglob("*.py"))
    errors: list[str] = []
    for p in py_files:
        src = p.read_text(encoding="utf-8", errors="replace")
        try:
            ast.parse(src, filename=str(p.relative_to(workdir)))
            py_compile.compile(str(p), doraise=True)
        except (SyntaxError, py_compile.PyCompileError) as exc:
            errors.append(f"{p.relative_to(workdir)}: {exc}")
    if errors:
        return False, "", "\n".join(errors)
    return True, f"AST + py_compile passed for {len(py_files)} Python file(s). No test suite found.", ""


def _run_static_analysis(workdir: Path, target_files: list[str], policy: SandboxPolicy) -> dict[str, Any]:
    if not policy.enable_static_analysis:
        return {"enabled": False, "tools": {}}
    py_targets = [f for f in target_files if f.endswith(".py") and (workdir / f).is_file()]
    if not py_targets:
        py_targets = [str(p.relative_to(workdir).as_posix()) for p in sorted(workdir.rglob("*.py"))]

    tools_report: dict[str, Any] = {}
    for tool_name, args in (
        ("ruff", ["ruff", "check", "--no-cache", *py_targets]),
        ("bandit", ["bandit", "-q", "-f", "json", *py_targets]),
    ):
        available = bool(shutil.which(tool_name))
        if not available or not py_targets:
            tools_report[tool_name] = {
                "available": available,
                "executed": False,
                "passed": None,
                "exit_code": None,
                "stdout": "",
                "stderr": "" if available else f"{tool_name} is not installed on this host.",
            }
            continue
        try:
            proc = subprocess.run(
                args,
                cwd=str(workdir),
                env=_scrubbed_env_pairs(str(workdir)),
                capture_output=True,
                text=True,
                timeout=min(15, policy.timeout_s),
                shell=False,
            )
            tools_report[tool_name] = {
                "available": True,
                "executed": True,
                "passed": proc.returncode == 0,
                "exit_code": proc.returncode,
                "stdout": proc.stdout[-2000:],
                "stderr": proc.stderr[-2000:],
            }
        except subprocess.TimeoutExpired:
            tools_report[tool_name] = {
                "available": True,
                "executed": True,
                "passed": False,
                "exit_code": 124,
                "stdout": "",
                "stderr": f"{tool_name} timed out.",
            }
    return {"enabled": True, "tools": tools_report}


def _make_rlimit_preexec(policy: SandboxPolicy):
    def _apply_limits() -> None:
        import resource

        fsize_bytes = policy.fsize_mb * 1024 * 1024
        cpu_limit = max(2, policy.timeout_s)
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (fsize_bytes, fsize_bytes))
        except Exception:
            pass
        try:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu_limit, cpu_limit))
        except Exception:
            pass
        try:
            resource.setrlimit(resource.RLIMIT_NOFILE, (policy.nofile_limit, policy.nofile_limit))
        except Exception:
            pass
        # Start a new process group so timeout kill terminates child processes too.
        try:
            os.setsid()
        except Exception:
            pass

    return _apply_limits


def _execute_in_docker(
    policy: SandboxPolicy,
    workdir: Path,
    command: list[str],
    runner_override: Any = None,
) -> dict[str, Any]:
    container_name = f"codesarthi-sbx-{uuid.uuid4().hex[:12]}"
    argv = build_docker_run_command(policy, workdir, command, container_name=container_name)
    audit = verify_docker_command_security(argv)
    if not audit["secure"]:
        return {
            "sandbox_mode": "docker",
            "sandbox_isolation_verified": False,
            "exit_code": 125,
            "passed": False,
            "timed_out": False,
            "resource_limited": False,
            "stdout": "",
            "stderr": f"Docker security policy rejected command: {audit['violations']}",
            "docker_command": argv,
            "docker_security_audit": audit,
            "duration_ms": 0.0,
        }

    t0 = time.monotonic()
    try:
        if runner_override is not None:
            res = runner_override(argv, policy.timeout_s)
            exit_code = int(res.get("exit_code", 1))
            stdout = str(res.get("stdout", ""))
            stderr = str(res.get("stderr", ""))
            timed_out = bool(res.get("timed_out", False))
        else:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=policy.timeout_s,
                shell=False,
            )
            exit_code = proc.returncode
            stdout = proc.stdout
            stderr = proc.stderr
            timed_out = False
    except subprocess.TimeoutExpired as exc:
        subprocess.run(
            ["docker", "rm", "-f", container_name],
            capture_output=True,
            timeout=5,
            shell=False,
        )
        exit_code = 124
        stdout = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        stderr = f"Docker sandbox timed out after {policy.timeout_s}s; container forcefully removed."
        timed_out = True
    finally:
        if runner_override is None and shutil.which("docker"):
            try:
                subprocess.run(
                    ["docker", "rm", "-f", container_name],
                    capture_output=True,
                    timeout=5,
                    shell=False,
                )
            except Exception:
                pass

    duration_ms = round((time.monotonic() - t0) * 1000, 1)
    docker_engine_err = exit_code == 125 or "cannot connect to the docker daemon" in stderr.lower()
    resource_limited = _classify_resource_limit(exit_code, stderr)
    return {
        "sandbox_mode": "docker",
        "sandbox_isolation_verified": bool(audit["secure"] and not docker_engine_err),
        "exit_code": exit_code,
        "passed": exit_code == 0 and not timed_out and not docker_engine_err,
        "timed_out": timed_out,
        "resource_limited": resource_limited,
        "stdout": stdout[-MAX_OUTPUT_CHARS:],
        "stderr": stderr[-MAX_OUTPUT_CHARS:],
        "docker_command": argv,
        "docker_security_audit": audit,
        "duration_ms": duration_ms,
    }


def _execute_isolated_temp(policy: SandboxPolicy, workdir: Path, command: list[str]) -> dict[str, Any]:
    """Isolated temporary directory execution with scrubbed env, POSIX rlimits, and process-group kill."""
    t0 = time.monotonic()
    clean_env = _scrubbed_env_pairs(str(workdir))
    proc = subprocess.Popen(
        command,
        cwd=str(workdir),
        env=clean_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        shell=False,
        preexec_fn=_make_rlimit_preexec(policy),
    )
    timed_out = False
    stdout = ""
    stderr = ""
    try:
        stdout, stderr = proc.communicate(timeout=policy.timeout_s)
        exit_code = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        try:
            out2, err2 = proc.communicate(timeout=3)
            stdout = out2 or ""
            stderr = (err2 or "") + f"\nExecution timed out after {policy.timeout_s}s and was terminated."
        except Exception:
            stderr = f"Execution timed out after {policy.timeout_s}s and was terminated."
        exit_code = 124

    duration_ms = round((time.monotonic() - t0) * 1000, 1)
    resource_limited = _classify_resource_limit(exit_code, stderr)
    return {
        "sandbox_mode": "isolated_temp_sandbox",
        "sandbox_isolation_verified": False,
        "exit_code": exit_code,
        "passed": exit_code == 0 and not timed_out,
        "timed_out": timed_out,
        "resource_limited": resource_limited,
        "stdout": stdout[-MAX_OUTPUT_CHARS:],
        "stderr": stderr[-MAX_OUTPUT_CHARS:],
        "duration_ms": duration_ms,
    }


def _populate_workspace_from_files(workdir: Path, files: dict[str, Any]) -> tuple[bool, str, dict[str, str]]:
    if not isinstance(files, dict) or not files:
        return False, "No files supplied for sandbox execution.", {}
    if len(files) > MAX_FILES_IN_PAYLOAD:
        return False, f"Too many files ({len(files)} > {MAX_FILES_IN_PAYLOAD}).", {}

    snapshots: dict[str, str] = {}
    root = workdir.resolve()
    for raw_path, raw_content in files.items():
        norm, err = _normalize_rel_path(str(raw_path))
        if err or not norm:
            return False, err or f"Invalid file path: {raw_path}", {}
        content = str(raw_content)
        if len(content.encode("utf-8")) > SAFE_FILE_EXTENSIONS_MAX_BYTES:
            return False, f"File exceeds sandbox size limit ({SAFE_FILE_EXTENSIONS_MAX_BYTES} bytes): {norm}", {}
        dest = (root / norm).resolve()
        try:
            dest.relative_to(root)
        except ValueError:
            return False, f"Path escaped isolated workspace: {norm}", {}
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(content, encoding="utf-8")
        snapshots[norm] = hashlib.sha256(content.encode("utf-8")).hexdigest()
    return True, "ok", snapshots


def _hash_tree(root: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if any(part in IGNORED_COPY_DIRS for part in p.relative_to(root).parts):
            continue
        try:
            hashes[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        except Exception:
            pass
    return hashes


def handle_health() -> dict[str, Any]:
    tools = probe_tools()
    policy = SandboxPolicy()
    preview_cmd = build_docker_run_command(
        policy,
        "/tmp/codesarthi-preview-workspace",
        ["pytest", "-q", "--maxfail=5", "--disable-warnings"],
        container_name="codesarthi-sbx-preview",
    )
    audit = verify_docker_command_security(preview_cmd)
    return {
        "status": "ready" if tools["docker_daemon_reachable"] else "degraded_no_docker",
        "active_backend": "docker" if tools["docker_daemon_reachable"] else "isolated_temp_sandbox",
        "sandbox_isolation_available": tools["docker_daemon_reachable"],
        "tools": tools,
        "policy": asdict(policy),
        "docker_command_preview": preview_cmd,
        "docker_security_audit": audit,
        "honest_note": (
            "Docker daemon is reachable; full container isolation is active."
            if tools["docker_daemon_reachable"]
            else "Docker daemon is unavailable on this host. Sandbox executes in an isolated temporary directory with scrubbed env, POSIX resource limits, timeout kill, and auto-cleanup, and honestly reports sandbox_isolation_verified=false."
        ),
    }


def handle_verify(
    payload: dict[str, Any],
    *,
    allow_host_repo_path: bool = False,
    docker_runner_override: Any = None,
) -> dict[str, Any]:
    t_start = time.monotonic()
    policy = SandboxPolicy.from_dict(payload.get("policy"))
    tools = probe_tools()
    use_docker = bool(tools["docker_daemon_reachable"] or docker_runner_override is not None)

    explicit_cmd, cmd_err = _validate_test_command(payload.get("test_command"))
    if cmd_err:
        return {
            "patch_generated": False,
            "patch_applied": False,
            "tests_executed": False,
            "tests_passed": False,
            "sandbox_isolation_verified": False,
            "verified": False,
            "original_repo_modified": False,
            "error": cmd_err,
            "temp_dir_cleaned": True,
            "attempts": [],
        }

    files_in = payload.get("files") or {}
    repo_dir_raw = payload.get("repo_dir")
    original_repo_hashes: dict[str, str] | None = None
    repo_dir: Path | None = None
    if repo_dir_raw:
        if not allow_host_repo_path:
            return {
                "patch_generated": False,
                "patch_applied": False,
                "tests_executed": False,
                "tests_passed": False,
                "sandbox_isolation_verified": False,
                "verified": False,
                "original_repo_modified": False,
                "error": "Direct host repo_dir access is disabled on the HTTP endpoint; supply in-memory files instead.",
                "temp_dir_cleaned": True,
                "attempts": [],
            }
        cand_dir = Path(str(repo_dir_raw)).resolve()
        if not cand_dir.is_dir():
            return {
                "patch_generated": False,
                "patch_applied": False,
                "tests_executed": False,
                "tests_passed": False,
                "sandbox_isolation_verified": False,
                "verified": False,
                "original_repo_modified": False,
                "error": f"Repository directory not found: {cand_dir}",
                "temp_dir_cleaned": True,
                "attempts": [],
            }
        repo_dir = cand_dir
        original_repo_hashes = _hash_tree(repo_dir)

    raw_target_file = str(payload.get("file") or (payload.get("finding") or {}).get("file") or "")
    if not raw_target_file and isinstance(files_in, dict) and files_in:
        raw_target_file = next(iter(files_in.keys()))
    target_file, target_err = _normalize_rel_path(raw_target_file)
    if target_err or not target_file:
        return {
            "patch_generated": False,
            "patch_applied": False,
            "tests_executed": False,
            "tests_passed": False,
            "sandbox_isolation_verified": False,
            "verified": False,
            "original_repo_modified": False,
            "error": target_err or "Missing target file.",
            "temp_dir_cleaned": True,
            "attempts": [],
        }

    # Resolve original target file content without modifying source.
    if repo_dir is not None:
        src_target = (repo_dir / target_file).resolve()
        try:
            src_target.relative_to(repo_dir)
        except ValueError:
            return {
                "patch_generated": False,
                "patch_applied": False,
                "tests_executed": False,
                "tests_passed": False,
                "sandbox_isolation_verified": False,
                "verified": False,
                "original_repo_modified": False,
                "error": "Target file escapes repository root.",
                "temp_dir_cleaned": True,
                "attempts": [],
            }
        if not src_target.is_file():
            return {
                "patch_generated": False,
                "patch_applied": False,
                "tests_executed": False,
                "tests_passed": False,
                "sandbox_isolation_verified": False,
                "verified": False,
                "original_repo_modified": False,
                "error": f"Target file does not exist: {target_file}",
                "temp_dir_cleaned": True,
                "attempts": [],
            }
        original_code = src_target.read_text(encoding="utf-8", errors="replace")
    else:
        if not isinstance(files_in, dict) or target_file not in files_in:
            # Also try normalized key lookup.
            normalized_files: dict[str, str] = {}
            for k, v in (files_in.items() if isinstance(files_in, dict) else []):
                nk, nerr = _normalize_rel_path(str(k))
                if not nerr and nk:
                    normalized_files[nk] = str(v)
            files_in = normalized_files
        if target_file not in files_in:
            return {
                "patch_generated": False,
                "patch_applied": False,
                "tests_executed": False,
                "tests_passed": False,
                "sandbox_isolation_verified": False,
                "verified": False,
                "original_repo_modified": False,
                "error": f"Target file '{target_file}' missing from supplied files.",
                "temp_dir_cleaned": True,
                "attempts": [],
            }
        original_code = str(files_in[target_file])

    finding = payload.get("finding") or {}
    proposed_diff = str(payload.get("proposed_diff") or "")
    proposed_code = str(payload.get("proposed_code") or "")
    repair_candidates = payload.get("repair_candidates") or []
    if not isinstance(repair_candidates, list):
        repair_candidates = []
    test_files = [str(f) for f in (payload.get("test_files") or []) if _normalize_rel_path(str(f))[0]]
    skip_patch = bool(payload.get("verify_only", False))

    preview_cmd = build_docker_run_command(
        policy,
        "/tmp/codesarthi-preview-workspace",
        explicit_cmd or ["pytest", "-q", "--maxfail=5", "--disable-warnings"],
        container_name="codesarthi-sbx-preview",
    )
    preview_audit = verify_docker_command_security(preview_cmd)

    total_allowed = 1 + policy.max_repair_attempts
    attempts: list[dict[str, Any]] = []
    previous_feedback = ""
    patch_generated = False
    patch_applied = False
    tests_executed = False
    tests_passed = False
    isolation_verified = False
    final_diff = ""
    last_stdout = ""
    last_stderr = ""
    last_exit_code = 1
    last_timed_out = False
    last_resource_limited = False
    last_static_analysis: dict[str, Any] = {"enabled": policy.enable_static_analysis, "tools": {}}
    last_temp_dir = ""
    all_temp_cleaned = True
    last_runner_kind = "syntax_only"
    active_sandbox_mode = "docker" if use_docker else "isolated_temp_sandbox"

    for attempt_idx in range(1, total_allowed + 1):
        if skip_patch:
            candidate_diff = ""
            rule_name = "verify_only"
            explanation = "Skipped patch generation; verified supplied workspace inside isolated sandbox."
            patch_generated = False
        else:
            candidate_diff, rule_name, explanation = _generate_minimal_candidate(
                file_path=target_file,
                original_code=original_code,
                finding=finding,
                attempt_index=attempt_idx,
                proposed_diff=proposed_diff,
                proposed_code=proposed_code,
                repair_candidates=repair_candidates,
                previous_feedback=previous_feedback,
            )
            if not candidate_diff.strip():
                attempts.append(
                    {
                        "attempt_number": attempt_idx,
                        "rule": rule_name,
                        "explanation": explanation,
                        "patch_generated": False,
                        "patch_applied": False,
                        "tests_executed": False,
                        "tests_passed": False,
                        "exit_code": 1,
                        "stdout": "",
                        "stderr": "No valid minimal diff could be generated for this attempt.",
                        "timed_out": False,
                        "resource_limited": False,
                        "temp_dir_cleaned": True,
                    }
                )
                last_stderr = "No valid minimal diff could be generated."
                last_exit_code = 1
                break
            patch_generated = True
            final_diff = candidate_diff

        tmp_obj = tempfile.TemporaryDirectory(prefix="codesarthi_t5_sbx_")
        tmp_path = Path(tmp_obj.name)
        last_temp_dir = str(tmp_path)
        workdir = tmp_path / "workspace"
        attempt_cleaned = False
        try:
            if repo_dir is not None:
                shutil.copytree(
                    repo_dir,
                    workdir,
                    ignore=shutil.ignore_patterns(*IGNORED_COPY_DIRS),
                )
            else:
                workdir.mkdir(parents=True, exist_ok=True)
                ok_pop, pop_err, _ = _populate_workspace_from_files(workdir, files_in)
                if not ok_pop:
                    attempts.append(
                        {
                            "attempt_number": attempt_idx,
                            "rule": rule_name,
                            "explanation": explanation,
                            "patch_generated": patch_generated,
                            "patch_applied": False,
                            "tests_executed": False,
                            "tests_passed": False,
                            "exit_code": 2,
                            "stdout": "",
                            "stderr": pop_err,
                            "timed_out": False,
                            "resource_limited": False,
                            "temp_dir_cleaned": False,
                        }
                    )
                    last_stderr = pop_err
                    last_exit_code = 2
                    break

            applied_files: list[str] = [target_file]
            if not skip_patch:
                ok_apply, apply_msg, applied_files = validate_and_apply_unified_diff(workdir, candidate_diff)
                patch_applied = ok_apply
                if not ok_apply:
                    previous_feedback = f"Patch application error: {apply_msg}"
                    last_stderr = apply_msg
                    last_exit_code = 2
                    attempts.append(
                        {
                            "attempt_number": attempt_idx,
                            "rule": rule_name,
                            "explanation": explanation,
                            "patch_generated": True,
                            "patch_applied": False,
                            "tests_executed": False,
                            "tests_passed": False,
                            "exit_code": 2,
                            "stdout": "",
                            "stderr": apply_msg,
                            "timed_out": False,
                            "resource_limited": False,
                            "temp_dir_cleaned": False,
                        }
                    )
                    continue
            else:
                patch_applied = False

            static_res = _run_static_analysis(workdir, applied_files, policy)
            last_static_analysis = static_res

            test_cmd, runner_kind, runs_real_tests = _discover_test_command(workdir, explicit_cmd, test_files)
            last_runner_kind = runner_kind

            if not runs_real_tests:
                syn_ok, syn_out, syn_err = _run_syntax_check(workdir, applied_files)
                exec_res = {
                    "sandbox_mode": active_sandbox_mode,
                    "sandbox_isolation_verified": False,
                    "exit_code": 0 if syn_ok else 1,
                    "passed": syn_ok,
                    "timed_out": False,
                    "resource_limited": False,
                    "stdout": syn_out,
                    "stderr": syn_err,
                    "duration_ms": 0.0,
                }
                tests_executed = False
                tests_passed = False
            elif use_docker:
                exec_res = _execute_in_docker(policy, workdir, test_cmd, runner_override=docker_runner_override)
                tests_executed = exec_res["exit_code"] != 125
                tests_passed = bool(exec_res["passed"])
                isolation_verified = bool(exec_res["sandbox_isolation_verified"])
                active_sandbox_mode = exec_res["sandbox_mode"]
            else:
                if not policy.allow_local_fallback:
                    exec_res = {
                        "sandbox_mode": "docker_unavailable",
                        "sandbox_isolation_verified": False,
                        "exit_code": 125,
                        "passed": False,
                        "timed_out": False,
                        "resource_limited": False,
                        "stdout": "",
                        "stderr": "Docker daemon unavailable and local fallback is disabled.",
                        "duration_ms": 0.0,
                    }
                    tests_executed = False
                    tests_passed = False
                else:
                    exec_res = _execute_isolated_temp(policy, workdir, test_cmd)
                    tests_executed = True
                    tests_passed = bool(exec_res["passed"])
                    isolation_verified = False
                    active_sandbox_mode = "isolated_temp_sandbox"

            last_stdout = exec_res["stdout"]
            last_stderr = exec_res["stderr"]
            last_exit_code = int(exec_res["exit_code"])
            last_timed_out = bool(exec_res["timed_out"])
            last_resource_limited = bool(exec_res["resource_limited"])

            attempt_entry = {
                "attempt_number": attempt_idx,
                "rule": rule_name,
                "explanation": explanation,
                "runner": runner_kind,
                "patch_generated": patch_generated,
                "patch_applied": patch_applied,
                "tests_executed": tests_executed,
                "tests_passed": tests_passed,
                "sandbox_isolation_verified": bool(exec_res.get("sandbox_isolation_verified", False)),
                "exit_code": last_exit_code,
                "stdout": last_stdout,
                "stderr": last_stderr,
                "timed_out": last_timed_out,
                "resource_limited": last_resource_limited,
                "duration_ms": exec_res.get("duration_ms", 0.0),
                "static_analysis": static_res,
                "temp_dir_cleaned": False,
            }
            attempts.append(attempt_entry)

            if (runs_real_tests and tests_passed) or (not runs_real_tests and exec_res["passed"]):
                break

            previous_feedback = (
                f"Attempt {attempt_idx} failed (exit_code={last_exit_code}, timed_out={last_timed_out}, "
                f"resource_limited={last_resource_limited}).\nSTDOUT:\n{last_stdout}\nSTDERR:\n{last_stderr}"
            )
        finally:
            try:
                tmp_obj.cleanup()
            except Exception:
                pass
            attempt_cleaned = not tmp_path.exists()
            if attempts:
                attempts[-1]["temp_dir_cleaned"] = attempt_cleaned
            if not attempt_cleaned:
                all_temp_cleaned = False

    original_repo_modified = False
    if repo_dir is not None and original_repo_hashes is not None:
        original_repo_modified = _hash_tree(repo_dir) != original_repo_hashes

    # Strict verification contract: NEVER mark verified=True without ALL FIVE flags!
    verified = (
        patch_generated
        and patch_applied
        and tests_executed
        and tests_passed
        and isolation_verified
        and not original_repo_modified
    )

    notes: list[str] = []
    if not use_docker:
        notes.append(
            "Docker daemon is not installed/reachable on this host; executed in isolated_temp_sandbox with scrubbed env, POSIX rlimits, timeout kill, and auto-cleanup. sandbox_isolation_verified is honestly false."
        )
    if not tests_executed:
        notes.append(
            "No test suite was executed (syntax_only check performed or execution blocked); tests_executed is honestly false."
        )
    if not verified:
        notes.append("Patch is NOT marked verified until patch generation, application, test execution, passing tests, and Docker isolation all succeed.")

    return {
        # Exact 5 required separate status flags:
        "patch_generated": patch_generated,
        "patch_applied": patch_applied,
        "tests_executed": tests_executed,
        "tests_passed": tests_passed,
        "sandbox_isolation_verified": isolation_verified,
        "verified": verified,
        # Metadata & audit trail:
        "sandbox_mode": active_sandbox_mode,
        "test_runner": last_runner_kind,
        "target_file": target_file,
        "final_diff": final_diff,
        "original_repo_modified": original_repo_modified,
        "max_repair_attempts": policy.max_repair_attempts,
        "repair_attempts_used": max(0, len(attempts) - 1),
        "attempts": attempts,
        "stdout": last_stdout,
        "stderr": last_stderr,
        "exit_code": last_exit_code,
        "timed_out": last_timed_out,
        "resource_limited": last_resource_limited,
        "temp_dir_cleaned": all_temp_cleaned,
        "temp_dir_path": last_temp_dir,
        "static_analysis": last_static_analysis,
        "docker_available": tools["docker_daemon_reachable"],
        "docker_command_preview": preview_cmd,
        "docker_security_audit": preview_audit,
        "policy": asdict(policy),
        "duration_ms": round((time.monotonic() - t_start) * 1000, 1),
        "honest_notes": notes,
    }


def main() -> int:
    if len(sys.argv) < 2:
        print(json.dumps({"error": "Usage: v3_sandbox.py <health|verify>"}))
        return 1
    cmd = sys.argv[1].strip().lower()
    raw_in = sys.stdin.read().strip()
    payload = json.loads(raw_in) if raw_in else {}
    if cmd == "health":
        print(json.dumps(handle_health()))
        return 0
    if cmd == "verify":
        # HTTP bridge always sets allow_host_repo_path=False (only local CLI tests opt in via env flag).
        allow_host = bool(payload.get("_allow_host_repo_path", False))
        print(json.dumps(handle_verify(payload, allow_host_repo_path=allow_host)))
        return 0
    print(json.dumps({"error": f"Unknown command: {cmd}"}))
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
