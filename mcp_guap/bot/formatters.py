"""Telegram HTML message formatters and safe message chunking."""

from __future__ import annotations

import html
import re
from typing import Any

from .. import guap_client as gc
from .. import lms_client as lms

TELEGRAM_MAX_LEN = 4000  # Leave safety margin under Telegram's 4096-char limit


def esc(val: object) -> str:
    return html.escape(str(val or ""))


def markdown_to_telegram_html(text: str) -> str:
    """Convert common LLM Markdown (**bold**, `code`, ```blocks```, [links](url)) to safe Telegram HTML."""
    code_blocks: list[str] = []

    def _save_fenced(m: re.Match[str]) -> str:
        code = html.escape(m.group(2).strip("\n"))
        idx = len(code_blocks)
        code_blocks.append(f"<pre><code>{code}</code></pre>")
        return f"\x00CB{idx}\x00"

    def _save_inline(m: re.Match[str]) -> str:
        code = html.escape(m.group(1))
        idx = len(code_blocks)
        code_blocks.append(f"<code>{code}</code>")
        return f"\x00CB{idx}\x00"

    s = re.sub(r"```([a-zA-Z0-9_-]*)\n?(.*?)```", _save_fenced, text, flags=re.DOTALL)
    s = re.sub(r"`([^`\n]+)`", _save_inline, s)

    # Escape raw HTML before inserting safe formatting tags
    s = html.escape(s)

    # Markdown headings -> bold line
    s = re.sub(r"(?m)^#{1,6}\s+(.+)$", r"<b>\1</b>", s)
    # Links [label](https://...)
    s = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>',
        s,
    )
    # Bold **text** and __text__
    s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s, flags=re.DOTALL)
    s = re.sub(r"__(.+?)__", r"<b>\1</b>", s, flags=re.DOTALL)
    # Italic *text* (avoid bullet lists at start of line)
    s = re.sub(r"(?<!\*)\*([^*\n]+?)\*(?!\*)", r"<i>\1</i>", s)

    for idx, block in enumerate(code_blocks):
        s = s.replace(f"\x00CB{idx}\x00", block)

    return s


def chunk_text(text: str, limit: int = TELEGRAM_MAX_LEN) -> list[str]:
    """Split a long message into chunks <= limit, preferring newline boundaries."""
    if len(text) <= limit:
        return [text]

    chunks: list[str] = []
    remaining = text
    while len(remaining) > limit:
        cut = remaining.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        chunks.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip("\n")
    if remaining:
        chunks.append(remaining)
    return chunks


def format_dashboard(dash: dict[str, Any]) -> str:
    s = dash["pro_tasks"]["summary"]
    lines = [
        f"📊 <b>Учебный дашборд ({esc(dash['generated_for_date'])})</b>",
        f"pro.guap.ru: всего <b>{s['total']}</b> · принято <b>{s['accepted']}</b> · "
        f"на проверке <b>{s['waiting_review']}</b> · просрочено <b>{s['overdue']}</b> · "
        f"скоро <b>{s['due_soon']}</b>",
    ]

    overdue = dash["pro_tasks"]["overdue"]
    if overdue:
        lines.append("\n🔴 <b>Просрочено (pro.guap.ru):</b>")
        for t in overdue[:10]:
            lines.append(
                f"  • [{esc(t['deadline'])}] <b>{esc(t['discipline'])}</b> — "
                f"{esc(t['name'])} (<code>{t['task_id']}</code>)"
            )

    due_soon = dash["pro_tasks"]["due_soon"]
    if due_soon:
        lines.append(f"\n🟠 <b>Горят ({dash['days_ahead']} дн.):</b>")
        for t in due_soon[:10]:
            lines.append(
                f"  • [{esc(t['deadline'])}] <b>{esc(t['discipline'])}</b> — "
                f"{esc(t['name'])} (<code>{t['task_id']}</code>)"
            )

    lms_blk = dash.get("lms")
    if lms_blk:
        ev_soon = lms_blk.get("events_due_soon") or []
        if ev_soon:
            lines.append("\n📚 <b>Ближайшие события ЛМС:</b>")
            for ev in ev_soon[:8]:
                lines.append(
                    f"  • [{esc(ev['mod_type'])}] <b>{esc(ev['name'])}</b> "
                    f"({esc(ev['course_name'])}) — {esc(ev['due_text'])}"
                )
        unread_chats = lms_blk.get("unread_conversations") or []
        if unread_chats:
            lines.append(f"\n💬 <b>Непрочитанные чаты ЛМС ({len(unread_chats)}):</b>")
            for cv in unread_chats[:3]:
                members = ", ".join(cv.get("members") or [])
                lines.append(f"  • <b>{esc(members)}</b>: {esc((cv.get('last_message') or '')[:120])}")

    notices = dash.get("unread_notices") or []
    if notices:
        lines.append(f"\n📢 <b>Непрочитанные объявления ({len(notices)}):</b>")
        for n in notices[:3]:
            lines.append(f"  • <b>{esc(n['title'])}</b> — {esc(n['author'])} ({esc(n['published_at'])})")

    exams = dash.get("session_exams") or []
    if exams:
        lines.append(f"\n🎓 <b>Ближайшие экзамены ({len(exams)}):</b>")
        for ex in exams[:4]:
            lines.append(
                f"  • <b>{esc(ex['date'])}</b> {esc(ex['time'])} — "
                f"{esc(ex['discipline'])} ({esc(ex['room'] or '-')})"
            )

    return "\n".join(lines)


