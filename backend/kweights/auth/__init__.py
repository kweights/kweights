"""Who is calling. The login method is chosen at install time (AUTH_MODE):

  openshift  an oauth-proxy sidecar signs users in with the cluster's own login page
             (whatever identity provider the cluster uses) and forwards the user and
             token; groups are read from OpenShift with that token.
  oidc       kweights signs users in itself with any OpenID Connect provider
             (Keycloak / Red Hat build of Keycloak, Microsoft Entra ID, Google, Okta, ...).
  proxy      a trusted reverse proxy in front (oauth2-proxy, an API gateway) sets
             user and group headers.
  none       no sign-in: a fixed development user. Never on a shared cluster.

Whatever the method, what a user may do in a project is decided by Kubernetes RBAC
(see access.py), so the identity must be the same name the cluster knows.
"""

from __future__ import annotations

from ..config import Settings
from ..kube import Kube
from .base import AuthProvider, User
from .none import NoAuth
from .oidc import OidcAuth
from .proxy import OpenShiftProxyAuth, ProxyAuth

__all__ = ["AuthProvider", "User", "build_auth"]


def build_auth(settings: Settings, kube: Kube | None) -> AuthProvider:
    if settings.auth_mode == "oidc":
        return OidcAuth(settings)
    if settings.auth_mode == "proxy":
        return ProxyAuth(settings)
    if settings.auth_mode == "openshift":
        if kube is None:
            raise RuntimeError("AUTH_MODE=openshift needs the Kubernetes API")
        return OpenShiftProxyAuth(settings, kube)
    return NoAuth(settings)
