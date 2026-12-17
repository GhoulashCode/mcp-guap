"""MCP server for GUAP personal cabinet (pro.guap.ru) and LMS (lms.guap.ru)."""

from __future__ import annotations

import logging
import sys
from urllib.parse import urlparse

from mcp.types import INTERNAL_ERROR, INVALID_PARAMS

try:
    from mcp import MCPError as McpError
    from mcp.server.mcpserver import MCPServer as _MCPServer

    def _mcp_error(code: int, message: str) -> McpError:
        return McpError(code, message)
except ImportError:
    from mcp import McpError  # type: ignore[no-redef]
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]
    from mcp.types import ErrorData

    def _mcp_error(code: int, message: str) -> McpError:
        return McpError(ErrorData(code=code, message=message))

try:
    from . import auth as guap_auth
    from . import dashboard as guap_dashboard
    from . import guap_client as gc
    from . import lms_client as lms
    from . import reader as guap_reader
except ImportError:
    import auth as guap_auth  # type: ignore[no-redef]
    import dashboard as guap_dashboard  # type: ignore[no-redef]
    import guap_client as gc  # type: ignore[no-redef]
    import lms_client as lms  # type: ignore[no-redef]
    import reader as guap_reader  # type: ignore[no-redef]

mcp = _MCPServer(
    "guap",
    instructions=(
        "This server provides access to the GUAP university personal cabinet (pro.guap.ru) "
        "and Moodle LMS (lms.guap.ru) via shared SSO authentication. "
        "You can authenticate, list tasks and study materials, inspect task/subject/teacher details, "
        "download materials, submit report files, and browse LMS courses, deadlines/events, grades, "
        "quizzes, assignments, and notifications."
    ),
)

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _get_cookie() -> str:
    """Return the active GUAP session cookie string or raise McpError."""
    cookie = guap_auth.resolve_cookie()
    if cookie:
        return cookie

    raise _mcp_error(
        INVALID_PARAMS,
        (
            "GUAP session cookie not configured. "
            "Use 'authenticate_sso' or 'authenticate' to sign in, or "
            "set the GUAP_COOKIE environment variable."
        ),
    )


def _parse_int_id(value: int | str, field_name: str) -> int:
    if isinstance(value, bool):
        raise _mcp_error(INVALID_PARAMS, f"Invalid {field_name}: {value!r}")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise _mcp_error(
            INVALID_PARAMS,
            f"{field_name} must be a numeric ID, got: {value!r}",
        ) from exc
    if parsed <= 0:
        raise _mcp_error(
            INVALID_PARAMS,
            f"{field_name} must be a positive integer, got: {parsed}",
        )
    return parsed


def _handle_client_error(exc: Exception, action: str) -> McpError:
    if isinstance(exc, McpError):
        return exc
    if isinstance(exc, (gc.AuthError, guap_reader.MaterialReadError, FileNotFoundError, ValueError)):
        return _mcp_error(INVALID_PARAMS, str(exc))
    return _mcp_error(INTERNAL_ERROR, f"Failed to {action}: {exc}")


# ---------------------------------------------------------------------------
# pro.guap.ru Tools
# ---------------------------------------------------------------------------


@mcp.tool(
    description=(
        "Get the current student's profile: full name (ФИО), group, student book number, "
        "institute, specialty, direction, study form, education level, and enrollment status."
    )
)
async def get_my_profile() -> dict:
    cookie = _get_cookie()
    try:
        p = await gc.get_profile_async(cookie)
    except Exception as e:
        raise _handle_client_error(e, "fetch profile") from e

    return {
        "full_name": p.full_name,
        "group": p.group,
        "student_id": p.student_id,
        "institute": p.institute,
        "specialty": p.specialty,
        "direction": p.direction,
        "study_form": p.study_form,
        "education_level": p.education_level,
        "status": p.status,
    }


