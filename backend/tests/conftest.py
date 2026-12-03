"""Shared test helpers: settings from a dict, a fake Kubernetes API, a mocked S3."""

from __future__ import annotations

import base64
import copy
from pathlib import Path

import boto3
import pytest
from moto import mock_aws

from kweights import hf
from kweights.config import Settings
from kweights.kube import KubeError

S3_ENDPOINT = "https://s3.amazonaws.com"     # moto intercepts the AWS endpoint

ENV_VARS = [
    "AUTH_MODE", "CONNECTIONS_SOURCE", "DATA_DIR", "STATIC_DIR", "KUBE_API", "KUBERNETES_SERVICE_HOST",
    "S3_ENDPOINT", "BUCKET_HOST", "BUCKET_NAME", "AWS_S3_BUCKET", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
    "ALLOWED_GROUPS", "ADMIN_GROUPS", "DEV_USER", "DEV_GROUPS", "JOB_WORKERS", "STAGING_HEADROOM_MB",
    "METRICS_PORT", "LOG_FORMAT", "HF_ENDPOINT", "SESSION_SECRET", "PUBLIC_URL", "ACCESS_CACHE_SECONDS",
    "IMPORT_RUNNER",
]


@pytest.fixture
def make_settings(monkeypatch, tmp_path):
    """make_settings(AUTH_MODE="proxy", ...) -> Settings, with DATA_DIR in tmp_path."""
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)

    def build(**env) -> Settings:
        base = {"DATA_DIR": str(tmp_path / "data"), "STATIC_DIR": str(tmp_path / "static"),
                "LOG_FORMAT": "text", "METRICS_PORT": "0", "STAGING_HEADROOM_MB": "0"}
        for k, v in {**base, **env}.items():
            monkeypatch.setenv(k, str(v))
        return Settings.from_env()

    return build


def _merge(target: dict, patch: dict) -> None:
    """JSON merge patch (RFC 7386)."""
    for k, v in patch.items():
        if v is None:
            target.pop(k, None)
        elif isinstance(v, dict) and isinstance(target.get(k), dict):
            _merge(target[k], v)
        else:
            target[k] = copy.deepcopy(v)


def _b64(value: str) -> str:
    return base64.b64encode(value.encode()).decode()


