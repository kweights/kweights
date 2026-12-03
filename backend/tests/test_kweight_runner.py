"""IMPORT_RUNNER=kweights: "Import" creates a KWeight; the Activity page shows KWeights."""

import base64

import pytest
from fastapi.testclient import TestClient
from test_api import ALICE, CAROL, MALLORY, ROOT, WRITE, as_user

from kweights import hf
from kweights.jobs import JobError
from kweights.main import create_app
from kweights.runners import ANN_RETRY, file_patterns, kweight_view

REPO = ["config.json", "tokenizer.json", "model.safetensors", "pytorch_model.bin", "README.md"]


@pytest.fixture
def setup(kube, s3, make_settings, monkeypatch):
    kube.add_project("team-a", "Team A")
    kube.add_s3_connection("team-a", "models-s3", bucket="models", display_name="Models")
    kube.grant("group:team-a-editors", "team-a", "edit")
    kube.grant("user:carol", "team-a", "admin")
    monkeypatch.setattr(hf, "list_repo",
                        lambda repo, rev, token: ("a" * 40, [{"path": p, "size": 10} for p in REPO]))
    settings = make_settings(AUTH_MODE="proxy", ADMIN_GROUPS="hub-admins", IMPORT_RUNNER="kweights")
    with TestClient(create_app(settings, kube=kube)) as client:
        yield client, kube


def start(client, files=("config.json", "tokenizer.json", "model.safetensors"), prefix="org/tiny",
          headers=ALICE, **extra):
    body = {"namespace": "team-a", "connection": "models-s3", "repo_id": "org/Tiny", "prefix": prefix,
            "files": [{"path": f, "size": 10} for f in files], **extra}
    return client.post("/api/jobs", json=body, headers={**headers, **WRITE})


def only_kweight(kube):
    (kw,) = kube.kweights.values()
    return kw


# ---- choosing include/exclude patterns ------------------------------------------

def test_default_selection_needs_no_patterns():
    assert file_patterns({"config.json", "tokenizer.json", "model.safetensors", "README.md"}, REPO) == ([], [])


def test_part_of_the_default_is_an_exclude():
    assert file_patterns({"config.json", "model.safetensors", "tokenizer.json"}, REPO) == ([], ["README.md"])


def test_other_selections_are_exact_includes_with_glob_characters_escaped():
    listing = ["config.json", "model.safetensors", "weights[1].bin", "a*b.bin"]
    inc, exc = file_patterns({"weights[1].bin", "a*b.bin"}, listing)
    assert inc == ["a[*]b.bin", "weights[[]1].bin"] and exc == []
    assert hf.select_files(listing, None, inc, exc) == {"weights[1].bin", "a*b.bin"}


def test_large_selections_exclude_the_rest():
    listing = [f"model-{i:05d}.safetensors" for i in range(200)] + ["notes.txt", "extra.bin"]
    selected = set(listing) - {"notes.txt", "extra.bin"}
    inc, exc = file_patterns(selected, listing + ["config.json"])
    assert len(inc) <= 64 and len(exc) <= 64
    assert hf.select_files(listing + ["config.json"], None, inc, exc) == selected


def test_impossible_selections_are_refused():
    listing = [f"f{i}.bin" for i in range(300)]
    with pytest.raises(JobError, match="patterns"):
        file_patterns({f"f{i}.bin" for i in range(0, 300, 2)}, listing)
    with pytest.raises(JobError, match="Not in the repository"):
        file_patterns({"missing.bin"}, listing)


# ---- the API ----------------------------------------------------------------------

def test_import_creates_a_kweight(setup):
    client, kube = setup
    r = start(client)
    assert r.status_code == 201, r.text
    job = r.json()
    kw = only_kweight(kube)
    md, spec = kw["metadata"], kw["spec"]
    assert job["id"] == f"team-a.{md['name']}" and md["name"].startswith("tiny-")
    assert md["annotations"]["kweights.github.io/created-by"] == "alice"
    assert spec["target"] == {"s3": {"connection": "models-s3", "path": "org/tiny"}}
    assert spec["source"]["huggingFace"] == {"repo": "org/Tiny", "revision": "main", "exclude": ["README.md"]}
    assert spec["suspend"] is False
    assert job["state"] == "queued" and [f["path"] for f in job["files"]] == sorted(
        ["config.json", "tokenizer.json", "model.safetensors"])
    assert client.get("/api/config", headers=ALICE).json()["import_runner"] == "kweights"


