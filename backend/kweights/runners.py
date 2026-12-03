"""Where imports run: in this app's worker threads (local) or as KWeights (kweights).

IMPORT_RUNNER=local      the JobManager in jobs.py downloads and uploads in this pod.
IMPORT_RUNNER=kweights   "Import" creates a KWeight in the project; the kweights operator runs
                         it as a Job there. The Activity page shows KWeights as jobs.

Both runners give the API the same calls and the same job shape (see JobManager._view), so
the web page does not need to know which one runs.
"""

from __future__ import annotations

import base64
import json
import logging
import re
import secrets
import time
from typing import Protocol

from fastapi.concurrency import run_in_threadpool

from . import hf
from .access import Access
from .auth import User
from .jobs import JobError, JobManager
from .kube import Kube, KubeError
from .util import check_file_path

log = logging.getLogger(__name__)

API_VERSION = "kweights.github.io/v1alpha1"
ANN_CREATED_BY = "kweights.github.io/created-by"
ANN_FILES = "kweights.github.io/files"
ANN_NEEDS_TOKEN = "kweights.github.io/needs-token"  # noqa: S105 (an annotation name)
ANN_RETRY = "kweights.github.io/retry"
ANN_CONNECTION_NAME = "kweights.github.io/connection-display-name"
ANN_PVC_KWEIGHT = "kweights.github.io/kweight"                  # set by the operator on the PVC
ANN_MODEL_PATH = "dashboard.opendatahub.io/model-path"
ANN_DISPLAY_NAME = "openshift.io/display-name"
LABEL_MANAGED_BY = "app.kubernetes.io/managed-by"
MANAGED_BY = "kweights"
MAX_PATTERNS = 64                  # spec.source.huggingFace.include / exclude maxItems
MAX_FILES_ANNOTATION = 100_000     # bytes; annotations may hold 256 KiB in total
ACTIVE = ("queued", "running")


class Runner(Protocol):
    kind: str

    async def list(self, user: User, namespace: str | None) -> list[dict]: ...
    async def get(self, job_id: str) -> dict: ...                         # KeyError if missing
    async def busy_prefixes(self, namespace: str, connection: str) -> set[str]: ...
    async def submit(self, user: User, *, namespace: str, connection: str, connection_display_name: str,
                     bucket: str, repo_id: str, revision: str, prefix: str, files: list[dict],
                     token: str | None, needs_token: bool, pvc: str | None = None) -> dict: ...
    async def cancel(self, job_id: str) -> dict: ...
    async def resume(self, job_id: str, token: str | None) -> dict: ...
    async def remove(self, job_id: str) -> None: ...


# ---- local ------------------------------------------------------------------------

class LocalRunner:
    """Today's worker threads. Jobs are visible to their owner and ADMIN_GROUPS."""

    kind = "local"

    def __init__(self, jobs: JobManager):
        self.jobs = jobs

    async def list(self, user: User, namespace: str | None) -> list[dict]:
        return self.jobs.list(username=None if user.is_admin else user.username, namespace=namespace)

    async def get(self, job_id: str) -> dict:
        self.jobs.get(job_id)
        return self.jobs.view(job_id)

    async def busy_prefixes(self, namespace: str, connection: str) -> set[str]:
        return self.jobs.busy_prefixes(namespace, connection)

    async def submit(self, user: User, pvc: str | None = None, **kw) -> dict:
        if pvc:
            raise JobError("Imports into a PVC need the kweights operator (IMPORT_RUNNER=kweights).")
        return self.jobs.submit(username=user.username, groups=user.groups, **kw)

    async def cancel(self, job_id: str) -> dict:
        return self.jobs.cancel(job_id)

    async def resume(self, job_id: str, token: str | None) -> dict:
        return self.jobs.resume(job_id, token)

    async def remove(self, job_id: str) -> None:
        self.jobs.remove(job_id)


# ---- KWeights -----------------------------------------------------------------------

def _escape(path: str) -> str:
    """A glob pattern that matches exactly this path."""
    return re.sub(r"([*?\[])", r"[\1]", path)


