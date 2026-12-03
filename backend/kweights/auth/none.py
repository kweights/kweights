"""AUTH_MODE=none: a fixed user for local development and tests."""

from __future__ import annotations

from fastapi import Request

from .base import AuthProvider, User, make_user


class NoAuth(AuthProvider):
    mode = "none"

    async def identify(self, request: Request) -> User | None:
        s = self.settings
        return make_user(s, s.dev_user, s.dev_user, "", s.dev_groups)