class FakeKube:
    """In-memory stand-in for kube.KubeClient (the Kube protocol)."""

    def __init__(self):
        self.namespaces: dict[str, dict] = {}
        self.secrets: dict[tuple[str, str], dict] = {}
        self.rules: set[tuple[str, str, str, str]] = set()     # (subject, verb, resource, namespace)
        self.users: dict[str, tuple[str, list[str]]] = {}      # token -> (name, groups)
        self.sar_calls = 0
        self.kweights: dict[tuple[str, str], dict] = {}
        self.pvcs: dict[tuple[str, str], dict] = {}
        self._uid = 0

    # ---- set-up --------------------------------------------------------

    def add_project(self, name: str, display_name: str | None = None, dashboard: bool = True) -> None:
        labels = {"opendatahub.io/dashboard": "true"} if dashboard else {}
        annotations = {"openshift.io/display-name": display_name} if display_name else {}
        self.namespaces[name] = {"metadata": {"name": name, "labels": labels, "annotations": annotations}}

    def add_secret(self, namespace: str, name: str, data: dict[str, str], annotations: dict[str, str],
                   version: str = "1", labels: dict | None = None) -> None:
        self.secrets[(namespace, name)] = {
            "metadata": {"namespace": namespace, "name": name, "resourceVersion": version,
                         "labels": {"opendatahub.io/dashboard": "true"} if labels is None else labels,
                         "annotations": annotations},
            "data": {k: _b64(v) for k, v in data.items()},
        }

    def add_s3_connection(self, namespace: str, name: str, bucket: str = "models",
                          display_name: str | None = None, version: str = "1",
                          endpoint: str = S3_ENDPOINT, annotation: str = "opendatahub.io/connection-type-ref",
                          **extra: str) -> None:
        data = {"AWS_S3_ENDPOINT": endpoint, "AWS_S3_BUCKET": bucket, "AWS_ACCESS_KEY_ID": "key",
                "AWS_SECRET_ACCESS_KEY": "secret", "AWS_DEFAULT_REGION": "us-east-1", **extra}
        ann = {annotation: "s3", "openshift.io/display-name": display_name or name}
        self.add_secret(namespace, name, data, ann, version)

    def add_pvc(self, namespace: str, name: str, size: str = "20Gi", annotations: dict | None = None) -> None:
        self.pvcs[(namespace, name)] = {
            "metadata": {"namespace": namespace, "name": name, "annotations": annotations or {}},
            "spec": {"accessModes": ["ReadWriteOnce"], "storageClassName": "standard",
                     "resources": {"requests": {"storage": size}}},
            "status": {"phase": "Bound", "capacity": {"storage": size}},
        }

    def grant(self, subject: str, namespace: str, role: str = "edit") -> None:
        """subject: "user:alice" or "group:team"; role edit or admin (admin implies edit)."""
        self.rules.add((subject, "get", "secrets", namespace))
        self.rules.add((subject, "create", "kweights", namespace))   # aggregated into edit by the chart
        if role == "admin":
            self.rules.add((subject, "create", "rolebindings", namespace))

    def revoke(self, subject: str, namespace: str) -> None:
        self.rules = {r for r in self.rules if not (r[0] == subject and r[3] == namespace)}

    # ---- the Kube protocol ----------------------------------------------

    @staticmethod
    def _match(labels: dict, selector: str) -> bool:
        for term in filter(None, (selector or "").split(",")):
            k, _, v = term.partition("=")
            if labels.get(k) != v:
                return False
        return True

    async def list_namespaces(self, selector: str) -> list[dict]:
        return [n for n in self.namespaces.values() if self._match(n["metadata"]["labels"], selector)]

    async def list_secrets(self, namespace: str, selector: str) -> list[dict]:
        return [s for (ns, _), s in self.secrets.items()
                if ns == namespace and self._match(s["metadata"]["labels"], selector)]

    async def get_secret(self, namespace: str, name: str) -> dict:
        try:
            return self.secrets[(namespace, name)]
        except KeyError:
            raise KubeError(f"GET /api/v1/namespaces/{namespace}/secrets/{name}: HTTP 404 not found") from None

    async def can(self, user, groups, verb, resource, namespace, group="") -> bool:
        self.sar_calls += 1
        subjects = {f"user:{user}"} | {f"group:{g}" for g in groups}
        return any((s, verb, resource, namespace) in self.rules for s in subjects)

    async def user_groups(self, user_token: str) -> tuple[str, list[str]]:
        if user_token not in self.users:
            raise KubeError("GET /apis/user.openshift.io/v1/users/~: HTTP 401")
        return self.users[user_token]

    # ---- KWeights and Secrets the app creates ------------------------------

    def _next_uid(self) -> str:
        self._uid += 1
        return f"uid-{self._uid}"

    async def list_kweights(self) -> list[dict]:
        return [copy.deepcopy(k) for k in self.kweights.values()]

    async def get_kweight(self, namespace: str, name: str) -> dict:
        try:
            return copy.deepcopy(self.kweights[(namespace, name)])
        except KeyError:
            raise KubeError(f"kweights {name} not found", 404) from None

    async def create_kweight(self, namespace: str, body: dict) -> dict:
        name = body["metadata"]["name"]
        if (namespace, name) in self.kweights:
            raise KubeError(f"kweights {name} already exists", 409)
        kw = copy.deepcopy(body)
        kw["metadata"].update(namespace=namespace, uid=self._next_uid(),
                              creationTimestamp=f"2026-12-03T10:00:{len(self.kweights):02d}Z")
        self.kweights[(namespace, name)] = kw
        return copy.deepcopy(kw)

    async def patch_kweight(self, namespace: str, name: str, patch: dict) -> dict:
        kw = self.kweights.get((namespace, name))
        if kw is None:
            raise KubeError(f"kweights {name} not found", 404)
        _merge(kw, patch)
        return copy.deepcopy(kw)

    async def delete_kweight(self, namespace: str, name: str) -> None:
        if self.kweights.pop((namespace, name), None) is None:
            raise KubeError(f"kweights {name} not found", 404)
        for key, sec in list(self.secrets.items()):     # garbage collection of owned Secrets
            if any(o.get("name") == name for o in sec["metadata"].get("ownerReferences", [])):
                del self.secrets[key]

    async def list_pvcs(self, namespace: str) -> list[dict]:
        return [copy.deepcopy(p) for (ns, _), p in self.pvcs.items() if ns == namespace]

    async def create_secret(self, namespace: str, body: dict) -> dict:
        name = body["metadata"]["name"]
        if (namespace, name) in self.secrets:
            raise KubeError(f"secrets {name} already exists", 409)
        self.secrets[(namespace, name)] = copy.deepcopy(body)
        return copy.deepcopy(body)

    async def patch_secret(self, namespace: str, name: str, patch: dict) -> dict:
        if (namespace, name) not in self.secrets:
            raise KubeError(f"secrets {name} not found", 404)
        _merge(self.secrets[(namespace, name)], patch)
        return copy.deepcopy(self.secrets[(namespace, name)])

    async def ready(self) -> bool:
        return True

    async def aclose(self) -> None:
        pass


@pytest.fixture
def kube() -> FakeKube:
    return FakeKube()


@pytest.fixture
def s3():
    """Mocked S3 with buckets "models" and "other"; yields a boto3 client."""
    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1")
        client.create_bucket(Bucket="models")
        client.create_bucket(Bucket="other")
        yield client


# ---- a fake Hugging Face download -----------------------------------------

FILES = {"config.json": b"{}", "tokenizer.json": b"{}", "model.bin": b"x" * 1000}


def fake_download(repo_id, revision, filename, dest: Path, expected_size, token, on_progress, should_stop):
    if should_stop():
        raise hf.Cancelled()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(FILES[filename])
    on_progress(len(FILES[filename]))
    return len(FILES[filename])


@pytest.fixture
def fake_hf(monkeypatch):
    monkeypatch.setattr(hf, "download_file", fake_download)
    return FILES