@mcp.tool(
    description=(
        "Get information about a teacher by their numeric profile ID. "
        "Returns full name (ФИО), academic degree/rank, and list of positions "
        "(each with position title, department, and organization). "
        "Teacher IDs are available in list_tasks, get_task, and list_materials results."
    )
)
async def get_teacher_info(teacher_id: int | str) -> dict:
    tid = _parse_int_id(teacher_id, "teacher_id")
    cookie = _get_cookie()
    try:
        t = await gc.get_teacher_profile_async(cookie, tid)
    except Exception as e:
        raise _handle_client_error(e, f"fetch teacher {tid}") from e

    return {
        "teacher_id": t.teacher_id,
        "full_name": t.full_name,
        "degree": t.degree,
        "positions": t.positions,
    }


@mcp.tool(
    description=(
        "Get detailed information about a specific subject/discipline by its numeric ID. "
        "Returns name, department (кафедра), year and semester, control type (экзамен/зачёт/КП etc.), "
        "current grade, total hours, and the assigned teacher with their position. "
        "Subject IDs are available as discipline_id in list_tasks, get_task, and list_materials results."
    )
)
async def get_subject_info(subject_id: int | str) -> dict:
    sid = _parse_int_id(subject_id, "subject_id")
    cookie = _get_cookie()
    try:
        s = await gc.get_subject_async(cookie, sid)
    except Exception as e:
        raise _handle_client_error(e, f"fetch subject {sid}") from e

    return {
        "subject_id": s.subject_id,
        "name": s.name,
        "department": s.department,
        "year_semester": s.year_semester,
        "control_type": s.control_type,
        "grade": s.grade,
        "hours": s.hours,
        "teacher": s.teacher,
        "teacher_id": s.teacher_id,
        "teacher_position": s.teacher_position,
        "lesson_types": s.lesson_types,
        "groups": s.groups,
        "teachers": s.teachers,
    }


@mcp.tool(
    description=(
        "Get the current student's order number (порядковый номер) in the group list. "
        "Also returns the total number of students in the group, the student's full name, "
        "and the group name."
    )
)
async def get_my_group_order() -> dict:
    cookie = _get_cookie()
    try:
        return await gc.get_group_order_async(cookie)
    except Exception as e:
        raise _handle_client_error(e, "fetch group order") from e


@mcp.tool(
    description=(
        "List tasks assigned to the student on pro.guap.ru. "
        "Returns task_id, discipline, discipline_id, name, status, points (earned/max), type, "
        "deadline, teacher, and teacher_id. "
        "All filters are optional and default to showing everything for the current semester. "
        "semester: numeric semester ID (e.g. 27 = '2025/2026 весенний'). "
        "subject_id: numeric discipline ID to show tasks for one subject only. "
        "task_type: 0=все, 1=Курсовой проект, 2=Лабораторная работа, 3=Реферат, 4=Контрольная работа, "
        "5=Расчетно-графическая работа, 6=Расчетное задание, 7=Эссе, 8=Отчет о практике, "
        "9=Проверочная работа, 10=Индив. задание по ин. яз., 11=Текущее тестирование, "
        "12=Научный доклад, 13=Отчет о науч. исслед., 14=Индивидуальное задание, "
        "15=Практические задания, 16=Работа на занятии. "
        "show_status: 0=все, 1=только без отчета, 2=ожидающие проверки, 3=только принятые, "
        "4=только непринятые, 5=все кроме принятых."
    )
)
async def list_tasks(
    semester: int | None = None,
    subject_id: int | None = None,
    task_type: int | None = None,
    show_status: int | None = None,
) -> list[dict]:
    cookie = _get_cookie()
    try:
        tasks = await gc.get_tasks_async(
            cookie,
            semester=semester,
            subject=subject_id,
            task_type=task_type,
            show_status=show_status,
        )
    except Exception as e:
        raise _handle_client_error(e, "fetch tasks") from e

    return [
        {
            "task_id": t.task_id,
            "discipline": t.discipline,
            "discipline_id": t.discipline_id,
            "name": t.name,
            "status": t.status or "не сдано",
            "points": f"{t.points_earned or '0'} / {t.points_max or '?'}",
            "points_earned": t.points_earned,
            "points_max": t.points_max,
            "type": t.task_type,
            "deadline": t.deadline or "не указана",
            "updated_at": t.updated_at,
            "teacher": t.teacher,
            "teacher_id": t.teacher_id,
        }
        for t in tasks
    ]


