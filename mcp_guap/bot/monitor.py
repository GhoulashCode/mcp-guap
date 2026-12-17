"""Background push monitor and diff engine for pro.guap.ru & lms.guap.ru."""

from __future__ import annotations

import asyncio
import html
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from .. import dashboard as guap_dashboard
from .. import guap_client as gc
from .. import lms_client as lms
from .session import GuapSessionManager
from .state import BotStateStore, MonitorState

logger = logging.getLogger(__name__)


@dataclass
class MonitorSnapshot:
    tasks: list[gc.Task] = field(default_factory=list)
    reports: list[gc.ReportItem] = field(default_factory=list)
    notices: list[gc.Notice] = field(default_factory=list)
    lms_events: list[lms.LmsEvent] = field(default_factory=list)
    lms_conversations: list[dict[str, Any]] = field(default_factory=list)


def _esc(val: object) -> str:
    return html.escape(str(val or ""))


def _parse_ru_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip()[:10], "%d.%m.%Y").replace(tzinfo=UTC)
    except ValueError:
        return None


def compute_updates(
    prev: MonitorState,
    snap: MonitorSnapshot,
    *,
    now: datetime | None = None,
) -> tuple[MonitorState, list[str]]:
    """Compare a fresh snapshot against `prev` state and produce (next_state, html_alerts).

    On the very first run (`prev.initialized is False`), populates baseline state silently
    without flooding the user with historical items.
    """
    ref_now = now or datetime.now(tz=UTC)
    alerts: list[str] = []

    next_tasks = {str(t.task_id): (t.status or "не сдано") for t in snap.tasks}
    next_reports = {
        str(r.report_id): {"status": r.status, "points": r.points}
        for r in snap.reports
        if r.report_id is not None
    }
    next_notice_ids = sorted({n.notice_id for n in snap.notices if n.notice_id is not None})
    next_event_ids = sorted({ev.event_id for ev in snap.lms_events})
    next_conv_unread = {
        str(cv.get("id")): int(cv.get("unread_count") or 0)
        for cv in snap.lms_conversations
        if cv.get("id") is not None
    }
    alerted_deadlines = set(prev.alerted_deadlines)

    if prev.initialized:
        # 1. New pro.guap.ru tasks
        for t in snap.tasks:
            tid = str(t.task_id)
            if tid not in prev.tasks:
                dl = f"\nДедлайн: <b>{_esc(t.deadline)}</b>" if t.deadline else ""
                alerts.append(
                    f"🆕 <b>Новое задание на pro.guap.ru</b>\n"
                    f"<b>{_esc(t.discipline)}</b>\n"
                    f"{_esc(t.name)} (#{t.task_id}){dl}"
                )

        # 2. Report status or points changes
        for r in snap.reports:
            if r.report_id is None:
                continue
            rid = str(r.report_id)
            old = prev.reports.get(rid)
            if old is None:
                continue
            if old.get("status") != r.status or old.get("points") != r.points:
                pts = f" ({_esc(r.points)})" if r.points else ""
                low_st = r.status.lower()
                icon = "✅" if low_st == "принят" else ("❌" if "не принят" in low_st else "📝")
                alerts.append(
                    f"{icon} <b>Обновление по отчёту</b>\n"
                    f"{_esc(r.task_name)} (#{r.task_id})\n"
                    f"Статус: <b>{_esc(r.status)}</b>{pts}\n"
                    f"Преподаватель: {_esc(r.teacher)}"
                )

        # 3. New notices on pro.guap.ru
        old_notices = set(prev.notice_ids)
        for n in snap.notices:
            if n.notice_id is None or n.notice_id in old_notices:
                continue
            subj = f" ({_esc(n.subject)})" if n.subject else ""
            preview = _esc(n.body[:350] + ("…" if len(n.body) > 350 else ""))
            alerts.append(
                f"📢 <b>Новое объявление</b>{subj}\n"
                f"<b>{_esc(n.title)}</b>\n"
                f"<i>{_esc(n.author)} · {_esc(n.published_at)}</i>\n\n"
                f"{preview}"
            )

        # 4. New unread LMS conversations/messages
        for cv in snap.lms_conversations:
            cid = str(cv.get("id"))
            unread_now = int(cv.get("unread_count") or 0)
            unread_prev = prev.lms_conv_unread.get(cid, 0)
            if unread_now > unread_prev and unread_now > 0:
                members = ", ".join(cv.get("members") or []) or "Собеседник"
                msg = str(cv.get("last_message") or "")
                preview = _esc(msg[:350] + ("…" if len(msg) > 350 else ""))
                alerts.append(
                    f"💬 <b>Новое сообщение в ЛМС</b>\n"
                    f"От: <b>{_esc(members)}</b>\n\n"
                    f"{preview}"
                )

        # 5. Deadline alerts within 24 hours (pro tasks + LMS events)
        today_utc = ref_now.date()
        tomorrow_utc = today_utc + timedelta(days=1)
        for t in snap.tasks:
            st = (t.status or "").lower()
            if st in ("принят", "ожидает проверки"):
                continue
            dl_dt = _parse_ru_date(t.deadline)
            if dl_dt and today_utc <= dl_dt.date() <= tomorrow_utc:
                key = f"task:{t.task_id}:{t.deadline}"
                if key not in alerted_deadlines:
                    alerted_deadlines.add(key)
                    alerts.append(
                        f"⏰ <b>Скоро дедлайн (pro.guap.ru)</b>\n"
                        f"<b>{_esc(t.discipline)}</b> — {_esc(t.name)} (#{t.task_id})\n"
                        f"Срок: <b>{_esc(t.deadline)}</b>"
                    )

        now_ts = int(ref_now.timestamp())
        for ev in snap.lms_events:
            if ev.due_timestamp is None:
                continue
            delta = ev.due_timestamp - now_ts
            if 0 < delta <= 24 * 3600:
                key = f"lms_event:{ev.event_id}:{ev.due_timestamp}"
                if key not in alerted_deadlines:
                    alerted_deadlines.add(key)
                    alerts.append(
                        f"⏰ <b>Событие в ЛМС менее чем через 24ч</b>\n"
                        f"<b>{_esc(ev.course_name)}</b>\n"
                        f"[{_esc(ev.mod_type)}] {_esc(ev.name)}\n"
                        f"Время: <b>{_esc(ev.due_text or ev.due_iso)}</b>"
                    )

    next_state = MonitorState(
        initialized=True,
        tasks=next_tasks,
        reports=next_reports,
        notice_ids=next_notice_ids,
        lms_event_ids=next_event_ids,
        lms_conv_unread=next_conv_unread,
        alerted_deadlines=sorted(alerted_deadlines),
        last_digest_date=prev.last_digest_date,
    )
    return next_state, alerts


