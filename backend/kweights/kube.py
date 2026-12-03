"""A small Kubernetes API client for the few calls kweights needs.

The service account reads OpenShift AI projects and their S3 connections, and asks the API
server whether a user may do something (SubjectAccessReview). With IMPORT_RUNNER=kweights it
also creates KWeights and their token Secrets. Users' own tokens are used only in
AUTH_MODE=openshift, to read the caller's groups.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Protocol

import httpx

log = logging.getLogger(__name__)


KWEIGHTS = "/apis/kweights.github.io/v1alpha1"


class KubeError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


class Kube(Protocol):
    async def list_namespaces(self, selector: str) -> list[dict]: ...
    async def list_secrets(self, namespace: str, selector: str) -> list[dict]: ...
    async def get_secret(self, namespace: str, name: str) -> dict: ...
    async def can(self, user: str, groups: list[str], verb: str, resource: str,
                  namespace: str, group: str = "") -> bool: ...
    async def user_groups(self, user_token: str) -> tuple[str, list[str]]: ...
    async def list_kweights(self) -> list[dict]: ...
    async def list_pvcs(self, namespace: str) -> list[dict]: ...
    async def get_kweight(self, namespace: str, name: str) -> dict: ...
    async def create_kweight(self, namespace: str, body: dict) -> dict: ...
    async def patch_kweight(self, namespace: str, name: str, patch: dict) -> dict: ...
    async def delete_kweight(self, namespace: str, name: str) -> None: ...
    async def create_secret(self, namespace: str, body: dict) -> dict: ...
    async def patch_secret(self, namespace: str, name: str, patch: dict) -> dict: ...
    async def ready(self) -> bool: ...
    async def aclose(self) -> None: ...


class KubeClient:
    """In-cluster client: service account token and CA, re-read when the token rotates."""

    def __init__(self, api: str, token_file: str, ca_file: str, timeout: float = 15.0):
        self.api = api.rstrip("/")
        self.token_file = Path(token_file)
        verify: Any = ca_file if Path(ca_file).exists() else True
        self.http = httpx.AsyncClient(base_url=self.api, verify=verify, timeout=timeout)

    def _token(self) -> str:
        try:
            return self.token_file.read_text().strip()
        except OSError as exc:
            raise KubeError(f"service account token not readable: {exc}") from exc

    async def _request(self, method: str, path: str, *, token: str | None = None,
                       extra_headers: dict | None = None, **kw) -> dict:
        headers = {"Authorization": f"Bearer {token or self._token()}", "Accept": "application/json",
                   **(extra_headers or {})}
        try:
            r = await self.http.request(method, path, headers=headers, **kw)
        except httpx.HTTPError as exc:
            raise KubeError(f"Kubernetes API not reachable: {exc}") from exc
        if r.status_code >= 400:
            reason = ""
            try:
                reason = r.json().get("message", "")
            except ValueError:
                reason = r.text[:200]
            raise KubeError(f"{method} {path}: HTTP {r.status_code} {reason}".strip(), r.status_code)
        return r.json()

    async def _merge_patch(self, path: str, patch: dict) -> dict:
        return await self._request("PATCH", path, content=json.dumps(patch),
                                   extra_headers={"Content-Type": "application/merge-patch+json"})

    async def list_namespaces(self, selector: str) -> list[dict]:
        params = {"labelSelector": selector} if selector else {}
        return (await self._request("GET", "/api/v1/namespaces", params=params)).get("items", [])

    async def list_secrets(self, namespace: str, selector: str) -> list[dict]:
        params = {"labelSelector": selector} if selector else {}
        data = await self._request("GET", f"/api/v1/namespaces/{namespace}/secrets", params=params)
        return data.get("items", [])

    async def get_secret(self, namespace: str, name: str) -> dict:
        return await self._request("GET", f"/api/v1/namespaces/{namespace}/secrets/{name}")

    async def can(self, user: str, groups: list[str], verb: str, resource: str,
                  namespace: str, group: str = "") -> bool:
        body = {
            "apiVersion": "authorization.k8s.io/v1",
            "kind": "SubjectAccessReview",
            "spec": {
                "user": user,
                "groups": sorted(set(groups) | {"system:authenticated"}),
                "resourceAttributes": {"namespace": namespace, "verb": verb, "group": group,
                                       "resource": resource},
            },
        }
        data = await self._request("POST", "/apis/authorization.k8s.io/v1/subjectaccessreviews", json=body)
        return bool(data.get("status", {}).get("allowed"))

    async def user_groups(self, user_token: str) -> tuple[str, list[str]]:
        """OpenShift only: who the token belongs to and the user's groups."""
        data = await self._request("GET", "/apis/user.openshift.io/v1/users/~", token=user_token)
        return data.get("metadata", {}).get("name", ""), list(data.get("groups") or [])

    # ---- KWeights (IMPORT_RUNNER=kweights) -------------------------------------

    async def list_kweights(self) -> list[dict]:
        return (await self._request("GET", f"{KWEIGHTS}/kweights")).get("items", [])

    async def get_kweight(self, namespace: str, name: str) -> dict:
        return await self._request("GET", f"{KWEIGHTS}/namespaces/{namespace}/kweights/{name}")

    async def create_kweight(self, namespace: str, body: dict) -> dict:
        return await self._request("POST", f"{KWEIGHTS}/namespaces/{namespace}/kweights", json=body)

    async def patch_kweight(self, namespace: str, name: str, patch: dict) -> dict:
        return await self._merge_patch(f"{KWEIGHTS}/namespaces/{namespace}/kweights/{name}", patch)

    async def delete_kweight(self, namespace: str, name: str) -> None:
        await self._request("DELETE", f"{KWEIGHTS}/namespaces/{namespace}/kweights/{name}")

    async def list_pvcs(self, namespace: str) -> list[dict]:
        data = await self._request("GET", f"/api/v1/namespaces/{namespace}/persistentvolumeclaims")
        return data.get("items", [])

    async def create_secret(self, namespace: str, body: dict) -> dict:
        return await self._request("POST", f"/api/v1/namespaces/{namespace}/secrets", json=body)

    async def patch_secret(self, namespace: str, name: str, patch: dict) -> dict:
        return await self._merge_patch(f"/api/v1/namespaces/{namespace}/secrets/{name}", patch)

    async def ready(self) -> bool:
        try:
            await self._request("GET", "/version")
            return True
        except KubeError:
            return False

    async def aclose(self) -> None:
        await self.http.aclose()
