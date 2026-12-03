"""Where models are stored: OpenShift AI projects and their S3 connections.

CONNECTIONS_SOURCE=kubernetes (default): the same S3 connections the OpenShift AI dashboard
shows. A connection is a Secret in a data science project, labelled
opendatahub.io/dashboard=true and annotated with connection type "s3". The service account
reads the Secret when it is used; keys never leave the server and are never sent to the browser.

CONNECTIONS_SOURCE=static: one bucket configured by the administrator, shown as a single
connection in a single pseudo-project (the first version's set-up).

Who may use which project is decided in access.py, not here.
"""

from __future__ import annotations

import base64
import logging
import threading
from dataclasses import dataclass, field
from typing import Protocol

from .catalog import Catalog
from .config import Settings
from .kube import Kube, KubeError
from .storage import ModelStore

log = logging.getLogger(__name__)

DASHBOARD_LABEL = "opendatahub.io/dashboard=true"
TYPE_ANNOTATIONS = ("opendatahub.io/connection-type-ref", "opendatahub.io/connection-type")
DISPLAY_NAME = "openshift.io/display-name"
DESCRIPTION = "openshift.io/description"
STATIC_PROJECT = "static"


class ConnectionNotFound(Exception):
    pass


@dataclass(frozen=True)
class Project:
    name: str
    display_name: str
    description: str = ""

    def as_dict(self) -> dict:
        return {"name": self.name, "display_name": self.display_name, "description": self.description}


@dataclass(frozen=True)
class Credentials:
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)


@dataclass(frozen=True)
class Connection:
    namespace: str
    name: str
    display_name: str
    description: str
    endpoint: str
    bucket: str
    region: str
    version: str                # Secret resourceVersion: changes when the keys change
    problem: str | None = None  # set when the connection cannot be used (e.g. no bucket)

    @property
    def id(self) -> str:
        return f"{self.namespace}/{self.name}"

    def as_dict(self) -> dict:
        """What the browser may see: never the keys."""
        return {"id": self.id, "namespace": self.namespace, "name": self.name,
                "display_name": self.display_name, "description": self.description,
                "endpoint": self.endpoint, "bucket": self.bucket, "region": self.region,
                "usable": self.problem is None, "problem": self.problem}


class ConnectionSource(Protocol):
    static: bool

    async def projects(self) -> list[Project]: ...
    async def connections(self, namespace: str) -> list[Connection]: ...
    async def resolve(self, namespace: str, name: str) -> tuple[Connection, Credentials]: ...


def _decode(data: dict, key: str) -> str:
    raw = (data or {}).get(key)
    if not raw:
        return ""
    try:
        return base64.b64decode(raw).decode().strip()
    except (ValueError, UnicodeDecodeError):
        return ""


def normalise_endpoint(endpoint: str) -> str:
    endpoint = endpoint.strip().rstrip("/")
    if endpoint and "://" not in endpoint:
        endpoint = f"https://{endpoint}"
    return endpoint


def connection_type(secret: dict) -> str | None:
    annotations = secret.get("metadata", {}).get("annotations") or {}
    for a in TYPE_ANNOTATIONS:
        if annotations.get(a):
            return annotations[a]
    return None


def parse_secret(secret: dict, types: tuple[str, ...]) -> tuple[Connection, Credentials] | None:
    """A Connection from a dashboard Secret, or None if it is not an S3 connection."""
    if connection_type(secret) not in types:
        return None
    meta = secret.get("metadata", {})
    annotations = meta.get("annotations") or {}
    data = secret.get("data") or {}
    endpoint = normalise_endpoint(_decode(data, "AWS_S3_ENDPOINT"))
    bucket = _decode(data, "AWS_S3_BUCKET")
    creds = Credentials(_decode(data, "AWS_ACCESS_KEY_ID"), _decode(data, "AWS_SECRET_ACCESS_KEY"))
    problem = None
    if not endpoint:
        problem = "The connection has no endpoint."
    elif not bucket:
        problem = "The connection has no bucket: edit it in OpenShift AI and set one."
    elif not creds.access_key or not creds.secret_key:
        problem = "The connection has no access key or secret key."
    conn = Connection(
        namespace=meta.get("namespace", ""),
        name=meta.get("name", ""),
        display_name=annotations.get(DISPLAY_NAME) or meta.get("name", ""),
        description=annotations.get(DESCRIPTION, ""),
        endpoint=endpoint,
        bucket=bucket,
        region=_decode(data, "AWS_DEFAULT_REGION") or "us-east-1",
        version=meta.get("resourceVersion", ""),
        problem=problem,
    )
    return conn, creds


