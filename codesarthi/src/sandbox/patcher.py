"""Task 5: Unified diff patch generator & applier for candidate LLM fixes."""

from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Any

from loguru import logger

from src.review.schemas import ReviewFinding

_FENCE_RE = re.compile(r"```(?:diff|patch)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


def generate_unified_diff(
    original_code: str,
    patched_code: str,
    file_path: str,
) -> str:
    """Create a standard unified diff between original and patched file contents."""
    orig_lines = original_code.splitlines(keepends=True)
    new_lines = patched_code.splitlines(keepends=True)
    norm_path = Path(file_path).as_posix()
    diff_lines = list(
        difflib.unified_diff(
            orig_lines,
            new_lines,
            fromfile=f"a/{norm_path}",
            tofile=f"b/{norm_path}",
            lineterm="\n",
        )
    )
    return "".join(diff_lines)


def extract_unified_diff(raw_llm_output: str) -> str:
    """Strip markdown code fences from LLM patch responses."""
    match = _FENCE_RE.search(raw_llm_output)
    candidate = match.group(1) if match else raw_llm_output
    return candidate.strip() + ("\n" if candidate.strip() else "")


def apply_unified_diff(workspace: str | Path, unified_diff: str) -> tuple[bool, str]:
    """Apply a unified diff inside ``workspace`` cleanly without shell interpolation.

    Supports single-file hunks via pure-Python hunk application so tests remain portable
    even if the ``patch`` binary is absent on the host.
    """
    if not unified_diff.strip():
        return False, "Empty unified diff."

    root = Path(workspace).resolve()
    file_patches = _split_diff_by_file(unified_diff)
    if not file_patches:
        return False, "No valid file hunk headers found in unified diff."

    applied_files: list[str] = []
    for rel_path, hunks in file_patches:
        target = (root / rel_path).resolve()
        try:
            target.relative_to(root)
        except ValueError:
            return False, f"Refusing path traversal outside workspace: {rel_path}"

        if not target.exists():
            return False, f"Target file does not exist in workspace: {rel_path}"

        original_lines = target.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        updated_lines, err = _apply_hunks(original_lines, hunks)
        if err is not None:
            return False, f"Failed applying hunk to {rel_path}: {err}"

        target.write_text("".join(updated_lines), encoding="utf-8")
        applied_files.append(rel_path)

    return True, f"Applied patch to {', '.join(applied_files)}"


def _split_diff_by_file(diff_text: str) -> list[tuple[str, list[list[str]]]]:
    result: list[tuple[str, list[list[str]]]] = []
    current_file: str | None = None
    current_hunks: list[list[str]] = []
    active_hunk: list[str] | None = None

    for line in diff_text.splitlines(keepends=True):
        if line.startswith("+++ "):
            if current_file and current_hunk:
                current_hunks.append(active_hunk)
            if current_file:
                result.append((current_file, current_hunks))
            raw_target = line[4:].strip().split("\t", 1)[0]
            current_file = raw_target[2:] if raw_target.startswith("b/") else raw_target
            current_hunks = []
            active_hunk = None
        elif line.startswith("--- "):
            continue
        elif line.startswith("@@ "):
            if active_hunk is not None:
                current_hunks.append(active_hunk)
            active_hunk = [line]
        elif active_hunk is not None:
            active_hunk.append(line)

    if current_file:
        if active_hunk is not None:
            current_hunks.append(active_hunk)
        result.append((current_file, current_hunks))
    return result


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
            tag = body_line[0]
            payload = body_line[1:]
            if tag == " ":
                old_lines.append(payload)
                new_lines.append(payload)
            elif tag == "-":
                old_lines.append(payload)
            elif tag == "+":
                new_lines.append(payload)

        slice_end = old_start + len(old_lines)
        current_slice = result[old_start:slice_end]
        if [l.rstrip("\r\n") for l in current_slice] != [l.rstrip("\r\n") for l in old_lines]:
            # Attempt a small fuzzy window scan (+/- 5 lines)
            found_idx = None
            target_norm = [l.rstrip("\r\n") for l in old_lines]
            for delta in range(-5, 6):
                cand = old_start + delta
                if 0 <= cand and cand + len(old_lines) <= len(result):
                    if [l.rstrip("\r\n") for l in result[cand : cand + len(old_lines)]] == target_norm:
                        found_idx = cand
                        break
            if found_idx is None:
                return [], f"Context mismatch near line {old_start + 1}"
            old_start = found_idx
            slice_end = old_start + len(old_lines)

        result[old_start:slice_end] = new_lines
        offset += len(new_lines) - len(old_lines)

    return result, None


class PatchGenerator:
    """Produces unified diff patches for a ReviewFinding using LLM or dry-run templates."""

    def __init__(self, reviewer: Any = None, dry_run: bool = True) -> None:
        self.reviewer = reviewer
        self.dry_run = dry_run

    def propose_patch(
        self,
        finding: ReviewFinding,
        original_file_content: str,
        repair_feedback: str | None = None,
    ) -> str:
        """Return a unified diff fixing ``finding``, incorporating stderr feedback on repairs."""
        if self.dry_run or self.reviewer is None:
            return self._dry_run_patch(finding, original_file_content)

        feedback_section = ""
        if repair_feedback:
            feedback_section = (
                "\nPrevious patch failed tests inside the isolated sandbox with the following output.\n"
                "Fix the root cause without breaking existing tests:\n"
                f"{repair_feedback[:2500]}\n"
            )

        prompt = (
            "Generate ONLY a valid unified diff patch (`--- a/...`, `+++ b/...`, `@@ ... @@`) "
            "that fixes the defect described below.\n"
            f"File: {finding.file} (line {finding.line})\n"
            f"Issue: {finding.issue}\n"
            f"Reason: {finding.reason}\n"
            f"Evidence: {finding.evidence}\n"
            f"{feedback_section}\n"
            "Current file content:\n"
            f"```python\n{original_file_content}\n```\n"
        )
        raw = self.reviewer.generate_raw(prompt)
        diff = extract_unified_diff(raw)
        logger.debug("Proposed patch ({} chars) for {}:{}", len(diff), finding.file, finding.line)
        return diff

    @staticmethod
    def _dry_run_patch(finding: ReviewFinding, original_content: str) -> str:
        """Safe deterministic patch synthesizer for dry-run verification."""
        patched = original_content
        if "except:" in patched:
            patched = patched.replace("except:", "except Exception:")
        elif "def " in patched and "=[]" in patched.replace(" ", ""):
            patched = re.sub(
                r"(def\s+\w+\([^)]*?)\s*=\s*\[\]",
                r"\1=None",
                patched,
                count=1,
            )
        elif "execute(f\"" in patched or "execute(f'" in patched:
            patched = re.sub(
                r"execute\(\s*f['\"]([^'\"]*?)\{(\w+)\}([^'\"]*?)['\"]\s*\)",
                r'execute("\1?\3", (\2,))',
                patched,
                count=1,
            )

        if patched == original_content:
            return ""
        return generate_unified_diff(original_content, patched, finding.file)