async def fetch_snapshot(session: GuapSessionManager) -> MonitorSnapshot:
    """Fetch current pro.guap.ru + lms.guap.ru state in parallel with partial-failure resilience."""
    tasks_coro = session.call_pro(lambda ck: gc.get_tasks_async(ck))
    reports_coro = session.call_pro(lambda ck: gc.get_reports_async(ck))
    notices_coro = session.call_pro(lambda ck: gc.get_notices_async(ck))
    events_coro = session.call_lms(lambda: lms.lms_get_events_async(limit=30))
    notifs_coro = session.call_lms(lambda: lms.lms_get_notifications_async(limit=15))

    results = await asyncio.gather(
        tasks_coro,
        reports_coro,
        notices_coro,
        events_coro,
        notifs_coro,
        return_exceptions=True,
    )

    snap = MonitorSnapshot()
    if not isinstance(results[0], Exception):
        snap.tasks = results[0]
    else:
        logger.warning("Monitor tasks fetch failed: %s", results[0])

    if not isinstance(results[1], Exception):
        snap.reports = results[1]
    else:
        logger.warning("Monitor reports fetch failed: %s", results[1])

    if not isinstance(results[2], Exception):
        snap.notices = results[2]
    else:
        logger.warning("Monitor notices fetch failed: %s", results[2])

    if not isinstance(results[3], Exception):
        snap.lms_events = results[3]
    else:
        logger.warning("Monitor LMS events fetch failed: %s", results[3])

    if not isinstance(results[4], Exception):
        snap.lms_conversations = list(results[4].get("conversations") or [])
    else:
        logger.warning("Monitor LMS notifications fetch failed: %s", results[4])

    return snap


