"""Tests for the Telegram bot: config, access control, monitor diff engine, auto-relogin, and AI chat."""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import httpx
import pytest

from mcp_guap import auth
from mcp_guap import guap_client as gc
from mcp_guap import lms_client as lms
from mcp_guap.bot.ai_chat import AiChatEngine
from mcp_guap.bot.config import GEMINI_OPENAI_BASE_URL, AiConfig, load_bot_config, load_dotenv_file
from mcp_guap.bot.formatters import chunk_text, esc, markdown_to_telegram_html
from mcp_guap.bot.handlers import AllowedUserMiddleware
from mcp_guap.bot.monitor import MonitorSnapshot, compute_updates
from mcp_guap.bot.session import GuapSessionManager
from mcp_guap.bot.state import BotStateStore, MonitorState


def test_bot_config_and_ai_auto_detection(tmp_path, monkeypatch):
    env_file = tmp_path / ".env"
    env_file.write_text('CUSTOM_TEST_KEY="hello"\n# comment\n', encoding="utf-8")
    monkeypatch.delenv("CUSTOM_TEST_KEY", raising=False)
    assert load_dotenv_file(env_file) is True
    assert load_dotenv_file(tmp_path / "missing.env") is False

    cfg_gemini = load_bot_config(
        {
            "TELEGRAM_BOT_TOKEN": "123:ABC",
            "TELEGRAM_ALLOWED_USER_ID": "999999",
            "GEMINI_API_KEY": "AIzaTest",
        }
    )
    assert cfg_gemini.allowed_user_id == 999999
    assert cfg_gemini.ai.enabled is True
    assert cfg_gemini.ai.base_url == GEMINI_OPENAI_BASE_URL
    assert cfg_gemini.ai.model == "gemini-2.5-flash"

    cfg_no_ai = load_bot_config(
        {
            "TELEGRAM_BOT_TOKEN": "123:ABC",
            "TELEGRAM_ALLOWED_USER_ID": "999999",
        }
    )
    assert cfg_no_ai.ai.enabled is False

    with pytest.raises(ValueError):
        load_bot_config({"TELEGRAM_BOT_TOKEN": "123:ABC", "TELEGRAM_ALLOWED_USER_ID": "not-an-int"})


def test_monitor_baseline_and_diff_alerts(tmp_path):
    store = BotStateStore(tmp_path / "state.json")
    now = datetime(2026, 12, 18, 12, 0, tzinfo=UTC)

    snap1 = MonitorSnapshot(
        tasks=[
            gc.Task(10, "АиГ", 1, "КР 1", None, "0", "12", "КР", "25.12.2026", "", "Т1", 1),
        ],
        reports=[
            gc.ReportItem(500, 10, "КР 1", "Т1", 1, "ожидает проверки", None, "17.12.2026", None, True),
        ],
        notices=[
            gc.Notice(1, "Старое", None, None, "Деканат", 1, "01.12.2026", "Текст", "info", False),
        ],
        lms_events=[],
        lms_conversations=[{"id": 7, "members": ["Преп"], "unread_count": 0, "last_message": ""}],
    )

    # First run must NOT spam historical items
    st1, alerts1 = compute_updates(MonitorState(), snap1, now=now)
    assert st1.initialized is True
    assert alerts1 == []
    store.save(st1)
    loaded = store.load()
    assert loaded.initialized is True
    assert loaded.tasks == {"10": "не сдано"}

    # Second run with changes across all categories
    soon_ts = int(now.timestamp()) + 3600 * 6  # 6 hours ahead
    snap2 = MonitorSnapshot(
        tasks=[
            gc.Task(10, "АиГ", 1, "КР 1", None, "0", "12", "КР", "25.12.2026", "", "Т1", 1),
            gc.Task(11, "ОПД", 2, "Отчёт 1", None, "0", "0", "Пр", "19.12.2026", "", "Т2", 2),
        ],
        reports=[
            gc.ReportItem(500, 10, "КР 1", "Т1", 1, "принят", "11/12", "17.12.2026", None, False),
        ],
        notices=[
            gc.Notice(1, "Старое", None, None, "Деканат", 1, "01.12.2026", "Текст", "info", False),
            gc.Notice(
                2, "Защита завтра", "ОПД", 2, "Лезова", 2, "18.12.2026", "Приходите к 10", "danger", True
            ),
        ],
        lms_events=[
            lms.LmsEvent(
                99, "Тест закрывается", 3096, "Физика", "quiz", soon_ts, "2026-12-18T18:00:00Z",
                "сегодня, 21:00", "https://lms.guap.ru/mod/quiz/view.php?id=1", "Перейти", False
            )
        ],
        lms_conversations=[
            {"id": 7, "members": ["Преп"], "unread_count": 1, "last_message": "Тестирование завтра"}
        ],
    )

    st2, alerts2 = compute_updates(loaded, snap2, now=now)
    joined = "\n".join(alerts2)
    assert "Новое задание" in joined
    assert "Обновление по отчёту" in joined and "11/12" in joined
    assert "Новое объявление" in joined and "Защита завтра" in joined
    assert "Новое сообщение в ЛМС" in joined
    assert "Скоро дедлайн" in joined
    assert "Событие в ЛМС менее чем через 24ч" in joined

    # Third identical run must produce zero duplicate alerts
    _, alerts3 = compute_updates(st2, snap2, now=now)
    assert alerts3 == []