@mcp.tool(
    description=(
        "Get full details for a specific pro.guap.ru task by its numeric ID. "
        "Includes: description, allowed file extensions for the report, extra materials links, "
        "deadline, discipline_id, teacher_id, and the list of already submitted reports with their statuses."
    )
)
async def get_task(task_id: int | str) -> dict:
    tid = _parse_int_id(task_id, "task_id")
    cookie = _get_cookie()
    try:
        t = await gc.get_task_async(cookie, tid)
    except Exception as e:
        raise _handle_client_error(e, f"fetch task {tid}") from e

    return {
        "task_id": t.task_id,
        "name": t.name,
        "discipline": t.discipline,
        "discipline_id": t.discipline_id,
        "type": t.task_type,
        "semester": t.semester,
        "teacher": t.teacher,
        "teacher_id": t.teacher_id,
        "points_max": t.points_max,
        "order_num": t.order_num,
        "added_at": t.added_at,
        "allowed_extensions": t.allowed_extensions,
        "deadline": t.deadline or "не указана",
        "description": t.description,
        "extra_materials": t.extra_materials,
        "submitted_reports": t.reports,
        "can_submit": bool(t.csrf_token),
    }


@mcp.tool(
    description=(
        "List learning materials available to the student on pro.guap.ru. "
        "Each material has a name, discipline, discipline_id, date added, teacher, teacher_id, "
        "and either a download URL (for files hosted on pro.guap.ru) or an external URL "
        "(Google Drive, etc.). "
        "All filters are optional and default to the current semester. "
        "semester: numeric semester ID (e.g. 27 = '2025/2026 весенний'). "
        "subject_id: numeric discipline ID to show materials for one subject only."
    )
)
async def list_materials(
    semester: int | None = None,
    subject_id: int | None = None,
) -> list[dict]:
    cookie = _get_cookie()
    try:
        materials = await gc.get_materials_async(cookie, semester=semester, subject=subject_id)
    except Exception as e:
        raise _handle_client_error(e, "fetch materials") from e

    return [
        {
            "name": m.name,
            "discipline": m.discipline,
            "discipline_id": m.discipline_id,
            "added_at": m.added_at,
            "teacher": m.teacher,
            "teacher_id": m.teacher_id,
            "download_url": m.download_url or m.external_url or "",
            "is_external": bool(not m.download_url and m.external_url),
        }
        for m in materials
    ]


@mcp.tool(
    description=(
        "Download a material file by URL. Works for four kinds of URLs: "
        "(1) pro.guap.ru internal links — authenticated automatically via the session cookie; "
        "(2) lms.guap.ru Moodle resource/pluginfile links — authenticated via shared SSO session; "
        "(3) Google Drive share links (drive.google.com/file/d/...) — handles the confirmation page; "
        "(4) any other direct download URL (PDF, ZIP, etc.). "
        "The file is saved to ~/Downloads/guap-materials/ by default."
    )
)
async def download_material(url: str, save_dir: str | None = None) -> dict:
    parsed = urlparse(url.strip())
    try:
        if parsed.scheme == "https" and (parsed.hostname or "").lower() == guap_auth.LMS_HOST:
            return await lms.lms_download_file_async(url, save_dir=save_dir)
        cookie = _get_cookie()
        return await gc.download_material_async(cookie, url, save_dir)
    except Exception as e:
        raise _handle_client_error(e, "download material") from e


