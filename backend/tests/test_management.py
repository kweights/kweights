import asyncio
import threading

import pytest
from fastapi.testclient import TestClient

from kweights.management import build_management_app
from kweights.util import combine_ca_files


@pytest.fixture
def loop():
    """An event loop running in a thread, like the app's loop next to the management thread."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    yield loop
    loop.call_soon_threadsafe(loop.stop)
    thread.join(5)
    loop.close()


def test_probes_and_metrics(loop):
    problems: list[str] = []

    async def readiness():
        return list(problems)

    client = TestClient(build_management_app(lambda: loop, readiness))
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").status_code == 200
    problems.append("job workers not running")
    r = client.get("/readyz")
    assert r.status_code == 503 and r.json()["problems"] == ["job workers not running"]
    assert "kweights_jobs_finished_total" in client.get("/metrics/").text


def test_stuck_or_stopped_app_fails(loop):
    async def slow():
        await asyncio.sleep(5)
        return []

    client = TestClient(build_management_app(lambda: loop, slow, timeout=0.1))
    assert client.get("/readyz").status_code == 503
    stopped = TestClient(build_management_app(lambda: None, slow))
    assert stopped.get("/healthz").status_code == 503


def test_ca_files_are_combined(tmp_path):
    a, b = tmp_path / "a.pem", tmp_path / "b.pem"
    a.write_text("-----BEGIN CERTIFICATE-----\nA\n-----END CERTIFICATE-----\n")
    b.write_text("-----BEGIN CERTIFICATE-----\nB\n-----END CERTIFICATE-----")
    assert combine_ca_files(None) is None
    assert combine_ca_files(str(a)) == str(a)
    assert combine_ca_files(f"{a},{tmp_path / 'missing.pem'}") == str(a)
    combined = combine_ca_files(f"{a}, {b}")
    text = open(combined).read()
    assert text.count("BEGIN CERTIFICATE") == 2 and text.endswith("-----END CERTIFICATE-----\n")
