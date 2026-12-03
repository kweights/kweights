"""What a signed-in user may do in a project: Kubernetes RBAC, whatever the login method.

The service account asks the API server (SubjectAccessReview) on the user's behalf:

  may "get secrets" in the namespace        -> may list its connections and import into them
                                               (the OpenShift AI "edit" role and above)
  may "create rolebindings" in the namespace -> project admin: may also delete models
  may "create kweights" in the namespace     -> IMPORT_RUNNER=kweights: may start an import
                                               (the chart adds it to the edit and admin roles)

With CONNECTIONS_SOURCE=static there is no project: every allowed user may import, and
ADMIN_GROUPS may delete. Answers are cached per user for ACCESS_CACHE_SECONDS.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass

from .auth import User
from .config import Settings
from .connections import ConnectionSource, Project
from .kube import Kube

log = logging.getLogger(__name__)

# (verb, resource, API group)
EDIT = ("get", "secrets", "")
ADMIN = ("create", "rolebindings", "rbac.authorization.k8s.io")
CREATE_KWEIGHTS = ("create", "kweights", "kweights.github.io")
CONCURRENCY = 16
MAX_CACHE = 20_000


@dataclass(frozen=True)
class ProjectAccess:
    project: Project
    can_import: bool
    can_delete: bool

    def as_dict(self) -> dict:
        return {**self.project.as_dict(), "can_import": self.can_import, "can_delete": self.can_delete}


class Access:
    def __init__(self, settings: Settings, kube: Kube | None, source: ConnectionSource):
        self.settings = settings
        self.kube = kube
        self.source = source
        self.ttl = settings.access_cache_seconds
        self._cache: dict[tuple, tuple[float, bool]] = {}
        self._sems: dict[int, asyncio.Semaphore] = {}

    def _sem(self) -> asyncio.Semaphore:
        # One per event loop: a semaphore is bound to the loop that first waits on it.
        loop = id(asyncio.get_running_loop())
        if loop not in self._sems:
            self._sems = {loop: asyncio.Semaphore(CONCURRENCY)}
        return self._sems[loop]

    async def _can(self, username: str, groups: tuple[str, ...], rule: tuple[str, str, str],
                   namespace: str) -> bool:
        key = (username, groups, rule, namespace)
        now = time.monotonic()
        hit = self._cache.get(key)
        if hit and now - hit[0] < self.ttl:
            return hit[1]
        verb, resource, group = rule
        assert self.kube is not None
        async with self._sem():
            allowed = await self.kube.can(username, list(groups), verb, resource, namespace, group)
        if len(self._cache) > MAX_CACHE:
            self._cache.clear()
        self._cache[key] = (now, allowed)
        return allowed

    async def can_import(self, user: User, namespace: str) -> bool:
        return await self.identity_can_import(user.username, user.groups, namespace)

    async def identity_can_import(self, username: str, groups, namespace: str) -> bool:
        """Also used by the job workers, with the identity stored at submit time."""
        if self.source.static:
            return True
        if not self._listed(namespace):
            return False
        return await self._can(username, tuple(groups), EDIT, namespace)

    def _listed(self, namespace: str) -> bool:
        allowed = self.settings.project_namespaces
        return not allowed or namespace in allowed

    async def can_delete(self, user: User, namespace: str) -> bool:
        if self.source.static:
            return user.is_admin
        if not self._listed(namespace):
            return False
        return await self._can(user.username, user.groups, ADMIN, namespace)

    async def can_create_kweights(self, user: User, namespace: str) -> bool:
        if self.source.static or not self._listed(namespace):
            return False
        return await self._can(user.username, tuple(user.groups), CREATE_KWEIGHTS, namespace)

    async def project(self, user: User, project: Project) -> ProjectAccess:
        can_import = await self.can_import(user, project.name)
        can_delete = can_import and await self.can_delete(user, project.name)
        return ProjectAccess(project, can_import, can_delete)

    async def projects(self, user: User) -> list[ProjectAccess]:
        """The projects the user may import into, checked concurrently."""
        projects = await self.source.projects()
        results = await asyncio.gather(*(self.project(user, p) for p in projects))
        return [r for r in results if r.can_import]

    def forget(self, username: str | None = None) -> None:
        if username is None:
            self._cache.clear()
        else:
            for key in [k for k in self._cache if k[0] == username]:
                self._cache.pop(key, None)