@mcp.tool(
    description=(
        "Submit a report file for a specific pro.guap.ru task. "
        "The file must already exist on the local filesystem. "
        "Allowed extensions depend on the task — check get_task first. "
        "An optional comment can be included with the submission."
    )
)
async def submit_report(
    task_id: int | str,
    file_path: str,
    comment: str | None = None,
) -> dict:
    tid = _parse_int_id(task_id, "task_id")
    cookie = _get_cookie()
    try:
        result = await gc.submit_report_async(cookie, tid, file_path, comment or "")
    except Exception as e:
        raise _handle_client_error(e, "submit report") from e

    if not result["success"]:
        errors = "; ".join(result["errors"]) if result["errors"] else "Unknown error"
        raise _mcp_error(INTERNAL_ERROR, f"Server rejected the report: {errors}")

    return {
        "success": True,
        "message": "Report submitted successfully.",
        "messages": result["messages"],
    }


@mcp.tool(
    description=(
        "List all available academic semesters on pro.guap.ru with their numeric semester_id "
        "and a flag indicating the current semester. Use these IDs for filtering tasks, subjects, "
        "materials, journals, and reports."
    )
)
async def list_semesters() -> list[dict]:
    cookie = _get_cookie()
    try:
        semesters = await gc.get_semesters_async(cookie)
    except Exception as e:
        raise _handle_client_error(e, "fetch semesters") from e

    return [
        {
            "semester_id": s.semester_id,
            "name": s.name,
            "is_current": s.is_current,
        }
        for s in semesters
    ]


@mcp.tool(
    description=(
        "List all subjects/disciplines for the current (or specified) semester on pro.guap.ru. "
        "Returns subject_id, name, control_type (Экзамен/Зачет/ДЗ etc.), semester, and teachers list."
    )
)
async def list_subjects(
    semester: int | None = None,
    control_type: int | None = None,
) -> list[dict]:
    cookie = _get_cookie()
    try:
        subjects = await gc.get_subjects_async(cookie, semester=semester, control_type=control_type)
    except Exception as e:
        raise _handle_client_error(e, "fetch subjects") from e

    return [
        {
            "subject_id": s.subject_id,
            "name": s.name,
            "control_type": s.control_type,
            "semester": s.semester,
            "teachers": s.teachers,
        }
        for s in subjects
    ]


@mcp.tool(
    description=(
        "Get the student's class schedule from pro.guap.ru for a single day or a full ISO week. "
        "date: optional ISO date 'YYYY-MM-DD' (defaults to today). "
        "mode: 'day' (default) or 'week'."
    )
)
async def get_schedule(
    date: str | None = None,
    mode: str = "day",
) -> list[dict]:
    cookie = _get_cookie()
    try:
        days = await gc.get_schedule_async(cookie, target_date=date, mode=mode)
    except Exception as e:
        raise _handle_client_error(e, "fetch schedule") from e

    return [
        {
            "date": d.date,
            "lessons": [
                {
                    "pair_num": les.pair_num,
                    "time_range": les.time_range,
                    "lesson_type": les.lesson_type,
                    "discipline": les.discipline,
                    "teacher": les.teacher,
                    "groups": les.groups,
                    "room": les.room,
                }
                for les in d.lessons
            ],
        }
        for d in days
    ]


@mcp.tool(
    description=(
        "Get the exam session schedule (расписание сессии) from pro.guap.ru. "
        "Returns date, discipline, exam_type, time/shift, room, teacher, group, and department."
    )
)
async def get_session_schedule() -> list[dict]:
    cookie = _get_cookie()
    try:
        exams = await gc.get_session_schedule_async(cookie)
    except Exception as e:
        raise _handle_client_error(e, "fetch session schedule") from e

    return [
        {
            "date": ex.date,
            "discipline": ex.discipline,
            "exam_type": ex.exam_type,
            "time": ex.time,
            "room": ex.room,
            "teacher": ex.teacher,
            "group": ex.group,
            "department": ex.department,
        }
        for ex in exams
    ]