async def build_evening_digest_text(session: GuapSessionManager) -> str:
    """Build a concise evening digest HTML message for tomorrow's classes and urgent deadlines."""
    dash = await session.call_pro(
        lambda ck: guap_dashboard.get_study_dashboard_async(ck, days_ahead=3, include_lms=True)
    )

    lines = ["🌙 <b>Вечерняя сводка ГУАП</b>"]

    tmr = (dash.get("schedule") or {}).get("tomorrow")
    if tmr:
        lines.append(f"\n📅 <b>Пары на завтра ({_esc(tmr['date'])}):</b>")
        lessons = tmr.get("lessons") or []
        if not lessons:
            lines.append("  Занятий нет 🎉")
        else:
            for les in lessons:
                room = f" · {_esc(les['room'])}" if les.get("room") else ""
                ltype = f"[{_esc(les['lesson_type'])}] " if les.get("lesson_type") else ""
                lines.append(
                    f"  <b>{les['pair_num']}.</b> {_esc(les['time_range'])} — {ltype}"
                    f"{_esc(les['discipline'])}{room}"
                )

    pro = dash["pro_tasks"]
    urgent = pro["due_soon"][:5]
    if urgent:
        lines.append("\n🔥 <b>Горят в ближайшие 3 дня (pro.guap.ru):</b>")
        for t in urgent:
            lines.append(f"  • [{_esc(t['deadline'])}] {_esc(t['discipline'])}: {_esc(t['name'])}")

    lms_blk = dash.get("lms") or {}
    lms_soon = (lms_blk.get("events_due_soon") or [])[:5]
    if lms_soon:
        lines.append("\n📚 <b>События ЛМС (3 дня):</b>")
        for ev in lms_soon:
            lines.append(f"  • {_esc(ev['name'])} ({_esc(ev['course_name'])}) — {_esc(ev['due_text'])}")

    unread_notices = dash.get("unread_notices") or []
    if unread_notices:
        lines.append(f"\n📢 Непрочитанных объявлений: <b>{len(unread_notices)}</b>")

    return "\n".join(lines)


async def run_monitor_loop(
    *,
    send_html: Any,
    session: GuapSessionManager,
    store: BotStateStore,
    poll_interval_minutes: int,
    digest_hour: int,
    stop_event: asyncio.Event,
    timezone_name: str = "Europe/Moscow",
) -> None:
    """Periodically poll pro.guap.ru & lms.guap.ru and push diffs + daily evening digest."""
    if poll_interval_minutes <= 0 and digest_hour < 0:
        logger.info("Background monitor and daily digest are disabled.")
        return

    try:
        tz = ZoneInfo(timezone_name)
    except Exception:
        tz = UTC

    sleep_seconds = max(60, poll_interval_minutes * 60) if poll_interval_minutes > 0 else 600
    logger.info(
        "Starting monitor loop (poll=%sm, digest_hour=%s, tz=%s)",
        poll_interval_minutes,
        digest_hour,
        timezone_name,
    )

    while not stop_event.is_set():
        try:
            state = store.load()

            if poll_interval_minutes > 0:
                snap = await fetch_snapshot(session)
                state, alerts = compute_updates(state, snap)
                store.save(state)
                for msg in alerts:
                    await send_html(msg)

            if digest_hour >= 0:
                now_local = datetime.now(tz=tz)
                today_str = now_local.date().isoformat()
                if now_local.hour >= digest_hour and state.last_digest_date != today_str:
                    digest_html = await build_evening_digest_text(session)
                    await send_html(digest_html)
                    state.last_digest_date = today_str
                    store.save(state)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Monitor loop iteration failed: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=sleep_seconds)
        except TimeoutError:
            pass
