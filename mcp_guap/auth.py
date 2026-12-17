#!/usr/bin/env python3
"""Authentication and multi-domain SSO cookie management for pro.guap.ru & lms.guap.ru."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

GUAP_HOST = "pro.guap.ru"
GUAP_URL = f"https://{GUAP_HOST}"
LMS_HOST = "lms.guap.ru"
LMS_URL = f"https://{LMS_HOST}"
SSO_HOST = "sso.guap.ru"
SSO_AUTH_URL = f"https://{SSO_HOST}/realms/master/protocol/openid-connect/auth"

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

CAPTCHA_MARKERS = ("captcha", "recaptcha", "hcaptcha", "turnstile", "g-recaptcha")

logger = logging.getLogger(__name__)


def get_default_cookie_path() -> Path:
    """Return the platform-appropriate user config path for cookie.json."""
    override = os.environ.get("GUAP_COOKIE_FILE", "").strip()
    if override:
        return Path(override).expanduser()

    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))

    return base / "mcp-guap" / "cookie.json"


def _legacy_cookie_paths() -> list[Path]:
    pkg_dir = Path(__file__).parent
    return [
        pkg_dir / "cookie.json",
        pkg_dir.parent / "cookie.json",
        pkg_dir / "cookie.txt",
        pkg_dir.parent / "cookie.txt",
    ]


def _read_cookie_file_data(path: Path) -> tuple[str | None, list[dict]]:
    """Read (cookie_string, structured_cookies) from a JSON or plain-text cookie file."""
    if not path.exists() or not path.is_file():
        return None, []

    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return None, []

    if path.suffix.lower() == ".json":
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return raw, []
        if isinstance(data, dict):
            val = data.get("cookie_string")
            cookie_str = val.strip() if isinstance(val, str) and val.strip() else None
            entries = data.get("cookies")
            structured = entries if isinstance(entries, list) else []
            if not cookie_str and structured:
                cookie_str = "; ".join(
                    f"{c['name']}={c['value']}"
                    for c in structured
                    if isinstance(c, dict) and c.get("name")
                )
            return cookie_str or None, structured
        return None, []

    return raw, []


def _read_cookie_file(path: Path) -> str | None:
    cookie_str, _ = _read_cookie_file_data(path)
    return cookie_str


def get_saved_cookie(cookie_file: Path | None = None) -> str | None:
    """Read cookie string from the specified file, default config path, or legacy paths."""
    if cookie_file is not None:
        return _read_cookie_file(cookie_file)

    for path in (get_default_cookie_path(), *_legacy_cookie_paths()):
        cookie = _read_cookie_file(path)
        if cookie:
            return cookie

    return None


def load_cookie_entries(cookie_file: Path | None = None) -> list[dict]:
    """Return structured cookie dicts (name, value, domain, path) from cookie.json if available."""
    if cookie_file is not None:
        _, entries = _read_cookie_file_data(cookie_file)
        return entries

    for path in (get_default_cookie_path(), *_legacy_cookie_paths()):
        _, entries = _read_cookie_file_data(path)
        if entries:
            return entries

    return []


def resolve_cookie(cookie_file: Path | None = None) -> str | None:
    """Resolve the active GUAP session cookie string.

    Priority:
    1. Explicit `cookie_file` if provided
    2. `GUAP_COOKIE` environment variable
    3. Default user config file (`get_default_cookie_path()`)
    4. Legacy `cookie.json` / `cookie.txt` next to the package
    """
    if cookie_file is not None:
        return _read_cookie_file(cookie_file)

    env_cookie = os.environ.get("GUAP_COOKIE", "").strip()
    if env_cookie:
        return env_cookie

    return get_saved_cookie()


def _parse_cookie_string(cookie_string: str, default_domain: str = ".guap.ru") -> list[dict]:
    entries: list[dict] = []
    for part in cookie_string.split(";"):
        part = part.strip()
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if name:
            entries.append({"name": name, "value": value.strip(), "domain": default_domain, "path": "/"})
    return entries


def build_cookie_jar(
    cookie_string: str | None = None,
    cookie_file: Path | None = None,
) -> httpx.Cookies:
    """Build a domain-aware httpx.Cookies jar for pro.guap.ru, sso.guap.ru, and lms.guap.ru."""
    jar = httpx.Cookies()

    if cookie_string:
        for entry in _parse_cookie_string(cookie_string):
            jar.set(entry["name"], entry["value"], domain=entry["domain"], path=entry["path"])
        return jar

    env_cookie = os.environ.get("GUAP_COOKIE", "").strip()
    if env_cookie and cookie_file is None:
        for entry in _parse_cookie_string(env_cookie):
            jar.set(entry["name"], entry["value"], domain=entry["domain"], path=entry["path"])
        return jar

    entries = load_cookie_entries(cookie_file)
    if entries:
        for c in entries:
            name = c.get("name")
            value = c.get("value")
            if not name or value is None:
                continue
            domain = c.get("domain") or ".guap.ru"
            path = c.get("path") or "/"
            jar.set(name, value, domain=domain, path=path)
        return jar

    fallback = get_saved_cookie(cookie_file)
    if fallback:
        for entry in _parse_cookie_string(fallback):
            jar.set(entry["name"], entry["value"], domain=entry["domain"], path=entry["path"])
    return jar


def _extract_guap_cookies_from_jar(jar: httpx.Cookies) -> list[dict]:
    result: list[dict] = []
    for ck in jar.jar:
        domain = ck.domain or ""
        if domain.lstrip(".").endswith("guap.ru"):
            result.append(
                {
                    "name": ck.name,
                    "value": ck.value,
                    "domain": domain,
                    "path": ck.path or "/",
                }
            )
    return result


def _save_cookie_file(save_path: Path, cookie_data: dict) -> None:
    save_path.parent.mkdir(parents=True, exist_ok=True)
    save_path.write_text(
        json.dumps(cookie_data, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    if os.name != "nt":
        try:
            os.chmod(save_path, 0o600)
        except OSError:
            pass


def save_cookies_from_jar(jar: httpx.Cookies, save_path: Path | None = None) -> list[dict]:
    """Persist all *.guap.ru cookies from an httpx.Cookies jar into cookie.json."""
    target = save_path or get_default_cookie_path()
    guap_cookies = _extract_guap_cookies_from_jar(jar)
    if not guap_cookies:
        return []

    # Build a clean pro.guap.ru-compatible flat cookie_string (deduplicated by name,
    # preferring pro.guap.ru / .guap.ru over sso.guap.ru when names collide)
    by_name: dict[str, str] = {}
    for c in guap_cookies:
        domain = (c.get("domain") or "").lstrip(".")
        if domain in (GUAP_HOST, "guap.ru", LMS_HOST) or c["name"] not in by_name:
            by_name[c["name"]] = c["value"]
    cookie_string = "; ".join(f"{k}={v}" for k, v in by_name.items())

    cookie_data = {
        "url": GUAP_URL,
        "cookies": guap_cookies,
        "cookie_string": cookie_string,
        "domain": ".guap.ru",
    }
    _save_cookie_file(target, cookie_data)
    return guap_cookies


def _is_authenticated_url(url: str) -> bool:
    """Return True only when the URL is an authenticated /inside/ page on pro.guap.ru."""
    parsed = urlparse(url)
    return parsed.hostname == GUAP_HOST and parsed.path.startswith("/inside/")


def is_authenticated_response(response: httpx.Response) -> bool:
    """Verify an HTTP response is an authenticated pro.guap.ru /inside/ page."""
    if response.status_code != 200:
        return False

    final_url = urlparse(str(response.url))
    if final_url.hostname != GUAP_HOST:
        return False

    if not final_url.path.startswith("/inside/"):
        return False

    content_type = response.headers.get("content-type", "").lower()
    if "text/html" in content_type:
        lowered = response.text.lower()
        if "sso.guap.ru/realms/" in lowered and "Вход в личный кабинет" in response.text:
            return False

    return True


def is_lms_authenticated_response(response: httpx.Response) -> bool:
    """Verify an HTTP response is an authenticated lms.guap.ru page (not login/SSO)."""
    if response.status_code != 200:
        return False

    final_url = urlparse(str(response.url))
    if final_url.hostname != LMS_HOST:
        return False

    if final_url.path.startswith("/login/"):
        return False

    return True


async def _bootstrap_lms_on_client(client: httpx.AsyncClient) -> bool:
    """Follow Moodle OAuth2 SSO redirect using an already-authenticated Keycloak client."""
    r = await client.get(f"{LMS_URL}/my/courses.php")
    if is_lms_authenticated_response(r):
        return True

    if urlparse(str(r.url)).hostname == LMS_HOST and urlparse(str(r.url)).path.startswith("/login/"):
        soup = BeautifulSoup(r.text, "lxml")
        oidc_link = next(
            (
                a.get("href")
                for a in soup.select("a[href]")
                if "auth/oauth2/login.php" in (a.get("href") or "")
            ),
            None,
        )
        if oidc_link:
            if oidc_link.startswith("/"):
                oidc_link = LMS_URL + oidc_link
            r2 = await client.get(oidc_link)
            return is_lms_authenticated_response(r2)

    return False


async def authenticate_with_credentials(
    username: str | None = None,
    password: str | None = None,
    *,
    save_path: Path | None = None,
    include_lms: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    """Fast headless SSO login via httpx against sso.guap.ru (no Playwright required).

    Authenticates into pro.guap.ru and optionally bootstraps lms.guap.ru in the same SSO session.
    Falls back with a clear error if SSO presents a CAPTCHA or 2FA challenge.
    """
    user = (username or os.environ.get("GUAP_USERNAME", "")).strip()
    pwd = password if password is not None else os.environ.get("GUAP_PASSWORD", "")

    if not user or not pwd:
        return {
            "success": False,
            "error": (
                "Missing credentials. Provide username and password or set "
                "GUAP_USERNAME and GUAP_PASSWORD environment variables."
            ),
        }

    target_path = save_path or get_default_cookie_path()

    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=30.0,
            headers={"User-Agent": DEFAULT_USER_AGENT},
            transport=transport,
        ) as client:
            r = await client.get(f"{GUAP_URL}/inside/profile")
            soup = BeautifulSoup(r.text, "lxml")

            # If pro.guap.ru rendered a landing page instead of redirecting straight to SSO
            if urlparse(str(r.url)).hostname == GUAP_HOST and not is_authenticated_response(r):
                login_a = (
                    soup.find("a", string=lambda s: bool(s and "Вход" in s))
                    or soup.select_one('a[href*="oauth"], a[href*="login"], a[href*="sso"]')
                )
                if login_a and login_a.get("href"):
                    href = str(login_a["href"])
                    if href.startswith("/"):
                        href = GUAP_URL + href
                    r = await client.get(href)
                    soup = BeautifulSoup(r.text, "lxml")

            low = r.text.lower()
            if any(marker in low for marker in CAPTCHA_MARKERS):
                return {
                    "success": False,
                    "error": (
                        "SSO login page requires CAPTCHA verification. "
                        "Please use browser authentication ('authenticate' or 'guap pro auth')."
                    ),
                }

            form = soup.select_one("form#kc-form-login") or soup.select_one("form")
            if not form or not form.get("action"):
                return {
                    "success": False,
                    "error": f"Could not locate SSO login form at {r.url}.",
                }

            action = str(form["action"])
            if action.startswith("/"):
                action = f"{r.url.scheme}://{r.url.host}{action}"

            form_data: dict[str, str] = {}
            for inp in form.select("input"):
                name = inp.get("name")
                if name:
                    form_data[str(name)] = str(inp.get("value") or "")
            form_data["username"] = user
            form_data["password"] = pwd

            r2 = await client.post(action, data=form_data)
            if not is_authenticated_response(r2):
                soup2 = BeautifulSoup(r2.text, "lxml")
                errs = [
                    e.get_text(" ", strip=True)
                    for e in soup2.select(".alert, .kc-feedback-text, #input-error, .error")
                    if e.get_text(strip=True)
                ]
                err_msg = (
                    "; ".join(errs)
                    if errs
                    else f"SSO login did not reach /inside/ (landed on {r2.url})"
                )
                return {"success": False, "error": err_msg}

            lms_ok = False
            if include_lms:
                try:
                    lms_ok = await _bootstrap_lms_on_client(client)
                except Exception as exc:
                    logger.warning("LMS SSO bootstrap skipped due to error: %s", exc)

            guap_cookies = save_cookies_from_jar(client.cookies, target_path)
            if not guap_cookies:
                return {"success": False, "error": "Authenticated, but no guap.ru cookies were captured."}

            logger.info(
                "SSO authentication succeeded (%d cookies saved to %s, lms=%s)",
                len(guap_cookies),
                target_path,
                lms_ok,
            )

            return {
                "success": True,
                "cookies": guap_cookies,
                "save_path": str(target_path),
                "pro_authenticated": True,
                "lms_authenticated": lms_ok,
            }
    except Exception as exc:
        return {"success": False, "error": str(exc)}


async def ensure_playwright_browsers() -> bool:
    """Ensure Playwright Chromium is available, installing it if necessary."""
    from playwright.async_api import async_playwright

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            await browser.close()
            return True
    except Exception:
        pass

    logger.info("Installing Playwright Chromium browser (this may take 1-2 minutes)...")

    def _install() -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            capture_output=True,
            text=True,
            timeout=300,
        )

    try:
        result = await asyncio.to_thread(_install)
        if result.returncode == 0:
            logger.info("Playwright Chromium installed successfully.")
            return True
        logger.error("Failed to install Playwright Chromium: %s", result.stderr.strip())
        return False
    except Exception as e:
        logger.error("Error installing Playwright Chromium: %s", e)
        return False


async def authenticate_with_browser(
    save_path: Path | None = None,
    timeout: int = 120,
    headless: bool = False,
) -> dict:
    """Authenticate via Playwright browser and save session cookies.

    Writes progress strictly via logging (never stdout) so MCP stdio stays intact.
    """
    from playwright.async_api import async_playwright

    if save_path is None:
        save_path = get_default_cookie_path()

    if not await ensure_playwright_browsers():
        return {
            "success": False,
            "error": (
                "Failed to install Playwright browsers. "
                "Please install manually: playwright install chromium"
            ),
        }

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        try:
            context = await browser.new_context()
            page = await context.new_page()

            logger.info("Opening %s for authentication (timeout: %ss)...", GUAP_URL, timeout)

            await page.goto(f"{GUAP_URL}/inside/profile", wait_until="domcontentloaded")

            if not _is_authenticated_url(page.url):
                try:
                    login_btn = page.locator('text="Вход в личный кабинет"').first
                    if await login_btn.is_visible(timeout=2000):
                        await login_btn.click()
                        logger.info("Clicked login button; waiting for SSO login...")
                except Exception:
                    logger.info("Already on SSO or login page; waiting for user sign-in...")

            deadline = time.monotonic() + timeout
            authenticated = False

            while time.monotonic() < deadline:
                if _is_authenticated_url(page.url):
                    authenticated = True
                    logger.info("Authentication succeeded at %s", page.url)
                    break
                await asyncio.sleep(0.5)

            if not authenticated:
                return {
                    "success": False,
                    "error": f"Timeout: authentication was not completed within {timeout} seconds.",
                }

            cookies = await context.cookies()
            guap_cookies = [
                c
                for c in cookies
                if (c.get("domain") or "").lstrip(".").endswith("guap.ru")
            ]

            if not guap_cookies:
                return {
                    "success": False,
                    "error": "No cookies found for guap.ru domain after login.",
                }

            cookie_string = "; ".join(f"{c['name']}={c['value']}" for c in guap_cookies)

            cookie_data = {
                "url": GUAP_URL,
                "cookies": guap_cookies,
                "cookie_string": cookie_string,
                "domain": ".guap.ru",
            }
            _save_cookie_file(save_path, cookie_data)

            cookie_names = [c["name"] for c in guap_cookies]
            logger.info(
                "Saved %d cookies (%s) to %s",
                len(guap_cookies),
                ", ".join(cookie_names),
                save_path,
            )

            return {
                "success": True,
                "cookies": guap_cookies,
                "cookie_string": cookie_string,
                "save_path": str(save_path),
            }
        finally:
            await browser.close()


async def check_auth(
    cookie_string: str | None = None,
    *,
    check_lms: bool = False,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    """Check whether the resolved or provided session cookies are valid."""
    if cookie_string is None:
        cookie_string = resolve_cookie()

    if not cookie_string:
        return {"valid": False, "error": "No cookies provided or found"}

    jar = build_cookie_jar(cookie_string if os.environ.get("GUAP_COOKIE") else None)
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    if cookie_string and not list(jar.jar):
        headers["Cookie"] = cookie_string
    elif cookie_string and cookie_string != get_saved_cookie():
        # Caller passed an explicit cookie_string directly
        jar = build_cookie_jar(cookie_string)

    try:
        async with httpx.AsyncClient(
            base_url=GUAP_URL,
            cookies=jar,
            headers=headers,
            follow_redirects=True,
            timeout=30,
            transport=transport,
        ) as client:
            response = await client.get("/inside/profile")

            if not is_authenticated_response(response):
                return {
                    "valid": False,
                    "status_code": response.status_code,
                    "url": str(response.url),
                    "error": "Invalid or expired cookies (redirected out of /inside/)",
                }

            soup = BeautifulSoup(response.text, "lxml")
            name_el = soup.select_one("h3.text-center")
            full_name = name_el.get_text(strip=True) if name_el else ""

            result: dict = {
                "valid": True,
                "status_code": response.status_code,
                "url": str(response.url),
                "full_name": full_name or None,
            }

            if check_lms:
                try:
                    lms_valid = await _bootstrap_lms_on_client(client)
                    result["lms_valid"] = lms_valid
                    if lms_valid and transport is None:
                        save_cookies_from_jar(client.cookies)
                except Exception as exc:
                    result["lms_valid"] = False
                    result["lms_error"] = str(exc)

            return result

    except Exception as e:
        return {"valid": False, "error": str(e)}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(message)s")

    if len(sys.argv) > 1 and sys.argv[1] == "check":
        result = asyncio.run(check_auth(check_lms=True))
        print(json.dumps(result, indent=2, ensure_ascii=False))
        sys.exit(0 if result.get("valid") else 1)
    else:
        result = asyncio.run(authenticate_with_browser())
        if result.get("success"):
            print(f"Authentication succeeded. Cookies saved to: {result['save_path']}")
        else:
            print(f"Error: {result.get('error')}", file=sys.stderr)
            sys.exit(1)