def file_patterns(selected: set[str], listing: list[str],
                  quantization: str | None = None) -> tuple[list[str], list[str]]:
    """include and exclude patterns that select exactly `selected` from `listing`, in at most
    MAX_PATTERNS each. Empty lists mean the importer's default selection."""
    everything = set(listing)
    unknown = selected - everything
    if unknown:
        raise JobError(f"Not in the repository: {', '.join(sorted(unknown)[:3])}")
    try:
        default = hf.default_selection(listing, quantization)
    except hf.HfError:
        default = set()
    if selected == default:
        return [], []
    if selected < default and len(default - selected) <= MAX_PATTERNS:
        return [], sorted(_escape(p) for p in default - selected)
    if len(selected) <= MAX_PATTERNS:
        return sorted(_escape(p) for p in selected), []
    if len(everything - selected) <= MAX_PATTERNS:
        return ["*"], sorted(_escape(p) for p in everything - selected)
    raise JobError(f"This selection cannot be described in {MAX_PATTERNS} patterns: "
                   "select fewer files, or use the default selection.")


def _check_patterns(selected: set[str], listing: list[str], include: list[str], exclude: list[str]) -> None:
    """The importer must pick exactly what the user selected (a safety net for file_patterns)."""
    got = hf.select_files(listing, None, include, exclude)
    if got != selected:
        raise JobError("Internal error: the file patterns do not match the selection.")


def _slug(prefix: str) -> str:
    last = prefix.rstrip("/").rsplit("/", 1)[-1].lower()
    return re.sub(r"[^a-z0-9]+", "-", last).strip("-")[:40].strip("-") or "model"


STATE = {"Pending": "queued", "Downloading": "running", "Copying": "running", "Verifying": "running",
         "Deleting": "running", "Ready": "done", "Failed": "failed", "Suspended": "cancelled"}


def kweight_view(kw: dict) -> dict:
    """A KWeight in the job shape of JobManager._view."""
    md, spec, st = kw.get("metadata", {}), kw.get("spec", {}), kw.get("status") or {}
    ann = md.get("annotations") or {}
    source = spec.get("source", {}).get("huggingFace", {})
    s3 = spec.get("target", {}).get("s3") or {}
    pvc = spec.get("target", {}).get("pvc") or {}
    phase = st.get("phase") or "Pending"
    state = STATE.get(phase, "queued")
    if spec.get("suspend") and state != "done":
        state = "cancelled"
    try:
        listed = json.loads(ann.get(ANN_FILES) or "[]")
    except ValueError:
        listed = []
    counts, nbytes = st.get("files") or {}, st.get("bytes") or {}
    done_files = len(listed) if state == "done" else int(counts.get("done") or 0)
    files = []
    for i, (path, size) in enumerate(listed):
        status = "done" if i < done_files else "downloading" if i == done_files and state == "running" else "pending"
        files.append({"path": path, "size": size, "status": status, "downloaded": 0, "uploaded": 0})
    total = int(nbytes.get("total") or 0) or sum(f["size"] or 0 for f in files)
    done = total if state == "done" else int(nbytes.get("done") or 0)
    uri = st.get("storageUri") or ""
    bucket = uri[5:].split("/", 1)[0] if uri.startswith("s3://") else ""
    message = st.get("message") or {"queued": "Waiting", "cancelled": "Stopped"}.get(state, phase)
    return {
        "id": f"{md.get('namespace')}.{md.get('name')}",
        "kind": "kweight",
        "name": md.get("name"),
        "namespace": md.get("namespace"),
        "connection": s3.get("connection", ""),
        "connection_display_name": (ann.get(ANN_CONNECTION_NAME) or s3.get("connection")
                                    or (f"PVC {pvc['claimName']}" if pvc else "")),
        "pvc": pvc.get("claimName"),
        "bucket": bucket,
        "repo_id": source.get("repo", ""),
        "revision": st.get("resolvedRevision") or source.get("revision") or "main",
        "prefix": s3.get("path") or pvc.get("path", ""),
        "created_by": ann.get(ANN_CREATED_BY, ""),
        "created_at": md.get("creationTimestamp", ""),
        "needs_token": ann.get(ANN_NEEDS_TOKEN) == "true",
        "files": files,
        "state": state,
        "message": message,
        "error": message if state == "failed" else None,
        "started_at": st.get("startTime"),
        "finished_at": st.get("completionTime"),
        "check": st.get("check"),
        "total": total,
        "done": done,
        "speed": None,
        "eta": None,
    }


def is_internal_pvc(pvc: dict) -> bool:
    """kweights' own volumes are not import targets: the web app's data volume (chart label) and
    temporary volumes that belong to a Pod (an importer's staging space)."""
    md = pvc.get("metadata", {})
    if (md.get("labels") or {}).get("app.kubernetes.io/part-of") == "kweights":
        return True
    return any(ref.get("kind") == "Pod" for ref in md.get("ownerReferences") or [])


