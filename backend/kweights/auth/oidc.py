"""AUTH_MODE=oidc: sign-in with any OpenID Connect provider (authorization code + PKCE).

After sign-in the signed session cookie holds only the user name, display name, e-mail and
groups; no provider tokens are kept. Claim names and prefixes are configurable so the
identity matches how the cluster names the same users and groups (RBAC decides access).
"""

from __future__ import annotations

import logging
from urllib.parse import urlencode

from authlib.integrations.starlette_client import OAuth, OAuthError
from fastapi import Request
from fastapi.responses import RedirectResponse

from ..config import Settings
from .base import AuthProvider, User, make_user

log = logging.getLogger(__name__)


def _claim(claims: dict, path: str):
    """Read a claim; dots reach into nested objects ("realm_access.roles")."""
    value = claims
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def identity_from_claims(settings: Settings, claims: dict) -> dict:
    o = settings.oidc
    username = _claim(claims, o.username_claim) or claims.get("sub") or ""
    raw = _claim(claims, o.groups_claim) or []
    if isinstance(raw, str):
        raw = [g for g in raw.replace(",", " ").split() if g]
    groups = []
    for g in raw:
        g = str(g)
        if o.strip_group_slash:
            g = g.lstrip("/")
        groups.append(o.groups_prefix + g)
    return {
        "username": o.username_prefix + str(username),
        "name": claims.get("name") or str(username),
        "email": claims.get("email") or "",
        "groups": groups,
    }


class OidcAuth(AuthProvider):
    mode = "oidc"

    def __init__(self, settings: Settings):
        super().__init__(settings)
        o = settings.oidc
        client_kwargs = {"scope": o.scopes, "code_challenge_method": "S256"}
        if settings.ca_bundle:
            client_kwargs["verify"] = settings.ca_bundle
        self.oauth = OAuth()
        self.oauth.register(
            name="idp",
            client_id=o.client_id,
            client_secret=o.client_secret,
            server_metadata_url=f"{o.issuer}/.well-known/openid-configuration",
            client_kwargs=client_kwargs,
        )
        self._routes()

    async def identify(self, request: Request) -> User | None:
        data = request.session.get("user")
        if not data:
            return None
        return make_user(self.settings, data["username"], data.get("name", ""), data.get("email", ""),
                         data.get("groups"))

    @property
    def login_url(self) -> str | None:
        return "/auth/login"

    @property
    def logout_url(self) -> str | None:
        return "/auth/logout"

    def _routes(self) -> None:
        settings = self.settings

        @self.router.get("/login")
        async def login(request: Request):
            return await self.oauth.idp.authorize_redirect(request, f"{settings.public_url}/auth/callback")

        @self.router.get("/callback")
        async def callback(request: Request):
            try:
                token = await self.oauth.idp.authorize_access_token(request)
            except OAuthError as exc:
                log.warning("sign-in failed: %s", exc)
                return RedirectResponse("/?signin=failed")
            claims = dict(token.get("userinfo") or {})
            if settings.oidc.groups_claim.split(".")[0] not in claims:
                # Some providers put groups only in the userinfo endpoint.
                try:
                    claims.update(await self.oauth.idp.userinfo(token=token))
                except Exception as exc:              # noqa: BLE001 - optional enrichment
                    log.info("userinfo not available: %s", exc)
            request.session.clear()
            request.session["user"] = identity_from_claims(settings, claims)
            log.info("signed in", extra={"user": request.session["user"]["username"],
                                         "groups": request.session["user"]["groups"]})
            return RedirectResponse("/")

        @self.router.get("/logout")
        async def logout(request: Request):
            request.session.clear()
            meta = await self.oauth.idp.load_server_metadata()
            end = meta.get("end_session_endpoint")
            if not end:
                return RedirectResponse("/")
            query = urlencode({"client_id": settings.oidc.client_id,
                               "post_logout_redirect_uri": f"{settings.public_url}/"})
            return RedirectResponse(f"{end}?{query}")
