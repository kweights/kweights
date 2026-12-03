"""Header-based sign-in behind a trusted proxy.

The proxy is the only way into the pod: the Helm chart binds kweights to 127.0.0.1 and
puts the proxy in the same pod, so these headers cannot be sent by anyone else.

OpenShiftProxyAuth: openshift/oauth-proxy (the same component the OpenShift console
ecosystem uses) forwards the user name and the user's OpenShift token; groups are read
from the cluster with that token and cached briefly.
ProxyAuth: any proxy that sends user and (optional) comma-separated group headers.
"""

from __future__ import annotations

import hashlib
import logging
import time

from fastapi import Request

from ..config import Settings
from ..kube import Kube, KubeError
from .base import AuthProvider, User, make_user

log = logging.getLogger(__name__)
GROUP_CACHE_SECONDS = 60


class ProxyAuth(AuthProvider):
    mode = "proxy"

    async def identify(self, request: Request) -> User | None:
        p = self.settings.proxy
        username = (request.headers.get(p.user_header) or "").strip()
        if not username:
            return None
        email = (request.headers.get(p.email_header) or "").strip()
        groups = [g.strip() for g in (request.headers.get(p.groups_header) or "").split(",") if g.strip()]
        return make_user(self.settings, username, username, email, groups)

    @property
    def logout_url(self) -> str | None:
        return self.settings.proxy.logout_url or None


class OpenShiftProxyAuth(ProxyAuth):
    mode = "openshift"

    def __init__(self, settings: Settings, kube: Kube):
        super().__init__(settings)
        self.kube = kube
        self._cache: dict[str, tuple[float, str, list[str]]] = {}

    async def identify(self, request: Request) -> User | None:
        p = self.settings.proxy
        header_user = (request.headers.get(p.user_header) or "").strip()
        token = (request.headers.get(p.token_header) or "").strip()
        if not header_user or not token:
            return None
        key = hashlib.sha256(token.encode()).hexdigest()
        now = time.monotonic()
        hit = self._cache.get(key)
        if hit and now - hit[0] < GROUP_CACHE_SECONDS:
            username, groups = hit[1], hit[2]
        else:
            try:
                username, groups = await self.kube.user_groups(token)
            except KubeError as exc:
                log.warning("could not read the groups of %s: %s", header_user, exc)
                return None
            if len(self._cache) > 5000:
                self._cache.clear()
            self._cache[key] = (now, username, groups)
        email = (request.headers.get(p.email_header) or "").strip()
        return make_user(self.settings, username or header_user, username or header_user, email, groups)
