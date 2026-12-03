"""JSON API used by the web page (all under /api).

Every route needs a signed-in, allowed user. Routes under /api/connections/{project}/{name}
also need RBAC access to the project (access.py). Writes need the header "X-Kweights: 1":
browsers cannot send it cross-site without a CORS pre-flight, which this app never allows.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from . import __version__, hf
from .access import Access
from .auth import AuthProvider, User
from .config import Settings
from .connections import Bucket, Buckets, ConnectionNotFound, ConnectionSource
from .jobs import JobError
from .runners import Runner
from .util import check_namespace, check_object_name, check_prefix, default_prefix, gguf_prefix

log = logging.getLogger(__name__)
CSRF_HEADER = "x-kweights"


class InspectRequest(BaseModel):
    model: str = Field(max_length=500)
    token: str | None = Field(default=None, max_length=500)
    namespace: str | None = None          # with connection: also report whether the folder exists
    connection: str | None = None


class FileChoice(BaseModel):
    path: str = Field(max_length=1024)
    size: int | None = Field(default=None, ge=0)


class ImportRequest(BaseModel):
    namespace: str
    connection: str | None = None         # an S3 connection, or
    pvc: str | None = None                # a PVC (IMPORT_RUNNER=kweights only)
    repo_id: str = Field(max_length=300)
    revision: str = Field(default="main", max_length=200)
    prefix: str = Field(max_length=600)
    files: list[FileChoice] = Field(min_length=1, max_length=10_000)
    token: str | None = Field(default=None, max_length=500)
    needs_token: bool = False


class ResumeRequest(BaseModel):
    token: str | None = Field(default=None, max_length=500)


def _bad(exc: Exception) -> HTTPException:
    return HTTPException(400, str(exc))


def _token(value: str | None) -> str | None:
    return (value or "").strip() or None


def build_router(settings: Settings, auth: AuthProvider, access: Access, source: ConnectionSource,
                 buckets: Buckets, runner: Runner) -> APIRouter:

    def csrf(request: Request) -> None:
        if request.method not in ("GET", "HEAD", "OPTIONS") and request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(400, "Missing X-Kweights header.")

    router = APIRouter(prefix="/api", dependencies=[Depends(csrf)])
    current_user = auth.require_user

    async def open_bucket(user: User, namespace: str, name: str) -> Bucket:
        try:
            check_namespace(namespace)
            check_object_name(name)
        except ValueError as exc:
            raise _bad(exc) from exc
        if not await access.can_import(user, namespace):
            raise HTTPException(403, f"You may not use project '{namespace}'.")
        try:
            return await buckets.open(namespace, name)
        except ConnectionNotFound as exc:
            raise HTTPException(404, str(exc)) from exc

    def prefix_param(prefix: str) -> str:
        try:
            return check_prefix(prefix)
        except ValueError as exc:
            raise _bad(exc) from exc

    # ---- session -----------------------------------------------------------

    @router.get("/me")
    async def me(request: Request):
        # Answers for signed-in users who are not allowed too, so the page can say why.
        user = await auth.identify(request)
        if user is None:
            raise HTTPException(401, "Not signed in.")
        return user.as_dict()

    @router.get("/config")
    async def config(user: User = Depends(current_user)):
        return {
            "version": __version__,
            "auth_mode": settings.auth_mode,
            "logout_url": auth.logout_url,
            "connections_source": settings.connections_source,
            "hf_endpoint": settings.hf_endpoint,
            "import_runner": runner.kind,
        }

    # ---- projects and connections -----------------------------------------

    @router.get("/projects")
    async def projects(user: User = Depends(current_user)):
        return [p.as_dict() for p in await access.projects(user)]

    @router.get("/projects/{namespace}/connections")
    async def connections(namespace: str, user: User = Depends(current_user)):
        try:
            check_namespace(namespace)
        except ValueError as exc:
            raise _bad(exc) from exc
        if not await access.can_import(user, namespace):
            raise HTTPException(403, f"You may not use project '{namespace}'.")
        return [c.as_dict() for c in await source.connections(namespace)]

    @router.get("/projects/{namespace}/pvcs")
    async def pvcs(namespace: str, user: User = Depends(current_user)):
        """PVCs that can hold a model. Only when the operator runs imports (it mounts them)."""
        if runner.kind != "kweights":
            raise HTTPException(404, "Imports into a PVC need the kweights operator.")
        try:
            check_namespace(namespace)
        except ValueError as exc:
            raise _bad(exc) from exc
        if not await access.can_import(user, namespace):
            raise HTTPException(403, f"You may not use project '{namespace}'.")
        return await runner.pvcs(namespace)

    @router.get("/connections/{namespace}/{name}")
    async def connection(namespace: str, name: str, user: User = Depends(current_user)):
        bucket = await open_bucket(user, namespace, name)
        return {**bucket.connection.as_dict(), "can_delete": await access.can_delete(user, namespace)}

    @router.get("/connections/{namespace}/{name}/prefix")
    async def prefix_info(namespace: str, name: str, path: str = Query(max_length=600),
                          user: User = Depends(current_user)):
        bucket = await open_bucket(user, namespace, name)
        prefix = prefix_param(path)
        return {"prefix": prefix, "exists": await run_in_threadpool(bucket.store.prefix_exists, prefix),
                "busy": prefix in await runner.busy_prefixes(namespace, name)}

    # ---- models in a connection -------------------------------------------

    @router.get("/connections/{namespace}/{name}/models")
    async def list_models(namespace: str, name: str, user: User = Depends(current_user)):
        bucket = await open_bucket(user, namespace, name)
        busy = await runner.busy_prefixes(namespace, name)

        def work():
            folders = bucket.catalog.folders()
            return [bucket.catalog.summary(f, busy) for f in folders], bucket.catalog.truncated

        items, truncated = await run_in_threadpool(work)
        return {
            "connection": bucket.connection.as_dict(),
            "can_delete": await access.can_delete(user, namespace),
            "total_size": sum(i["size"] for i in items),
            "truncated": truncated,
            "items": items,
        }

    def _folder(bucket: Bucket, prefix: str):
        folder = bucket.catalog.folder(prefix)
        if folder is None:
            raise HTTPException(404, f"Folder '{prefix}' not found in the bucket.")
        return folder

    @router.get("/connections/{namespace}/{name}/model")
    async def model_detail(namespace: str, name: str, prefix: str = Query(max_length=600),
                           user: User = Depends(current_user)):
        bucket = await open_bucket(user, namespace, name)
        prefix = prefix_param(prefix)
        busy = await runner.busy_prefixes(namespace, name)

        def work():
            folder = _folder(bucket, prefix)
            data = bucket.catalog.summary(folder, busy)
            data["files"] = sorted(
                ({"path": p, "size": o.size, "modified": o.modified.isoformat()}
                 for p, o in folder.files.items()),
                key=lambda f: f["path"],
            )
            return data

        data = await run_in_threadpool(work)
        # Where to point "Deploy model" in the OpenShift AI dashboard.
        data["deploy"] = {"project": namespace, "connection": bucket.connection.display_name,
                          "path": f"{prefix}/"}
        return data

    @router.post("/connections/{namespace}/{name}/model/check")
    async def recheck(namespace: str, name: str, prefix: str = Query(max_length=600),
                      user: User = Depends(current_user)):
        bucket = await open_bucket(user, namespace, name)
        prefix = prefix_param(prefix)
        busy = await runner.busy_prefixes(namespace, name)
        return await run_in_threadpool(
            lambda: bucket.catalog.summary(_folder(bucket, prefix), busy, force=True))

    @router.delete("/connections/{namespace}/{name}/model")
    async def delete_model(namespace: str, name: str, prefix: str = Query(max_length=600),
                           user: User = Depends(current_user)):
        bucket = await open_bucket(user, namespace, name)
        prefix = prefix_param(prefix)
        if not await access.can_delete(user, namespace):
            who = "an admin of this project" if not source.static else "a kweights admin"
            raise HTTPException(403, f"Only {who} can delete models.")
        if prefix in await runner.busy_prefixes(namespace, name):
            raise HTTPException(409, "An import into this folder is running: cancel it first.")
        count = await run_in_threadpool(bucket.store.delete_prefix, prefix)
        bucket.catalog.forget(prefix)
        log.info("model deleted", extra={"user": user.username, "project": namespace,
                                         "connection": name, "prefix": prefix, "objects": count})
        return {"deleted": count}

    # ---- Hugging Face ------------------------------------------------------

    @router.post("/hf/inspect")
    async def inspect(body: InspectRequest, user: User = Depends(current_user)):
        bucket = None
        if body.namespace and body.connection:
            bucket = await open_bucket(user, body.namespace, body.connection)
        try:
            card = await run_in_threadpool(hf.get_model_card, body.model, _token(body.token))
        except hf.HfError as exc:
            raise _bad(exc) from exc
        card["prefix_base"] = default_prefix(card["repo_id"])
        if card["gguf"]:
            quant = next((f["quant"] for f in card["files"] if f["selected"] and f["quant"]), None)
            card["prefix"] = gguf_prefix(card["repo_id"], quant)
        else:
            card["prefix"] = card["prefix_base"]
        card["prefix_exists"] = card["prefix_busy"] = None
        if bucket is not None:
            card["prefix_exists"] = await run_in_threadpool(bucket.store.prefix_exists, card["prefix"])
            card["prefix_busy"] = card["prefix"] in await runner.busy_prefixes(body.namespace, body.connection)
        return card

    # ---- jobs (worker threads or KWeights, see runners.py) ---------------------

    async def _owned(job_id: str, user: User) -> dict:
        """The job, if the user may see it: its owner (who still may use the project) or an admin."""
        try:
            job = await runner.get(job_id)
        except KeyError:
            raise HTTPException(404, "No such job.") from None
        mine = job["created_by"] == user.username and await access.can_import(user, job["namespace"])
        if not (mine or user.is_admin):
            # Same answer as a missing job: do not reveal other people's jobs.
            raise HTTPException(404, "No such job.")
        return job

    @router.get("/jobs")
    async def list_jobs(namespace: str | None = None, user: User = Depends(current_user)):
        return await runner.list(user, namespace)

    @router.get("/jobs/{job_id}")
    async def get_job(job_id: str, user: User = Depends(current_user)):
        return await _owned(job_id, user)

    @router.post("/jobs", status_code=201)
    async def create_job(body: ImportRequest, user: User = Depends(current_user)):
        if bool(body.connection) == bool(body.pvc):
            raise HTTPException(400, "Choose an S3 connection or a PVC.")
        if body.pvc:
            try:
                check_namespace(body.namespace)
                check_object_name(body.pvc)
            except ValueError as exc:
                raise _bad(exc) from exc
            if not await access.can_import(user, body.namespace):
                raise HTTPException(403, f"You may not use project '{body.namespace}'.")
            connection, display_name, bucket_name = "", "", ""
        else:
            bucket = await open_bucket(user, body.namespace, body.connection)
            connection, display_name = body.connection, bucket.connection.display_name
            bucket_name = bucket.connection.bucket
        try:
            prefix = check_prefix(body.prefix)
            repo_id, _ = hf.parse_model_ref(body.repo_id)
            job = await runner.submit(
                user, namespace=body.namespace, connection=connection, pvc=body.pvc,
                connection_display_name=display_name, bucket=bucket_name,
                repo_id=repo_id, revision=body.revision or "main", prefix=prefix,
                files=[f.model_dump() for f in body.files], token=_token(body.token), needs_token=body.needs_token)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except (ValueError, hf.HfError, JobError) as exc:
            raise _bad(exc) from exc
        log.info("import queued", extra={"user": user.username, "job": job["id"], "repo": repo_id,
                                         "project": body.namespace, "connection": body.connection, "pvc": body.pvc,
                                         "prefix": prefix, "files": len(body.files), "runner": runner.kind})
        return job

    @router.post("/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str, user: User = Depends(current_user)):
        await _owned(job_id, user)
        return await runner.cancel(job_id)

    @router.post("/jobs/{job_id}/resume")
    async def resume_job(job_id: str, body: ResumeRequest, user: User = Depends(current_user)):
        await _owned(job_id, user)
        try:
            return await runner.resume(job_id, _token(body.token))
        except JobError as exc:
            raise _bad(exc) from exc

    @router.delete("/jobs/{job_id}", status_code=204)
    async def remove_job(job_id: str, user: User = Depends(current_user)):
        await _owned(job_id, user)
        try:
            await runner.remove(job_id)
        except JobError as exc:
            raise _bad(exc) from exc

    return router
