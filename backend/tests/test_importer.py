"""The import command that runs in a KWeight's Job (kweights.importer)."""

import json
import struct
import threading

import pytest
from conftest import S3_ENDPOINT

from kweights import hf, importer
from kweights.importer import EXIT_CHECK_FAILED, EXIT_FAILED, EXIT_OK, EXIT_STOPPED, Importer, Reporter, Spec

SHA = "a" * 40


def safetensors(n_floats: int = 2, truncate: int = 0) -> bytes:
    header = json.dumps({"w": {"dtype": "F32", "shape": [n_floats], "data_offsets": [0, 4 * n_floats]}}).encode()
    data = struct.pack("<Q", len(header)) + header + b"\0" * (4 * n_floats)
    return data[: len(data) - truncate] if truncate else data


class Hub:
    """A fake Hugging Face Hub: one repository, files in memory, downloads counted."""

    def __init__(self, files: dict[str, bytes]):
        self.files = files
        self.downloads: list[str] = []
        self.revisions: list[str] = []

    def list_repo(self, repo_id, revision, token):
        return SHA, [{"path": p, "size": len(b)} for p, b in sorted(self.files.items())]

    def download(self, repo_id, revision, filename, dest, expected_size, token, on_progress, should_stop):
        if should_stop():
            raise hf.Cancelled()
        self.downloads.append(filename)
        self.revisions.append(revision)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.files[filename])
        on_progress(len(self.files[filename]))
        return len(self.files[filename])


@pytest.fixture
def hub(monkeypatch):
    h = Hub({"config.json": b'{"model_type": "llama"}', "tokenizer.json": b"{}",
             "model.safetensors": safetensors(), "pytorch_model.bin": b"x" * 64})
    monkeypatch.setattr(hf, "list_repo", h.list_repo)
    monkeypatch.setattr(hf, "download_file", h.download)
    return h


class FakeReporter(Reporter):
    def __init__(self):
        super().__init__("", "")
        self.patches: list[dict] = []

    def patch(self, status, force=True):
        self.patches.append(json.loads(json.dumps(status)))


def s3_env(tmp_path, **extra):
    env = {"HF_REPO": "org/model", "TARGET_TYPE": "s3", "TARGET_PATH": "team/model",
           "AWS_S3_ENDPOINT": S3_ENDPOINT, "AWS_S3_BUCKET": "models", "AWS_ACCESS_KEY_ID": "k",
           "AWS_SECRET_ACCESS_KEY": "s", "STAGING_DIR": str(tmp_path / "staging"),
           "KWEIGHT_CREATED_BY": "alice"}
    env.update(extra)
    return env


def pvc_env(tmp_path, **extra):
    (tmp_path / "pvc").mkdir(exist_ok=True)
    env = {"HF_REPO": "org/model", "TARGET_TYPE": "pvc", "TARGET_PATH": "model",
           "TARGET_ROOT": str(tmp_path / "pvc")}
    env.update(extra)
    return env


def run(env, reporter=None, stop=None):
    rep = reporter or FakeReporter()
    imp = Importer(Spec.from_env(env), rep, stop)
    return imp.run(), imp, rep


# ---- settings ----------------------------------------------------------------

def test_spec_needs_repo_target_and_connection_keys():
    with pytest.raises(importer.ImportFailed) as exc:
        Spec.from_env({"TARGET_TYPE": "s3", "TARGET_PATH": "a"})
    msg = str(exc.value)
    assert "HF_REPO" in msg and "AWS_S3_BUCKET" in msg and "AWS_ACCESS_KEY_ID" in msg


def test_spec_rejects_bad_paths_and_types():
    with pytest.raises(importer.ImportFailed, match="TARGET_TYPE"):
        Spec.from_env({"HF_REPO": "o/m", "TARGET_TYPE": "oci", "TARGET_PATH": "a"})
    with pytest.raises(importer.ImportFailed, match="TARGET_PATH"):
        Spec.from_env({"HF_REPO": "o/m", "TARGET_TYPE": "pvc", "TARGET_PATH": "../etc"})
    with pytest.raises(importer.ImportFailed, match="TARGET_PATH is required"):
        Spec.from_env({"HF_REPO": "o/m", "TARGET_TYPE": "pvc"})


def test_spec_defaults_and_lists(tmp_path):
    spec = Spec.from_env(pvc_env(tmp_path, HF_INCLUDE="*.json, *.safetensors", VERIFY="false"))
    assert spec.revision == "main" and spec.include == ["*.json", "*.safetensors"]
    assert spec.verify is False and spec.target_type == "pvc"