def format_schedule(days: list[gc.DaySchedule], title: str) -> str:
    lines = [f"📅 <b>{esc(title)}</b>"]
    for d in days:
        lines.append(f"\n<b>{esc(d.date)}</b>")
        if not d.lessons:
            lines.append("  Занятий нет")
            continue
        for les in d.lessons:
            ltype = f"[{esc(les.lesson_type)}] " if les.lesson_type else ""
            room = f"\n     📍 {esc(les.room)}" if les.room else ""
            teacher = f" · {esc(les.teacher)}" if les.teacher else ""
            lines.append(
                f"  <b>{esc(les.pair_num)}.</b> {esc(les.time_range)} — "
                f"{ltype}<b>{esc(les.discipline)}</b>{teacher}{room}"
            )
    return "\n".join(lines)


def format_session_exams(exams: list[gc.SessionExam]) -> str:
    if not exams:
        return "🎓 Расписание сессии пока пустое."
    lines = [f"🎓 <b>Расписание экзаменационной сессии ({len(exams)})</b>"]
    for ex in exams:
        lines.append(
            f"\n<b>{esc(ex.date)}</b> · {esc(ex.time)}\n"
            f"[{esc(ex.exam_type)}] <b>{esc(ex.discipline)}</b>\n"
            f"📍 {esc(ex.room or '-')} · 👤 {esc(ex.teacher or '-')}"
        )
    return "\n".join(lines)


def format_tasks(tasks: list[gc.Task], title: str = "Несданные задания") -> str:
    if not tasks:
        return f"📝 <b>{esc(title)}:</b> ничего не найдено 🎉"
    lines = [f"📝 <b>{esc(title)} ({len(tasks)})</b>"]
    for t in tasks[:25]:
        dl = esc(t.deadline or "без срока")
        pts = f"{t.points_earned or '0'}/{t.points_max or '?'}"
        st = esc(t.status or "не сдано")
        lines.append(
            f"  • <code>{t.task_id}</code> [{dl}] <b>{esc(t.discipline)}</b>\n"
            f"    {esc(t.name)} · {st} ({esc(pts)})"
        )
    return "\n".join(lines)


def format_lms_overview(
    courses: list[lms.LmsCourse],
    events: list[lms.LmsEvent],
    notifs: dict[str, Any],
) -> str:
    lines = [f"📚 <b>СДО ЛМС (lms.guap.ru)</b> — курсов: <b>{len(courses)}</b>"]
    for c in courses:
        prog = f"{c.progress}%" if c.progress is not None else "—"
        lines.append(f"  • <code>{c.course_id}</code> {esc(c.full_name)} ({prog})")

    if events:
        lines.append(f"\n⏰ <b>Ближайшие события ({len(events)}):</b>")
        for ev in events[:8]:
            lines.append(
                f"  • [{esc(ev.mod_type)}] <b>{esc(ev.name)}</b>\n"
                f"    {esc(ev.course_name)} · {esc(ev.due_text or ev.due_iso or '-')}"
            )

    unread_chats = [cv for cv in notifs.get("conversations", []) if int(cv.get("unread_count") or 0) > 0]
    if unread_chats:
        lines.append(f"\n💬 <b>Непрочитанные чаты ({len(unread_chats)}):</b>")
        for cv in unread_chats[:5]:
            members = ", ".join(cv.get("members") or [])
            lines.append(f"  • <b>{esc(members)}</b>: {esc((cv.get('last_message') or '')[:160])}")

    return "\n".join(lines)


def format_notices(notices: list[gc.Notice]) -> str:
    if not notices:
        return "📢 Объявлений не найдено."
    lines = [f"📢 <b>Объявления ({len(notices)})</b>"]
    for n in notices[:10]:
        badge = "🆕 " if n.unread else ""
        subj = f" ({esc(n.subject)})" if n.subject else ""
        body_preview = esc(n.body[:220] + ("…" if len(n.body) > 220 else ""))
        lines.append(
            f"\n{badge}<b>{esc(n.title)}</b>{subj}\n"
            f"<i>{esc(n.author)} · {esc(n.published_at)}</i>\n"
            f"{body_preview}"
        )
    return "\n".join(lines)


def format_marks_and_journal(marks: list[gc.MarkRecord], journal: list[gc.JournalRecord]) -> str:
    lines = ["📖 <b>Зачётная книжка</b>"]
    for m in marks:
        lines.append(f"  • {esc(m.subject)} ({esc(m.control_type)}): <b>{esc(m.grade)}</b>")

    filled = [j for j in journal if j.attendance_pct or j.avg_score or j.entries]
    if filled:
        lines.append("\n📊 <b>Журналы (заполненные):</b>")
        for j in filled:
            lines.append(
                f"  • {esc(j.subject)}: посещ. <b>{esc(j.attendance_pct or '-')}</b>, "
                f"ср. балл <b>{esc(j.avg_score or '-')}</b>"
            )
    return "\n".join(lines)
