"""Localhost HTTP bridge (`guap-hub`) for integrating GUAP + AI Chat into an existing Telegram bot."""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import httpx
from aiohttp import web

from .. import dashboard as guap_dashboard
from .. import guap_client as gc
from .. import lms_client as lms
from .ai_chat import AiChatEngine
from .config import BotConfig, load_bot_config, load_dotenv_file
from .formatters import (
    chunk_text,
    esc,
    format_dashboard,
    format_lms_overview,
    format_marks_and_journal,
    format_notices,
    format_schedule,
    format_session_exams,
    format_tasks,
    markdown_to_telegram_html,
)
from .monitor import compute_updates, fetch_snapshot, run_monitor_loop
from .session import GuapSessionManager
from .state import BotStateStore

logger = logging.getLogger(__name__)


async def _send_telegram_html(token: str, chat_id: int, text: str) -> None:
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    async with httpx.AsyncClient(timeout=20.0) as client:
        for chunk in chunk_text(text):
            r = await client.post(
                url,
                json={
                    "chat_id": chat_id,
                    "text": chunk,
                    "parse_mode": "HTML",
                    "disable_web_page_preview": True,
                },
            )
            if not r.is_success:
                logger.warning("Telegram push failed (%s): %s", r.status_code, r.text[:200])


async def _download_telegram_file(token: str, file_id: str, dest: Path) -> None:
    async with httpx.AsyncClient(timeout=60.0) as client:
        r_meta = await client.post(
            f"https://api.telegram.org/bot{token}/getFile",
            json={"file_id": file_id},
        )
        r_meta.raise_for_status()
        meta = r_meta.json()
        if not meta.get("ok") or not (meta.get("result") or {}).get("file_path"):
            raise RuntimeError(f"Telegram getFile failed: {meta}")
        file_path = meta["result"]["file_path"]

        r_file = await client.get(f"https://api.telegram.org/file/bot{token}/{file_path}")
        r_file.raise_for_status()
        dest.write_bytes(r_file.content)


async def execute_action(
    action: str,
    *,
    session: GuapSessionManager,
    store: BotStateStore,
) -> str:
    """Execute a GUAP menu action and return Telegram-ready HTML text."""
    if action == "dashboard":
        dash = await session.call_pro(
            lambda ck: guap_dashboard.get_study_dashboard_async(ck, days_ahead=7, include_lms=True)
        )
        return format_dashboard(dash)

    if action in ("today", "tomorrow", "week"):
        offset = 1 if action == "tomorrow" else 0
        mode = "week" if action == "week" else "day"
        target_dt = (date.today() + timedelta(days=offset)).isoformat()
        days = await session.call_pro(
            lambda ck: gc.get_schedule_async(ck, target_date=target_dt, mode=mode)
        )
        title = (
            "Расписание на неделю"
            if mode == "week"
            else (f"Пары сегодня ({target_dt})" if offset == 0 else f"Пары завтра ({target_dt})")
        )
        return format_schedule(days, title)

    if action == "session":
        exams = await session.call_pro(lambda ck: gc.get_session_schedule_async(ck))
        return format_session_exams(exams)

    if action == "tasks":
        tasks = await session.call_pro(lambda ck: gc.get_tasks_async(ck, show_status=5))
        return format_tasks(tasks, "Несданные / непринятые задания")

    if action == "lms":
        courses, events, notifs = await asyncio.gather(
            session.call_lms(lambda: lms.lms_get_courses_async()),
            session.call_lms(lambda: lms.lms_get_events_async(limit=15)),
            session.call_lms(lambda: lms.lms_get_notifications_async(limit=10)),
        )
        return format_lms_overview(courses, events, notifs)

    if action == "notices":
        notices = await session.call_pro(lambda ck: gc.get_notices_async(ck))
        return format_notices(notices)

    if action == "marks":
        marks, journal = await asyncio.gather(
            session.call_pro(lambda ck: gc.get_marks_async(ck)),
            session.call_pro(lambda ck: gc.get_journal_async(ck)),
        )
        return format_marks_and_journal(marks, journal)

    if action == "check":
        state = store.load()
        snap = await fetch_snapshot(session)
        next_state, alerts = compute_updates(state, snap)
        store.save(next_state)
        if not state.initialized:
            return (
                "✅ Базовое состояние ГУАП сохранено. Теперь бот будет присылать пуши "
                "о новых объявлениях, оценках, заданиях и дедлайнах."
            )
        if not alerts:
            return "✅ Новых обновлений на <code>pro.guap.ru</code> и <code>lms.guap.ru</code> нет."
        return "\n\n".join(alerts)

    raise ValueError(f"Unknown GUAP action: {action!r}")


