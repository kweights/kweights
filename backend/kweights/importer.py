"""Run one import, as the Job that the kweights operator starts for a KWeight.

    python -m kweights.importer

Everything comes from the environment (the operator sets it, see docs/design/kweight-crd.md):

  KWEIGHT_NAMESPACE, KWEIGHT_NAME   the KWeight to report to (optional: no reporting without)
  KWEIGHT_CREATED_BY                who asked for the import (written to the provenance file)
  HF_REPO, HF_REVISION              the model and its branch, tag or commit (default main)
  HF_QUANTIZATION                   GGUF quantization to take, e.g. Q4_K_M (optional)
  HF_INCLUDE, HF_EXCLUDE            comma-separated glob patterns (optional)
  HF_TOKEN                          for gated or private models (optional)
  HF_ENDPOINT, CA_BUNDLE            Hub URL or mirror, extra trusted CAs (optional)
  TARGET_TYPE                       s3 or pvc
  TARGET_PATH                       folder inside the bucket or the volume
  S3:  AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY, AWS_S3_ENDPOINT, AWS_S3_BUCKET,
       AWS_DEFAULT_REGION           the keys of an OpenShift AI S3 connection Secret
  PVC: TARGET_ROOT                  where the PVC is mounted (default /target)
  STAGING_DIR                       S3 only: where files wait before upload (default /staging)
  VERIFY                            run the completeness check (default true)
  KWEIGHTS_ACTION                   import (default) or delete: delete removes TARGET_PATH and
                                    everything below it (deletionPolicy Delete); HF_* are ignored

Per file: skip it when the target already has it with the right size; otherwise download it
(resuming a partial download) and, for S3, upload it and delete the local copy. A PVC target
gets the file in place under a temporary name that is renamed when complete.

The importer patches the KWeight's status with its progress and results (stage, revision,
files, bytes, check, message). The operator owns phase and conditions. The final result is
also written to the termination message, in case a status patch failed.

Exit codes: 0 imported or deleted (check OK or WARN), 1 failed, 2 check FAIL, 3 stopped (SIGTERM).
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import requests

from . import hf
from .catalog import Catalog, check_folder
from .connections import normalise_endpoint
from .storage import METADATA_FILE, LocalStore, ModelStore
from .util import check_file_path, check_prefix, combine_ca_files, utc_now

log = logging.getLogger("kweights.importer")

API_GROUP = "kweights.github.io"
API_VERSION = "v1alpha1"
REPORT_EVERY = 5.0                       # seconds between progress patches
SA_DIR = Path("/var/run/secrets/kubernetes.io/serviceaccount")
TERMINATION_LOG = Path("/dev/termination-log")

EXIT_OK, EXIT_FAILED, EXIT_CHECK_FAILED, EXIT_STOPPED = 0, 1, 2, 3


class ImportFailed(Exception):
    """An error whose message is shown to the user as is."""


def _list(value: str | None) -> list[str]:
    return [p.strip() for p in (value or "").split(",") if p.strip()]


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Spec:
    repo: str
    revision: str
    target_type: str
    target_path: str
    quantization: str | None = None
    include: list[str] = field(default_factory=list)
    exclude: list[str] = field(default_factory=list)
    token: str | None = None
    created_by: str = ""
    namespace: str = ""
    name: str = ""
    verify: bool = True
    staging_dir: Path = Path("/staging")
    target_root: Path = Path("/target")
    s3: dict = field(default_factory=dict)
    action: str = "import"

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Spec:
        env = dict(os.environ if env is None else env)
        problems = []
        action = (env.get("KWEIGHTS_ACTION") or "").strip().lower() or "import"
        if action not in ("import", "delete"):
            problems.append("KWEIGHTS_ACTION must be import or delete")
        repo = (env.get("HF_REPO") or "").strip()
        if not repo and action == "import":
            problems.append("HF_REPO is required")
        target_type = (env.get("TARGET_TYPE") or "").strip().lower()
        if target_type not in ("s3", "pvc"):
            problems.append("TARGET_TYPE must be s3 or pvc")
        target_path = (env.get("TARGET_PATH") or "").strip().strip("/")
        if not target_path:
            problems.append("TARGET_PATH is required")
        else:
            try:
                target_path = check_prefix(target_path)
            except ValueError as exc:
                problems.append(f"TARGET_PATH: {exc}")
        s3 = {}
        if target_type == "s3":
            s3 = {
                "endpoint": normalise_endpoint(env.get("AWS_S3_ENDPOINT") or ""),
                "bucket": (env.get("AWS_S3_BUCKET") or "").strip(),
                "access_key": env.get("AWS_ACCESS_KEY_ID") or "",
                "secret_key": env.get("AWS_SECRET_ACCESS_KEY") or "",
                "region": (env.get("AWS_DEFAULT_REGION") or "").strip() or "us-east-1",
            }
            for key, var in (("endpoint", "AWS_S3_ENDPOINT"), ("bucket", "AWS_S3_BUCKET"),
                             ("access_key", "AWS_ACCESS_KEY_ID"), ("secret_key", "AWS_SECRET_ACCESS_KEY")):
                if not s3[key]:
                    problems.append(f"{var} is required for an S3 target (from the connection Secret)")
        if problems:
            raise ImportFailed("Invalid import settings: " + "; ".join(problems))
        return cls(
            repo=repo,
            revision=(env.get("HF_REVISION") or "").strip() or "main",
            target_type=target_type,
            target_path=target_path,
            quantization=(env.get("HF_QUANTIZATION") or "").strip() or None,
            include=_list(env.get("HF_INCLUDE")),
            exclude=_list(env.get("HF_EXCLUDE")),
            token=(env.get("HF_TOKEN") or "").strip() or None,
            created_by=(env.get("KWEIGHT_CREATED_BY") or "").strip(),
            namespace=(env.get("KWEIGHT_NAMESPACE") or "").strip(),
            name=(env.get("KWEIGHT_NAME") or "").strip(),
            verify=_bool(env.get("VERIFY"), True),
            staging_dir=Path(env.get("STAGING_DIR") or "/staging"),
            target_root=Path(env.get("TARGET_ROOT") or "/target"),
            s3=s3,
            action=action,
        )


class Reporter:
    """Patches the KWeight's status subresource. Never fails the import because of reporting."""

    def __init__(self, namespace: str, name: str, api: str | None = None, token: str | None = None,
                 ca: str | bool | None = None, session: requests.Session | None = None):
        self.enabled = bool(namespace and name)
        self.url = None
        if self.enabled:
            host, port = os.getenv("KUBERNETES_SERVICE_HOST"), os.getenv("KUBERNETES_SERVICE_PORT", "443")
            api = api or (f"https://{host}:{port}" if host else None)
            if not api:
                log.warning("no Kubernetes API: progress is not reported")
                self.enabled = False
            else:
                self.url = (f"{api.rstrip('/')}/apis/{API_GROUP}/{API_VERSION}/namespaces/{namespace}"
                            f"/kweights/{name}/status")
        self.session = session or requests.Session()
        if token is None and (SA_DIR / "token").exists():
            token = (SA_DIR / "token").read_text().strip()
        if token:
            self.session.headers["Authorization"] = f"Bearer {token}"
        if ca is None:
            ca = str(SA_DIR / "ca.crt") if (SA_DIR / "ca.crt").exists() else True
        self.session.verify = ca
        self.gone = False                # the KWeight was deleted: stop the import
        self._last = 0.0

    def patch(self, status: dict, force: bool = True) -> None:
        if not self.enabled:
            return
        now = time.monotonic()
        if not force and now - self._last < REPORT_EVERY:
            return
        self._last = now
        try:
            r = self.session.patch(self.url, data=json.dumps({"status": status}),
                                   headers={"Content-Type": "application/merge-patch+json"}, timeout=15)
            if r.status_code == 404:
                self.gone = True
            elif r.status_code >= 400:
                log.warning("status patch refused: HTTP %d %s", r.status_code, r.text[:300])
        except requests.RequestException as exc:
            log.warning("status patch failed: %s", exc)