@mcp.tool(
    description=(
        "Get announcements/notices (объявления) from teachers and dean's office on pro.guap.ru. "
        "Supports filtering by subject_id, notice_type ('info', 'danger', 'warning', 'succes'), "
        "and unread_only=True."
    )
)
async def get_notices(
    subject_id: int | None = None,
    notice_type: str | None = None,
    unread_only: bool = False,
) -> list[dict]:
    cookie = _get_cookie()
    try:
        notices = await gc.get_notices_async(
            cookie,
            subject=subject_id,
            notice_type=notice_type,
            unread_only=unread_only,
        )
    except Exception as e:
        raise _handle_client_error(e, "fetch notices") from e

    return [
        {
            "notice_id": n.notice_id,
            "title": n.title,
            "subject": n.subject,
            "subject_id": n.subject_id,
            "author": n.author,
            "author_id": n.author_id,
            "published_at": n.published_at,
            "body": n.body,
            "level": n.level,
            "unread": n.unread,
        }
        for n in notices
    ]


@mcp.tool(
    description=(
        "Get student record-book marks (зачётная книжка) from pro.guap.ru. "
        "semester: optional ordinal semester number (1, 2, 3, ...; defaults to current/first)."
    )
)
async def get_marks(semester: int | None = None) -> list[dict]:
    cookie = _get_cookie()
    try:
        marks = await gc.get_marks_async(cookie, semester=semester)
    except Exception as e:
        raise _handle_client_error(e, "fetch marks") from e

    return [
        {
            "subject_id": m.subject_id,
            "subject": m.subject,
            "semester": m.semester,
            "control_type": m.control_type,
            "grade": m.grade,
            "teachers": m.teachers,
        }
        for m in marks
    ]


@mcp.tool(
    description=(
        "Get attendance and score journals (журналы) for all subjects in the given (or current) semester "
        "on pro.guap.ru. Returns average score, attendance percentage, and dated journal entries (e.g. Нб)."
    )
)
async def get_journal(semester: int | None = None) -> list[dict]:
    cookie = _get_cookie()
    try:
        records = await gc.get_journal_async(cookie, semester=semester)
    except Exception as e:
        raise _handle_client_error(e, "fetch journal") from e

    return [
        {
            "subject": rec.subject,
            "status": rec.status,
            "avg_score": rec.avg_score,
            "attendance_pct": rec.attendance_pct,
            "entries": rec.entries,
        }
        for rec in records
    ]


@mcp.tool(
    description=(
        "List all reports submitted by the student on pro.guap.ru across tasks. "
        "status: 1=ожидает проверки, 2=принят, 3=не принят."
    )
)
async def list_reports(
    semester: int | None = None,
    subject_id: int | None = None,
    status: int | None = None,
) -> list[dict]:
    cookie = _get_cookie()
    try:
        reports = await gc.get_reports_async(
            cookie,
            semester=semester,
            subject=subject_id,
            status=status,
        )
    except Exception as e:
        raise _handle_client_error(e, "fetch reports") from e

    return [
        {
            "report_id": rep.report_id,
            "task_id": rep.task_id,
            "task_name": rep.task_name,
            "teacher": rep.teacher,
            "teacher_id": rep.teacher_id,
            "status": rep.status,
            "points": rep.points,
            "uploaded_at": rep.uploaded_at,
            "download_url": rep.download_url,
            "can_remove": rep.can_remove,
        }
        for rep in reports
    ]


# ---------------------------------------------------------------------------
# lms.guap.ru (Moodle LMS) Tools
# ---------------------------------------------------------------------------


@mcp.tool(
    description=(
        "List enrolled Moodle courses on lms.guap.ru. "
        "Returns course_id, full_name, short_name, category, progress (%), url, and flags. "
        "classification: 'all' (default), 'inprogress', 'future', 'past', 'favourites', or 'hidden'."
    )
)
async def lms_list_courses(classification: str = "all") -> list[dict]:
    try:
        courses = await lms.lms_get_courses_async(classification=classification)
    except Exception as e:
        raise _handle_client_error(e, "fetch LMS courses") from e

    return [
        {
            "course_id": c.course_id,
            "full_name": c.full_name,
            "short_name": c.short_name,
            "category": c.category,
            "progress": c.progress,
            "has_progress": c.has_progress,
            "url": c.url,
            "is_favourite": c.is_favourite,
            "hidden": c.hidden,
        }
        for c in courses
    ]


