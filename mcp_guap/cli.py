#!/usr/bin/env python3
"""GUAP CLI - Command line interface for pro.guap.ru and lms.guap.ru.

Usage:
    guap pro auth              Authenticate via browser
    guap pro login             Fast headless SSO login (pro + LMS)
    guap pro check             Check authentication status (pro + LMS)
    guap pro tasks             List all tasks
    guap pro task <id>         Get task details
    guap pro materials         List materials
    guap pro profile           Show my profile
    guap lms courses           List Moodle LMS courses
    guap lms course <id>       Show course sections and activities
    guap lms events            List upcoming LMS deadlines/events
    guap lms grades [id]       Show LMS grades overview or course gradebook
    guap lms quiz <cmid>       Show LMS quiz details and attempts
    guap lms assign <cmid>     Show LMS assignment details and status
    guap lms notifications     Show LMS notifications and messages
    guap lms download <url>    Download a file from lms.guap.ru
    guap skill                 Install skill/instructions for AI assistants
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import getpass
import json
import logging
import os
import sys
from io import StringIO
from pathlib import Path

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


def output_json(data) -> None:
    """Output data as JSON."""
    print(json.dumps(data, ensure_ascii=False, indent=2))


def output_csv(headers: list[str], rows: list[dict | list]) -> None:
    """Output data as CSV."""
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(headers)
    for row in rows:
        if isinstance(row, dict):
            writer.writerow([row.get(h, "") for h in headers])
        else:
            writer.writerow(row)
    print(output.getvalue(), end="")


def get_cookie() -> str:
    """Resolve cookie from GUAP_COOKIE env var or saved cookie file."""
    cookie = guap_auth.resolve_cookie()
    if cookie:
        return cookie

    raise RuntimeError(
        "Not authenticated. Run 'guap pro login' or 'guap pro auth' first, or set GUAP_COOKIE."
    )


# ---------------------------------------------------------------------------
# pro.guap.ru commands
# ---------------------------------------------------------------------------


def cmd_auth(args) -> int:
    """Authenticate via browser."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(message)s")
    print("Starting browser authentication...")
    print("A browser window will open. Please log in to pro.guap.ru")
    print("=" * 60)

    result = asyncio.run(guap_auth.authenticate_with_browser(timeout=args.timeout))

    if result.get("success"):
        print("\n" + "=" * 60)
        print("Authentication successful!")
        print(f"Cookies saved to: {result.get('save_path')}")
        print(f"Total cookies: {len(result.get('cookies', []))}")
        return 0

    print("\n" + "=" * 60)
    print(f"Authentication failed: {result.get('error')}", file=sys.stderr)
    return 1


def cmd_login(args) -> int:
    """Fast headless SSO login for pro.guap.ru and lms.guap.ru."""
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(message)s")
    username = args.username or os.environ.get("GUAP_USERNAME")
    password = os.environ.get("GUAP_PASSWORD")

    if not username:
        username = input("GUAP username/email: ").strip()
    if not password:
        password = getpass.getpass("GUAP password: ")

    result = asyncio.run(
        guap_auth.authenticate_with_credentials(
            username=username,
            password=password,
            include_lms=not args.no_lms,
        )
    )

    if result.get("success"):
        print("SSO login successful!")
        print("  pro.guap.ru: OK")
        print(f"  lms.guap.ru: {'OK' if result.get('lms_authenticated') else 'skipped/unavailable'}")
        print(f"  Saved to:    {result.get('save_path')}")
        return 0

    print(f"SSO login failed: {result.get('error')}", file=sys.stderr)
    return 1


def cmd_check(args) -> int:
    """Check authentication status."""
    result = asyncio.run(guap_auth.check_auth(check_lms=not args.no_lms))

    if result.get("valid"):
        print("Authentication valid")
        if result.get("full_name"):
            print(f"  User:        {result['full_name']}")
        print(f"  pro.guap.ru: OK ({result.get('url')})")
        if "lms_valid" in result:
            print(f"  lms.guap.ru: {'OK' if result['lms_valid'] else 'INVALID'}")
    else:
        print("Authentication invalid", file=sys.stderr)
        print(f"  Error: {result.get('error')}", file=sys.stderr)

    return 0 if result.get("valid") else 1


