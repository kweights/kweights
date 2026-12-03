"""Prometheus metrics. They are served on the management port (management.py)."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from prometheus_client import Counter, Gauge

if TYPE_CHECKING:
    from .jobs import JobManager

log = logging.getLogger(__name__)

JOBS_FINISHED = Counter("kweights_jobs_finished", "Import jobs that ended, by final state", ["state"])
FILES = Counter("kweights_files", "Files handled by import jobs, by result", ["result"])
BYTES_IMPORTED = Counter("kweights_imported_bytes", "Bytes uploaded to S3 by import jobs")
JOBS = Gauge("kweights_jobs", "Import jobs by current state", ["state"])


def track_jobs(jobs: "JobManager") -> None:
    for state in ("queued", "running"):
        JOBS.labels(state).set_function(lambda s=state: jobs.count(s))