@dataclass
class Progress:
    files_total: int = 0
    files_done: int = 0
    bytes_total: int = 0
    bytes_done: int = 0


class Importer:
    def __init__(self, spec: Spec, reporter: Reporter | None = None, stop: threading.Event | None = None,
                 ca_bundle: str | None = None):
        self.spec = spec
        self.ca_bundle = ca_bundle
        self.reporter = reporter or Reporter("", "")
        self.stop = stop or threading.Event()
        self.progress = Progress()
        self.status: dict = {}

    # ---- reporting ---------------------------------------------------------

    def report(self, force: bool = True, **fields) -> None:
        self.status.update(fields)
        p = self.progress
        self.status["files"] = {"total": p.files_total, "done": p.files_done}
        self.status["bytes"] = {"total": p.bytes_total, "done": p.bytes_done}
        self.reporter.patch(self.status, force=force)

    def should_stop(self) -> bool:
        return self.stop.is_set() or self.reporter.gone

    # ---- the import --------------------------------------------------------

    def run(self) -> int:
        if self.spec.action == "delete":
            return self.delete()
        spec = self.spec
        try:
            self.report(stage="Resolving", message=f"Reading {spec.repo}@{spec.revision}")
            sha, files = hf.list_repo(spec.repo, spec.revision, spec.token)
            paths = [f["path"] for f in files]
            chosen = hf.select_files(paths, spec.quantization, spec.include, spec.exclude)
            tasks = [f for f in files if f["path"] in chosen]
            for f in tasks:
                check_file_path(f["path"])
            fmt, quant = _describe(tasks)
            p = self.progress
            p.files_total, p.bytes_total = len(tasks), sum(f["size"] or 0 for f in tasks)
            self.report(resolvedRevision=sha, format=fmt, quantization=quant)
            log.info("importing %d files (%d bytes) of %s@%s into %s:%s", len(tasks), p.bytes_total,
                     spec.repo, sha, spec.target_type, spec.target_path)

            store = self._open_store()
            for f in tasks:
                if self.should_stop():
                    raise hf.Cancelled()
                self._copy(store, f, sha)
                p.files_done += 1
                self.report(force=False)

            store.write_json(f"{spec.target_path}/{METADATA_FILE}", {
                "repo_id": spec.repo,
                "revision": sha,
                "requested_revision": spec.revision,
                "imported_by": spec.created_by or None,
                "kweight": f"{spec.namespace}/{spec.name}" if spec.name else None,
                "imported_at": utc_now(),
                "files": len(tasks),
                "bytes": p.bytes_total,
            })

            check = None
            if spec.verify:
                self.report(stage="Verifying", message="Checking that the model is complete")
                check = self._check(store)
            result = EXIT_CHECK_FAILED if check and check["status"] == "FAIL" else EXIT_OK
            message = ("Imported and verified" if check and check["status"] == "OK"
                       else "Imported; the check found problems" if check else "Imported (not verified)")
            self.report(stage="Done" if result == EXIT_OK else "Failed", message=message, check=check)
            return result
        except hf.Cancelled:
            msg = "The KWeight was deleted" if self.reporter.gone else "Stopped"
            self.report(stage="Stopped", message=msg)
            return EXIT_STOPPED
        except (ImportFailed, hf.HfError, ValueError) as exc:
            self.report(stage="Failed", message=str(exc))
            return EXIT_FAILED
        except Exception as exc:              # storage errors and the unexpected: say what failed
            log.exception("import failed")
            self.report(stage="Failed", message=f"{type(exc).__name__}: {exc}")
            return EXIT_FAILED

    def delete(self) -> int:
        """Remove the model folder (deletionPolicy Delete). A missing folder is not an error."""
        spec = self.spec
        try:
            store = self._open_store()
            count = store.delete_prefix(spec.target_path)
        except ImportFailed as exc:
            self.status = {"message": str(exc)}
            log.error("%s", exc)
            return EXIT_FAILED
        except Exception as exc:
            log.exception("delete failed")
            self.status = {"message": f"{type(exc).__name__}: {exc}"}
            return EXIT_FAILED
        self.status = {"message": f"Deleted {count} files from {spec.target_type}:{spec.target_path}"}
        log.info("%s", self.status["message"])
        return EXIT_OK

    def _open_store(self) -> ModelStore | LocalStore:
        spec = self.spec
        if spec.target_type == "s3":
            s = spec.s3
            store = ModelStore(s["endpoint"], s["bucket"], s["access_key"], s["secret_key"], s["region"],
                               self.ca_bundle)
            try:
                store.check_access()
            except Exception as exc:
                raise ImportFailed(f"Cannot use bucket '{s['bucket']}' at {s['endpoint']}: {exc}") from exc
            return store
        if not spec.target_root.is_dir():
            raise ImportFailed(f"The volume is not mounted at {spec.target_root}")
        return LocalStore(spec.target_root)

    def _copy(self, store: ModelStore | LocalStore, f: dict, sha: str) -> None:
        spec, p = self.spec, self.progress
        path, size = f["path"], f["size"]
        key = f"{spec.target_path}/{path}"
        existing = store.object_size(key)
        if existing is not None and size is not None and existing == size:
            p.bytes_done += size
            log.info("skip %s: already there", path)
            return

        base = p.bytes_done
        self.report(stage="Downloading", message=f"Downloading {path}")

        def on_download(n: int) -> None:
            p.bytes_done = base + n
            self.report(force=False)

        if isinstance(store, LocalStore):
            dest = store.path(key)
            _ensure_space(dest.parent, size, dest.with_name(dest.name + ".part"))
            got = hf.download_file(spec.repo, sha, path, dest, size, spec.token, on_download, self.should_stop)
        else:
            dest = spec.staging_dir / path
            _ensure_space(spec.staging_dir, size, dest.with_name(dest.name + ".part"))
            got = hf.download_file(spec.repo, sha, path, dest, size, spec.token, on_download, self.should_stop)
            if size is not None and got != size:
                raise ImportFailed(f"{path}: downloaded {got} bytes, expected {size}.")
            self.report(stage="Copying", message=f"Uploading {path}")

            def on_upload(_: int) -> None:
                if self.should_stop():
                    raise hf.Cancelled()

            store.upload(dest, key, on_upload)
            dest.unlink(missing_ok=True)
        if size is not None and got != size:
            raise ImportFailed(f"{path}: downloaded {got} bytes, expected {size}.")
        remote = store.object_size(key)
        if remote != got:
            raise ImportFailed(f"{path}: the target has {remote} bytes after the copy, expected {got}.")
        p.bytes_done = base + got

    def _check(self, store: ModelStore | LocalStore) -> dict:
        folder = Catalog(store).folder(self.spec.target_path)
        if folder is None:
            return {"status": "WARN", "issues": ["no files found after the import"]}
        if not folder.is_model:
            return {"status": "WARN",
                    "issues": ["no config.json or GGUF file: this folder cannot be served as a model"]}
        return check_folder(folder, store.read)


