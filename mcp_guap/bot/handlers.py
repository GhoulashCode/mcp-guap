"""Aiogram 3 router, strict single-user middleware, inline UI, report uploads, and AI chat."""

from __future__ import annotations

import asyncio
import logging
import tempfile
from collections.abc import Awaitable, Callable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from aiogram import BaseMiddleware, Bot, F, Router
from aiogram.enums import ChatAction, ParseMode
from aiogram.filters import Command
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    TelegramObject,
)

from .. import dashboard as guap_dashboard
from .. import guap_client as gc
from .. import lms_client as lms
from .ai_chat import AiChatEngine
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
)
from .monitor import compute_updates, fetch_snapshot
from .session import GuapSessionManager
from .state import BotStateStore

logger = logging.getLogger(__name__)


class AllowedUserMiddleware(BaseMiddleware):
    """Strict access-control middleware: only the configured owner user ID may interact."""

    def __init__(self, allowed_user_id: int) -> None:
        self.allowed_user_id = allowed_user_id

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        from_user = getattr(event, "from_user", None)
        if from_user is None or from_user.id != self.allowed_user_id:
            logger.warning(
                "Blocked unauthorized Telegram interaction from user_id=%s",
                getattr(from_user, "id", None),
            )
            return None
        return await handler(event, data)


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📊 Дашборд", callback_data="menu:dashboard"),
                InlineKeyboardButton(text="🔄 Проверить обновления", callback_data="menu:check"),
            ],
            [
                InlineKeyboardButton(text="📅 Сегодня", callback_data="menu:today"),
                InlineKeyboardButton(text="📆 Завтра", callback_data="menu:tomorrow"),
                InlineKeyboardButton(text="🗓 Неделя", callback_data="menu:week"),
            ],
            [
                InlineKeyboardButton(text="📝 Долги (pro)", callback_data="menu:tasks"),
                InlineKeyboardButton(text="📚 СДО ЛМС", callback_data="menu:lms"),
            ],
            [
                InlineKeyboardButton(text="🎓 Сессия", callback_data="menu:session"),
                InlineKeyboardButton(text="📢 Объявления", callback_data="menu:notices"),
            ],
            [
                InlineKeyboardButton(text="📖 Зачётка и журнал", callback_data="menu:marks"),
            ],
        ]
    )