def pvc_view(pvc: dict) -> dict:
    """A PVC as a possible import target. One model per PVC (the operator enforces it too)."""
    md, spec, st = pvc.get("metadata", {}), pvc.get("spec", {}), pvc.get("status") or {}
    ann = md.get("annotations") or {}
    problem = None
    if md.get("deletionTimestamp"):
        problem = "being deleted"
    elif ann.get(ANN_PVC_KWEIGHT):
        problem = f"holds the model of KWeight {ann[ANN_PVC_KWEIGHT]}"
    return {
        "name": md.get("name"),
        "display_name": ann.get(ANN_DISPLAY_NAME) or md.get("name"),
        "size": (st.get("capacity") or {}).get("storage")
        or ((spec.get("resources") or {}).get("requests") or {}).get("storage"),
        "storage_class": spec.get("storageClassName"),
        "access_modes": spec.get("accessModes") or [],
        "phase": st.get("phase"),
        "model_path": ann.get(ANN_MODEL_PATH),
        "usable": problem is None,
        "problem": problem,
    }


def split_id(job_id: str) -> tuple[str, str]:
    namespace, _, name = job_id.partition(".")
    if not namespace or not name:
        raise KeyError(job_id)
    return namespace, name


class KWeightRunner:
    """Imports as KWeights, created by this app's service account for the signed-in user.

    The user must be allowed to import into the project (access.py) and to create KWeights
    there (the chart adds that to the edit and admin roles). The user is recorded in the
    annotation kweights.github.io/created-by. A token typed in the page goes into a Secret
    owned by the KWeight, so it is deleted with it.
    """

    kind = "kweights"

    def __init__(self, kube: Kube, access: Access, project_namespaces: tuple[str, ...] = ()):
        self.kube = kube
        self.access = access
        self.project_namespaces = project_namespaces

    async def _all(self) -> list[dict]:
        items = await self.kube.list_kweights()
        if self.project_namespaces:
            items = [k for k in items if k["metadata"]["namespace"] in self.project_namespaces]
        return items

    async def list(self, user: User, namespace: str | None) -> list[dict]:
        views = [kweight_view(k) for k in await self._all()
                 if namespace is None or k["metadata"]["namespace"] == namespace]
        if not user.is_admin:
            views = [v for v in views if v["created_by"] == user.username]
        return sorted(views, key=lambda v: v["created_at"], reverse=True)

    async def _get(self, job_id: str) -> dict:
        namespace, name = split_id(job_id)
        try:
            return await self.kube.get_kweight(namespace, name)
        except KubeError as exc:
            if exc.status == 404:
                raise KeyError(job_id) from None
            raise

    async def get(self, job_id: str) -> dict:
        return kweight_view(await self._get(job_id))

    async def busy_prefixes(self, namespace: str, connection: str) -> set[str]:
        return {v["prefix"] for v in map(kweight_view, await self._all())
                if v["namespace"] == namespace and v["connection"] == connection and v["state"] in ACTIVE}

    async def pvcs(self, namespace: str) -> list[dict]:
        views = [pvc_view(p) for p in await self.kube.list_pvcs(namespace) if not is_internal_pvc(p)]
        return sorted(views, key=lambda v: v["name"])

    async def submit(self, user: User, *, namespace: str, connection: str, connection_display_name: str,
                     bucket: str, repo_id: str, revision: str, prefix: str, files: list[dict],
                     token: str | None, needs_token: bool, pvc: str | None = None) -> dict:
        if not await self.access.can_create_kweights(user, namespace):
            raise PermissionError(f"You may not create KWeights in project '{namespace}'.")
        if needs_token and not token:
            raise JobError("This model needs a Hugging Face token.")
        selected = {check_file_path(f["path"]) for f in files}
        if not selected:
            raise JobError("Select at least one file.")
        if pvc:
            claims = {p["name"]: p for p in await self.pvcs(namespace)}
            if pvc not in claims:
                raise JobError(f"PVC '{pvc}' not found in project '{namespace}'.")
            if not claims[pvc]["usable"]:
                raise JobError(f"PVC '{pvc}' {claims[pvc]['problem']}: one model per PVC.")
            target = {"pvc": {"claimName": pvc, "path": prefix}}
        else:
            if prefix in await self.busy_prefixes(namespace, connection):
                raise JobError(f"An import into '{prefix}' is already running.")
            target = {"s3": {"connection": connection, "path": prefix}}
        _, repo_files = await run_in_threadpool(hf.list_repo, repo_id, revision, token)
        listing = [f["path"] for f in repo_files]
        include, exclude = file_patterns(selected, listing)
        _check_patterns(selected, listing, include, exclude)

        sizes = {f["path"]: f.get("size") for f in files}
        listed = json.dumps([[p, sizes.get(p)] for p in sorted(selected)], separators=(",", ":"))
        annotations = {ANN_CREATED_BY: user.username}
        if connection_display_name:
            annotations[ANN_CONNECTION_NAME] = connection_display_name
        if len(listed) <= MAX_FILES_ANNOTATION:
            annotations[ANN_FILES] = listed
        if token:
            annotations[ANN_NEEDS_TOKEN] = "true"
        source = {"repo": repo_id, "revision": revision or "main"}
        if include:
            source["include"] = include
        if exclude:
            source["exclude"] = exclude

        for _ in range(5):
            name = f"{_slug(prefix)}-{secrets.token_hex(3)[:5]}"
            body = {
                "apiVersion": API_VERSION, "kind": "KWeight",
                "metadata": {"name": name, "namespace": namespace, "annotations": annotations,
                             "labels": {LABEL_MANAGED_BY: MANAGED_BY}},
                "spec": {
                    "source": {"huggingFace": {**source, **({"tokenSecretRef": {"name": f"{name}-hf-token",
                                                                                 "key": "token"}} if token else {})}},
                    "target": target,
                    # With a token: start suspended until the token Secret exists.
                    "suspend": bool(token),
                },
            }
            try:
                kw = await self.kube.create_kweight(namespace, body)
                break
            except KubeError as exc:
                if exc.status in (400, 403, 422):
                    raise JobError(f"The cluster refused the KWeight: {exc}") from exc
                if exc.status != 409:
                    raise
        else:
            raise JobError("Could not find a free KWeight name: try again.")

        if token:
            try:
                await self._create_token_secret(kw, token)
                kw = await self.kube.patch_kweight(namespace, name, {"spec": {"suspend": False}})
            except Exception:
                await self._delete_quietly(namespace, name)
                raise
        log.info("KWeight created", extra={"user": user.username, "project": namespace, "kweight": name,
                                           "repo": repo_id, "files": len(selected)})
        return kweight_view(kw)

    async def _create_token_secret(self, kw: dict, token: str) -> None:
        md = kw["metadata"]
        await self.kube.create_secret(md["namespace"], {
            "apiVersion": "v1", "kind": "Secret", "type": "Opaque",
            "metadata": {"name": f"{md['name']}-hf-token", "namespace": md["namespace"],
                         "labels": {LABEL_MANAGED_BY: MANAGED_BY},
                         "ownerReferences": [{"apiVersion": API_VERSION, "kind": "KWeight",
                                              "name": md["name"], "uid": md["uid"]}]},
            "data": {"token": base64.b64encode(token.encode()).decode()},
        })

    async def _delete_quietly(self, namespace: str, name: str) -> None:
        try:
            await self.kube.delete_kweight(namespace, name)
        except KubeError as exc:
            log.warning("could not remove KWeight %s/%s after a failed create: %s", namespace, name, exc)

    async def cancel(self, job_id: str) -> dict:
        namespace, name = split_id(job_id)
        await self._get(job_id)
        return kweight_view(await self.kube.patch_kweight(namespace, name, {"spec": {"suspend": True}}))

    async def resume(self, job_id: str, token: str | None) -> dict:
        namespace, name = split_id(job_id)
        kw = await self._get(job_id)
        view = kweight_view(kw)
        if view["state"] not in ("failed", "cancelled"):
            raise JobError("Only a stopped import can be resumed.")
        if token:
            ref = kw["spec"]["source"]["huggingFace"].get("tokenSecretRef")
            if not ref:
                raise JobError("This import was created without a token: start a new import with the token.")
            await self.kube.patch_secret(namespace, ref["name"], {
                "data": {ref.get("key", "token"): base64.b64encode(token.encode()).decode()}})
        patch = {"metadata": {"annotations": {ANN_RETRY: str(time.time_ns())}}, "spec": {"suspend": False}}
        return kweight_view(await self.kube.patch_kweight(namespace, name, patch))

    async def remove(self, job_id: str) -> None:
        namespace, name = split_id(job_id)
        if kweight_view(await self._get(job_id))["state"] in ACTIVE:
            raise JobError("Cancel the import before removing it.")
        await self.kube.delete_kweight(namespace, name)
