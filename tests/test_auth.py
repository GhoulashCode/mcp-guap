"""Tests for auth, cookie resolution, and expired session detection."""

import json

import httpx
import pytest

from mcp_guap import auth
from mcp_guap import guap_client as gc


def test_resolve_cookie_priority(tmp_path, monkeypatch):
    cfg_file = tmp_path / "cookie.json"
    cfg_file.write_text(json.dumps({"cookie_string": "PHPSESSID=from_config"}), encoding="utf-8")
    explicit_file = tmp_path / "explicit.txt"
    explicit_file.write_text("PHPSESSID=from_explicit", encoding="utf-8")

    monkeypatch.setenv("GUAP_COOKIE_FILE", str(cfg_file))
    monkeypatch.delenv("GUAP_COOKIE", raising=False)

    assert auth.resolve_cookie() == "PHPSESSID=from_config"

    monkeypatch.setenv("GUAP_COOKIE", "PHPSESSID=from_env")
    assert auth.resolve_cookie() == "PHPSESSID=from_env"

    # Explicit cookie_file wins over env
    assert auth.resolve_cookie(explicit_file) == "PHPSESSID=from_explicit"


def test_is_authenticated_url_strict():
    assert auth._is_authenticated_url("https://pro.guap.ru/inside/profile") is True
    assert auth._is_authenticated_url("https://pro.guap.ru/inside/student/tasks/") is True
    # Regression: landing page must NOT be treated as authenticated
    assert auth._is_authenticated_url("https://pro.guap.ru/") is False
    sso_url = "https://sso.guap.ru/realms/master/protocol/openid-connect/auth"
    assert auth._is_authenticated_url(sso_url) is False
    assert auth._is_authenticated_url("https://evil.com/inside/profile") is False


@pytest.mark.asyncio
async def test_check_auth_valid_even_with_login_word_in_js(monkeypatch):
    monkeypatch.setenv("GUAP_COOKIE", "PHPSESSID=valid")
    html = """
    <html><body>
      <script>const lastLoginAt = '2026-03-01';</script>
      <h3 class="text-center">Иванов Алексей</h3>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["cookie"] == "PHPSESSID=valid"
        return httpx.Response(200, text=html, headers={"content-type": "text/html"})

    res = await auth.check_auth(transport=httpx.MockTransport(handler))
    assert res["valid"] is True
    assert res["full_name"] == "Иванов Алексей"


@pytest.mark.asyncio
async def test_check_auth_detects_sso_redirect():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "pro.guap.ru":
            return httpx.Response(
                302,
                headers={"location": "https://sso.guap.ru/realms/master/protocol/openid-connect/auth"},
            )
        return httpx.Response(
            200, text="<html><body>Sign in</body></html>", headers={"content-type": "text/html"}
        )

    res = await auth.check_auth("PHPSESSID=expired", transport=httpx.MockTransport(handler))
    assert res["valid"] is False
    assert "expired" in res["error"].lower()


@pytest.mark.asyncio
async def test_client_raises_auth_error_on_expired_redirect():
    """Expired cookies redirecting to SSO must raise AuthError, not silently return []."""
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "pro.guap.ru":
            return httpx.Response(302, headers={"location": "https://sso.guap.ru/realms/master/login"})
        return httpx.Response(
            200, text="<html><body>SSO</body></html>", headers={"content-type": "text/html"}
        )

    with pytest.raises(gc.AuthError):
        await gc.get_tasks_async("PHPSESSID=expired", transport=httpx.MockTransport(handler))