async def _send_html_chunks(
    target: Message,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    chunks = chunk_text(text)
    for idx, chunk in enumerate(chunks):
        rm = reply_markup if idx == len(chunks) - 1 else None
        await target.answer(chunk, parse_mode=ParseMode.HTML, reply_markup=rm)


async def _send_plain_chunks(target: Message, text: str) -> None:
    for chunk in chunk_text(text):
        await target.answer(chunk)


def build_router(
    *,
    allowed_user_id: int,
    session: GuapSessionManager,
    store: BotStateStore,
    ai_chat: AiChatEngine,
) -> Router:
    router = Router(name="guap_bot")
    guard = AllowedUserMiddleware(allowed_user_id)
    router.message.middleware(guard)
    router.callback_query.middleware(guard)

    # Pending uploaded file awaiting target task selection: file_token -> {file_id, file_name}
    pending_uploads: dict[str, dict[str, str]] = {}

    async def _render_dashboard(msg: Message) -> None:
        dash = await session.call_pro(
            lambda ck: guap_dashboard.get_study_dashboard_async(ck, days_ahead=7, include_lms=True)
        )
        await _send_html_chunks(msg, format_dashboard(dash), reply_markup=main_menu_keyboard())

    async def _render_schedule(msg: Message, *, offset_days: int = 0, mode: str = "day") -> None:
        target_dt = (date.today() + timedelta(days=offset_days)).isoformat()
        days = await session.call_pro(
            lambda ck: gc.get_schedule_async(ck, target_date=target_dt, mode=mode)
        )
        if mode == "week":
            title = "Расписание на неделю"
        elif offset_days == 0:
            title = f"Пары сегодня ({target_dt})"
        else:
            title = f"Пары завтра ({target_dt})"
        await _send_html_chunks(msg, format_schedule(days, title), reply_markup=main_menu_keyboard())

    async def _render_session(msg: Message) -> None:
        exams = await session.call_pro(lambda ck: gc.get_session_schedule_async(ck))
        await _send_html_chunks(msg, format_session_exams(exams), reply_markup=main_menu_keyboard())

    async def _render_tasks(msg: Message) -> None:
        tasks = await session.call_pro(lambda ck: gc.get_tasks_async(ck, show_status=5))
        await _send_html_chunks(
            msg,
            format_tasks(tasks, "Несданные / непринятые задания"),
            reply_markup=main_menu_keyboard(),
        )

    async def _render_lms(msg: Message) -> None:
        courses, events, notifs = await asyncio.gather(
            session.call_lms(lambda: lms.lms_get_courses_async()),
            session.call_lms(lambda: lms.lms_get_events_async(limit=15)),
            session.call_lms(lambda: lms.lms_get_notifications_async(limit=10)),
        )
        await _send_html_chunks(
            msg,
            format_lms_overview(courses, events, notifs),
            reply_markup=main_menu_keyboard(),
        )

    async def _render_notices(msg: Message) -> None:
        notices = await session.call_pro(lambda ck: gc.get_notices_async(ck))
        await _send_html_chunks(msg, format_notices(notices), reply_markup=main_menu_keyboard())

    async def _render_marks(msg: Message) -> None:
        marks, journal = await asyncio.gather(
            session.call_pro(lambda ck: gc.get_marks_async(ck)),
            session.call_pro(lambda ck: gc.get_journal_async(ck)),
        )
        await _send_html_chunks(
            msg,
            format_marks_and_journal(marks, journal),
            reply_markup=main_menu_keyboard(),
        )

    async def _run_manual_check(msg: Message) -> None:
        state = store.load()
        snap = await fetch_snapshot(session)
        next_state, alerts = compute_updates(state, snap)
        store.save(next_state)
        if not state.initialized:
            await msg.answer(
                "✅ Базовое состояние сохранено. Теперь бот будет автоматически присылать "
                "пуши о новых объявлениях, оценках, заданиях и дедлайнах.",
                reply_markup=main_menu_keyboard(),
            )
            return
        if not alerts:
            await msg.answer(
                "✅ Новых обновлений на pro.guap.ru и lms.guap.ru нет.",
                reply_markup=main_menu_keyboard(),
            )
            return
        for alert in alerts:
            await _send_html_chunks(msg, alert)

    async def _safe_run(msg: Message, action: Callable[[], Awaitable[None]]) -> None:
        try:
            await action()
        except Exception as exc:
            logger.exception("Bot handler error: %s", exc)
            await msg.answer(f"⚠️ Ошибка: <code>{esc(exc)}</code>", parse_mode=ParseMode.HTML)

    # --- Commands ---

    @router.message(Command("start", "menu", "help"))
    async def cmd_start(msg: Message) -> None:
        ai_status = (
            f"включён (<code>{esc(ai_chat.config.model)}</code>)"
            if ai_chat.enabled
            else "выключен (добавь <code>GEMINI_API_KEY</code> или <code>AI_API_KEY</code> в .env)"
        )
        await msg.answer(
            "👋 <b>ГУАП Ассистент</b> (<code>pro.guap.ru</code> + <code>lms.guap.ru</code>)\n\n"
            "• Выбирай раздел кнопками ниже\n"
            "• Отправь файл (PDF/DOCX/ZIP), чтобы загрузить отчёт к заданию\n"
            f"• Или просто напиши вопрос текстом — ИИ-чат {ai_status}\n"
            "• /clear — очистить историю ИИ-чата",
            parse_mode=ParseMode.HTML,
            reply_markup=main_menu_keyboard(),
        )

    @router.message(Command("dashboard"))
    async def cmd_dashboard(msg: Message) -> None:
        await _safe_run(msg, lambda: _render_dashboard(msg))

    @router.message(Command("schedule"))
    async def cmd_schedule(msg: Message) -> None:
        await _safe_run(msg, lambda: _render_schedule(msg, offset_days=0, mode="day"))

    @router.message(Command("tomorrow"))
    async def cmd_tomorrow(msg: Message) -> None:
        await _safe_run(msg, lambda: _render_schedule(msg, offset_days=1, mode="day"))

    @router.message(Command("week"))
    async def cmd_week(msg: Message) -> None:
        await _safe_run(msg, lambda: _render_schedule(msg, offset_days=0, mode="week"))

    @router.message(Command("session"))
    async def cmd_session(msg: Message) -> None:
        await _safe_run(msg, lambda: _render_session(msg))

    @router.message(Command("tasks"))
    async def cmd_tasks(msg: Message) -> None:
        await _safe_run(msg, lambda: _render_tasks(msg))

    @router.message(Command("lms"))
    async def cmd_lms(msg: Message) -> None:
        await _safe_run(msg, lambda: _render_lms(msg))

    @router.message(Command("notices"))
    async def cmd_notices(msg: Message) -> None:
        await _safe_run(msg, lambda: _render_notices(msg))

    @router.message(Command("marks", "journal"))
    async def cmd_marks(msg: Message) -> None:
        await _safe_run(msg, lambda: _render_marks(msg))

    @router.message(Command("check"))
    async def cmd_check(msg: Message) -> None:
        await _safe_run(msg, lambda: _run_manual_check(msg))

    @router.message(Command("clear"))
    async def cmd_clear(msg: Message) -> None:
        ai_chat.clear_history(msg.chat.id)
        await msg.answer("🧹 История ИИ-чата очищена.")

    # --- Inline menu callbacks ---

    @router.callback_query(F.data.startswith("menu:"))
    async def cb_menu(cb: CallbackQuery) -> None:
        await cb.answer()
        if not cb.message or not isinstance(cb.message, Message):
            return
        action = (cb.data or "").split(":", 1)[1]
        dispatch: dict[str, Callable[[], Awaitable[None]]] = {
            "dashboard": lambda: _render_dashboard(cb.message),  # type: ignore[arg-type]
            "today": lambda: _render_schedule(cb.message, offset_days=0, mode="day"),  # type: ignore[arg-type]
            "tomorrow": lambda: _render_schedule(cb.message, offset_days=1, mode="day"),  # type: ignore[arg-type]
            "week": lambda: _render_schedule(cb.message, offset_days=0, mode="week"),  # type: ignore[arg-type]
            "session": lambda: _render_session(cb.message),  # type: ignore[arg-type]
            "tasks": lambda: _render_tasks(cb.message),  # type: ignore[arg-type]
            "lms": lambda: _render_lms(cb.message),  # type: ignore[arg-type]
            "notices": lambda: _render_notices(cb.message),  # type: ignore[arg-type]
            "marks": lambda: _render_marks(cb.message),  # type: ignore[arg-type]
            "check": lambda: _run_manual_check(cb.message),  # type: ignore[arg-type]
        }
        fn = dispatch.get(action)
        if fn:
            await _safe_run(cb.message, fn)

    # --- Direct document -> pro.guap.ru report upload flow ---

    @router.message(F.document)
    async def on_document(msg: Message) -> None:
        doc = msg.document
        if not doc:
            return

        async def _prepare_upload() -> None:
            tasks = await session.call_pro(lambda ck: gc.get_tasks_async(ck, show_status=5))
            candidates = [t for t in tasks if (t.status or "").lower() != "ожидает проверки"][:12]
            if not candidates:
                await msg.answer("Нет открытых несданных заданий для загрузки отчёта.")
                return

            token = str(msg.message_id)
            pending_uploads[token] = {
                "file_id": doc.file_id,
                "file_name": doc.file_name or "report.pdf",
                "caption": (msg.caption or "").strip(),
            }
            # Keep pending map bounded
            if len(pending_uploads) > 20:
                oldest = next(iter(pending_uploads))
                pending_uploads.pop(oldest, None)

            rows = [
                [
                    InlineKeyboardButton(
                        text=f"#{t.task_id} {t.discipline[:18]}: {t.name[:24]}",
                        callback_data=f"upload:{token}:{t.task_id}",
                    )
                ]
                for t in candidates
            ]
            rows.append([InlineKeyboardButton(text="✖ Отмена", callback_data=f"upload_cancel:{token}")])
            kb = InlineKeyboardMarkup(inline_keyboard=rows)
            await msg.answer(
                f"📎 Файл <code>{esc(doc.file_name)}</code> готов к отправке.\n"
                "Выбери задание на <code>pro.guap.ru</code>, куда загрузить отчёт:",
                parse_mode=ParseMode.HTML,
                reply_markup=kb,
            )

        await _safe_run(msg, _prepare_upload)

    @router.callback_query(F.data.startswith("upload_cancel:"))
    async def cb_upload_cancel(cb: CallbackQuery) -> None:
        token = (cb.data or "").split(":", 1)[1]
        pending_uploads.pop(token, None)
        await cb.answer("Отменено")
        if cb.message and isinstance(cb.message, Message):
            await cb.message.edit_text("✖ Загрузка отчёта отменена.")

    @router.callback_query(F.data.startswith("upload:"))
    async def cb_upload_submit(cb: CallbackQuery, bot: Bot) -> None:
        parts = (cb.data or "").split(":")
        if len(parts) != 3:
            await cb.answer("Некорректные данные", show_alert=True)
            return
        _, token, task_id_str = parts
        entry = pending_uploads.pop(token, None)
        if not entry:
            await cb.answer("Файл устарел, отправь его заново.", show_alert=True)
            return

        await cb.answer("Загружаю отчёт в pro.guap.ru…")
        if not cb.message or not isinstance(cb.message, Message):
            return

        async def _do_submit() -> None:
            task_id = int(task_id_str)
            with tempfile.TemporaryDirectory() as td:
                safe_name = gc._safe_filename(entry["file_name"])
                local_file = Path(td) / safe_name
                tg_file = await bot.get_file(entry["file_id"])
                if not tg_file.file_path:
                    raise RuntimeError("Telegram did not return a downloadable file_path.")
                await bot.download_file(tg_file.file_path, destination=local_file)

                res = await session.call_pro(
                    lambda ck: gc.submit_report_async(
                        ck,
                        task_id,
                        str(local_file),
                        comment=entry.get("caption", ""),
                    )
                )

            if res.get("success"):
                await cb.message.edit_text(  # type: ignore[union-attr]
                    f"✅ Отчёт <code>{esc(entry['file_name'])}</code> успешно загружен "
                    f"к заданию <code>#{task_id}</code>!",
                    parse_mode=ParseMode.HTML,
                )
            else:
                errs = "; ".join(res.get("errors") or ["Неизвестная ошибка"])
                await cb.message.edit_text(  # type: ignore[union-attr]
                    f"❌ Сервер отклонил отчёт: <code>{esc(errs)}</code>",
                    parse_mode=ParseMode.HTML,
                )

        await _safe_run(cb.message, _do_submit)

    # --- Free-text AI Chat handler (must be registered last) ---

    @router.message(F.text & ~F.text.startswith("/"))
    async def on_free_text(msg: Message, bot: Bot) -> None:
        text = (msg.text or "").strip()
        if not text:
            return

        async def _chat() -> None:
            await bot.send_chat_action(chat_id=msg.chat.id, action=ChatAction.TYPING)
            answer = await ai_chat.reply(msg.chat.id, text)
            await _send_plain_chunks(msg, answer)

        await _safe_run(msg, _chat)

    return router