def test_token_goes_into_a_secret_owned_by_the_kweight(setup):
    client, kube = setup
    assert start(client, token="hf_secret", needs_token=True).status_code == 201
    kw = only_kweight(kube)
    name, uid = kw["metadata"]["name"], kw["metadata"]["uid"]
    secret = kube.secrets[("team-a", f"{name}-hf-token")]
    assert base64.b64decode(secret["data"]["token"]).decode() == "hf_secret"
    assert secret["metadata"]["ownerReferences"][0]["uid"] == uid
    assert kw["spec"]["source"]["huggingFace"]["tokenSecretRef"] == {"name": f"{name}-hf-token", "key": "token"}
    assert kw["spec"]["suspend"] is False                   # started once the Secret exists
    assert "hf_secret" not in str(kw)


def test_progress_and_result_come_from_the_status(setup):
    client, kube = setup
    job_id = start(client).json()["id"]
    kw = only_kweight(kube)
    kw["status"] = {"phase": "Downloading", "message": "Downloading model.safetensors",
                    "files": {"total": 3, "done": 1}, "bytes": {"total": 30, "done": 15}}
    job = client.get(f"/api/jobs/{job_id}", headers=ALICE).json()
    assert job["state"] == "running" and job["done"] == 15 and job["total"] == 30
    assert [f["status"] for f in job["files"]] == ["done", "downloading", "pending"]

    kw["status"].update(phase="Ready", message="Imported and verified", check={"status": "OK", "issues": []},
                        storageUri="s3://models/org/tiny", resolvedRevision="a" * 40)
    job = client.get(f"/api/jobs/{job_id}", headers=ALICE).json()
    assert job["state"] == "done" and job["check"]["status"] == "OK" and job["bucket"] == "models"
    assert job["revision"] == "a" * 40 and job["done"] == job["total"]


def test_visibility_follows_owner_and_admins(setup):
    client, _ = setup
    job_id = start(client).json()["id"]
    assert [j["id"] for j in client.get("/api/jobs", headers=ALICE).json()] == [job_id]
    assert client.get("/api/jobs", headers=CAROL).json() == []
    assert client.get(f"/api/jobs/{job_id}", headers=CAROL).status_code == 404
    assert client.get(f"/api/jobs/{job_id}", headers=MALLORY).status_code == 404
    assert client.get(f"/api/jobs/{job_id}", headers=ROOT).status_code == 200
    assert client.get("/api/jobs/no-dot", headers=ALICE).status_code == 404


def test_cancel_resume_and_remove(setup):
    client, kube = setup
    job_id = start(client).json()["id"]
    kw = only_kweight(kube)
    assert client.delete(f"/api/jobs/{job_id}", headers={**ALICE, **WRITE}).status_code == 400   # active

    r = client.post(f"/api/jobs/{job_id}/cancel", headers={**ALICE, **WRITE})
    assert r.json()["state"] == "cancelled" and kw["spec"]["suspend"] is True

    r = client.post(f"/api/jobs/{job_id}/resume", json={}, headers={**ALICE, **WRITE})
    assert r.status_code == 200 and kw["spec"]["suspend"] is False
    assert kw["metadata"]["annotations"][ANN_RETRY]

    kw["status"] = {"phase": "Failed", "message": "boom"}
    first = kw["metadata"]["annotations"][ANN_RETRY]
    assert client.post(f"/api/jobs/{job_id}/resume", json={}, headers={**ALICE, **WRITE}).status_code == 200
    assert kw["metadata"]["annotations"][ANN_RETRY] != first     # a new value retries the failed Job

    assert client.delete(f"/api/jobs/{job_id}", headers={**ALICE, **WRITE}).status_code == 204
    assert kube.kweights == {}


def test_resume_with_a_new_token_updates_the_secret(setup):
    client, kube = setup
    job_id = start(client, token="old", needs_token=True).json()["id"]
    kw = only_kweight(kube)
    kw["status"] = {"phase": "Failed", "message": "401"}
    r = client.post(f"/api/jobs/{job_id}/resume", json={"token": "new"}, headers={**ALICE, **WRITE})
    assert r.status_code == 200
    secret = kube.secrets[("team-a", f"{kw['metadata']['name']}-hf-token")]
    assert base64.b64decode(secret["data"]["token"]).decode() == "new"


def test_busy_folder_and_missing_rights(setup):
    client, kube = setup
    assert start(client).status_code == 201
    r = start(client)
    assert r.status_code == 400 and "already running" in r.json()["detail"]

    kube.rules.discard(("group:team-a-editors", "create", "kweights", "team-a"))
    r = start(client, prefix="org/other", headers=as_user("alice", "team-a-editors", "fresh"))
    assert r.status_code == 403 and "KWeights" in r.json()["detail"]


def test_token_required_when_the_model_is_gated(setup):
    client, _ = setup
    r = start(client, needs_token=True)
    assert r.status_code == 400 and "token" in r.json()["detail"]


