"""kweights web application: wires the modules together.

Run:  python -m kweights          (settings from environment variables, see config.py)
or:   uvicorn kweights.main:create_app --factory --port 8080
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import secrets
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from starlette.middleware.gzip import GZipMiddleware
from starlette.middleware.sessions import SessionMiddleware

from . import __version__, hf, metrics
from .access import Access
from .api import build_router
from .auth import build_auth
from .config import Settings
from .connections import Buckets, ConnectionNotFound, build_source
from .jobs import JobManager, LoopBridge
from .kube import Kube, KubeClient, KubeError
from .runners import KWeightRunner, LocalRunner, Runner
from .util import combine_ca_files

log = logging.getLogger("kweights")

_RECORD_FIELDS = set(vars(logging.LogRecord("", 0, "", 0, "", None, None))) | {"message", "asctime", "color_message"}

CSP = ("default-src 'self'; img-src 'self' https: data:; style-src 'self' 'unsafe-inline'; "
       "font-src 'self' data:; script-src 'self'; connect-src 'self'; object-src 'none'; "
       "base-uri 'self'; form-action 'self'; frame-ancestors 'none'")

NOT_BUILT = """<!DOCTYPE html><html><head><title>kweights</title></head><body>
<h1>kweights</h1><p>The API is running, but the web page is not built.
Build the frontend (see docs/development.md) or set STATIC_DIR.</p></body></html>"""

NOT_SIGNED_IN = """<!DOCTYPE html><html><head><title>kweights</title></head><body>
<h1>Not signed in</h1><p>kweights did not receive your identity from the sign-in proxy.
Open it through its route, or ask the administrator to check the installation.</p></body></html>"""


class JsonFormatter(logging.Formatter):
    """One JSON object per line; extra={...} fields are added as keys."""

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _RECORD_FIELDS and not key.startswith("_"):
                data[key] = value
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data, default=str)


def configure_logging(settings: Settings) -> None:
    handler = logging.StreamHandler(sys.stdout)
    if settings.log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level)
    # Quieter third-party loggers.
    for name in ("botocore", "boto3", "s3transfer", "urllib3", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(max(logging.WARNING, root.level))


def _writable(path: Path) -> bool:
    try:
        with tempfile.NamedTemporaryFile(dir=path):
            return True
    except OSError:
        return False


def create_app(settings: Settings | None = None, kube: Kube | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    configure_logging(settings)
    if kube is not None and not settings.kube_api:
        # A test or embedding passed its own client: no in-cluster API needed.
        settings = _with(settings, kube_api="injected")
    settings.validate()
    settings = _with(settings, ca_bundle=combine_ca_files(settings.ca_bundle))
    if settings.auth_mode == "none":
        log.warning("AUTH_MODE=none: sign-in is DISABLED. Use only on your own machine.")

    hf.configure(settings.hf_endpoint, settings.ca_bundle)
    needs_kube = settings.connections_source == "kubernetes" or settings.auth_mode == "openshift"
    owns_kube = kube is None and needs_kube
    if owns_kube:
        kube = KubeClient(settings.kube_api, settings.kube_token_file, settings.kube_ca_file)

    auth = build_auth(settings, kube)
    source = build_source(settings, kube)
    access = Access(settings, kube, source)
    buckets = Buckets(settings, source)
    jobs = JobManager(settings)
    runner: Runner = (KWeightRunner(kube, access, settings.project_namespaces)
                      if settings.import_runner == "kweights" and kube is not None else LocalRunner(jobs))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.loop = asyncio.get_running_loop()
        jobs.start(LoopBridge(app.state.loop, buckets.open, access.identity_can_import))
        metrics.track_jobs(jobs)
        log.info("kweights %s ready", __version__,
                 extra={"auth_mode": settings.auth_mode, "connections": settings.connections_source,
                        "import_runner": runner.kind,
                        "workers": settings.job_workers})
        yield
        await asyncio.to_thread(jobs.stop)
        app.state.loop = None
        if owns_kube and kube is not None:
            await kube.aclose()

    app = FastAPI(title="kweights", version=__version__, docs_url=None, redoc_url=None,
                  openapi_url=None, lifespan=lifespan)
    app.state.settings, app.state.jobs, app.state.access = settings, jobs, access
    app.state.loop = None

    async def readiness() -> list[str]:
        problems = []
        if not jobs.alive():
            problems.append("job workers not running")
        if not await asyncio.to_thread(_writable, settings.data_dir):
            problems.append(f"{settings.data_dir} not writable")
        if kube is not None and not await kube.ready():
            problems.append("Kubernetes API not reachable")
        return problems

    app.state.readiness = readiness
    app.add_middleware(
        SessionMiddleware,
        secret_key=settings.session_secret or secrets.token_urlsafe(32),
        session_cookie="kweights_session",
        max_age=8 * 3600,
        same_site="lax",
        https_only=settings.public_url.startswith("https://"),
    )

    # Compresses the web page's assets and large API answers (the PatternFly CSS is ~1.3 MB).
    app.add_middleware(GZipMiddleware, minimum_size=1024)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "same-origin")
        h.setdefault("Content-Security-Policy", CSP)
        if settings.public_url.startswith("https://"):
            h.setdefault("Strict-Transport-Security", "max-age=31536000")
        if request.url.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        return response

    @app.exception_handler(KubeError)
    async def kube_error(request: Request, exc: KubeError):
        log.warning("Kubernetes API error: %s", exc)
        return JSONResponse({"detail": "The Kubernetes API did not answer as expected. Try again later."},
                            status_code=503)

    @app.exception_handler(ConnectionNotFound)
    async def no_connection(request: Request, exc: ConnectionNotFound):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ClientError)
    @app.exception_handler(BotoCoreError)
    async def s3_error(request: Request, exc: Exception):
        log.warning("S3 error: %s", exc)
        return JSONResponse({"detail": f"The S3 storage refused the request: {exc}"}, status_code=502)

    app.include_router(auth.router)
    app.include_router(build_router(settings, auth, access, source, buckets, runner))

    @app.get("/healthz", include_in_schema=False)
    async def healthz():
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    async def readyz():
        problems = await readiness()
        if problems:
            return JSONResponse({"status": "not ready", "problems": problems}, status_code=503)
        return {"status": "ok"}

    static_root = settings.static_dir.resolve()

    @app.get("/{path:path}", include_in_schema=False)
    async def page(path: str, request: Request):
        if path.startswith(("api/", "auth/")):
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        # Files of the built frontend (hashed names: cache them long).
        if path:
            candidate = (static_root / path).resolve()
            if candidate.is_relative_to(static_root) and candidate.is_file() and candidate.name != "index.html":
                return FileResponse(candidate, headers={"Cache-Control": "public, max-age=31536000, immutable"})
            if "." in path.rsplit("/", 1)[-1]:
                return Response(status_code=404)
        # Every other path is a page of the single-page app.
        if await auth.identify(request) is None:
            if auth.login_url:
                return RedirectResponse(auth.login_url)
            return HTMLResponse(NOT_SIGNED_IN, status_code=401)
        index = static_root / "index.html"
        if not index.is_file():
            return HTMLResponse(NOT_BUILT)
        return FileResponse(index, headers={"Cache-Control": "no-store"})

    return app


def _with(settings: Settings, **changes) -> Settings:
    from dataclasses import replace
    return replace(settings, **changes)


def run() -> None:
    import uvicorn

    from .management import build_management_app, serve_in_thread

    settings = Settings.from_env()
    app = create_app(settings)
    if settings.metrics_port > 0:
        serve_in_thread(build_management_app(lambda: app.state.loop, app.state.readiness), settings.metrics_port)
    uvicorn.run(
        app, host=settings.host, port=settings.port,
        log_config=None,                       # use our logging set-up for uvicorn's loggers too
        proxy_headers=True, forwarded_allow_ips=os.getenv("FORWARDED_ALLOW_IPS", "127.0.0.1"),
        timeout_graceful_shutdown=25,
    )
