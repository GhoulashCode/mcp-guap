"""Configuration and lightweight .env loader for guap-bot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from ..auth import get_default_cookie_path

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai"
OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1"


def load_dotenv_file(path: Path | str | None = None) -> bool:
    """Load KEY=VALUE pairs from a .env file into os.environ without overwriting existing vars."""
    target = Path(path) if path else Path.cwd() / ".env"
    if not target.exists() or not target.is_file():
        return False

    for raw_line in target.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if not key:
            continue
        if len(val) >= 2 and val[0] == val[-1] and val[0] in ("'", '"'):
            val = val[1:-1]
        os.environ.setdefault(key, val)
    return True


def get_default_state_path() -> Path:
    override = os.environ.get("GUAP_BOT_STATE_FILE", "").strip()
    if override:
        return Path(override).expanduser()
    return get_default_cookie_path().parent / "bot_state.json"


@dataclass(frozen=True)
class AiConfig:
    api_key: str
    base_url: str
    model: str
    max_history_messages: int = 16
    max_tool_rounds: int = 5

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.base_url and self.model)


@dataclass(frozen=True)
class BotConfig:
    bot_token: str
    allowed_user_id: int
    guap_username: str | None
    guap_password: str | None
    poll_interval_minutes: int
    digest_hour: int
    state_file: Path
    ai: AiConfig

    @property
    def can_auto_relogin(self) -> bool:
        return bool(self.guap_username and self.guap_password)


def _resolve_ai_config(env: dict[str, str]) -> AiConfig:
    explicit_key = env.get("AI_API_KEY", "").strip()
    gemini_key = env.get("GEMINI_API_KEY", "").strip()
    openai_key = env.get("OPENAI_API_KEY", "").strip()
    explicit_base = env.get("AI_BASE_URL", "").strip().rstrip("/")
    explicit_model = env.get("AI_MODEL", "").strip()

    if explicit_key:
        base_url = explicit_base or (
            GEMINI_OPENAI_BASE_URL if explicit_model.startswith("gemini") else OPENAI_DEFAULT_BASE_URL
        )
        model = explicit_model or (
            "gemini-2.5-flash" if "generativelanguage.googleapis.com" in base_url else "gpt-4o-mini"
        )
        return AiConfig(api_key=explicit_key, base_url=base_url, model=model)

    if gemini_key:
        return AiConfig(
            api_key=gemini_key,
            base_url=explicit_base or GEMINI_OPENAI_BASE_URL,
            model=explicit_model or "gemini-2.5-flash",
        )

    if openai_key:
        return AiConfig(
            api_key=openai_key,
            base_url=explicit_base or OPENAI_DEFAULT_BASE_URL,
            model=explicit_model or "gpt-4o-mini",
        )

    # Local OpenAI-compatible servers (e.g. Ollama) can work with AI_BASE_URL + AI_MODEL only
    if explicit_base and explicit_model:
        return AiConfig(api_key="local", base_url=explicit_base, model=explicit_model)

    return AiConfig(api_key="", base_url="", model="")


def load_bot_config(env: dict[str, str] | None = None) -> BotConfig:
    """Build and validate BotConfig from environment variables."""
    src = dict(os.environ) if env is None else env

    bot_token = src.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not bot_token:
        raise ValueError("TELEGRAM_BOT_TOKEN is required. Get a token from @BotFather.")

    raw_uid = src.get("TELEGRAM_ALLOWED_USER_ID", "").strip()
    if not raw_uid or not raw_uid.lstrip("-").isdigit():
        raise ValueError(
            "TELEGRAM_ALLOWED_USER_ID must be a valid integer Telegram user ID "
            "(get yours from @userinfobot)."
        )
    allowed_user_id = int(raw_uid)

    raw_poll = src.get("GUAP_POLL_INTERVAL_MINUTES", "20").strip()
    try:
        poll_interval = max(0, int(raw_poll))
    except ValueError as exc:
        raise ValueError(f"Invalid GUAP_POLL_INTERVAL_MINUTES: {raw_poll!r}") from exc

    raw_digest = src.get("GUAP_DIGEST_HOUR", "20").strip()
    try:
        digest_hour = int(raw_digest)
    except ValueError as exc:
        raise ValueError(f"Invalid GUAP_DIGEST_HOUR: {raw_digest!r}") from exc
    if digest_hour < -1 or digest_hour > 23:
        raise ValueError("GUAP_DIGEST_HOUR must be between -1 (disabled) and 23.")

    state_override = src.get("GUAP_BOT_STATE_FILE", "").strip()
    state_file = Path(state_override).expanduser() if state_override else get_default_state_path()

    return BotConfig(
        bot_token=bot_token,
        allowed_user_id=allowed_user_id,
        guap_username=src.get("GUAP_USERNAME", "").strip() or None,
        guap_password=src.get("GUAP_PASSWORD", "") or None,
        poll_interval_minutes=poll_interval,
        digest_hour=digest_hour,
        state_file=state_file,
        ai=_resolve_ai_config(src),
    )
