"""GUAP session manager with transparent SSO auto-relogin for long-running bot tasks."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from .. import auth as guap_auth
from .. import guap_client as gc

logger = logging.getLogger(__name__)
T = TypeVar("T")


class GuapSessionManager:
    """Manages pro.guap.ru & lms.guap.ru session cookies with optional SSO auto-relogin."""

    def __init__(
        self,
        username: str | None = None,
        password: str | None = None,
    ) -> None:
        self._username = username
        self._password = password
        self._reauth_lock = asyncio.Lock()

    @property
    def can_auto_relogin(self) -> bool:
        return bool(self._username and self._password)

    async def relogin(self) -> str:
        """Perform serialized headless SSO login for both pro.guap.ru and lms.guap.ru."""
        if not self.can_auto_relogin:
            raise gc.AuthError(
                "Session expired and GUAP_USERNAME/GUAP_PASSWORD are not configured for auto-relogin."
            )

        async with self._reauth_lock:
            logger.info("Refreshing GUAP SSO session via headless credentials...")
            res = await guap_auth.authenticate_with_credentials(
                username=self._username,
                password=self._password,
                include_lms=True,
            )
            if not res.get("success"):
                raise gc.AuthError(f"Auto-relogin failed: {res.get('error', 'Unknown error')}")

            cookie = guap_auth.resolve_cookie()
            if not cookie:
                raise gc.AuthError("Auto-relogin succeeded, but no cookie could be resolved afterwards.")
            return cookie

    async def get_cookie(self) -> str:
        cookie = guap_auth.resolve_cookie()
        if cookie:
            return cookie
        if self.can_auto_relogin:
            return await self.relogin()
        raise gc.AuthError(
            "GUAP session not configured. Run 'guap pro login' or set GUAP_USERNAME/GUAP_PASSWORD."
        )

    async def call_pro(self, fn: Callable[[str], Awaitable[T]]) -> T:
        """Execute an async pro.guap.ru operation, retrying once after SSO relogin on AuthError."""
        cookie = await self.get_cookie()
        try:
            return await fn(cookie)
        except gc.AuthError:
            if not self.can_auto_relogin:
                raise
            fresh_cookie = await self.relogin()
            return await fn(fresh_cookie)

    async def call_lms(self, fn: Callable[[], Awaitable[T]]) -> T:
        """Execute an async lms.guap.ru operation, retrying once after SSO relogin on AuthError."""
        await self.get_cookie()
        try:
            return await fn()
        except gc.AuthError:
            if not self.can_auto_relogin:
                raise
            await self.relogin()
            return await fn()
