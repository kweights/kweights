"""Import jobs: download from Hugging Face, upload to a connection's bucket, verify.

JOB_WORKERS threads run the jobs. Jobs are saved in SQLite on the persistent volume
(DATA_DIR/kweights.db); Hugging Face tokens are kept in memory only, so after a restart an
interrupted job of a gated model asks for the token again.

A job stores the project, the connection name and the submitter's user name and groups,
never S3 keys. When it starts, the worker checks again that the submitter may still import
into the project, then reads the connection's keys afresh.

Per file: skip if already in the bucket with the right size, otherwise download (with resume)
to the staging volume, upload, compare sizes and delete the local copy. The staging volume
only has to hold the largest file of each running job.
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import logging
import queue
import shutil
import sqlite3
import threading
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from . import hf, metrics
from .catalog import check_folder
from .config import Settings
from .connections import Bucket
from .storage import METADATA_FILE
from .util import check_file_path, utc_now

log = logging.getLogger(__name__)

ACTIVE = {"queued", "running"}
STOPPED = {"failed", "cancelled", "interrupted"}
SAVE_EVERY = 5.0                       # seconds between progress saves of a running job
SCHEMA_VERSION = 1


class JobError(Exception):
    """An error with a message that can be shown to the user as is."""


class Shutdown(Exception):
    pass


class JobContext(Protocol):
    """What a worker needs from the rest of the app (called from worker threads)."""

    def open(self, namespace: str, connection: str) -> Bucket: ...
    def may_import(self, username: str, groups: list[str], namespace: str) -> bool: ...


class LoopBridge:
    """Runs the app's async connection and access code from worker threads."""

    def __init__(self, loop: asyncio.AbstractEventLoop,
                 open_bucket: Callable[[str, str], Awaitable[Bucket]],
                 may_import: Callable[[str, list[str], str], Awaitable[bool]],
                 timeout: float = 60.0):
        self.loop, self._open, self._may, self.timeout = loop, open_bucket, may_import, timeout

    def open(self, namespace: str, connection: str) -> Bucket:
        return asyncio.run_coroutine_threadsafe(self._open(namespace, connection), self.loop).result(self.timeout)

    def may_import(self, username: str, groups: list[str], namespace: str) -> bool:
        fut = asyncio.run_coroutine_threadsafe(self._may(username, groups, namespace), self.loop)
        return fut.result(self.timeout)


@dataclass
class FileTask:
    path: str
    size: int | None
    status: str = "pending"            # pending, downloading, uploading, done, skipped, failed
    downloaded: int = 0
    uploaded: int = 0


@dataclass
class Job:
    id: str
    namespace: str
    connection: str
    connection_display_name: str
    bucket: str
    repo_id: str
    revision: str
    prefix: str
    created_by: str
    created_at: str
    needs_token: bool
    files: list[FileTask]
    created_groups: list[str] = field(default_factory=list)
    state: str = "queued"
    message: str = "Waiting"
    error: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    check: dict | None = None

    @property
    def busy_key(self) -> tuple[str, str, str]:
        return (self.namespace, self.connection, self.prefix)

    @property
    def total(self) -> int:
        return sum(f.size or 0 for f in self.files)

    @property
    def done(self) -> int:
        return sum((f.size or f.downloaded) if f.status in ("done", "skipped") else f.downloaded
                   for f in self.files)

    @classmethod
    def from_dict(cls, d: dict) -> "Job":
        known = {f.name for f in dataclasses.fields(cls)}
        d = {k: v for k, v in d.items() if k in known}
        d["files"] = [FileTask(**f) for f in d.get("files", [])]
        return cls(**d)


class JobDB:
    """Jobs as JSON documents in SQLite, with the fields used for filtering as columns."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute("PRAGMA journal_mode=WAL")
            self.db.execute("PRAGMA synchronous=NORMAL")
            self.db.execute("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    namespace TEXT NOT NULL,
                    state TEXT NOT NULL,
                    data TEXT NOT NULL
                )""")
            self.db.execute("CREATE INDEX IF NOT EXISTS jobs_created ON jobs (created_at)")
            self.db.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def load(self) -> list[Job]:
        with self.lock:
            rows = self.db.execute("SELECT id, data FROM jobs ORDER BY created_at").fetchall()
        jobs = []
        for job_id, data in rows:
            try:
                jobs.append(Job.from_dict(json.loads(data)))
            except (ValueError, TypeError) as exc:
                log.error("skipping unreadable job %s: %s", job_id, exc)
        return jobs

    def save(self, job: Job) -> None:
        data = json.dumps(asdict(job))
        with self.lock:
            self.db.execute(
                "INSERT INTO jobs (id, created_at, created_by, namespace, state, data) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET state=excluded.state, data=excluded.data",
                (job.id, job.created_at, job.created_by, job.namespace, job.state, data))

    def delete(self, job_id: str) -> None:
        with self.lock:
            self.db.execute("DELETE FROM jobs WHERE id = ?", (job_id,))

    def close(self) -> None:
        with self.lock:
            self.db.close()