@mcp.tool(
    description=(
        "Get the full structure of a Moodle course on lms.guap.ru by its numeric course_id. "
        "Returns sections and all activities (quizzes, assignments, files/resources, forums, links) "
        "with cmid, mod_type, url, and completion status."
    )
)
async def lms_get_course(course_id: int | str) -> dict:
    cid = _parse_int_id(course_id, "course_id")
    try:
        detail = await lms.lms_get_course_async(cid)
    except Exception as e:
        raise _handle_client_error(e, f"fetch LMS course {cid}") from e

    return {
        "course_id": detail.course_id,
        "title": detail.title,
        "url": detail.url,
        "sections": [
            {
                "section_num": sec.section_num,
                "title": sec.title,
                "summary": sec.summary,
                "activities": [
                    {
                        "cmid": act.cmid,
                        "mod_type": act.mod_type,
                        "name": act.name,
                        "url": act.url,
                        "completion": act.completion,
                        "completed": act.completed,
                    }
                    for act in sec.activities
                ],
            }
            for sec in detail.sections
        ],
    }


@mcp.tool(
    description=(
        "List upcoming and overdue action events (test openings/closings, assignment deadlines) "
        "from the lms.guap.ru calendar."
    )
)
async def lms_list_events(limit: int = 30) -> list[dict]:
    if limit <= 0 or limit > 100:
        raise _mcp_error(INVALID_PARAMS, "limit must be between 1 and 100")
    try:
        events = await lms.lms_get_events_async(limit=limit)
    except Exception as e:
        raise _handle_client_error(e, "fetch LMS events") from e

    return [
        {
            "event_id": ev.event_id,
            "name": ev.name,
            "course_id": ev.course_id,
            "course_name": ev.course_name,
            "mod_type": ev.mod_type,
            "due_timestamp": ev.due_timestamp,
            "due_iso": ev.due_iso,
            "due_text": ev.due_text,
            "url": ev.url,
            "action_name": ev.action_name,
            "overdue": ev.overdue,
        }
        for ev in events
    ]


@mcp.tool(
    description=(
        "Get grades from lms.guap.ru. "
        "If course_id is omitted, returns the overview grade table across all courses. "
        "If course_id is provided, returns the detailed gradebook (weights, points, percentages, feedback) "
        "for that specific course."
    )
)
async def lms_get_grades(course_id: int | str | None = None) -> dict:
    try:
        if course_id is None:
            rows = await lms.lms_get_grades_overview_async()
            return {
                "scope": "overview",
                "courses": [
                    {
                        "course_id": r.course_id,
                        "course_name": r.course_name,
                        "grade": r.grade,
                        "url": r.url,
                    }
                    for r in rows
                ],
            }
        cid = _parse_int_id(course_id, "course_id")
        grades = await lms.lms_get_course_grades_async(cid)
        return {
            "scope": "course",
            "course_id": grades.course_id,
            "course_name": grades.course_name,
            "items": [
                {
                    "name": item.name,
                    "weight": item.weight,
                    "grade": item.grade,
                    "range": item.grade_range,
                    "percentage": item.percentage,
                    "feedback": item.feedback,
                    "contribution": item.contribution,
                    "is_total": item.is_total,
                }
                for item in grades.items
            ],
        }
    except Exception as e:
        raise _handle_client_error(e, "fetch LMS grades") from e