def test_view_of_a_kweight_made_with_kubectl():
    view = kweight_view({"metadata": {"namespace": "ns", "name": "m", "creationTimestamp": "t"},
                         "spec": {"source": {"huggingFace": {"repo": "o/m"}},
                                  "target": {"pvc": {"claimName": "c", "path": "m"}}}})
    assert view["state"] == "queued" and view["created_by"] == "" and view["files"] == []


def test_kweights_runner_needs_kubernetes_connections(make_settings):
    with pytest.raises(RuntimeError, match="IMPORT_RUNNER=kweights"):
        make_settings(IMPORT_RUNNER="kweights", CONNECTIONS_SOURCE="static", S3_ENDPOINT="http://x",
                      BUCKET_NAME="b", AWS_ACCESS_KEY_ID="k", AWS_SECRET_ACCESS_KEY="s").validate()


# ---- PVC targets ---------------------------------------------------------------------

def start_pvc(client, pvc="models-pvc", prefix="tiny", headers=ALICE):
    body = {"namespace": "team-a", "pvc": pvc, "repo_id": "org/Tiny", "prefix": prefix,
            "files": [{"path": f, "size": 10} for f in ("config.json", "tokenizer.json", "model.safetensors")]}
    return client.post("/api/jobs", json=body, headers={**headers, **WRITE})


def test_pvcs_are_listed_with_their_state(setup):
    client, kube = setup
    kube.add_pvc("team-a", "models-pvc", "50Gi", {"openshift.io/display-name": "Models"})
    kube.add_pvc("team-a", "taken", annotations={"kweights.github.io/kweight": "other",
                                                 "dashboard.opendatahub.io/model-path": "llama"})
    pvcs = client.get("/api/projects/team-a/pvcs", headers=ALICE).json()
    assert [(p["name"], p["usable"], p["size"]) for p in pvcs] == [
        ("models-pvc", True, "50Gi"), ("taken", False, "20Gi")]
    assert pvcs[0]["display_name"] == "Models" and "other" in pvcs[1]["problem"]
    assert pvcs[1]["model_path"] == "llama"
    assert client.get("/api/projects/team-a/pvcs", headers=MALLORY).status_code == 403


def test_kweights_own_pvcs_are_not_targets(setup):
    client, kube = setup
    kube.add_pvc("team-a", "models-pvc")
    kube.add_pvc("team-a", "kweights-data")
    kube.pvcs[("team-a", "kweights-data")]["metadata"]["labels"] = {"app.kubernetes.io/part-of": "kweights"}
    kube.add_pvc("team-a", "importer-pod-staging")
    kube.pvcs[("team-a", "importer-pod-staging")]["metadata"]["ownerReferences"] = [{"kind": "Pod", "name": "x"}]
    pvcs = client.get("/api/projects/team-a/pvcs", headers=ALICE).json()
    assert [p["name"] for p in pvcs] == ["models-pvc"]
    assert "not found" in start_pvc(client, pvc="kweights-data").json()["detail"]


def test_import_into_a_pvc(setup):
    client, kube = setup
    kube.add_pvc("team-a", "models-pvc")
    r = start_pvc(client)
    assert r.status_code == 201, r.text
    kw = only_kweight(kube)
    assert kw["spec"]["target"] == {"pvc": {"claimName": "models-pvc", "path": "tiny"}}
    job = r.json()
    assert job["pvc"] == "models-pvc" and job["prefix"] == "tiny" and job["connection_display_name"] == "PVC models-pvc"


def test_pvc_import_is_refused_when_missing_or_in_use(setup):
    client, kube = setup
    kube.add_pvc("team-a", "taken", annotations={"kweights.github.io/kweight": "other"})
    assert "not found" in start_pvc(client, pvc="nope").json()["detail"]
    r = start_pvc(client, pvc="taken")
    assert r.status_code == 400 and "one model per PVC" in r.json()["detail"]


def test_connection_or_pvc_but_not_both(setup):
    client, kube = setup
    kube.add_pvc("team-a", "models-pvc")
    body = {"namespace": "team-a", "pvc": "models-pvc", "connection": "models-s3", "repo_id": "org/Tiny",
            "prefix": "tiny", "files": [{"path": "config.json", "size": 10}]}
    assert client.post("/api/jobs", json=body, headers={**ALICE, **WRITE}).status_code == 400


def test_a_refused_kweight_gives_a_clear_message(setup, monkeypatch):
    client, kube = setup
    from kweights.kube import KubeError

    async def refuse(namespace, body):
        raise KubeError("POST ...: HTTP 422 spec.target.s3.path: Invalid value", 422)

    monkeypatch.setattr(kube, "create_kweight", refuse)
    r = start(client)
    assert r.status_code == 400 and "refused the KWeight" in r.json()["detail"]
