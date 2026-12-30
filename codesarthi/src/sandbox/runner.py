"""Task 5: Isolated Docker test runner with network disabled, limits, and max 2 repair loops."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Iterable

from loguru import logger

from src.review.schemas import PatchAttempt, PatchResult, ReviewFinding
from src.sandbox.patcher import PatchGenerator, apply_unified_diff

try:
    import docker
    from docker.errors import ContainerError, DockerException, ImageNotFound

    _HAS_DOCKER = True
except ImportError:  # pragma: no cover
    docker = None  # type: ignore[assignment]
    ContainerError = Exception  # type: ignore[assignment,misc]
    DockerException = Exception  # type: ignore[assignment,misc]
    ImageNotFound = Exception  # type: ignore[assignment,misc]
    _HAS_DOCKER = False


class SandboxRunner:
    """Applies candidate patches in a temporary copy and runs pytest inside Docker."""

    def __init__(
        self,
        docker_image: str = "codesarthi-sandbox:latest",
        network_mode: str = "none",
        mem_limit: str = "512m",
        nano_cpus: int = 1_000_000_000,
        timeout_seconds: int = 60,
        max_repair_attempts: int = 2,
        pytest_cmd: list[str] | None = None,
        allow_local_fallback: bool = True,
    ) -> None:
        self.docker_image = docker_image
        self.network_mode = network_mode
        self.mem_limit = mem_limit
        self.nano_cpus = nano_cpus
        self.timeout_seconds = timeout_seconds
        self.max_repair_attempts = max_repair_attempts
        self.pytest_cmd = pytest_cmd or ["pytest", "-q", "--maxfail=5", "--disable-warnings"]
        self.allow_local_fallback = allow_local_fallback
        self._docker_client = self._init_docker_client()

    def _init_docker_client(self):
        if not _HAS_DOCKER:
            return None
        try:
            client = docker.from_env()
            client.ping()
            return client
        except Exception as exc:
            logger.warning("Docker daemon unreachable ({}); sandbox will use dry-run/local mode.", exc)
            return None

    def verify_and_repair(
        self,
        repo_root: str | Path,
        finding: ReviewFinding,
        patch_generator: PatchGenerator,
        ignored_folders: Iterable[str] | None = None,
    ) -> PatchResult:
        """Attempt patch generation, application, and test execution with up to 2 repair loops."""
        root = Path(repo_root).resolve()
        target_path = root / finding.file
        finding_id = f"{finding.file}:{finding.line}:{abs(hash(finding.issue)) % 100000}"

        if not target_path.exists():
            return PatchResult(
                finding_id=finding_id,
                target_file=finding.file,
                applied=False,
                verified=False,
                error=f"Target file not found: {finding.file}",
            )

        original_content = target_path.read_text(encoding="utf-8", errors="replace")
        attempts: list[PatchAttempt] = []
        repair_feedback: str | None = None
        last_applied = False
        last_diff = ""
        ignored = set(ignored_folders or {".git", ".venv", "venv", "__pycache__", "node_modules", ".codesarthi"})

        total_attempts = 1 + max(0, self.max_repair_attempts)
        for attempt_idx in range(1, total_attempts + 1):
            candidate_diff = patch_generator.propose_patch(
                finding=finding,
                original_file_content=original_content,
                repair_feedback=repair_feedback,
            )
            last_diff = candidate_diff
            if not candidate_diff.strip():
                attempts.append(
                    PatchAttempt(
                        attempt_number=attempt_idx,
                        unified_diff="",
                        exit_code=1,
                        passed=False,
                        stderr="Patch generator returned an empty diff.",
                    )
                )
                break

            with tempfile.TemporaryDirectory(prefix="codesarthi_sbx_") as tmp_dir:
                workdir = Path(tmp_dir) / "workspace"
                shutil.copytree(
                    root,
                    workdir,
                    ignore=shutil.ignore_patterns(*ignored),
                )
                applied, apply_msg = apply_unified_diff(workdir, candidate_diff)
                last_applied = applied
                if not applied:
                    repair_feedback = f"Patch application error: {apply_msg}"
                    attempts.append(
                        PatchAttempt(
                            attempt_number=attempt_idx,
                            unified_diff=candidate_diff,
                            exit_code=2,
                            passed=False,
                            stderr=apply_msg,
                        )
                    )
                    continue

                attempt_result = self._execute_pytest(workdir, attempt_idx, candidate_diff)
                attempts.append(attempt_result)

                if attempt_result.passed:
                    logger.info(
                        "Patch verified on attempt {} for {}:{}",
                        attempt_idx,
                        finding.file,
                        finding.line,
                    )
                    return PatchResult(
                        finding_id=finding_id,
                        target_file=finding.file,
                        applied=True,
                        verified=True,
                        final_diff=candidate_diff,
                        attempts=attempts,
                    )

                repair_feedback = (
                    f"Attempt {attempt_idx} failed (exit_code={attempt_result.exit_code}, "
                    f"timed_out={attempt_result.timed_out}).\n"
                    f"STDOUT:\n{attempt_result.stdout}\n"
                    f"STDERR:\n{attempt_result.stderr}"
                )

        return PatchResult(
            finding_id=finding_id,
            target_file=finding.file,
            applied=last_applied,
            verified=False,
            final_diff=last_diff,
            attempts=attempts,
            error="Exceeded maximum repair attempts without passing test suite.",
        )

    def _execute_pytest(self, workdir: Path, attempt_number: int, unified_diff: str) -> PatchAttempt:
        if self._docker_client is not None:
            return self._run_in_docker(workdir, attempt_number, unified_diff)
        if self.allow_local_fallback:
            return self._run_local_subprocess(workdir, attempt_number, unified_diff)
        return PatchAttempt(
            attempt_number=attempt_number,
            unified_diff=unified_diff,
            exit_code=125,
            passed=False,
            stderr="Docker daemon unavailable and local fallback disabled.",
        )

    def _run_in_docker(self, workdir: Path, attempt_number: int, unified_diff: str) -> PatchAttempt:
        assert self._docker_client is not None
        start = time.monotonic()
        container = None
        try:
            container = self._docker_client.containers.run(
                image=self.docker_image,
                command=self.pytest_cmd,
                volumes={str(workdir): {"bind": "/workspace", "mode": "rw"}},
                working_dir="/workspace",
                network_mode=self.network_mode,
                mem_limit=self.mem_limit,
                nano_cpus=self.nano_cpus,
                pids_limit=128,
                cap_drop=["ALL"],
                security_opt=["no-new-privileges:true"],
                detach=True,
                stdout=True,
                stderr=True,
            )
            try:
                wait_res = container.wait(timeout=self.timeout_seconds)
                exit_code = int(wait_res.get("StatusCode", 1))
                timed_out = False
            except Exception:
                container.kill()
                exit_code = 124
                timed_out = True

            stdout = container.logs(stdout=True, stderr=False).decode("utf-8", errors="replace")
            stderr = container.logs(stdout=False, stderr=True).decode("utf-8", errors="replace")
            duration = round(time.monotonic() - start, 3)
            return PatchAttempt(
                attempt_number=attempt_number,
                unified_diff=unified_diff,
                exit_code=exit_code,
                passed=(exit_code == 0 and not timed_out),
                stdout=stdout[-4000:],
                stderr=stderr[-4000:],
                duration_seconds=duration,
                timed_out=timed_out,
            )
        except (DockerException, ImageNotFound, ContainerError) as exc:
            duration = round(time.monotonic() - start, 3)
            return PatchAttempt(
                attempt_number=attempt_number,
                unified_diff=unified_diff,
                exit_code=125,
                passed=False,
                stderr=f"Docker execution error: {exc}",
                duration_seconds=duration,
            )
        finally:
            if container is not None:
                try:
                    container.remove(force=True)
                except Exception:
                    pass

    def _run_local_subprocess(self, workdir: Path, attempt_number: int, unified_diff: str) -> PatchAttempt:
        start = time.monotonic()
        try:
            proc = subprocess.run(
                self.pytest_cmd,
                cwd=str(workdir),
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
            )
            return PatchAttempt(
                attempt_number=attempt_number,
                unified_diff=unified_diff,
                exit_code=proc.returncode,
                passed=(proc.returncode == 0),
                stdout=proc.stdout[-4000:],
                stderr=proc.stderr[-4000:],
                duration_seconds=round(time.monotonic() - start, 3),
            )
        except subprocess.TimeoutExpired as exc:
            return PatchAttempt(
                attempt_number=attempt_number,
                unified_diff=unified_diff,
                exit_code=124,
                passed=False,
                stdout=(exc.stdout or "")[-2000:] if isinstance(exc.stdout, str) else "",
                stderr=f"Execution timed out after {self.timeout_seconds}s.",
                duration_seconds=round(time.monotonic() - start, 3),
                timed_out=True,
            )