# ---- S3 target ---------------------------------------------------------------

def test_s3_import_selects_copies_records_and_verifies(s3, hub, tmp_path):
    code, imp, rep = run(s3_env(tmp_path))
    assert code == EXIT_OK
    keys = {o["Key"] for o in s3.list_objects_v2(Bucket="models")["Contents"]}
    # safetensors present: the .bin duplicate is not copied
    assert keys == {"team/model/config.json", "team/model/tokenizer.json", "team/model/model.safetensors",
                    "team/model/.kweights.json"}
    meta = json.loads(s3.get_object(Bucket="models", Key="team/model/.kweights.json")["Body"].read())
    assert meta["revision"] == SHA and meta["requested_revision"] == "main" and meta["imported_by"] == "alice"
    final = rep.patches[-1]
    assert final["stage"] == "Done" and final["check"]["status"] == "OK"
    assert final["resolvedRevision"] == SHA and final["format"] == "safetensors"
    assert final["files"] == {"total": 3, "done": 3}
    assert final["bytes"]["done"] == final["bytes"]["total"] > 0
    assert set(hub.revisions) == {SHA}                     # downloads are pinned to the commit
    assert not list((tmp_path / "staging").rglob("*.*"))   # staging is emptied


def test_s3_rerun_skips_files_already_there(s3, hub, tmp_path):
    assert run(s3_env(tmp_path))[0] == EXIT_OK
    hub.downloads.clear()
    code, _, rep = run(s3_env(tmp_path))
    assert code == EXIT_OK and hub.downloads == []
    assert rep.patches[-1]["files"] == {"total": 3, "done": 3}


def test_s3_bad_bucket_fails_with_a_message(s3, hub, tmp_path):
    code, _, rep = run(s3_env(tmp_path, AWS_S3_BUCKET="missing"))
    assert code == EXIT_FAILED
    assert rep.patches[-1]["stage"] == "Failed" and "missing" in rep.patches[-1]["message"]


def test_truncated_model_fails_the_check(s3, hub, tmp_path):
    hub.files["model.safetensors"] = safetensors(truncate=4)
    code, _, rep = run(s3_env(tmp_path))
    assert code == EXIT_CHECK_FAILED
    assert rep.patches[-1]["check"]["status"] == "FAIL" and rep.patches[-1]["stage"] == "Failed"


def test_verify_can_be_turned_off(s3, hub, tmp_path):
    hub.files["model.safetensors"] = safetensors(truncate=4)
    code, _, rep = run(s3_env(tmp_path, VERIFY="false"))
    assert code == EXIT_OK and rep.patches[-1]["check"] is None


# ---- PVC target --------------------------------------------------------------

def test_pvc_import_writes_in_place(hub, tmp_path):
    code, _, rep = run(pvc_env(tmp_path))
    assert code == EXIT_OK
    folder = tmp_path / "pvc" / "model"
    assert sorted(p.name for p in folder.iterdir()) == [".kweights.json", "config.json", "model.safetensors",
                                                        "tokenizer.json"]
    assert not list(folder.rglob("*.part"))
    assert rep.patches[-1]["check"]["status"] == "OK"


def test_pvc_target_must_be_mounted(hub, tmp_path):
    env = pvc_env(tmp_path, TARGET_ROOT=str(tmp_path / "not-mounted"))
    code, _, rep = run(env)
    assert code == EXIT_FAILED and "not mounted" in rep.patches[-1]["message"]


# ---- file selection ----------------------------------------------------------

def gguf(quant_bytes: bytes = b"") -> bytes:
    return b"GGUF" + struct.pack("<I", 3) + b"\0" * 16 + quant_bytes


def test_gguf_quantization_choice(hub, tmp_path):
    hub.files.clear()
    hub.files.update({"README.md": b"# m", "m-Q4_K_M.gguf": gguf(), "m-Q8_0.gguf": gguf(b"8"),
                      "mmproj-m-f16.gguf": gguf(b"p")})
    code, _, rep = run(pvc_env(tmp_path, HF_QUANTIZATION="q8_0"))
    assert code == EXIT_OK
    assert sorted(hub.downloads) == ["README.md", "m-Q8_0.gguf"]
    assert rep.patches[-1]["format"] == "gguf" and rep.patches[-1]["quantization"] == "Q8_0"


def test_unknown_quantization_lists_the_available_ones(hub, tmp_path):
    hub.files.clear()
    hub.files.update({"m-Q4_K_M.gguf": gguf(), "m-Q8_0.gguf": gguf()})
    code, _, rep = run(pvc_env(tmp_path, HF_QUANTIZATION="Q2_K"))
    assert code == EXIT_FAILED
    assert "Q4_K_M" in rep.patches[-1]["message"] and "Q8_0" in rep.patches[-1]["message"]


