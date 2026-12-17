"""Unified study dashboard aggregating pro.guap.ru and lms.guap.ru."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from typing import Any

from . import guap_client as gc
from . import lms_client as lms


def _parse_ru_date(raw: str | None) -> date | None:
    """Parse DD.MM.YYYY date strings used on pro.guap.ru."""
    if not raw:
        return None
    s = raw.strip()
    try:
        return datetime.strptime(s[:10], "%d.%m.%Y").date()
    except ValueError:
        return None


def _task_to_dict(t: gc.Task, days_left: int | None = None) -> dict[str, Any]:
    return {
        "task_id": t.task_id,
        "discipline": t.discipline,
        "discipline_id": t.discipline_id,
        "name": t.name,
        "status": t.status or "не сдано",
        "points": f"{t.points_earned or '0'} / {t.points_max or '?'}",
        "type": t.task_type,
        "deadline": t.deadline,
        "days_left": days_left,
        "teacher": t.teacher,
        "teacher_id": t.teacher_id,
    }


def _classify_tasks(
    tasks: list[gc.Task],
    today: date,
    days_ahead: int,
) -> dict[str, Any]:
    overdue: list[dict[str, Any]] = []
    upcoming: list[dict[str, Any]] = []
    other_pending: list[dict[str, Any]] = []
    waiting_review: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    accepted_count = 0

    for t in tasks:
        st = (t.status or "").strip().lower()
        dl = _parse_ru_date(t.deadline)
        days_left = (dl - today).days if dl is not None else None

        if st == "принят":
            accepted_count += 1
            continue
        if st == "ожидает проверки":
            waiting_review.append(_task_to_dict(t, days_left))
            continue

        item = _task_to_dict(t, days_left)
        if st == "не принят":
            rejected.append(item)

        if days_left is not None and days_left < 0:
            overdue.append(item)
        elif days_left is not None and days_left <= days_ahead:
            upcoming.append(item)
        else:
            other_pending.append(item)

    overdue.sort(key=lambda x: (x["days_left"] is None, x["days_left"] or 0))
    upcoming.sort(key=lambda x: (x["days_left"] is None, x["days_left"] or 9999))
    other_pending.sort(key=lambda x: (x["days_left"] is None, x["days_left"] or 9999))

    return {
        "summary": {
            "total": len(tasks),
            "accepted": accepted_count,
            "waiting_review": len(waiting_review),
            "not_submitted_or_rejected": len(overdue) + len(upcoming) + len(other_pending),
            "overdue": len(overdue),
            "due_soon": len(upcoming),
            "rejected": len(rejected),
        },
        "overdue": overdue,
        "due_soon": upcoming,
        "other_pending": other_pending,
        "waiting_review": waiting_review,
        "rejected": rejected,
    }


def _schedule_to_dict(days: list[gc.DaySchedule]) -> dict[str, Any] | None:
    if not days:
        return None
    d = days[0]
    return {
        "date": d.date,
        "lessons": [
            {
                "pair_num": les.pair_num,
                "time_range": les.time_range,
                "lesson_type": les.lesson_type,
                "discipline": les.discipline,
                "teacher": les.teacher,
                "room": les.room,
            }
            for les in d.lessons
        ],
    }


async def get_study_dashboard_async(
    cookie: str,
    *,
    days_ahead: int = 7,
    include_lms: bool = True,
    today: date | None = None,
) -> dict[str, Any]:
    """Build a unified student study dashboard from pro.guap.ru and lms.guap.ru."""
    ref_today = today or date.today()
    ref_tomorrow = ref_today + timedelta(days=1)

    warnings: list[str] = []

    coros: list[Any] = [
        gc.get_tasks_async(cookie),
        gc.get_schedule_async(cookie, target_date=ref_today.isoformat(), mode="day"),
        gc.get_schedule_async(cookie, target_date=ref_tomorrow.isoformat(), mode="day"),
        gc.get_session_schedule_async(cookie),
        gc.get_notices_async(cookie, unread_only=True),
    ]
    if include_lms:
        coros.extend(
            [
                lms.lms_get_events_async(limit=25),
                lms.lms_get_notifications_async(limit=10),
                lms.lms_get_courses_async(),
            ]
        )

    results = await asyncio.gather(*coros, return_exceptions=True)

    # 1. pro.guap.ru tasks
    tasks_res = results[0]
    if isinstance(tasks_res, Exception):
        warnings.append(f"pro.guap.ru tasks failed: {tasks_res}")
        pro_tasks_block: dict[str, Any] = _classify_tasks([], ref_today, days_ahead)
    else:
        pro_tasks_block = _classify_tasks(tasks_res, ref_today, days_ahead)

    # 2. Schedule (today & tomorrow)
    today_res = results[1]
    if isinstance(today_res, Exception):
        warnings.append(f"today schedule failed: {today_res}")
        today_schedule = None
    else:
        today_schedule = _schedule_to_dict(today_res)

    tomorrow_res = results[2]
    if isinstance(tomorrow_res, Exception):
        warnings.append(f"tomorrow schedule failed: {tomorrow_res}")
        tomorrow_schedule = None
    else:
        tomorrow_schedule = _schedule_to_dict(tomorrow_res)

    # 3. Exam session schedule
    session_res = results[3]
    if isinstance(session_res, Exception):
        warnings.append(f"session schedule failed: {session_res}")
        session_exams: list[dict[str, Any]] = []
    else:
        session_exams = [
            {
                "date": ex.date,
                "discipline": ex.discipline,
                "exam_type": ex.exam_type,
                "time": ex.time,
                "room": ex.room,
                "teacher": ex.teacher,
            }
            for ex in session_res
        ]

    # 4. Unread notices
    notices_res = results[4]
    if isinstance(notices_res, Exception):
        warnings.append(f"pro notices failed: {notices_res}")
        unread_notices: list[dict[str, Any]] = []
    else:
        unread_notices = [
            {
                "notice_id": n.notice_id,
                "title": n.title,
                "subject": n.subject,
                "author": n.author,
                "published_at": n.published_at,
                "level": n.level,
                "body": n.body,
            }
            for n in notices_res
        ]

    # 5. LMS block
    lms_block: dict[str, Any] | None = None
    if include_lms:
        ev_res, notif_res, courses_res = results[5], results[6], results[7]
        now_ts = datetime.now(tz=UTC).timestamp()
        horizon_ts = now_ts + days_ahead * 86400

        lms_events_soon: list[dict[str, Any]] = []
        lms_events_later: list[dict[str, Any]] = []
        if isinstance(ev_res, Exception):
            warnings.append(f"LMS events failed: {ev_res}")
        else:
            for ev in ev_res:
                ev_dict = {
                    "event_id": ev.event_id,
                    "name": ev.name,
                    "course_id": ev.course_id,
                    "course_name": ev.course_name,
                    "mod_type": ev.mod_type,
                    "due_iso": ev.due_iso,
                    "due_text": ev.due_text,
                    "url": ev.url,
                    "overdue": ev.overdue,
                }
                if ev.overdue or (ev.due_timestamp is not None and ev.due_timestamp <= horizon_ts):
                    lms_events_soon.append(ev_dict)
                else:
                    lms_events_later.append(ev_dict)

        unread_notifs = 0
        unread_chats: list[dict[str, Any]] = []
        if isinstance(notif_res, Exception):
            warnings.append(f"LMS notifications failed: {notif_res}")
        else:
            unread_notifs = int(notif_res.get("unread_notifications") or 0)
            unread_chats = [
                cv for cv in notif_res.get("conversations", []) if int(cv.get("unread_count") or 0) > 0
            ]

        courses_summary: list[dict[str, Any]] = []
        if isinstance(courses_res, Exception):
            warnings.append(f"LMS courses failed: {courses_res}")
        else:
            courses_summary = [
                {
                    "course_id": c.course_id,
                    "full_name": c.full_name,
                    "progress": c.progress,
                }
                for c in courses_res
            ]

        lms_block = {
            "events_due_soon": lms_events_soon,
            "events_later": lms_events_later,
            "unread_notifications": unread_notifs,
            "unread_conversations": unread_chats,
            "courses": courses_summary,
        }

    return {
        "generated_for_date": ref_today.isoformat(),
        "days_ahead": days_ahead,
        "pro_tasks": pro_tasks_block,
        "schedule": {
            "today": today_schedule,
            "tomorrow": tomorrow_schedule,
        },
        "session_exams": session_exams,
        "unread_notices": unread_notices,
        "lms": lms_block,
        "warnings": warnings,
    }


def get_study_dashboard(
    cookie: str,
    *,
    days_ahead: int = 7,
    include_lms: bool = True,
) -> dict[str, Any]:
    return asyncio.run(
        get_study_dashboard_async(cookie, days_ahead=days_ahead, include_lms=include_lms)
    )