@mcp.tool(
    description=(
        "Get details for a specific quiz/test on lms.guap.ru by its numeric course module ID (cmid). "
        "Returns open/close dates, attempt limits, time limit, passing grade, "
        "past attempts, and final grade. "
        "cmid is available in lms_get_course results."
    )
)
async def lms_get_quiz(cmid: int | str) -> dict:
    mid = _parse_int_id(cmid, "cmid")
    try:
        q = await lms.lms_get_quiz_async(mid)
    except Exception as e:
        raise _handle_client_error(e, f"fetch LMS quiz {mid}") from e

    return {
        "cmid": q.cmid,
        "title": q.title,
        "url": q.url,
        "description": q.description,
        "dates": q.dates,
        "info": q.info,
        "attempts": q.attempts,
        "final_grade": q.final_grade,
    }


@mcp.tool(
    description=(
        "Get details for a specific assignment on lms.guap.ru by its numeric course module ID (cmid). "
        "Returns description, attachments, submission status, submitted files, grade, and teacher feedback. "
        "cmid is available in lms_get_course results."
    )
)
async def lms_get_assignment(cmid: int | str) -> dict:
    mid = _parse_int_id(cmid, "cmid")
    try:
        a = await lms.lms_get_assignment_async(mid)
    except Exception as e:
        raise _handle_client_error(e, f"fetch LMS assignment {mid}") from e

    return {
        "cmid": a.cmid,
        "title": a.title,
        "url": a.url,
        "description": a.description,
        "attachments": a.attachments,
        "status_fields": a.status_fields,
        "submission_files": a.submission_files,
        "grade": a.grade,
        "feedback": a.feedback,
    }


@mcp.tool(
    description=(
        "Get notifications and private conversations/messages (e.g. from teachers) on lms.guap.ru, "
        "including unread counts."
    )
)
async def lms_get_notifications(limit: int = 20) -> dict:
    if limit <= 0 or limit > 50:
        raise _mcp_error(INVALID_PARAMS, "limit must be between 1 and 50")
    try:
        return await lms.lms_get_notifications_async(limit=limit)
    except Exception as e:
        raise _handle_client_error(e, "fetch LMS notifications") from e


@mcp.tool(
    description=(
        "Download a file hosted on lms.guap.ru (e.g. /mod/resource/view.php?id=... or /pluginfile.php/...). "
        "Saved to ~/Downloads/guap-materials/lms/ by default."
    )
)
async def lms_download_file(url: str, save_dir: str | None = None) -> dict:
    try:
        return await lms.lms_download_file_async(url, save_dir=save_dir)
    except Exception as e:
        raise _handle_client_error(e, "download LMS file") from e


# ---------------------------------------------------------------------------
# Unified Dashboard & Document Reader Tools
# ---------------------------------------------------------------------------


@mcp.tool(
    description=(
        "Build a unified student study dashboard combining pro.guap.ru and lms.guap.ru in a single call. "
        "Includes overdue and upcoming pro.guap.ru tasks, waiting-for-review and rejected reports, "
        "today/tomorrow class schedule, exam session schedule, unread pro.guap.ru notices, "
        "and (when include_lms=True) LMS calendar deadlines/tests, unread LMS chats/notifications, "
        "and course progress."
    )
)
async def get_study_dashboard(days_ahead: int = 7, include_lms: bool = True) -> dict:
    if days_ahead < 0 or days_ahead > 180:
        raise _mcp_error(INVALID_PARAMS, "days_ahead must be between 0 and 180")
    cookie = _get_cookie()
    try:
        return await guap_dashboard.get_study_dashboard_async(
            cookie,
            days_ahead=days_ahead,
            include_lms=include_lms,
        )
    except Exception as e:
        raise _handle_client_error(e, "build study dashboard") from e


