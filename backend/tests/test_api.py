"""The whole app through HTTP: proxy sign-in headers, RBAC from a fake Kubernetes API, moto S3."""

import time

import pytest
from fastapi.testclient import TestClient

from kweights.kube import KubeError
from kweights.main import create_app

WRITE = {"X-Kweights": "1"}


def as_user(name, *groups):
    return {"X-Forwarded-User": name, "X-Forwarded-Groups": ",".join(groups)}


ALICE = as_user("alice", "team-a-editors")          # edit in team-a
CAROL = as_user("carol")                            # admin of team-a
MALLORY = as_user("mallory")                        # no project
ROOT = as_user("root", "hub-admins")                # ADMIN_GROUPS, no project role


@pytest.fixture
def setup(kube, s3, fake_hf, make_settings, tmp_path):
    kube.add_project("team-a", "Team A")
    kube.add_project("team-b", "Team B")
    kube.add_s3_connection("team-a", "models-s3", bucket="models", display_name="Models")
    kube.add_secret("team-a", "web", {"URI": "https://x"}, {"opendatahub.io/connection-type-ref": "uri-v1"})
    kube.add_s3_connection("team-b", "other-s3", bucket="other")
    kube.grant("group:team-a-editors", "team-a", "edit")
    kube.grant("user:carol", "team-a", "admin")

    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<html>app</html>")
    (static / "assets" / "main.abc123.js").write_text("console.log(1);" * 200)
    (tmp_path / "secret.txt").write_text("do not serve")

    settings = make_settings(AUTH_MODE="proxy", ADMIN_GROUPS="hub-admins", JOB_WORKERS="1")
    app = create_app(settings, kube=kube)
    with TestClient(app) as client:
        yield client, kube


def wait_job(client, job_id, headers, timeout=10):
    end = time.time() + timeout
    while time.time() < end:
        job = client.get(f"/api/jobs/{job_id}", headers=headers).json()
        if job["state"] not in ("queued", "running"):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def start_import(client, headers=ALICE, prefix="tiny", namespace="team-a", connection="models-s3"):
    files = [{"path": "config.json", "size": 2}, {"path": "tokenizer.json", "size": 2},
             {"path": "model.bin", "size": 1000}]
    body = {"namespace": namespace, "connection": connection, "repo_id": "https://huggingface.co/org/Tiny",
            "prefix": prefix, "files": files}
    return client.post("/api/jobs", json=body, headers={**headers, **WRITE})


# ---- sign-in and page ------------------------------------------------------

def test_not_signed_in(setup):
    client, _ = setup
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/projects").status_code == 401
    page = client.get("/")
    assert page.status_code == 401 and "Not signed in" in page.text


def test_page_and_assets(setup):
    client, _ = setup
    page = client.get("/models/team-a", headers=ALICE)                # client-side route
    assert page.text == "<html>app</html>" and page.headers["cache-control"] == "no-store"
    asset = client.get("/assets/main.abc123.js")
    assert asset.status_code == 200 and "immutable" in asset.headers["cache-control"]
    gz = client.get("/assets/main.abc123.js", headers={"Accept-Encoding": "gzip"})
    assert gz.headers.get("content-encoding") == "gzip"
    assert client.get("/assets/missing.js").status_code == 404
    assert client.get("/../secret.txt").status_code in (400, 404)
    assert "do not serve" not in client.get("/assets/..%2f..%2fsecret.txt", headers=ALICE).text
    assert client.get("/api/nothing", headers=ALICE).status_code == 404


def test_security_headers_and_probes(setup):
    client, _ = setup
    r = client.get("/healthz")
    assert r.json() == {"status": "ok"}
    assert "frame-ancestors 'none'" in r.headers["content-security-policy"]
    assert r.headers["x-content-type-options"] == "nosniff"
    assert client.get("/readyz").json() == {"status": "ok"}


def test_me_and_config(setup):
    client, _ = setup
    me = client.get("/api/me", headers=ROOT).json()
    assert me["username"] == "root" and me["is_admin"] is True
    cfg = client.get("/api/config", headers=ALICE).json()
    assert cfg["auth_mode"] == "proxy" and cfg["connections_source"] == "kubernetes"


def test_writes_need_the_csrf_header(setup):
    client, _ = setup
    r = client.post("/api/jobs", json={}, headers=ALICE)
    assert r.status_code == 400 and "X-Kweights" in r.json()["detail"]


# ---- projects and connections ---------------------------------------------

def test_projects_follow_rbac(setup):
    client, _ = setup
    assert client.get("/api/projects", headers=ALICE).json() == [
        {"name": "team-a", "display_name": "Team A", "description": "", "can_import": True, "can_delete": False}]
    assert client.get("/api/projects", headers=CAROL).json()[0]["can_delete"] is True
    assert client.get("/api/projects", headers=MALLORY).json() == []
    assert client.get("/api/projects", headers=ROOT).json() == []      # ADMIN_GROUPS is not project access


def test_connections_are_listed_without_keys(setup):
    client, _ = setup
    r = client.get("/api/projects/team-a/connections", headers=ALICE)
    assert r.status_code == 200
    [conn] = r.json()                                                  # the uri-v1 connection is left out
    assert conn["id"] == "team-a/models-s3" and conn["bucket"] == "models" and conn["usable"]
    assert "secret" not in r.text and "AWS_" not in r.text
    assert client.get("/api/projects/team-b/connections", headers=ALICE).status_code == 403
    assert client.get("/api/connections/team-b/other-s3/models", headers=ALICE).status_code == 403