@pytest.mark.asyncio
async def test_session_manager_auto_relogin_on_auth_error(monkeypatch):
    state = {"cookie": "PHPSESSID=expired", "relogins": 0}

    monkeypatch.setattr(auth, "resolve_cookie", lambda: state["cookie"])

    async def fake_relogin(username=None, password=None, include_lms=True):
        state["relogins"] += 1
        state["cookie"] = "PHPSESSID=fresh"
        return {"success": True, "cookies": [{"name": "PHPSESSID", "value": "fresh"}]}

    monkeypatch.setattr(auth, "authenticate_with_credentials", fake_relogin)

    mgr = GuapSessionManager(username="u@example.com", password="pw")

    async def op(ck: str) -> str:
        if ck == "PHPSESSID=expired":
            raise gc.AuthError("expired")
        return f"OK:{ck}"

    res = await mgr.call_pro(op)
    assert res == "OK:PHPSESSID=fresh"
    assert state["relogins"] == 1


@pytest.mark.asyncio
async def test_ai_chat_tool_calling_loop_and_disabled_mode(monkeypatch):
    mgr = GuapSessionManager()

    # 1. Disabled mode returns helpful setup instructions
    disabled_engine = AiChatEngine(AiConfig("", "", ""), mgr)
    msg = await disabled_engine.reply(1, "привет")
    assert "GEMINI_API_KEY" in msg

    # 2. Active mode performs tool call -> tool result -> final answer
    monkeypatch.setattr(auth, "resolve_cookie", lambda: "PHPSESSID=ok")

    async def fake_schedule(cookie, target_date=None, mode="day"):
        return [
            gc.DaySchedule(
                date="2026-12-18",
                lessons=[
                    gc.ScheduleLesson("1", "09:30 - 11:00", "Л", "Физика", "Горелая", ["1638"], "12-02")
                ],
            )
        ]

    monkeypatch.setattr(gc, "get_schedule_async", fake_schedule)

    round_num = 0

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal round_num
        round_num += 1
        body = json.loads(request.content.decode("utf-8"))
        if round_num == 1:
            assert any(t["function"]["name"] == "get_schedule" for t in body["tools"])
            return httpx.Response(
                200,
                json={
                    "choices": [
                        {
                            "message": {
                                "role": "assistant",
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "type": "function",
                                        "function": {
                                            "name": "get_schedule",
                                            "arguments": json.dumps({"date": "2026-12-18", "mode": "day"}),
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
            )
        tool_msgs = [m for m in body["messages"] if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        assert "Физика" in tool_msgs[0]["content"]
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "Сегодня в 09:30 Физика в аудитории 12-02.",
                        }
                    }
                ]
            },
        )

    engine = AiChatEngine(
        AiConfig(api_key="test-key", base_url="https://llm.example/v1", model="test-model"),
        mgr,
        transport=httpx.MockTransport(llm_handler),
    )
    reply = await engine.reply(42, "какие пары сегодня?")
    assert "12-02" in reply
    assert round_num == 2

    engine.clear_history(42)
    assert 42 not in engine._histories


@pytest.mark.asyncio
async def test_allowed_user_middleware_and_chunking():
    mw = AllowedUserMiddleware(allowed_user_id=777)
    called = False

    async def handler(event, data):
        nonlocal called
        called = True
        return "ALLOWED"

    # Unauthorized user blocked
    res_bad = await mw(handler, SimpleNamespace(from_user=SimpleNamespace(id=111)), {})
    assert res_bad is None
    assert called is False

    # Owner allowed
    res_ok = await mw(handler, SimpleNamespace(from_user=SimpleNamespace(id=777)), {})
    assert res_ok == "ALLOWED"
    assert called is True

    # Chunking, Markdown-to-HTML, and HTML escaping
    assert esc("<b>&</b>") == "&lt;b&gt;&amp;&lt;/b&gt;"
    rendered = markdown_to_telegram_html("**ИАП ГУАП** — ауд. `24-06` и [сайт](https://guap.ru)")
    assert "<b>ИАП ГУАП</b>" in rendered
    assert "<code>24-06</code>" in rendered
    assert '<a href="https://guap.ru">сайт</a>' in rendered
    big = "\n".join(f"Line {i} " + ("x" * 50) for i in range(100))
    chunks = chunk_text(big, limit=500)
    assert len(chunks) > 1
    assert all(len(c) <= 500 for c in chunks)