def cmd_tasks(args) -> int:
    """List tasks."""
    try:
        cookie = get_cookie()
        tasks = gc.get_tasks(
            cookie,
            semester=args.semester,
            subject=args.subject,
            task_type=args.type,
            show_status=args.status,
        )

        if not tasks:
            if args.format == "json":
                output_json([])
            elif args.format == "csv":
                output_csv(
                    [
                        "id",
                        "subject",
                        "subject_id",
                        "name",
                        "type",
                        "status",
                        "points_earned",
                        "points_max",
                        "deadline",
                        "teacher",
                        "teacher_id",
                    ],
                    [],
                )
            else:
                print("No tasks found.")
            return 0

        if args.format == "json":
            data = [
                {
                    "id": t.task_id,
                    "subject": t.discipline,
                    "subject_id": t.discipline_id,
                    "name": t.name,
                    "type": t.task_type,
                    "status": t.status or None,
                    "points_earned": t.points_earned,
                    "points_max": t.points_max,
                    "deadline": t.deadline,
                    "teacher": t.teacher,
                    "teacher_id": t.teacher_id,
                }
                for t in tasks
            ]
            output_json(data)
            return 0

        if args.format == "csv":
            headers = [
                "id",
                "subject",
                "subject_id",
                "name",
                "type",
                "status",
                "points_earned",
                "points_max",
                "deadline",
                "teacher",
                "teacher_id",
            ]
            rows = [
                {
                    "id": t.task_id,
                    "subject": t.discipline,
                    "subject_id": t.discipline_id or "",
                    "name": t.name,
                    "type": t.task_type,
                    "status": t.status or "",
                    "points_earned": t.points_earned or "",
                    "points_max": t.points_max or "",
                    "deadline": t.deadline or "",
                    "teacher": t.teacher or "",
                    "teacher_id": t.teacher_id or "",
                }
                for t in tasks
            ]
            output_csv(headers, rows)
            return 0

        print(f"\nTasks ({len(tasks)} total):\n")
        print(f"{'ID':<10} {'Subject':<30} {'Name':<40} {'Status':<15} {'Points':<10} {'Deadline':<12}")
        print("-" * 120)

        for t in tasks:
            status = t.status or "не сдано"
            points = f"{t.points_earned or '0'}/{t.points_max or '?'}"
            deadline = t.deadline or "N/A"
            subject = t.discipline[:28] + ".." if len(t.discipline) > 30 else t.discipline
            name = t.name[:38] + ".." if len(t.name) > 40 else t.name

            print(f"{t.task_id:<10} {subject:<30} {name:<40} {status:<15} {points:<10} {deadline:<12}")

        return 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_task(args) -> int:
    """Get task details."""
    try:
        try:
            task_id = int(args.id)
        except ValueError as exc:
            raise ValueError(f"Task ID must be numeric, got: {args.id!r}") from exc

        cookie = get_cookie()
        task = gc.get_task(cookie, task_id)

        if args.format == "json":
            data = {
                "id": task.task_id,
                "name": task.name,
                "subject": task.discipline,
                "subject_id": task.discipline_id,
                "type": task.task_type,
                "semester": task.semester,
                "teacher": task.teacher,
                "teacher_id": task.teacher_id,
                "points_max": task.points_max,
                "deadline": task.deadline,
                "description": task.description,
                "allowed_extensions": task.allowed_extensions,
                "extra_materials": task.extra_materials,
                "reports": task.reports,
                "can_submit": bool(task.csrf_token),
            }
            output_json(data)
            return 0

        print(f"\nTask #{task.task_id}: {task.name}\n")
        print(f"Subject:    {task.discipline} (ID: {task.discipline_id or 'N/A'})")
        print(f"Type:       {task.task_type}")
        print(f"Semester:   {task.semester}")
        print(f"Teacher:    {task.teacher} (ID: {task.teacher_id or 'N/A'})")
        print(f"Max points: {task.points_max or 'N/A'}")
        print(f"Deadline:   {task.deadline or 'Not specified'}")
        print(f"\nDescription:\n{task.description}\n")

        if task.allowed_extensions:
            print(f"Allowed file types: {task.allowed_extensions}")

        if task.extra_materials:
            print("\nExtra materials:")
            for m in task.extra_materials:
                print(f"  - {m['text']}: {m['url']}")

        if task.reports:
            print("\nSubmitted reports:")
            for r in task.reports:
                print(f"  - Status: {r['status']}")
                print(f"    Uploaded: {r['uploaded_at']}")
                if r.get("student_comment"):
                    print(f"    Student comment: {r['student_comment']}")
                if r.get("teacher_comment"):
                    print(f"    Teacher comment: {r['teacher_comment']}")
        else:
            print("\nNo reports submitted yet.")

        return 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_materials(args) -> int:
    """List materials."""
    try:
        cookie = get_cookie()
        materials = gc.get_materials(cookie, semester=args.semester, subject=args.subject)

        if not materials:
            if args.format == "json":
                output_json([])
            elif args.format == "csv":
                output_csv(["name", "subject", "subject_id", "teacher", "teacher_id", "added_at", "url"], [])
            else:
                print("No materials found.")
            return 0

        if args.format == "json":
            data = [
                {
                    "name": m.name,
                    "subject": m.discipline,
                    "subject_id": m.discipline_id,
                    "teacher": m.teacher,
                    "teacher_id": m.teacher_id,
                    "added_at": m.added_at,
                    "download_url": m.download_url,
                    "external_url": m.external_url,
                }
                for m in materials
            ]
            output_json(data)
            return 0

        if args.format == "csv":
            headers = ["name", "subject", "subject_id", "teacher", "teacher_id", "added_at", "url"]
            rows = [
                {
                    "name": m.name,
                    "subject": m.discipline,
                    "subject_id": m.discipline_id or "",
                    "teacher": m.teacher,
                    "teacher_id": m.teacher_id or "",
                    "added_at": m.added_at,
                    "url": m.download_url or m.external_url or "",
                }
                for m in materials
            ]
            output_csv(headers, rows)
            return 0

        print(f"\nMaterials ({len(materials)} total):\n")
        print(f"{'Subject':<30} {'Name':<50} {'Teacher':<25} {'Added':<12}")
        print("-" * 120)

        for m in materials:
            subject = m.discipline[:28] + ".." if len(m.discipline) > 30 else m.discipline
            name = m.name[:48] + ".." if len(m.name) > 50 else m.name
            teacher = m.teacher[:23] + ".." if len(m.teacher) > 25 else m.teacher

            print(f"{subject:<30} {name:<50} {teacher:<25} {m.added_at:<12}")

            if args.urls:
                url = m.download_url or m.external_url or "N/A"
                print(f"  -> {url}")

        return 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_profile(args) -> int:
    """Show user profile."""
    try:
        cookie = get_cookie()
        profile = gc.get_profile(cookie)

        if args.format == "json":
            data = {
                "full_name": profile.full_name,
                "group": profile.group,
                "student_id": profile.student_id,
                "institute": profile.institute,
                "specialty": profile.specialty,
                "direction": profile.direction,
                "study_form": profile.study_form,
                "education_level": profile.education_level,
                "status": profile.status,
            }
            output_json(data)
            return 0

        print("\nProfile:\n")
        print(f"Name:           {profile.full_name}")
        print(f"Group:          {profile.group}")
        print(f"Student ID:     {profile.student_id}")
        if profile.institute:
            print(f"Institute:      {profile.institute}")
        if profile.specialty:
            print(f"Specialty:      {profile.specialty}")
        if profile.direction:
            print(f"Direction:      {profile.direction}")
        if profile.study_form:
            print(f"Study form:     {profile.study_form}")
        if profile.education_level:
            print(f"Education:      {profile.education_level}")
        if profile.status:
            print(f"Status:         {profile.status}")

        return 0

    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_semesters(args) -> int:
    try:
        cookie = get_cookie()
        sems = gc.get_semesters(cookie)
        if args.format == "json":
            output_json(
                [{"semester_id": s.semester_id, "name": s.name, "is_current": s.is_current} for s in sems]
            )
            return 0
        print(f"\nSemesters ({len(sems)} total):\n")
        for s in sems:
            mark = " *" if s.is_current else ""
            print(f"  {s.semester_id:<5} {s.name}{mark}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_subjects(args) -> int:
    try:
        cookie = get_cookie()
        subjects = gc.get_subjects(cookie, semester=args.semester)
        if args.format == "json":
            output_json(
                [
                    {
                        "subject_id": s.subject_id,
                        "name": s.name,
                        "control_type": s.control_type,
                        "semester": s.semester,
                        "teachers": s.teachers,
                    }
                    for s in subjects
                ]
            )
            return 0
        if args.format == "csv":
            headers = ["subject_id", "name", "control_type", "semester", "teachers"]
            rows = [
                {
                    "subject_id": s.subject_id,
                    "name": s.name,
                    "control_type": s.control_type,
                    "semester": s.semester,
                    "teachers": "; ".join(t["name"] for t in s.teachers),
                }
                for s in subjects
            ]
            output_csv(headers, rows)
            return 0
        print(f"\nSubjects ({len(subjects)} total):\n")
        print(f"{'ID':<10} {'Control':<24} {'Name'}")
        print("-" * 90)
        for s in subjects:
            print(f"{s.subject_id:<10} {s.control_type:<24} {s.name}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_schedule(args) -> int:
    try:
        cookie = get_cookie()
        mode = "week" if args.week else "day"
        days = gc.get_schedule(cookie, target_date=args.date, mode=mode)
        if args.format == "json":
            output_json(
                [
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
            )
            return 0
        for d in days:
            print(f"\n{d.date}:")
            if not d.lessons:
                print("  (no classes)")
                continue
            for les in d.lessons:
                ltype = f"[{les.lesson_type}] " if les.lesson_type else ""
                room = f" | {les.room}" if les.room else ""
                print(f"  {les.pair_num}. {les.time_range} {ltype}{les.discipline}{room}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_session(args) -> int:
    try:
        cookie = get_cookie()
        exams = gc.get_session_schedule(cookie)
        if args.format == "json":
            output_json(
                [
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
            )
            return 0
        if not exams:
            print("No session exams found.")
            return 0
        print(f"\nSession Schedule ({len(exams)} exams):\n")
        for ex in exams:
            print(f"- {ex.date} | {ex.time} | [{ex.exam_type}] {ex.discipline}")
            print(f"  Room: {ex.room or '-'} | Teacher: {ex.teacher or '-'}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_notices(args) -> int:
    try:
        cookie = get_cookie()
        notices = gc.get_notices(cookie, subject=args.subject, unread_only=args.unread)
        if args.format == "json":
            output_json(
                [
                    {
                        "notice_id": n.notice_id,
                        "title": n.title,
                        "subject": n.subject,
                        "subject_id": n.subject_id,
                        "author": n.author,
                        "published_at": n.published_at,
                        "body": n.body,
                        "level": n.level,
                        "unread": n.unread,
                    }
                    for n in notices
                ]
            )
            return 0
        if not notices:
            print("No notices found.")
            return 0
        print(f"\nNotices ({len(notices)} total):\n")
        for n in notices:
            flag = "[NEW] " if n.unread else ""
            subj = f" ({n.subject})" if n.subject else ""
            print(f"- {flag}{n.title}{subj} — {n.author}, {n.published_at}")
            if n.body:
                preview = n.body.replace("\n", " ")[:160]
                print(f"  {preview}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_marks(args) -> int:
    try:
        cookie = get_cookie()
        marks = gc.get_marks(cookie, semester=args.semester)
        if args.format == "json":
            output_json(
                [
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
            )
            return 0
        if args.format == "csv":
            headers = ["subject_id", "subject", "semester", "control_type", "grade"]
            rows = [
                {
                    "subject_id": m.subject_id or "",
                    "subject": m.subject,
                    "semester": m.semester,
                    "control_type": m.control_type,
                    "grade": m.grade,
                }
                for m in marks
            ]
            output_csv(headers, rows)
            return 0
        print(f"\nMarks ({len(marks)} total):\n")
        for m in marks:
            print(f"  [{m.semester}] {m.subject} ({m.control_type}): {m.grade}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_journal(args) -> int:
    try:
        cookie = get_cookie()
        records = gc.get_journal(cookie, semester=args.semester)
        if args.format == "json":
            output_json(
                [
                    {
                        "subject": r.subject,
                        "status": r.status,
                        "avg_score": r.avg_score,
                        "attendance_pct": r.attendance_pct,
                        "entries": r.entries,
                    }
                    for r in records
                ]
            )
            return 0
        print(f"\nJournal ({len(records)} subjects):\n")
        for r in records:
            info = r.status or f"avg={r.avg_score or '-'}, attendance={r.attendance_pct or '-'}"
            print(f"- {r.subject}: {info}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_reports(args) -> int:
    try:
        cookie = get_cookie()
        reports = gc.get_reports(
            cookie,
            semester=args.semester,
            subject=args.subject,
            status=args.status,
        )
        if args.format == "json":
            output_json(
                [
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
            )
            return 0
        if args.format == "csv":
            headers = ["report_id", "task_id", "task_name", "teacher", "status", "points", "uploaded_at"]
            rows = [
                {
                    "report_id": rep.report_id or "",
                    "task_id": rep.task_id or "",
                    "task_name": rep.task_name,
                    "teacher": rep.teacher,
                    "status": rep.status,
                    "points": rep.points or "",
                    "uploaded_at": rep.uploaded_at,
                }
                for rep in reports
            ]
            output_csv(headers, rows)
            return 0
        print(f"\nSubmitted Reports ({len(reports)} total):\n")
        for rep in reports:
            pts = f" ({rep.points})" if rep.points else ""
            print(f"- [{rep.status}{pts}] #{rep.task_id} {rep.task_name} — {rep.uploaded_at}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


# ---------------------------------------------------------------------------
# lms.guap.ru commands
# ---------------------------------------------------------------------------


def cmd_lms_courses(args) -> int:
    try:
        courses = lms.lms_get_courses(classification=args.classification)
        if args.format == "json":
            output_json(
                [
                    {
                        "course_id": c.course_id,
                        "full_name": c.full_name,
                        "short_name": c.short_name,
                        "category": c.category,
                        "progress": c.progress,
                        "url": c.url,
                    }
                    for c in courses
                ]
            )
            return 0
        if args.format == "csv":
            headers = ["course_id", "full_name", "progress", "url"]
            rows = [
                {
                    "course_id": c.course_id,
                    "full_name": c.full_name,
                    "progress": "" if c.progress is None else c.progress,
                    "url": c.url,
                }
                for c in courses
            ]
            output_csv(headers, rows)
            return 0

        if not courses:
            print("No LMS courses found.")
            return 0

        print(f"\nLMS Courses ({len(courses)} total):\n")
        print(f"{'ID':<8} {'Progress':<10} {'Course Name'}")
        print("-" * 80)
        for c in courses:
            prog = f"{c.progress}%" if c.progress is not None else "-"
            print(f"{c.course_id:<8} {prog:<10} {c.full_name}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_lms_course(args) -> int:
    try:
        cid = int(args.id)
        detail = lms.lms_get_course(cid)
        if args.format == "json":
            output_json(
                {
                    "course_id": detail.course_id,
                    "title": detail.title,
                    "url": detail.url,
                    "sections": [
                        {
                            "section_num": s.section_num,
                            "title": s.title,
                            "summary": s.summary,
                            "activities": [
                                {
                                    "cmid": a.cmid,
                                    "mod_type": a.mod_type,
                                    "name": a.name,
                                    "url": a.url,
                                    "completion": a.completion,
                                    "completed": a.completed,
                                }
                                for a in s.activities
                            ],
                        }
                        for s in detail.sections
                    ],
                }
            )
            return 0

        print(f"\nLMS Course #{detail.course_id}: {detail.title}\n")
        for sec in detail.sections:
            print(f"[{sec.section_num}] {sec.title}")
            for act in sec.activities:
                mark = "[x]" if act.completed is True else ("[ ]" if act.completed is False else "[-]")
                cm = f"cmid={act.cmid}" if act.cmid else ""
                print(f"  {mark} ({act.mod_type}) {act.name} {cm}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_lms_events(args) -> int:
    try:
        events = lms.lms_get_events(limit=args.limit)
        if args.format == "json":
            output_json(
                [
                    {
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
                    for ev in events
                ]
            )
            return 0

        if not events:
            print("No upcoming LMS events.")
            return 0

        print(f"\nLMS Events ({len(events)} total):\n")
        for ev in events:
            flag = "[OVERDUE] " if ev.overdue else ""
            print(f"- {flag}[{ev.mod_type}] {ev.name}")
            print(f"  Course: {ev.course_name} (ID: {ev.course_id})")
            print(f"  Due:    {ev.due_text or ev.due_iso or 'N/A'}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_lms_grades(args) -> int:
    try:
        if args.course_id is None:
            rows = lms.lms_get_grades_overview()
            if args.format == "json":
                output_json(
                    [
                        {
                            "course_id": r.course_id,
                            "course_name": r.course_name,
                            "grade": r.grade,
                            "url": r.url,
                        }
                        for r in rows
                    ]
                )
                return 0
            print(f"\nLMS Grades Overview ({len(rows)} courses):\n")
            for r in rows:
                print(f"  [{r.course_id or '-':>5}] {r.course_name}: {r.grade}")
            return 0

        cid = int(args.course_id)
        grades = lms.lms_get_course_grades(cid)
        if args.format == "json":
            output_json(
                {
                    "course_id": grades.course_id,
                    "course_name": grades.course_name,
                    "items": [
                        {
                            "name": it.name,
                            "weight": it.weight,
                            "grade": it.grade,
                            "range": it.grade_range,
                            "percentage": it.percentage,
                            "feedback": it.feedback,
                            "contribution": it.contribution,
                            "is_total": it.is_total,
                        }
                        for it in grades.items
                    ],
                }
            )
            return 0

        print(f"\nLMS Grades for #{grades.course_id} {grades.course_name}:\n")
        for it in grades.items:
            prefix = "TOTAL: " if it.is_total else "- "
            pct = it.percentage or "-"
            rng = it.grade_range or "-"
            print(f"  {prefix}{it.name}: {it.grade or '-'} ({pct}, range {rng})")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_lms_quiz(args) -> int:
    try:
        q = lms.lms_get_quiz(int(args.cmid))
        if args.format == "json":
            output_json(
                {
                    "cmid": q.cmid,
                    "title": q.title,
                    "url": q.url,
                    "description": q.description,
                    "dates": q.dates,
                    "info": q.info,
                    "attempts": q.attempts,
                    "final_grade": q.final_grade,
                }
            )
            return 0

        print(f"\nQuiz #{q.cmid}: {q.title}")
        for d in q.dates:
            print(f"  {d}")
        for line in q.info:
            print(f"  {line}")
        if q.final_grade:
            print(f"\n  {q.final_grade}")
        if q.attempts:
            print("\nAttempts:")
            for att in q.attempts:
                print(f"  - {att}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_lms_assign(args) -> int:
    try:
        a = lms.lms_get_assignment(int(args.cmid))
        if args.format == "json":
            output_json(
                {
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
            )
            return 0

        print(f"\nAssignment #{a.cmid}: {a.title}\n")
        if a.description:
            print(f"{a.description}\n")
        for k, v in a.status_fields.items():
            print(f"  {k}: {v}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_lms_notifications(args) -> int:
    try:
        data = lms.lms_get_notifications(limit=args.limit)
        if args.format == "json":
            output_json(data)
            return 0

        print(
            f"\nLMS Notifications (unread={data['unread_notifications']}) "
            f"& Conversations (unread={data['unread_conversations']}):\n"
        )
        for n in data["notifications"]:
            print(f"- [Notif] {n['subject']} ({n['time']}): {n['text'][:120]}")
        for cv in data["conversations"]:
            members = ", ".join(cv["members"])
            unread = f" [UNREAD:{cv['unread_count']}]" if cv["unread_count"] else ""
            print(f"- [Chat]{unread} {members}: {cv['last_message'][:140]}")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_lms_download(args) -> int:
    try:
        res = lms.lms_download_file(args.url, save_dir=args.dir)
        output_json(res)
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_dashboard(args) -> int:
    try:
        cookie = get_cookie()
        data = guap_dashboard.get_study_dashboard(
            cookie,
            days_ahead=args.days,
            include_lms=not args.no_lms,
        )
        if args.format == "json":
            output_json(data)
            return 0

        s = data["pro_tasks"]["summary"]
        print(f"\nStudy Dashboard ({data['generated_for_date']}, horizon={data['days_ahead']}d)")
        print("=" * 72)
        print(
            f"pro.guap.ru tasks: {s['total']} total | {s['accepted']} accepted | "
            f"{s['waiting_review']} waiting | {s['overdue']} overdue | {s['due_soon']} due soon"
        )

        if data["pro_tasks"]["overdue"]:
            print("\nOverdue tasks:")
            for t in data["pro_tasks"]["overdue"]:
                print(f"  - [{t['deadline']}] #{t['task_id']} {t['discipline']}: {t['name']}")

        if data["pro_tasks"]["due_soon"]:
            print(f"\nDue within {data['days_ahead']} days:")
            for t in data["pro_tasks"]["due_soon"]:
                print(f"  - [{t['deadline']}] #{t['task_id']} {t['discipline']}: {t['name']}")

        if data["unread_notices"]:
            print(f"\nUnread notices ({len(data['unread_notices'])}):")
            for n in data["unread_notices"][:5]:
                print(f"  - [{n['level']}] {n['title']} ({n['author']}, {n['published_at']})")

        lms_data = data.get("lms")
        if lms_data:
            print(f"\nLMS events due soon ({len(lms_data['events_due_soon'])}):")
            for ev in lms_data["events_due_soon"]:
                print(f"  - [{ev['mod_type']}] {ev['name']} ({ev['course_name']}) — {ev['due_text']}")
            if lms_data["unread_conversations"]:
                print(f"\nLMS unread conversations ({len(lms_data['unread_conversations'])}):")
                for cv in lms_data["unread_conversations"]:
                    members = ", ".join(cv["members"])
                    print(f"  - {members}: {cv['last_message'][:120]}")

        if data["session_exams"]:
            print(f"\nSession exams ({len(data['session_exams'])}):")
            for ex in data["session_exams"]:
                print(f"  - {ex['date']} {ex['time']} | {ex['discipline']} ({ex['room'] or '-'})")

        if data["warnings"]:
            print("\nWarnings:", file=sys.stderr)
            for w in data["warnings"]:
                print(f"  ! {w}", file=sys.stderr)
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_read(args) -> int:
    try:
        cookie = guap_auth.resolve_cookie()
        res = guap_reader.read_material(
            args.source,
            cookie=cookie,
            max_chars=args.max_chars,
            save_dir=args.dir,
        )
        if args.format == "json":
            output_json(res)
            return 0
        print(f"=== {res['filename']} ({res['format']}, {res['total_chars']} chars) ===\n")
        print(res["text"])
        if res["truncated"]:
            print(f"\n... [truncated at {args.max_chars} of {res['total_chars']} chars]")
        return 0
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


def cmd_skill(args) -> int:
    """Install GUAP skill to agents/skills/guap/ directory."""
    import shutil

    source_dir = Path(__file__).parent / "skill"

    if args.path:
        target_dir = Path(args.path) / "guap"
    else:
        cwd_skills = Path.cwd() / "agents" / "skills"
        home_skills = Path.home() / "agents" / "skills"
        target_dir = (cwd_skills / "guap") if cwd_skills.parent.exists() else (home_skills / "guap")

    print("=" * 60)
    print("Installing GUAP Agent Skill")
    print("=" * 60)
    print(f"\nSource: {source_dir}")
    print(f"Target: {target_dir}")

    if not source_dir.exists():
        print(f"\nError: Skill directory not found at {source_dir}", file=sys.stderr)
        return 1

    try:
        target_dir.mkdir(parents=True, exist_ok=True)

        for item in source_dir.iterdir():
            if item.is_file():
                shutil.copy2(item, target_dir)
                print(f"  + {item.name}")
            elif item.is_dir():
                dest = target_dir / item.name
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(item, dest)
                print(f"  + {item.name}/")

        print("\nSkill installed successfully!")
        print(f"Location: {target_dir}")
        return 0

    except Exception as e:
        print(f"\nInstallation failed: {e}", file=sys.stderr)
        return 1


def main() -> int:
    """Main CLI entry point."""
    parser = argparse.ArgumentParser(
        prog="guap",
        description="GUAP university personal cabinet (pro.guap.ru) & LMS (lms.guap.ru) CLI",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  guap pro login                   # Fast headless SSO login (pro + LMS)
  guap pro auth                    # Authenticate via browser
  guap pro tasks                   # List all pro.guap.ru tasks
  guap lms courses                 # List enrolled LMS courses
  guap lms events                  # Show upcoming LMS test/assignment deadlines
  guap lms grades                  # Show LMS grades overview

For MCP server mode, use: mcp-guap
        """,
    )

    subparsers = parser.add_subparsers(dest="command", help="Available commands")

    # Pro commands
    pro_parser = subparsers.add_parser("pro", help="pro.guap.ru commands")
    pro_subparsers = pro_parser.add_subparsers(dest="pro_command", help="Pro commands")

    auth_parser = pro_subparsers.add_parser("auth", help="Authenticate via browser")
    auth_parser.add_argument("--timeout", type=int, default=120, help="Authentication timeout (seconds)")
    auth_parser.set_defaults(func=cmd_auth)

    login_parser = pro_subparsers.add_parser("login", help="Fast headless SSO login (pro + LMS)")
    login_parser.add_argument("--username", "-u", help="GUAP username/email (or GUAP_USERNAME env var)")
    login_parser.add_argument("--no-lms", action="store_true", help="Skip lms.guap.ru SSO bootstrap")
    login_parser.set_defaults(func=cmd_login)

    check_parser = pro_subparsers.add_parser("check", help="Check authentication status")
    check_parser.add_argument("--no-lms", action="store_true", help="Skip lms.guap.ru check")
    check_parser.set_defaults(func=cmd_check)

    tasks_parser = pro_subparsers.add_parser("tasks", help="List tasks")
    tasks_parser.add_argument("--semester", type=int, help="Filter by semester ID")
    tasks_parser.add_argument("--subject", type=int, help="Filter by subject ID")
    tasks_parser.add_argument("--type", type=int, help="Filter by task type (1-16)")
    tasks_parser.add_argument("--status", type=int, help="Filter by status (0-5)")
    tasks_parser.add_argument("--format", choices=["table", "json", "csv"], default="table")
    tasks_parser.set_defaults(func=cmd_tasks)

    task_parser = pro_subparsers.add_parser("task", help="Get task details")
    task_parser.add_argument("id", help="Task ID")
    task_parser.add_argument("--format", choices=["table", "json"], default="table")
    task_parser.set_defaults(func=cmd_task)

    materials_parser = pro_subparsers.add_parser("materials", help="List materials")
    materials_parser.add_argument("--semester", type=int, help="Filter by semester ID")
    materials_parser.add_argument("--subject", type=int, help="Filter by subject ID")
    materials_parser.add_argument("--urls", action="store_true", help="Show download URLs")
    materials_parser.add_argument("--format", choices=["table", "json", "csv"], default="table")
    materials_parser.set_defaults(func=cmd_materials)

    profile_parser = pro_subparsers.add_parser("profile", help="Show profile")
    profile_parser.add_argument("--format", choices=["table", "json"], default="table")
    profile_parser.set_defaults(func=cmd_profile)

    semesters_p = pro_subparsers.add_parser("semesters", help="List available semesters")
    semesters_p.add_argument("--format", choices=["table", "json"], default="table")
    semesters_p.set_defaults(func=cmd_semesters)

    subjects_p = pro_subparsers.add_parser("subjects", help="List subjects for semester")
    subjects_p.add_argument("--semester", type=int, help="Semester ID")
    subjects_p.add_argument("--format", choices=["table", "json", "csv"], default="table")
    subjects_p.set_defaults(func=cmd_subjects)

    schedule_p = pro_subparsers.add_parser("schedule", help="Show class schedule")
    schedule_p.add_argument("--date", help="ISO date YYYY-MM-DD (default: today)")
    schedule_p.add_argument("--week", action="store_true", help="Show full ISO week")
    schedule_p.add_argument("--format", choices=["table", "json"], default="table")
    schedule_p.set_defaults(func=cmd_schedule)

    session_p = pro_subparsers.add_parser("session", help="Show exam session schedule")
    session_p.add_argument("--format", choices=["table", "json"], default="table")
    session_p.set_defaults(func=cmd_session)

    notices_p = pro_subparsers.add_parser("notices", help="Show announcements/notices")
    notices_p.add_argument("--subject", type=int, help="Filter by subject ID")
    notices_p.add_argument("--unread", action="store_true", help="Show unread notices only")
    notices_p.add_argument("--format", choices=["table", "json"], default="table")
    notices_p.set_defaults(func=cmd_notices)

    marks_p = pro_subparsers.add_parser("marks", help="Show student record-book marks")
    marks_p.add_argument("--semester", type=int, help="Ordinal semester number (1, 2, ...)")
    marks_p.add_argument("--format", choices=["table", "json", "csv"], default="table")
    marks_p.set_defaults(func=cmd_marks)

    journal_p = pro_subparsers.add_parser("journal", help="Show attendance and score journals")
    journal_p.add_argument("--semester", type=int, help="Semester ID")
    journal_p.add_argument("--format", choices=["table", "json"], default="table")
    journal_p.set_defaults(func=cmd_journal)

    reports_p = pro_subparsers.add_parser("reports", help="List submitted reports")
    reports_p.add_argument("--semester", type=int, help="Semester ID")
    reports_p.add_argument("--subject", type=int, help="Subject ID")
    reports_p.add_argument("--status", type=int, choices=[1, 2, 3], help="1=pending, 2=accepted, 3=rejected")
    reports_p.add_argument("--format", choices=["table", "json", "csv"], default="table")
    reports_p.set_defaults(func=cmd_reports)

    # LMS commands
    lms_parser = subparsers.add_parser("lms", help="lms.guap.ru (Moodle LMS) commands")
    lms_subparsers = lms_parser.add_subparsers(dest="lms_command", help="LMS commands")

    lms_courses_p = lms_subparsers.add_parser("courses", help="List enrolled LMS courses")
    lms_courses_p.add_argument(
        "--classification",
        default="all",
        choices=["all", "inprogress", "future", "past", "favourites", "hidden"],
    )
    lms_courses_p.add_argument("--format", choices=["table", "json", "csv"], default="table")
    lms_courses_p.set_defaults(func=cmd_lms_courses)

    lms_course_p = lms_subparsers.add_parser("course", help="Show LMS course sections and activities")
    lms_course_p.add_argument("id", help="LMS course ID")
    lms_course_p.add_argument("--format", choices=["table", "json"], default="table")
    lms_course_p.set_defaults(func=cmd_lms_course)

    lms_events_p = lms_subparsers.add_parser("events", help="List upcoming LMS events/deadlines")
    lms_events_p.add_argument("--limit", type=int, default=30)
    lms_events_p.add_argument("--format", choices=["table", "json"], default="table")
    lms_events_p.set_defaults(func=cmd_lms_events)

    lms_grades_p = lms_subparsers.add_parser("grades", help="Show LMS grades (overview or course)")
    lms_grades_p.add_argument("course_id", nargs="?", help="Optional LMS course ID")
    lms_grades_p.add_argument("--format", choices=["table", "json"], default="table")
    lms_grades_p.set_defaults(func=cmd_lms_grades)

    lms_quiz_p = lms_subparsers.add_parser("quiz", help="Show LMS quiz details and attempts")
    lms_quiz_p.add_argument("cmid", help="Quiz course module ID (cmid)")
    lms_quiz_p.add_argument("--format", choices=["table", "json"], default="table")
    lms_quiz_p.set_defaults(func=cmd_lms_quiz)

    lms_assign_p = lms_subparsers.add_parser("assign", help="Show LMS assignment details")
    lms_assign_p.add_argument("cmid", help="Assignment course module ID (cmid)")
    lms_assign_p.add_argument("--format", choices=["table", "json"], default="table")
    lms_assign_p.set_defaults(func=cmd_lms_assign)

    lms_notif_p = lms_subparsers.add_parser("notifications", help="Show LMS notifications and messages")
    lms_notif_p.add_argument("--limit", type=int, default=20)
    lms_notif_p.add_argument("--format", choices=["table", "json"], default="table")
    lms_notif_p.set_defaults(func=cmd_lms_notifications)

    lms_dl_p = lms_subparsers.add_parser("download", help="Download a file from lms.guap.ru")
    lms_dl_p.add_argument("url", help="LMS file/resource URL")
    lms_dl_p.add_argument("--dir", help="Target directory")
    lms_dl_p.set_defaults(func=cmd_lms_download)

    # Unified dashboard & reader commands
    dash_p = subparsers.add_parser("dashboard", help="Unified study dashboard (pro.guap.ru + lms.guap.ru)")
    dash_p.add_argument("--days", type=int, default=7, help="Lookahead window in days (default: 7)")
    dash_p.add_argument("--no-lms", action="store_true", help="Exclude lms.guap.ru data")
    dash_p.add_argument("--format", choices=["table", "json"], default="table")
    dash_p.set_defaults(func=cmd_dashboard)

    read_p = subparsers.add_parser("read", help="Read text from a PDF/DOCX/PPTX/TXT URL or local file")
    read_p.add_argument("source", help="Remote URL (pro/lms/GDrive/direct) or local file path")
    read_p.add_argument("--max-chars", type=int, default=25000, help="Max characters to output")
    read_p.add_argument("--dir", help="Download directory for remote URLs")
    read_p.add_argument("--format", choices=["text", "json"], default="text")
    read_p.set_defaults(func=cmd_read)

    # Skill command
    skill_parser = subparsers.add_parser("skill", help="Install GUAP agent skill")
    skill_parser.add_argument("--path", type=str, help="Custom path to agents/skills/ directory")
    skill_parser.set_defaults(func=cmd_skill)

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        return 0

    if args.command == "pro" and not args.pro_command:
        pro_parser.print_help()
        return 0

    if args.command == "lms" and not args.lms_command:
        lms_parser.print_help()
        return 0

    if hasattr(args, "func"):
        return args.func(args)

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