def test_include_and_exclude_patterns(hub, tmp_path):
    code, _, _ = run(pvc_env(tmp_path, HF_INCLUDE="*.json,*.bin", HF_EXCLUDE="tokenizer.json", VERIFY="false"))
    assert code == EXIT_OK and sorted(hub.downloads) == ["config.json", "pytorch_model.bin"]


def test_patterns_that_match_nothing_fail(hub, tmp_path):
    code, _, rep = run(pvc_env(tmp_path, HF_INCLUDE="*.onnx"))
    assert code == EXIT_FAILED and "No files are selected" in rep.patches[-1]["message"]


# ---- stopping ----------------------------------------------------------------

def test_stop_signal_stops_the_import(hub, tmp_path):
    stop = threading.Event()
    stop.set()
    code, _, rep = run(pvc_env(tmp_path), stop=stop)
    assert code == EXIT_STOPPED and rep.patches[-1]["stage"] == "Stopped"


def test_deleted_kweight_stops_the_import(hub, tmp_path):
    rep = FakeReporter()
    rep.gone = True
    code, _, _ = run(pvc_env(tmp_path), reporter=rep)
    assert code == EXIT_STOPPED and "deleted" in rep.patches[-1]["message"]


# ---- status reporting ----------------------------------------------------------

class FakeResponse:
    def __init__(self, code):
        self.status_code, self.text = code, ""


class FakeSession:
    def __init__(self, code=200):
        self.code, self.calls, self.headers, self.verify = code, [], {}, None

    def patch(self, url, data, headers, timeout):
        self.calls.append((url, json.loads(data), headers["Content-Type"]))
        return FakeResponse(self.code)


def test_reporter_merge_patches_the_status_subresource():
    session = FakeSession()
    rep = Reporter("team-a", "qwen", api="https://api:6443", token="t", ca=False, session=session)
    rep.patch({"stage": "Downloading"})
    rep.patch({"stage": "Downloading"}, force=False)        # throttled
    assert len(session.calls) == 1
    url, body, ctype = session.calls[0]
    assert url == "https://api:6443/apis/kweights.github.io/v1alpha1/namespaces/team-a/kweights/qwen/status"
    assert body == {"status": {"stage": "Downloading"}} and ctype == "application/merge-patch+json"
    assert session.headers["Authorization"] == "Bearer t"


def test_reporter_notices_a_deleted_kweight():
    rep = Reporter("team-a", "qwen", api="https://api:6443", token="t", ca=False, session=FakeSession(404))
    rep.patch({"stage": "Downloading"})
    assert rep.gone


def test_reporter_is_off_without_a_kweight():
    session = FakeSession()
    rep = Reporter("", "", session=session)
    rep.patch({"stage": "Done"})
    assert not rep.enabled and session.calls == []


# ---- delete action (deletionPolicy Delete) --------------------------------------

def test_delete_removes_the_s3_folder_only(s3, hub, tmp_path):
    assert run(s3_env(tmp_path))[0] == EXIT_OK
    s3.put_object(Bucket="models", Key="team/other/config.json", Body=b"{}")
    env = s3_env(tmp_path, KWEIGHTS_ACTION="delete")
    del env["HF_REPO"]                                     # not needed to delete
    code, imp, _ = run(env)
    assert code == EXIT_OK and "Deleted 4 files" in imp.status["message"]
    keys = {o["Key"] for o in s3.list_objects_v2(Bucket="models")["Contents"]}
    assert keys == {"team/other/config.json"}


def test_delete_removes_the_pvc_folder_and_tolerates_a_missing_one(hub, tmp_path):
    assert run(pvc_env(tmp_path))[0] == EXIT_OK
    (tmp_path / "pvc" / "keep.txt").write_text("x")
    code, imp, _ = run(pvc_env(tmp_path, KWEIGHTS_ACTION="delete"))
    assert code == EXIT_OK and not (tmp_path / "pvc" / "model").exists()
    assert (tmp_path / "pvc" / "keep.txt").exists()
    assert run(pvc_env(tmp_path, KWEIGHTS_ACTION="delete"))[0] == EXIT_OK


def test_unknown_action_is_rejected(tmp_path):
    with pytest.raises(importer.ImportFailed, match="KWEIGHTS_ACTION"):
        Spec.from_env(pvc_env(tmp_path, KWEIGHTS_ACTION="purge"))