class JobManager:
    def __init__(self, settings: Settings, context: JobContext | None = None):
        self.settings = settings
        self.context = context
        self.db = JobDB(settings.db_file)
        self._jobs: dict[str, Job] = {}
        self._tokens: dict[str, str] = {}               # job id -> HF token, memory only
        self._cancel: dict[str, threading.Event] = {}
        self._rate: dict[str, deque] = {}               # job id -> (time, bytes) samples
        self._reserved: dict[str, int] = {}             # job id -> staging bytes still needed
        self._last_save: dict[str, float] = {}
        self._lock = threading.RLock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._threads: list[threading.Thread] = []
        self._shutdown = threading.Event()

    # ---- lifecycle ---------------------------------------------------------

    def start(self, context: JobContext | None = None) -> None:
        if context is not None:
            self.context = context
        if self.context is None:
            raise RuntimeError("JobManager needs a JobContext")
        self.settings.staging_dir.mkdir(parents=True, exist_ok=True)
        self._load()
        self._sweep_staging()
        self._shutdown.clear()
        for i in range(self.settings.job_workers):
            t = threading.Thread(target=self._worker, name=f"import-worker-{i}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self, timeout: float = 20.0) -> None:
        """Stop the workers: running jobs end as "interrupted" and can be resumed later."""
        self._shutdown.set()
        for _ in self._threads:
            self._queue.put(None)
        end = time.monotonic() + timeout
        for t in self._threads:
            t.join(max(0.1, end - time.monotonic()))
        self._threads.clear()

    def alive(self) -> bool:
        return bool(self._threads) and all(t.is_alive() for t in self._threads)

    def _load(self) -> None:
        for job in self.db.load():
            if job.state in ACTIVE:
                # The pod stopped while this job ran or waited.
                job.state, job.message = "interrupted", "Stopped by a restart: press Resume"
                for f in job.files:
                    if f.status in ("downloading", "uploading"):
                        f.status = "pending"
                self.db.save(job)
            self._jobs[job.id] = job

    def _sweep_staging(self) -> None:
        """Delete staging folders that belong to no job (e.g. after the job list was lost).

        Folders of failed or interrupted jobs are kept on purpose: Resume continues
        from the partial file instead of downloading it again.
        """
        for path in self.settings.staging_dir.iterdir():
            if path.name not in self._jobs:
                log.info("removing orphaned staging folder %s", path.name)
                shutil.rmtree(path, ignore_errors=True)

    def _save(self, job: Job, force: bool = True) -> None:
        now = time.monotonic()
        if not force and now - self._last_save.get(job.id, 0.0) < SAVE_EVERY:
            return
        with self._lock:
            if job.id not in self._jobs:              # removed meanwhile
                return
            self.db.save(job)
        self._last_save[job.id] = now

    # ---- public API --------------------------------------------------------

    def list(self, username: str | None = None, namespace: str | None = None) -> list[dict]:
        """Newest first. username: only that user's jobs (None: everyone's)."""
        with self._lock:
            jobs = [j for j in self._jobs.values()
                    if (username is None or j.created_by == username)
                    and (namespace is None or j.namespace == namespace)]
            jobs.sort(key=lambda j: j.created_at, reverse=True)
            return [self._view(j) for j in jobs]

    def get(self, job_id: str) -> Job:
        with self._lock:
            job = self._jobs.get(job_id)
        if not job:
            raise KeyError(job_id)
        return job

    def view(self, job_id: str) -> dict:
        with self._lock:
            return self._view(self.get(job_id))

    def count(self, state: str) -> int:
        with self._lock:
            return sum(1 for j in self._jobs.values() if j.state == state)

    def _busy_keys(self) -> set[tuple[str, str, str]]:
        return {j.busy_key for j in self._jobs.values() if j.state in ACTIVE}

    def busy_prefixes(self, namespace: str, connection: str) -> set[str]:
        with self._lock:
            return {p for ns, c, p in self._busy_keys() if (ns, c) == (namespace, connection)}

    def submit(self, *, namespace: str, connection: str, connection_display_name: str, bucket: str,
               repo_id: str, revision: str, prefix: str, files: list[dict], username: str,
               groups: list[str] | tuple[str, ...], token: str | None, needs_token: bool) -> dict:
        if not files:
            raise JobError("Select at least one file.")
        tasks: dict[str, FileTask] = {}
        for f in files:
            try:
                path = check_file_path(f["path"])
            except ValueError as exc:
                raise JobError(str(exc)) from exc
            size = f.get("size")
            if size is not None and (not isinstance(size, int) or size < 0):
                raise JobError(f"Invalid size for {path}.")
            tasks[path] = FileTask(path, size)
        with self._lock:
            if (namespace, connection, prefix) in self._busy_keys():
                raise JobError(f"An import into '{prefix}' is already running.")
            job = Job(
                id=uuid.uuid4().hex[:12], namespace=namespace, connection=connection,
                connection_display_name=connection_display_name, bucket=bucket,
                repo_id=repo_id, revision=revision, prefix=prefix,
                created_by=username, created_groups=list(groups), created_at=utc_now(),
                needs_token=needs_token, files=list(tasks.values()),
            )
            self._jobs[job.id] = job
            if token:
                self._tokens[job.id] = token
            self.db.save(job)
        self._queue.put(job.id)
        return self.view(job.id)

    def cancel(self, job_id: str) -> dict:
        job = self.get(job_id)
        with self._lock:
            if job.state == "queued":
                job.state, job.message, job.finished_at = "cancelled", "Cancelled", utc_now()
                metrics.JOBS_FINISHED.labels("cancelled").inc()
            elif job.state == "running":
                self._cancel.setdefault(job_id, threading.Event()).set()
                job.message = "Cancelling…"
        self._save(job)
        return self.view(job_id)

    def resume(self, job_id: str, token: str | None) -> dict:
        job = self.get(job_id)
        with self._lock:
            if job.state not in STOPPED:
                raise JobError("Only a stopped job can be resumed.")
            if job.busy_key in self._busy_keys():
                raise JobError(f"Another import into '{job.prefix}' is running.")
            if token:
                self._tokens[job_id] = token
            if job.needs_token and job_id not in self._tokens:
                raise JobError("This model needs a Hugging Face token: enter it to resume.")
            job.state, job.message, job.error, job.finished_at = "queued", "Waiting", None, None
            for f in job.files:
                if f.status == "failed":
                    f.status = "pending"
        self._save(job)
        self._queue.put(job_id)
        return self.view(job_id)

    def remove(self, job_id: str) -> None:
        job = self.get(job_id)
        with self._lock:
            if job.state in ACTIVE:
                raise JobError("Cancel the job before removing it.")
            self._jobs.pop(job_id, None)
            self._tokens.pop(job_id, None)
            self._last_save.pop(job_id, None)
            self.db.delete(job_id)
        shutil.rmtree(self.settings.staging_dir / job_id, ignore_errors=True)

    # ---- worker ------------------------------------------------------------

    def _worker(self) -> None:
        while not self._shutdown.is_set():
            job_id = self._queue.get()
            if job_id is None:
                break
            try:
                job = self.get(job_id)
            except KeyError:
                continue
            with self._lock:
                if job.state != "queued":
                    continue
                job.state, job.started_at, job.message = "running", utc_now(), "Starting"
                stop = self._cancel[job_id] = threading.Event()
            try:
                self._save(job)
                self._run(job, stop)
            except (hf.Cancelled, Shutdown):
                if self._shutdown.is_set():
                    self._finish(job, "interrupted", "Stopped by a restart: press Resume")
                else:
                    self._finish(job, "cancelled", "Cancelled")
            except (hf.HfError, JobError) as exc:
                self._finish(job, "failed", "Failed", str(exc))
            except Exception as exc:                       # keep the worker alive
                log.exception("job %s failed", job_id)
                self._finish(job, "failed", "Failed", f"{type(exc).__name__}: {exc}")
            finally:
                self._rate.pop(job_id, None)
                self._reserved.pop(job_id, None)
                self._cancel.pop(job_id, None)

    def _finish(self, job: Job, state: str, message: str, error: str | None = None) -> None:
        # Clean up first, so a job never shows "done" while its staging files still exist.
        if state in ("done", "cancelled"):
            shutil.rmtree(self.settings.staging_dir / job.id, ignore_errors=True)
        with self._lock:
            job.state, job.message, job.error, job.finished_at = state, message, error, utc_now()
            for f in job.files:
                if f.status in ("downloading", "uploading"):
                    f.status = "failed" if state == "failed" else "pending"
            if state == "done":
                self._tokens.pop(job.id, None)
        metrics.JOBS_FINISHED.labels(state).inc()
        log.info("job %s %s", job.id, state, extra={"job": job.id, "repo": job.repo_id,
                                                     "project": job.namespace, "error": error})
        self._save(job)

    def _open(self, job: Job) -> Bucket:
        assert self.context is not None
        job.message = "Checking access"
        try:
            allowed = self.context.may_import(job.created_by, job.created_groups, job.namespace)
        except Exception as exc:
            raise JobError(f"Could not check access to project '{job.namespace}': {exc}") from exc
        if not allowed:
            raise JobError(f"{job.created_by} may no longer import into project '{job.namespace}'.")
        try:
            return self.context.open(job.namespace, job.connection)
        except Exception as exc:
            raise JobError(f"Could not open connection '{job.connection}': {exc}") from exc

    def _run(self, job: Job, stop: threading.Event) -> None:
        def should_stop() -> bool:
            return stop.is_set() or self._shutdown.is_set()

        bucket = self._open(job)
        store = bucket.store
        token = self._tokens.get(job.id)
        staging = self.settings.staging_dir / job.id

        for ft in job.files:
            if ft.status in ("done", "skipped"):
                continue
            if should_stop():
                raise hf.Cancelled()
            key = f"{job.prefix}/{ft.path}"

            existing = store.object_size(key)
            if existing is not None and ft.size is not None and existing == ft.size:
                ft.status, ft.downloaded, ft.uploaded = "skipped", ft.size, ft.size
                metrics.FILES.labels("skipped").inc()
                self._save(job, force=False)
                continue

            local = staging / ft.path
            if ft.size is not None and local.exists() and local.stat().st_size == ft.size:
                # Downloaded before, but the upload failed: upload it again, do not re-download.
                size = ft.size
                ft.downloaded = size
            else:
                self._ensure_space(job, staging, ft)
                ft.status = "downloading"
                job.message = f"Downloading {ft.path}"

                def on_download(n: int, ft=ft) -> None:
                    ft.downloaded = n
                    self._sample(job)
                    self._save(job, force=False)

                size = hf.download_file(job.repo_id, job.revision, ft.path, local, ft.size,
                                        token, on_download, should_stop)
            if ft.size is not None and size != ft.size:
                raise JobError(f"{ft.path}: downloaded {size} bytes, expected {ft.size}.")
            ft.size = size

            ft.status, ft.uploaded = "uploading", 0
            job.message = f"Uploading {ft.path}"

            def on_upload(n: int, ft=ft) -> None:
                if should_stop():
                    raise hf.Cancelled()
                ft.uploaded = n

            store.upload(local, key, on_upload)
            remote = store.object_size(key)
            if remote != size:
                raise JobError(f"{ft.path}: bucket has {remote} bytes after upload, expected {size}.")
            local.unlink(missing_ok=True)
            self._reserved.pop(job.id, None)
            ft.status = "done"
            metrics.FILES.labels("uploaded").inc()
            metrics.BYTES_IMPORTED.inc(size)
            self._save(job)

        job.message = "Checking the model"
        self._save(job)
        store.write_json(f"{job.prefix}/{METADATA_FILE}", {
            "repo_id": job.repo_id,
            "revision": job.revision,
            "imported_by": job.created_by,
            "imported_at": utc_now(),
            "files": len(job.files),
            "bytes": job.total,
        })
        bucket.catalog.forget(job.prefix)
        folder = bucket.catalog.folder(job.prefix)
        if folder is None:
            job.check = {"status": "WARN", "issues": ["no files found in the bucket after the import"]}
        else:
            job.check = check_folder(folder, store.read) if folder.is_model else {
                "status": "WARN", "issues": ["no config.json or GGUF file: this folder cannot be served as a model"]}
        self._finish(job, "done", "Done")

    def _ensure_space(self, job: Job, staging: Path, ft: FileTask) -> None:
        """Refuse a download that cannot fit, counting what other running jobs still need."""
        if ft.size is None:
            return
        staging.mkdir(parents=True, exist_ok=True)
        part = staging / (ft.path + ".part")
        need = ft.size - (part.stat().st_size if part.exists() else 0)
        with self._lock:
            self._reserved.pop(job.id, None)
            others = sum(self._reserved.values())
            free = shutil.disk_usage(staging).free
            if free - self.settings.staging_headroom - others < need:
                raise JobError(
                    f"Not enough space on the staging volume for {ft.path} "
                    f"({need / 1e9:.1f} GB needed, {max(0, free - others) / 1e9:.1f} GB free "
                    "after other running imports). Enlarge the volume or wait for other imports."
                )
            self._reserved[job.id] = need

    # ---- progress ----------------------------------------------------------

    def _sample(self, job: Job) -> None:
        samples = self._rate.setdefault(job.id, deque(maxlen=60))
        now = time.monotonic()
        if not samples or now - samples[-1][0] >= 1:
            samples.append((now, job.done))

    def _view(self, job: Job) -> dict:
        d = asdict(job)
        d.pop("created_groups", None)
        d["total"], d["done"] = job.total, job.done
        speed = None
        samples = self._rate.get(job.id)
        if job.state == "running" and samples and len(samples) >= 2:
            (t0, b0), (t1, b1) = samples[max(0, len(samples) - 15)], samples[-1]
            if t1 > t0:
                speed = max(0.0, (b1 - b0) / (t1 - t0))
        d["speed"] = speed
        d["eta"] = (job.total - job.done) / speed if speed else None
        return d
