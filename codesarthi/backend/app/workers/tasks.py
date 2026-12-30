"""Optional Celery worker definitions for background indexing and review queues.

Redis (e.g., Upstash free tier) is strictly optional. When REDIS_URL is unset, Celery is
disabled and the backend runs indexing/review tasks synchronously without startup errors.
"""

from __future__ import annotations

import os
from typing import Any

REDIS_URL = (os.getenv("REDIS_URL") or "").strip()
celery_app: Any = None

if REDIS_URL:
    try:
        from celery import Celery

        celery_app = Celery("codesarthi", broker=REDIS_URL, backend=REDIS_URL)
        # Upstash TLS URLs use rediss:// and benefit from lower polling overhead
        if REDIS_URL.startswith("rediss://"):
            celery_app.conf.update(broker_use_ssl={"ssl_cert_reqs": "CERT_REQUIRED"})
    except ImportError:  # pragma: no cover
        celery_app = None


if celery_app is not None:

    @celery_app.task(bind=True, name="codesarthi.index_repository")
    def index_repository_task(self: Any, repository_id: str, commit_sha: str) -> dict[str, Any]:
        return {"job_id": self.request.id, "repository_id": repository_id, "commit_sha": commit_sha, "status": "queued"}

    @celery_app.task(bind=True, name="codesarthi.run_pr_review")
    def run_pr_review_task(self: Any, pull_request_id: str, strategy: str = "combined") -> dict[str, Any]:
        return {"job_id": self.request.id, "pull_request_id": pull_request_id, "strategy": strategy, "status": "queued"}