def _describe(tasks: list[dict]) -> tuple[str, str | None]:
    """Format of the selected weights (safetensors, gguf, pytorch, other) and the GGUF quantization."""
    paths = [t["path"] for t in tasks]
    if any(p.endswith(".safetensors") for p in paths):
        return "safetensors", None
    ggufs = [p for p in paths if hf.is_gguf_weight(p)]
    if ggufs:
        quants = {hf.gguf_quant_label(p) for p in ggufs} - {None}
        return "gguf", (quants.pop().upper() if len(quants) == 1 else None)
    if any(p.endswith((".bin", ".pt", ".pth")) for p in paths):
        return "pytorch", None
    return "other", None


def _ensure_space(folder: Path, size: int | None, part: Path) -> None:
    if size is None:
        return
    folder.mkdir(parents=True, exist_ok=True)
    need = size - (part.stat().st_size if part.exists() else 0)
    free = shutil.disk_usage(folder).free
    if free < need:
        raise ImportFailed(f"Not enough space in {folder}: {need / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free.")


def _write_termination_message(status: dict) -> None:
    try:
        TERMINATION_LOG.write_text(json.dumps(status)[:4000])
    except OSError:
        pass


def main() -> int:
    handler = logging.StreamHandler(sys.stdout)
    if os.getenv("LOG_FORMAT", "json") == "json":
        from .main import JsonFormatter
        handler.setFormatter(JsonFormatter())
    logging.basicConfig(level=os.getenv("LOG_LEVEL", "INFO"), handlers=[handler])
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    try:
        spec = Spec.from_env()
    except ImportFailed as exc:
        log.error("%s", exc)
        _write_termination_message({"stage": "Failed", "message": str(exc)})
        return EXIT_FAILED
    ca_bundle = combine_ca_files(os.getenv("CA_BUNDLE"))
    hf.configure(os.getenv("HF_ENDPOINT") or None, ca_bundle)
    importer = Importer(spec, Reporter(spec.namespace, spec.name), stop, ca_bundle)
    code = importer.run()
    _write_termination_message(importer.status)
    log.info("finished: %s", importer.status.get("message"))
    return code


if __name__ == "__main__":
    sys.exit(main())
