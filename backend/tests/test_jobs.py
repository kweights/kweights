"""Import jobs against a mocked S3 (moto) with the Hugging Face download faked."""

import threading
import time

import pytest
from conftest import FILES, S3_ENDPOINT, fake_download

from kweights import hf
from kweights.catalog import Catalog
from kweights.connections import Bucket, Connection
from kweights.jobs import JobError, JobManager
from kweights.storage import ModelStore


class FakeContext:
    """Connections "p/c1" -> bucket models, "p/c2" -> bucket other; access from a set."""

    def __init__(self):
        self.allowed = {("dev", "p")}
        self.buckets = {}
        for name, bucket in (("c1", "models"), ("c2", "other")):
            conn = Connection("p", name, name.upper(), "", S3_ENDPOINT, bucket, "us-east-1", "1")
            store = ModelStore(S3_ENDPOINT, bucket, "k", "s")
            self.buckets[name] = Bucket(conn, store, Catalog(store))

    def open(self, namespace, connection):
        return self.buckets[connection]

    def may_import(self, username, groups, namespace):
        return (username, namespace) in self.allowed


def submit(jobs, files=None, prefix="tiny", connection="c1", user="dev", token=None, needs_token=False):
    files = files if files is not None else [{"path": p, "size": len(b)} for p, b in FILES.items()]
    return jobs.submit(namespace="p", connection=connection, connection_display_name=connection.upper(),
                       bucket="models", repo_id="org/tiny", revision="main", prefix=prefix, files=files,
                       username=user, groups=["team"], token=token, needs_token=needs_token)