def create_hub_app(
    config: BotConfig,
    *,
    session: GuapSessionManager | None = None,
    store: BotStateStore | None = None,
    ai_chat: AiChatEngine | None = None,
    enable_monitor: bool = True,
) -> web.Application:
    sess = session or GuapSessionManager(username=config.guap_username, password=config.guap_password)
    st = store or BotStateStore(config.state_file)
    ai = ai_chat or AiChatEngine(config.ai, sess)

    app = web.Application()

    async def handle_health(_: web.Request) -> web.Response:
        return web.json_response(
            {
                "ok": True,
                "ai_enabled": ai.enabled,
                "ai_model": config.ai.model if ai.enabled else None,
                "auto_relogin": sess.can_auto_relogin,
            }
        )

    async def handle_action(request: web.Request) -> web.Response:
        try:
            body: dict[str, Any] = await request.json()
            action = str(body.get("action") or "").strip()
            html_out = await execute_action(action, session=sess, store=st)
            return web.json_response({"ok": True, "html": html_out, "chunks": chunk_text(html_out)})
        except Exception as exc:
            logger.exception("Hub /action failed: %s", exc)
            return web.json_response(
                {"ok": False, "error": str(exc), "html": f"⚠️ Ошибка ГУАП: <code>{esc(exc)}</code>"},
                status=500,
            )

    async def handle_chat(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            chat_id = int(body.get("chat_id") or config.allowed_user_id)
            text = str(body.get("text") or "").strip()
            if not text:
                return web.json_response({"ok": False, "error": "Empty message"}, status=400)
            reply = await ai.reply(chat_id, text)
            html_reply = markdown_to_telegram_html(reply)
            return web.json_response(
                {
                    "ok": True,
                    "text": reply,
                    "html": html_reply,
                    "chunks": chunk_text(reply),
                    "html_chunks": chunk_text(html_reply),
                }
            )
        except Exception as exc:
            logger.exception("Hub /chat failed: %s", exc)
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def handle_chat_clear(request: web.Request) -> web.Response:
        body = await request.json() if request.can_read_body else {}
        chat_id = int((body or {}).get("chat_id") or config.allowed_user_id)
        ai.clear_history(chat_id)
        return web.json_response({"ok": True})

    async def handle_upload_tasks(_: web.Request) -> web.Response:
        try:
            tasks = await sess.call_pro(lambda ck: gc.get_tasks_async(ck, show_status=5))
            candidates = [
                {
                    "task_id": t.task_id,
                    "discipline": t.discipline,
                    "name": t.name,
                    "deadline": t.deadline,
                }
                for t in tasks
                if (t.status or "").lower() != "ожидает проверки"
            ][:12]
            return web.json_response({"ok": True, "tasks": candidates})
        except Exception as exc:
            logger.exception("Hub /upload/tasks failed: %s", exc)
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

    async def handle_upload_submit(request: web.Request) -> web.Response:
        try:
            body = await request.json()
            task_id = int(body["task_id"])
            file_id = str(body["file_id"])
            file_name = str(body.get("file_name") or "report.pdf")
            caption = str(body.get("caption") or "")

            with tempfile.TemporaryDirectory() as td:
                safe_name = gc._safe_filename(file_name)
                local_file = Path(td) / safe_name
                await _download_telegram_file(config.bot_token, file_id, local_file)
                res = await sess.call_pro(
                    lambda ck: gc.submit_report_async(ck, task_id, str(local_file), comment=caption)
                )

            if res.get("success"):
                return web.json_response(
                    {
                        "ok": True,
                        "html": (
                            f"✅ Отчёт <code>{esc(file_name)}</code> успешно загружен "
                            f"к заданию <code>#{task_id}</code>!"
                        ),
                    }
                )
            errs = "; ".join(res.get("errors") or ["Неизвестная ошибка"])
            return web.json_response(
                {"ok": False, "error": errs, "html": f"❌ Сервер отклонил отчёт: <code>{esc(errs)}</code>"},
                status=400,
            )
        except Exception as exc:
            logger.exception("Hub /upload/submit failed: %s", exc)
            return web.json_response(
                {"ok": False, "error": str(exc), "html": f"⚠️ Ошибка загрузки: <code>{esc(exc)}</code>"},
                status=500,
            )

    app.router.add_get("/health", handle_health)
    app.router.add_post("/action", handle_action)
    app.router.add_post("/chat", handle_chat)
    app.router.add_post("/chat/clear", handle_chat_clear)
    app.router.add_get("/upload/tasks", handle_upload_tasks)
    app.router.add_post("/upload/submit", handle_upload_submit)

    if enable_monitor:
        stop_event = asyncio.Event()
        tz_name = os.environ.get("GUAP_TIMEZONE", "Europe/Moscow").strip() or "Europe/Moscow"

        async def _on_startup(a: web.Application) -> None:
            async def _push(msg_html: str) -> None:
                await _send_telegram_html(config.bot_token, config.allowed_user_id, msg_html)

            a["monitor_task"] = asyncio.create_task(
                run_monitor_loop(
                    send_html=_push,
                    session=sess,
                    store=st,
                    poll_interval_minutes=config.poll_interval_minutes,
                    digest_hour=config.digest_hour,
                    stop_event=stop_event,
                    timezone_name=tz_name,
                )
            )

        async def _on_cleanup(a: web.Application) -> None:
            stop_event.set()
            task = a.get("monitor_task")
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass

        app.on_startup.append(_on_startup)
        app.on_cleanup.append(_on_cleanup)

    return app


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    load_dotenv_file()

    try:
        config = load_bot_config()
    except ValueError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 1

    host = os.environ.get("GUAP_HUB_HOST", "127.0.0.1").strip() or "127.0.0.1"
    port = int(os.environ.get("GUAP_HUB_PORT", "18421"))

    app = create_hub_app(config)
    logger.info("Starting guap-hub on http://%s:%d (ai=%s)", host, port, config.ai.model or "disabled")
    web.run_app(app, host=host, port=port, print=None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