class KubernetesConnections:
    static = False

    def __init__(self, settings: Settings, kube: Kube):
        self.settings = settings
        self.kube = kube

    async def projects(self) -> list[Project]:
        items = await self.kube.list_namespaces(self.settings.project_selector)
        out = []
        for ns in items:
            meta = ns.get("metadata", {})
            if meta.get("deletionTimestamp"):
                continue
            if self.settings.project_namespaces and meta["name"] not in self.settings.project_namespaces:
                continue
            ann = meta.get("annotations") or {}
            out.append(Project(meta["name"], ann.get(DISPLAY_NAME) or meta["name"], ann.get(DESCRIPTION, "")))
        return sorted(out, key=lambda p: p.display_name.lower())

    async def connections(self, namespace: str) -> list[Connection]:
        secrets = await self.kube.list_secrets(namespace, DASHBOARD_LABEL)
        out = []
        for s in secrets:
            parsed = parse_secret(s, self.settings.connection_types)
            if parsed:
                out.append(parsed[0])
        return sorted(out, key=lambda c: c.display_name.lower())

    async def resolve(self, namespace: str, name: str) -> tuple[Connection, Credentials]:
        try:
            secret = await self.kube.get_secret(namespace, name)
        except KubeError as exc:
            if "HTTP 404" in str(exc):
                raise ConnectionNotFound(f"Connection '{name}' not found in project '{namespace}'.") from exc
            raise
        parsed = parse_secret(secret, self.settings.connection_types)
        if parsed is None:
            raise ConnectionNotFound(f"'{name}' in project '{namespace}' is not an S3 connection.")
        return parsed


class StaticConnections:
    """One bucket from the settings, in one pseudo-project named "static"."""
    static = True

    def __init__(self, settings: Settings):
        s = settings.static
        self.project = Project(STATIC_PROJECT, s.display_name)
        self.connection = Connection(
            namespace=STATIC_PROJECT, name=s.name, display_name=s.display_name, description="",
            endpoint=normalise_endpoint(s.endpoint), bucket=s.bucket, region=s.region, version="static")
        self.credentials = Credentials(s.access_key, s.secret_key)

    async def projects(self) -> list[Project]:
        return [self.project]

    async def connections(self, namespace: str) -> list[Connection]:
        return [self.connection] if namespace == STATIC_PROJECT else []

    async def resolve(self, namespace: str, name: str) -> tuple[Connection, Credentials]:
        if (namespace, name) != (STATIC_PROJECT, self.connection.name):
            raise ConnectionNotFound(f"Connection '{namespace}/{name}' not found.")
        return self.connection, self.credentials


@dataclass
class Bucket:
    """An opened connection: S3 client and catalog (with its cached check results)."""
    connection: Connection
    store: ModelStore
    catalog: Catalog


class Buckets:
    """Opens connections; S3 clients are reused until the Secret changes (resourceVersion)."""

    def __init__(self, settings: Settings, source: ConnectionSource):
        self.settings = settings
        self.source = source
        self._cache: dict[str, Bucket] = {}
        self._lock = threading.Lock()

    async def open(self, namespace: str, name: str) -> Bucket:
        conn, creds = await self.source.resolve(namespace, name)
        if conn.problem:
            raise ConnectionNotFound(f"{conn.display_name}: {conn.problem}")
        with self._lock:
            hit = self._cache.get(conn.id)
            if hit and hit.connection == conn:
                return hit
        store = ModelStore(conn.endpoint, conn.bucket, creds.access_key, creds.secret_key,
                           conn.region, self.settings.ca_bundle)
        bucket = Bucket(conn, store, Catalog(store, self.settings.max_listed_objects))
        with self._lock:
            if len(self._cache) > 500:
                self._cache.clear()
            self._cache[conn.id] = bucket
        log.debug("opened connection %s (version %s)", conn.id, conn.version)
        return bucket


def build_source(settings: Settings, kube: Kube | None) -> ConnectionSource:
    if settings.connections_source == "static":
        return StaticConnections(settings)
    if kube is None:
        raise RuntimeError("CONNECTIONS_SOURCE=kubernetes needs the Kubernetes API")
    return KubernetesConnections(settings, kube)