def test_names_are_validated_before_reaching_kubernetes(setup):
    client, _ = setup
    assert client.get("/api/projects/Team_A/connections", headers=ALICE).status_code == 400
    assert client.get("/api/connections/team-a/..secret/models", headers=ALICE).status_code == 400
    assert client.get("/api/connections/team-a/missing/models", headers=ALICE).status_code == 404


def test_kubernetes_errors_answer_503(setup):
    client, kube = setup

    async def broken(selector):
        raise KubeError("GET /api/v1/namespaces: HTTP 500")

    kube.list_namespaces = broken
    r = client.get("/api/projects", headers=ALICE)
    assert r.status_code == 503 and "HTTP 500" not in r.text


# ---- import, models, delete -----------------------------------------------

def test_import_then_browse_then_delete(setup):
    client, _ = setup
    r = start_import(client)
    assert r.status_code == 201, r.text
    job = wait_job(client, r.json()["id"], ALICE)
    assert job["state"] == "done", job
    assert job["repo_id"] == "org/Tiny" and job["connection_display_name"] == "Models"

    prefix = client.get("/api/connections/team-a/models-s3/prefix", params={"path": "tiny"}, headers=ALICE).json()
    assert prefix == {"prefix": "tiny", "exists": True, "busy": False}

    models = client.get("/api/connections/team-a/models-s3/models", headers=ALICE).json()
    assert models["can_delete"] is False and models["truncated"] is False
    [item] = models["items"]
    assert item["prefix"] == "tiny" and item["status"] == "OK" and item["source"]["imported_by"] == "alice"

    detail = client.get("/api/connections/team-a/models-s3/model", params={"prefix": "tiny"}, headers=ALICE).json()
    assert {f["path"] for f in detail["files"]} >= {"config.json", "model.bin"}
    assert detail["deploy"] == {"project": "team-a", "connection": "Models", "path": "tiny/"}

    check = client.post("/api/connections/team-a/models-s3/model/check", params={"prefix": "tiny"},
                        headers={**ALICE, **WRITE})
    assert check.json()["status"] == "OK"

    url = "/api/connections/team-a/models-s3/model"
    denied = client.delete(url, params={"prefix": "tiny"}, headers={**ALICE, **WRITE})
    assert denied.status_code == 403
    deleted = client.delete(url, params={"prefix": "tiny"}, headers={**CAROL, **WRITE})
    assert deleted.json() == {"deleted": 4}
    assert client.get(url, params={"prefix": "tiny"}, headers=ALICE).status_code == 404


def test_import_needs_project_access(setup):
    client, _ = setup
    assert start_import(client, headers=MALLORY).status_code == 403
    assert start_import(client, namespace="team-b", connection="other-s3").status_code == 403
    bad = start_import(client, prefix="../escape")
    assert bad.status_code == 400


def test_jobs_are_private_to_their_owner(setup):
    client, _ = setup
    job_id = start_import(client).json()["id"]
    wait_job(client, job_id, ALICE)
    assert [j["id"] for j in client.get("/api/jobs", headers=ALICE).json()] == [job_id]
    assert client.get("/api/jobs", headers=CAROL).json() == []
    assert client.get(f"/api/jobs/{job_id}", headers=CAROL).status_code == 404
    assert client.delete(f"/api/jobs/{job_id}", headers={**CAROL, **WRITE}).status_code == 404
    assert [j["id"] for j in client.get("/api/jobs", headers=ROOT).json()] == [job_id]   # admins see all
    assert client.delete(f"/api/jobs/{job_id}", headers={**ROOT, **WRITE}).status_code == 204
    assert client.get("/api/jobs", headers=ALICE).json() == []


def test_allowed_groups(kube, s3, make_settings):
    settings = make_settings(AUTH_MODE="proxy", ALLOWED_GROUPS="ai-users")
    with TestClient(create_app(settings, kube=kube)) as client:
        me = client.get("/api/me", headers=MALLORY)
        assert me.status_code == 200 and me.json()["allowed"] is False   # so the page can explain
        assert client.get("/api/projects", headers=MALLORY).status_code == 403
        assert client.get("/api/projects", headers=as_user("u", "ai-users")).status_code == 200


def test_static_connection_mode(s3, fake_hf, make_settings):
    settings = make_settings(AUTH_MODE="proxy", CONNECTIONS_SOURCE="static", S3_ENDPOINT="https://s3.amazonaws.com",
                             BUCKET_NAME="models", AWS_ACCESS_KEY_ID="k", AWS_SECRET_ACCESS_KEY="s",
                             ADMIN_GROUPS="hub-admins")
    with TestClient(create_app(settings)) as client:
        [project] = client.get("/api/projects", headers=MALLORY).json()
        assert project["name"] == "static" and project["can_delete"] is False
        [conn] = client.get("/api/projects/static/connections", headers=MALLORY).json()
        r = start_import(client, headers=MALLORY, namespace="static", connection=conn["name"])
        assert wait_job(client, r.json()["id"], MALLORY)["state"] == "done"
        url = f"/api/connections/static/{conn['name']}/model"
        assert client.delete(url, params={"prefix": "tiny"}, headers={**MALLORY, **WRITE}).status_code == 403
        assert client.delete(url, params={"prefix": "tiny"}, headers={**ROOT, **WRITE}).status_code == 200


def test_pvcs_need_the_operator(setup):
    client, _ = setup
    assert client.get("/api/projects/team-a/pvcs", headers=ALICE).status_code == 404
    body = {"namespace": "team-a", "pvc": "x", "repo_id": "org/Tiny", "prefix": "tiny",
            "files": [{"path": "config.json", "size": 2}]}
    r = client.post("/api/jobs", json=body, headers={**ALICE, **WRITE})
    assert r.status_code == 400 and "operator" in r.json()["detail"]
