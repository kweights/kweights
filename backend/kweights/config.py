"""Runtime settings, read once from environment variables.

The image is the same everywhere; the Helm chart (deploy/helm/kweights) turns its
values into these variables. docs/reference/configuration.md lists every one of them.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

AUTH_MODES = ("openshift", "oidc", "proxy", "none")
CONNECTION_SOURCES = ("kubernetes", "static")
IMPORT_RUNNERS = ("local", "kweights")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    return value if value not in (None, "") else default


def _list(name: str, default: str = "") -> tuple[str, ...]:
    raw = _env(name, default) or ""
    return tuple(v.strip() for v in raw.split(",") if v.strip())


def _int(name: str, default: int) -> int:
    raw = _env(name)
    try:
        return int(raw) if raw is not None else default
    except ValueError as exc:
        raise RuntimeError(f"{name} must be a whole number, not '{raw}'") from exc


def _bool(name: str, default: bool) -> bool:
    raw = _env(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class OidcSettings:
    issuer: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    scopes: str = "openid profile email"
    username_claim: str = "preferred_username"
    groups_claim: str = "groups"
    # Prefixes make OIDC identities match how the cluster names the same people, e.g. when
    # OpenShift itself uses this provider with a claim prefix ("oidc:" / "oidc-group:").
    username_prefix: str = ""
    groups_prefix: str = ""
    # Some providers send "/team" (Keycloak full group path): strip the leading slash.
    strip_group_slash: bool = True


@dataclass(frozen=True)
class ProxySettings:
    user_header: str = "X-Forwarded-User"
    email_header: str = "X-Forwarded-Email"
    groups_header: str = "X-Forwarded-Groups"
    token_header: str = "X-Forwarded-Access-Token"  # noqa: S105 - a header name
    logout_url: str = "/oauth/sign_out"


@dataclass(frozen=True)
class StaticConnection:
    """One bucket configured by the administrator (CONNECTIONS_SOURCE=static)."""
    name: str = "models"
    display_name: str = "Models bucket"
    endpoint: str = ""
    bucket: str = ""
    region: str = "us-east-1"
    access_key: str = ""
    secret_key: str = ""


@dataclass(frozen=True)
class Settings:
    public_url: str
    data_dir: Path
    static_dir: Path
    ca_bundle: str | None

    auth_mode: str
    session_secret: str
    allowed_groups: tuple[str, ...]     # empty: every signed-in user
    admin_groups: tuple[str, ...]       # see and manage every job; delete in static mode
    dev_user: str
    dev_groups: tuple[str, ...]
    oidc: OidcSettings
    proxy: ProxySettings

    connections_source: str
    project_selector: str               # label selector for OpenShift AI projects
    project_namespaces: tuple[str, ...]  # if set: only these projects (the chart's namespace-limited RBAC)
    connection_types: tuple[str, ...]   # connection-type-ref values treated as S3
    static: StaticConnection
    kube_api: str
    kube_token_file: str
    kube_ca_file: str
    access_cache_seconds: int

    import_runner: str                  # local (worker threads here) or kweights (create KWeights)
    job_workers: int
    staging_headroom: int
    max_listed_objects: int
    hf_endpoint: str
    metrics_port: int
    log_format: str                     # json or text
    log_level: str
    host: str                           # 127.0.0.1 when a sign-in proxy runs in the same pod
    port: int

    @classmethod
    def from_env(cls) -> "Settings":
        sa = "/var/run/secrets/kubernetes.io/serviceaccount"
        host, port = _env("KUBERNETES_SERVICE_HOST"), _env("KUBERNETES_SERVICE_PORT", "443")
        endpoint = _env("S3_ENDPOINT")
        if not endpoint and _env("BUCKET_HOST"):          # ObjectBucketClaim ConfigMap keys
            endpoint = f"https://{_env('BUCKET_HOST')}:{_env('BUCKET_PORT', '443')}"
        return cls(
            public_url=(_env("PUBLIC_URL", "http://localhost:8080") or "").rstrip("/"),
            data_dir=Path(_env("DATA_DIR", "/data") or "/data"),
            static_dir=Path(_env("STATIC_DIR", str(Path(__file__).parent / "static")) or ""),
            ca_bundle=_env("CA_BUNDLE"),
            auth_mode=(_env("AUTH_MODE", "openshift") or "openshift").lower(),
            session_secret=_env("SESSION_SECRET", "") or "",
            allowed_groups=_list("ALLOWED_GROUPS"),
            admin_groups=_list("ADMIN_GROUPS"),
            dev_user=_env("DEV_USER", "developer") or "developer",
            dev_groups=_list("DEV_GROUPS", "kweights-admins"),
            oidc=OidcSettings(
                issuer=(_env("OIDC_ISSUER") or "").rstrip("/") or None,
                client_id=_env("OIDC_CLIENT_ID"),
                client_secret=_env("OIDC_CLIENT_SECRET"),
                scopes=_env("OIDC_SCOPES", "openid profile email") or "openid profile email",
                username_claim=_env("OIDC_USERNAME_CLAIM", "preferred_username") or "preferred_username",
                groups_claim=_env("OIDC_GROUPS_CLAIM", "groups") or "groups",
                username_prefix=_env("OIDC_USERNAME_PREFIX", "") or "",
                groups_prefix=_env("OIDC_GROUPS_PREFIX", "") or "",
                strip_group_slash=_bool("OIDC_STRIP_GROUP_SLASH", True),
            ),
            proxy=ProxySettings(
                user_header=_env("PROXY_USER_HEADER", "X-Forwarded-User") or "X-Forwarded-User",
                email_header=_env("PROXY_EMAIL_HEADER", "X-Forwarded-Email") or "X-Forwarded-Email",
                groups_header=_env("PROXY_GROUPS_HEADER", "X-Forwarded-Groups") or "X-Forwarded-Groups",
                token_header=_env("PROXY_TOKEN_HEADER", "X-Forwarded-Access-Token") or "X-Forwarded-Access-Token",
                logout_url=_env("PROXY_LOGOUT_URL", "/oauth/sign_out") or "/oauth/sign_out",
            ),
            connections_source=(_env("CONNECTIONS_SOURCE", "kubernetes") or "kubernetes").lower(),
            project_selector=_env("PROJECT_SELECTOR", "opendatahub.io/dashboard=true") or "",
            connection_types=_list("CONNECTION_TYPES", "s3"),
            project_namespaces=_list("PROJECT_NAMESPACES"),
            static=StaticConnection(
                name=_env("STATIC_CONNECTION_NAME", "models") or "models",
                display_name=_env("STATIC_CONNECTION_DISPLAY_NAME", "Models bucket") or "Models bucket",
                endpoint=endpoint or "",
                bucket=_env("BUCKET_NAME") or _env("AWS_S3_BUCKET", "") or "",
                region=_env("BUCKET_REGION") or _env("AWS_DEFAULT_REGION", "us-east-1") or "us-east-1",
                access_key=_env("AWS_ACCESS_KEY_ID", "") or "",
                secret_key=_env("AWS_SECRET_ACCESS_KEY", "") or "",
            ),
            kube_api=_env("KUBE_API") or (f"https://{host}:{port}" if host else ""),
            kube_token_file=_env("KUBE_TOKEN_FILE", f"{sa}/token") or f"{sa}/token",
            kube_ca_file=_env("KUBE_CA_FILE", f"{sa}/ca.crt") or f"{sa}/ca.crt",
            access_cache_seconds=_int("ACCESS_CACHE_SECONDS", 60),
            import_runner=(_env("IMPORT_RUNNER", "local") or "local").lower(),
            job_workers=max(1, _int("JOB_WORKERS", 2)),
            staging_headroom=_int("STAGING_HEADROOM_MB", 512) * 1024 * 1024,
            max_listed_objects=_int("MAX_LISTED_OBJECTS", 100_000),
            hf_endpoint=(_env("HF_ENDPOINT", "https://huggingface.co") or "").rstrip("/"),
            metrics_port=_int("METRICS_PORT", 9090),
            log_format=(_env("LOG_FORMAT", "json") or "json").lower(),
            log_level=(_env("LOG_LEVEL", "INFO") or "INFO").upper(),
            host=_env("HOST", "0.0.0.0") or "0.0.0.0",
            port=_int("PORT", 8080),
        )

    def validate(self) -> None:
        """Fail at start-up with a clear message instead of at the first request."""
        problems: list[str] = []
        if self.auth_mode not in AUTH_MODES:
            problems.append(f"AUTH_MODE must be one of {', '.join(AUTH_MODES)}")
        if self.connections_source not in CONNECTION_SOURCES:
            problems.append(f"CONNECTIONS_SOURCE must be one of {', '.join(CONNECTION_SOURCES)}")
        if self.auth_mode == "oidc":
            for attr, env in (("issuer", "OIDC_ISSUER"), ("client_id", "OIDC_CLIENT_ID"),
                              ("client_secret", "OIDC_CLIENT_SECRET")):
                if not getattr(self.oidc, attr):
                    problems.append(f"{env} is required with AUTH_MODE=oidc")
            if len(self.session_secret) < 32:
                problems.append("SESSION_SECRET of at least 32 characters is required with AUTH_MODE=oidc")
        if self.connections_source == "static":
            s = self.static
            for value, env in ((s.endpoint, "S3_ENDPOINT"), (s.bucket, "BUCKET_NAME"),
                               (s.access_key, "AWS_ACCESS_KEY_ID"), (s.secret_key, "AWS_SECRET_ACCESS_KEY")):
                if not value:
                    problems.append(f"{env} is required with CONNECTIONS_SOURCE=static")
        elif self.connections_source == "kubernetes" and not self.kube_api:
            problems.append("CONNECTIONS_SOURCE=kubernetes needs the Kubernetes API (in-cluster, or set KUBE_API)")
        if self.import_runner not in IMPORT_RUNNERS:
            problems.append(f"IMPORT_RUNNER must be one of {', '.join(IMPORT_RUNNERS)}")
        elif self.import_runner == "kweights" and self.connections_source != "kubernetes":
            problems.append("IMPORT_RUNNER=kweights needs CONNECTIONS_SOURCE=kubernetes")
        if problems:
            raise RuntimeError("Invalid configuration: " + "; ".join(problems))

    @property
    def staging_dir(self) -> Path:
        return self.data_dir / "staging"

    @property
    def db_file(self) -> Path:
        return self.data_dir / "kweights.db"