@mcp.tool(
    description=(
        "Read and extract text from a study material (PDF, DOCX, PPTX, HTML, or plain text/code). "
        "`source` can be either a local file path or a remote URL (pro.guap.ru, lms.guap.ru, "
        "Google Drive, or any direct download URL — downloaded automatically first). "
        "Use `max_chars` (default 25000) to limit response size."
    )
)
async def read_material(
    source: str,
    max_chars: int = 25000,
    save_dir: str | None = None,
) -> dict:
    if max_chars <= 0 or max_chars > 200_000:
        raise _mcp_error(INVALID_PARAMS, "max_chars must be between 1 and 200000")
    cookie = guap_auth.resolve_cookie()
    try:
        return await guap_reader.read_material_async(
            source,
            cookie=cookie,
            max_chars=max_chars,
            save_dir=save_dir,
        )
    except Exception as e:
        raise _handle_client_error(e, "read material") from e


# ---------------------------------------------------------------------------
# Auth Tools
# ---------------------------------------------------------------------------


@mcp.tool(
    description=(
        "Fast headless SSO login to both pro.guap.ru and lms.guap.ru without opening a browser. "
        "Uses provided username/password or falls back to GUAP_USERNAME / GUAP_PASSWORD "
        "environment variables. "
        "Saves session cookies to the user config file for all subsequent pro and LMS calls."
    )
)
async def authenticate_sso(
    username: str | None = None,
    password: str | None = None,
    include_lms: bool = True,
) -> dict:
    try:
        result = await guap_auth.authenticate_with_credentials(
            username=username,
            password=password,
            include_lms=include_lms,
        )
    except Exception as e:
        raise _mcp_error(INTERNAL_ERROR, f"SSO authentication error: {e}") from e

    if result.get("success"):
        return {
            "success": True,
            "message": "SSO authentication successful. Cookies saved for pro.guap.ru and lms.guap.ru.",
            "cookies_count": len(result.get("cookies", [])),
            "save_path": result.get("save_path"),
            "pro_authenticated": result.get("pro_authenticated", True),
            "lms_authenticated": result.get("lms_authenticated", False),
        }

    raise _mcp_error(
        INVALID_PARAMS,
        f"SSO authentication failed: {result.get('error', 'Unknown error')}",
    )


@mcp.tool(
    description=(
        "Authenticate with GUAP via browser automation (Playwright). "
        "Opens a browser window, navigates to pro.guap.ru login page, "
        "waits for you to enter credentials, and saves session cookies. "
        "Use this if SSO requires interactive verification (e.g. CAPTCHA/2FA). "
        "Timeout is 120 seconds by default."
    )
)
async def authenticate(timeout: int = 120) -> dict:
    """Authenticate via browser and save cookies."""
    if timeout <= 0:
        raise _mcp_error(INVALID_PARAMS, "timeout must be positive")

    try:
        result = await guap_auth.authenticate_with_browser(timeout=timeout)
    except Exception as e:
        raise _mcp_error(INTERNAL_ERROR, f"Authentication error: {e}") from e

    if result.get("success"):
        return {
            "success": True,
            "message": "Authentication successful. Cookies saved and will be used automatically.",
            "cookies_count": len(result.get("cookies", [])),
            "save_path": result.get("save_path"),
        }

    raise _mcp_error(
        INVALID_PARAMS,
        f"Authentication failed: {result.get('error', 'Unknown error')}",
    )


@mcp.tool(
    description=(
        "Check if current authentication cookies (from GUAP_COOKIE env var or saved cookie file) are valid. "
        "Returns whether cookies can access pro.guap.ru and optionally lms.guap.ru."
    )
)
async def check_auth_status(check_lms: bool = True) -> dict:
    """Check if active cookies are valid."""
    try:
        cookie = guap_auth.resolve_cookie()
        result = await guap_auth.check_auth(cookie, check_lms=check_lms)
        return {
            "valid": result.get("valid", False),
            "lms_valid": result.get("lms_valid"),
            "message": (
                "Authentication valid"
                if result.get("valid")
                else f"Invalid: {result.get('error', 'Unknown error')}"
            ),
            "details": result,
        }
    except Exception as e:
        return {
            "valid": False,
            "message": f"Error checking auth: {e}",
        }


def main():
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    mcp.run()


if __name__ == "__main__":
    main()
