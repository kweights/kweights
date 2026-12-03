"""Management port (METRICS_PORT): /metrics, /healthz and /readyz for Prometheus and the kubelet.

It listens on all addresses while the main port may be bound to 127.0.0.1 behind a sign-in
proxy, so probes and scraping never pass through the proxy and never need a user. It serves
no user data.

It runs in its own thread with its own event loop. The checks that need the app (Kubernetes
client, workers) run on the app's event loop, with a time limit:
  /healthz  the app's event loop answers within 5 s (a stuck loop fails liveness)
  /readyz   the app's own readiness checks pass (workers, data volume, Kubernetes API)
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable
from concurrent.futures import TimeoutError as FutureTimeout

from prometheus_client import make_asgi_app
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

log = logging.getLogger(__name__)

Readiness = Callable[[], Awaitable[list[str]]]


def build_management_app(get_loop: Callable[[], asyncio.AbstractEventLoop | None], readiness: Readiness,
                         timeout: float = 5.0) -> Starlette:
    def on_app_loop(coro_factory: Callable[[], Awaitable], limit: float):
        loop = get_loop()
        if loop is None or loop.is_closed():
            raise RuntimeError("the application is not running")
        future = asyncio.run_coroutine_threadsafe(coro_factory(), loop)
        try:
            return future.result(limit)
        except FutureTimeout:
            future.cancel()             # do not let slow checks pile up on the app's loop
            raise

    async def healthz(request: Request) -> JSONResponse:
        try:
            await asyncio.to_thread(on_app_loop, lambda: asyncio.sleep(0), timeout)
        except (FutureTimeout, RuntimeError) as exc:
            return JSONResponse({"status": "failing", "problem": str(exc) or "event loop not answering"}, 503)
        return JSONResponse({"status": "ok"})

    async def readyz(request: Request) -> JSONResponse:
        try:
            problems = await asyncio.to_thread(on_app_loop, readiness, timeout * 3)
        except (FutureTimeout, RuntimeError) as exc:
            problems = [str(exc) or "readiness check timed out"]
        if problems:
            return JSONResponse({"status": "not ready", "problems": problems}, 503)
        return JSONResponse({"status": "ok"})

    return Starlette(routes=[
        Route("/healthz", healthz),
        Route("/readyz", readyz),
        Mount("/metrics", app=make_asgi_app()),
    ])


def serve_in_thread(app: Starlette, port: int) -> threading.Thread:
    """Run the management app with uvicorn in a daemon thread (no signal handlers there)."""
    import uvicorn

    config = uvicorn.Config(app, host="0.0.0.0", port=port, log_config=None, access_log=False,  # noqa: S104
                            lifespan="off")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="management", daemon=True)
    thread.start()
    log.info("management port %d: /metrics /healthz /readyz", port)
    return thread
