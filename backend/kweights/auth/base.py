"""The signed-in user and the interface every login method implements."""

from __future__ import annotations

from dataclasses import dataclass

from fastapi import APIRouter, HTTPException, Request

from ..config import Settings


@dataclass(frozen=True)
class User:
    username: str
    name: str
    email: str
    groups: tuple[str, ...]
    allowed: bool            # may use kweights at all (ALLOWED_GROUPS)
    is_admin: bool           # ADMIN_GROUPS: sees and manages every job

    def as_dict(self) -> dict:
        return {"username": self.username, "name": self.name, "email": self.email,
                "groups": list(self.groups), "allowed": self.allowed, "is_admin": self.is_admin}


def make_user(settings: Settings, username: str, name: str = "", email: str = "",
              groups=()) -> User:
    groups = tuple(dict.fromkeys(str(g) for g in (groups or []) if str(g)))
    is_admin = any(g in settings.admin_groups for g in groups)
    allowed = is_admin or not settings.allowed_groups or any(g in settings.allowed_groups for g in groups)
    return User(username, name or username, email, groups, allowed, is_admin)


class AuthProvider:
    """Base class: subclasses implement identify() and, if needed, extra routes."""

    mode = "none"

    def __init__(self, settings: Settings):
        self.settings = settings
        self.router = APIRouter(prefix="/auth")

    async def identify(self, request: Request) -> User | None:
        raise NotImplementedError

    @property
    def login_url(self) -> str | None:
        """Where to send a browser that is not signed in (None: show an error page)."""
        return None

    @property
    def logout_url(self) -> str | None:
        return None

    async def require_user(self, request: Request) -> User:
        user = await self.identify(request)
        if user is None:
            raise HTTPException(401, "Not signed in.")
        if not user.allowed:
            raise HTTPException(403, "Your account is not in a group that may use kweights.")
        return user