def wait(jobs, job_id, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        view = jobs.view(job_id)
        if view["state"] not in ("queued", "running"):
            return view
        time.sleep(0.02)
    raise AssertionError(f"job did not finish: {jobs.view(job_id)}")


@pytest.fixture
def env(s3, fake_hf, make_settings):
    settings = make_settings(JOB_WORKERS="2")
    ctx = FakeContext()
    jobs = JobManager(settings, ctx)
    jobs.start()
    yield settings, ctx, jobs
    jobs.stop()


def test_import_uploads_verifies_and_cleans_up(env):
    settings, ctx, jobs = env
    store = ctx.buckets["c1"].store
    job = submit(jobs)
    view = wait(jobs, job["id"])

    assert view["state"] == "done", view
    assert view["done"] == view["total"] == sum(len(b) for b in FILES.values())
    keys = {o.key for o in store.list_objects("tiny/")}
    assert keys == {"tiny/config.json", "tiny/tokenizer.json", "tiny/model.bin", "tiny/.kweights.json"}
    assert store.read_json("tiny/.kweights.json")["repo_id"] == "org/tiny"
    assert view["check"]["status"] == "OK"
    assert "created_groups" not in view                       # groups are stored, not shown
    assert not (settings.staging_dir / job["id"]).exists()

    # A second import of the same files skips them all.
    again = wait(jobs, submit(jobs)["id"])
    assert all(f["status"] == "skipped" for f in again["files"])

    assert store.delete_prefix("tiny") == 4
    assert not store.prefix_exists("tiny")


def test_nested_prefix(env):
    _, ctx, jobs = env
    view = wait(jobs, submit(jobs, prefix="team-a/llm/tiny")["id"])
    assert view["state"] == "done"
    assert ctx.buckets["c1"].store.prefix_exists("team-a/llm/tiny")


def test_jobs_survive_a_restart_as_interrupted(env, make_settings):
    settings, ctx, jobs = env
    jobs.stop()
    # Persist a job in "queued" state, as if the pod died before it ran.
    paused = JobManager(settings, ctx)                      # not started: nothing runs
    job = submit(paused, token="hf_secret", needs_token=True)
    paused.db.close()

    fresh = JobManager(settings, ctx)
    fresh._load()
    view = fresh.view(job["id"])
    assert view["state"] == "interrupted"
    assert fresh.get(job["id"]).created_groups == ["team"]  # identity kept for the access re-check
    with pytest.raises(JobError, match="token"):            # tokens are never saved
        fresh.resume(job["id"], None)


def test_failed_upload_is_retried_without_new_download(env, monkeypatch):
    settings, ctx, jobs = env
    store = ctx.buckets["c1"].store
    calls = {"download": 0, "upload": 0}
    real_upload = store.upload

    def counting_download(*args, **kwargs):
        calls["download"] += 1
        return fake_download(*args, **kwargs)

    def flaky_upload(path, key, on_progress=None):
        calls["upload"] += 1
        if calls["upload"] == 1:
            raise RuntimeError("S3 unavailable")
        return real_upload(path, key, on_progress)

    monkeypatch.setattr(hf, "download_file", counting_download)
    monkeypatch.setattr(store, "upload", flaky_upload)
    job = submit(jobs, files=[{"path": "model.bin", "size": 1000}], prefix="m")
    failed = wait(jobs, job["id"])
    assert failed["state"] == "failed" and "S3 unavailable" in failed["error"]
    assert (settings.staging_dir / job["id"] / "model.bin").exists()      # kept for Resume

    jobs.resume(job["id"], None)
    view = wait(jobs, job["id"])
    assert view["state"] == "done"
    assert calls["download"] == 1                                         # not downloaded twice
    assert not (settings.staging_dir / job["id"]).exists()


def test_busy_key_is_per_connection(env, monkeypatch):
    _, ctx, jobs = env
    gate = threading.Event()

    def slow(*args, **kwargs):
        gate.wait(5)
        return fake_download(*args, **kwargs)

    monkeypatch.setattr(hf, "download_file", slow)
    first = submit(jobs, prefix="m")
    with pytest.raises(JobError, match="already running"):
        submit(jobs, prefix="m")
    other = submit(jobs, prefix="m", connection="c2")                 # same folder, other bucket: fine
    assert jobs.busy_prefixes("p", "c1") == {"m"}
    gate.set()
    assert wait(jobs, first["id"])["state"] == "done"
    assert wait(jobs, other["id"])["state"] == "done"
    assert jobs.busy_prefixes("p", "c1") == set()


def test_access_is_checked_again_when_the_job_starts(env):
    _, ctx, jobs = env
    ctx.allowed.clear()                                               # edit role removed after submit
    view = wait(jobs, submit(jobs)["id"])
    assert view["state"] == "failed"
    assert "may no longer import" in view["error"]
    assert not ctx.buckets["c1"].store.prefix_exists("tiny")


@pytest.mark.parametrize("path", ["../etc/passwd", "/abs", "a//b", "a/./b", "a\\b", ""])
def test_unsafe_file_paths_are_refused(env, path):
    _, _, jobs = env
    with pytest.raises(JobError):
        submit(jobs, files=[{"path": path, "size": 1}])


def test_cancel_and_remove(env, monkeypatch):
    settings, _, jobs = env
    started = threading.Event()

    def endless(repo_id, revision, filename, dest, expected_size, token, on_progress, should_stop):
        started.set()
        while not should_stop():
            time.sleep(0.01)
        raise hf.Cancelled()

    monkeypatch.setattr(hf, "download_file", endless)
    job = submit(jobs)
    assert started.wait(5)
    with pytest.raises(JobError, match="Cancel"):
        jobs.remove(job["id"])
    jobs.cancel(job["id"])
    assert wait(jobs, job["id"])["state"] == "cancelled"
    jobs.remove(job["id"])
    assert jobs.list() == []
    assert JobManager(settings, None).db.load() == []                  # gone from SQLite too


def test_shutdown_marks_running_jobs_interrupted(env, monkeypatch):
    _, _, jobs = env
    started = threading.Event()

    def endless(repo_id, revision, filename, dest, expected_size, token, on_progress, should_stop):
        started.set()
        while not should_stop():
            time.sleep(0.01)
        raise hf.Cancelled()

    monkeypatch.setattr(hf, "download_file", endless)
    job = submit(jobs)
    assert started.wait(5)
    jobs.stop()
    assert jobs.view(job["id"])["state"] == "interrupted"


def test_workers_run_jobs_in_parallel(env, monkeypatch):
    _, _, jobs = env
    running = set()
    both = threading.Event()
    lock = threading.Lock()

    def meet(repo_id, revision, filename, dest, *args):
        with lock:
            running.add(threading.current_thread().name)
            if len(running) == 2:
                both.set()
        both.wait(5)
        return fake_download(repo_id, revision, filename, dest, *args)

    monkeypatch.setattr(hf, "download_file", meet)
    a, b = submit(jobs, prefix="a"), submit(jobs, prefix="b")
    assert wait(jobs, a["id"])["state"] == "done" and wait(jobs, b["id"])["state"] == "done"
    assert both.is_set()                                               # two workers at the same time


def test_list_filters_by_user_and_project(env):
    _, _, jobs = env
    mine = wait(jobs, submit(jobs, prefix="a")["id"])
    wait(jobs, submit(jobs, prefix="b", user="someone")["id"])
    assert [j["id"] for j in jobs.list(username="dev")] == [mine["id"]]
    assert len(jobs.list()) == 2
    assert jobs.list(namespace="elsewhere") == []


def test_orphaned_staging_folders_are_removed(env, make_settings):
    settings, ctx, _ = env
    orphan = settings.staging_dir / "nojob"
    orphan.mkdir(parents=True)
    (orphan / "x.part").write_bytes(b"x")
    fresh = JobManager(settings, ctx)
    fresh._load()
    fresh._sweep_staging()
    assert not orphan.exists()


def test_source_of_lab_imports_is_still_read(env):
    _, ctx, _ = env
    bucket = ctx.buckets["c1"]
    bucket.store.write_json("old/config.json", {})
    bucket.store.write_json("old/.model-hub.json", {"repo_id": "org/old", "imported_by": "lab"})
    [folder] = [f for f in bucket.catalog.folders() if f.prefix == "old"]
    assert bucket.catalog.summary(folder, set())["source"]["repo_id"] == "org/old"
