"""Async-first Moodle/LMS client and parsers for lms.guap.ru."""

from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup, Tag

from .auth import (
    DEFAULT_USER_AGENT,
    LMS_HOST,
    LMS_URL,
    build_cookie_jar,
    is_lms_authenticated_response,
    save_cookies_from_jar,
)
from .guap_client import (
    DOWNLOAD_DIR,
    MAX_DOWNLOAD_BYTES,
    AuthError,
    GuapDownloadError,
    GuapError,
    _filename_from_response,
    _read_stream_limited,
    _write_file,
)

LMS_DOWNLOAD_DIR = DOWNLOAD_DIR / "lms"


class LmsError(GuapError):
    """Base exception for lms.guap.ru errors."""


@dataclass
class LmsCourse:
    course_id: int
    full_name: str
    short_name: str
    category: str
    progress: int | None
    has_progress: bool
    url: str
    is_favourite: bool
    hidden: bool


@dataclass
class LmsActivity:
    cmid: int | None
    mod_type: str
    name: str
    url: str
    completion: str | None
    completed: bool | None


@dataclass
class LmsSection:
    section_num: int
    title: str
    summary: str
    activities: list[LmsActivity]


@dataclass
class LmsCourseDetail:
    course_id: int
    title: str
    url: str
    sections: list[LmsSection]


@dataclass
class LmsEvent:
    event_id: int
    name: str
    course_id: int | None
    course_name: str
    mod_type: str
    due_timestamp: int | None
    due_iso: str | None
    due_text: str
    url: str
    action_name: str | None
    overdue: bool


@dataclass
class LmsGradeOverview:
    course_id: int | None
    course_name: str
    grade: str
    url: str | None


@dataclass
class LmsGradeItem:
    name: str
    weight: str | None
    grade: str | None
    grade_range: str | None
    percentage: str | None
    feedback: str | None
    contribution: str | None
    is_total: bool = False


@dataclass
class LmsCourseGrades:
    course_id: int
    course_name: str
    items: list[LmsGradeItem]


@dataclass
class LmsQuizDetail:
    cmid: int
    title: str
    url: str
    description: str
    dates: list[str]
    info: list[str]
    attempts: list[dict[str, str]]
    final_grade: str | None


@dataclass
class LmsAssignmentDetail:
    cmid: int
    title: str
    url: str
    description: str
    attachments: list[dict[str, str]]
    status_fields: dict[str, str]
    submission_files: list[dict[str, str]]
    grade: str | None
    feedback: str | None


# ---------------------------------------------------------------------------
# Session management
# ---------------------------------------------------------------------------


def _extract_sesskey_and_userid(html: str) -> tuple[str | None, int | None]:
    m_sess = re.search(r'"sesskey"\s*:\s*"([^"]+)"', html)
    sesskey = m_sess.group(1) if m_sess else None

    m_uid = (
        re.search(r'"userId"\s*:\s*(\d+)', html)
        or re.search(r'data-userid="(\d+)"', html)
        or re.search(r'user/profile\.php\?id=(\d+)', html)
    )
    userid = int(m_uid.group(1)) if m_uid else None
    return sesskey, userid


def _ensure_lms_authenticated(response: httpx.Response) -> None:
    if response.status_code in (401, 403):
        raise AuthError(
            f"LMS authentication failed (HTTP {response.status_code}). "
            "Please re-authenticate using 'authenticate' or 'authenticate_sso'."
        )
    response.raise_for_status()
    if not is_lms_authenticated_response(response):
        raise AuthError(
            f"LMS session expired or SSO cookies invalid (landed on {response.url}). "
            "Please re-authenticate using 'authenticate' or 'authenticate_sso'."
        )


@asynccontextmanager
async def open_lms_session(
    cookie_string: str | None = None,
    *,
    timeout: float = 30.0,
    persist_cookies: bool = True,
    transport: httpx.AsyncBaseTransport | None = None,
):
    """Open an authenticated httpx.AsyncClient for lms.guap.ru, bootstrapping via SSO if needed.

    Yields `(client, sesskey, userid)`.
    """
    jar = build_cookie_jar(cookie_string)
    if not list(jar.jar):
        raise AuthError(
            "GUAP session cookies not found. Authenticate first with 'authenticate' or 'authenticate_sso'."
        )

    async with httpx.AsyncClient(
        base_url=LMS_URL,
        cookies=jar,
        headers={"User-Agent": DEFAULT_USER_AGENT},
        follow_redirects=True,
        timeout=timeout,
        transport=transport,
    ) as client:
        r = await client.get("/my/courses.php")
        r.raise_for_status()

        if not is_lms_authenticated_response(r):
            # Try automatic Moodle OAuth2 login using existing sso.guap.ru cookies
            parsed = urlparse(str(r.url))
            if parsed.hostname == LMS_HOST and parsed.path.startswith("/login/"):
                soup = BeautifulSoup(r.text, "lxml")
                oidc_href = next(
                    (
                        a.get("href")
                        for a in soup.select("a[href]")
                        if "auth/oauth2/login.php" in (a.get("href") or "")
                    ),
                    None,
                )
                if oidc_href:
                    r = await client.get(oidc_href)
                    r.raise_for_status()

        _ensure_lms_authenticated(r)

        if persist_cookies and transport is None:
            save_cookies_from_jar(client.cookies)

        sesskey, userid = _extract_sesskey_and_userid(r.text)
        yield client, sesskey, userid


async def _moodle_ajax(
    client: httpx.AsyncClient,
    sesskey: str,
    calls: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    payload = [
        {"index": i, "methodname": call["methodname"], "args": call.get("args", {})}
        for i, call in enumerate(calls)
    ]
    r = await client.post(f"/lib/ajax/service.php?sesskey={sesskey}", json=payload)
    _ensure_lms_authenticated(r)
    data = r.json()
    if not isinstance(data, list):
        raise LmsError(f"Unexpected Moodle AJAX response format: {type(data).__name__}")
    return data


# ---------------------------------------------------------------------------
# Pure parsers
# ---------------------------------------------------------------------------


def _clean_text(el: Tag | None) -> str:
    if el is None:
        return ""
    return re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()


def _clean_activity_link_text(link: Tag) -> str:
    """Extract clean activity name without Moodle's screen-reader `.accesshide` suffix."""
    clone = BeautifulSoup(str(link), "lxml")
    for hidden in clone.select(".accesshide, .sr-only"):
        hidden.decompose()
    return re.sub(r"\s+", " ", clone.get_text(" ", strip=True)).strip()


def _parse_cm_url(href: str) -> tuple[str, int | None]:
    """Extract (mod_type, cmid) from a Moodle /mod/<type>/view.php?id=<cmid> URL."""
    parsed = urlparse(href)
    m = re.search(r"/mod/([a-zA-Z0-9_]+)/", parsed.path)
    mod_type = m.group(1) if m else "other"
    qs = parse_qs(parsed.query)
    cmid_vals = qs.get("id", [])
    cmid = int(cmid_vals[0]) if cmid_vals and cmid_vals[0].isdigit() else None
    return mod_type, cmid


def parse_lms_courses_payload(data: dict[str, Any]) -> list[LmsCourse]:
    courses: list[LmsCourse] = []
    for raw in data.get("courses", []):
        cid = raw.get("id")
        if cid is None:
            continue
        progress_val = raw.get("progress")
        progress = int(round(progress_val)) if isinstance(progress_val, (int, float)) else None
        courses.append(
            LmsCourse(
                course_id=int(cid),
                full_name=str(raw.get("fullname") or "").strip(),
                short_name=str(raw.get("shortname") or "").strip(),
                category=str(raw.get("coursecategory") or "").strip(),
                progress=progress,
                has_progress=bool(raw.get("hasprogress")),
                url=str(raw.get("viewurl") or f"{LMS_URL}/course/view.php?id={cid}"),
                is_favourite=bool(raw.get("isfavourite")),
                hidden=bool(raw.get("hidden")),
            )
        )
    return courses


def parse_lms_course_html(html: str, course_id: int) -> LmsCourseDetail:
    soup = BeautifulSoup(html, "lxml")

    title_el = soup.select_one("h1.h2, .page-header-headings h1, h1")
    title = _clean_text(title_el)

    sections: list[LmsSection] = []
    section_els = soup.select("li.section.course-section, li.section.main")
    if not section_els:
        section_els = soup.select("li.section")

    for idx, sec in enumerate(section_els):
        sec_id_attr = sec.get("data-sectionid") or sec.get("id") or ""
        m_num = re.search(r"(\d+)$", str(sec_id_attr))
        sec_num = int(m_num.group(1)) if m_num else idx

        heading_el = sec.select_one("h3.sectionname, .sectionname, h3")
        sec_title = _clean_text(heading_el) or f"Раздел {sec_num}"

        summary_el = sec.select_one(".summary, .section_availability")
        summary = _clean_text(summary_el)

        activities: list[LmsActivity] = []
        seen_urls: set[str] = set()
        for act in sec.select("li.activity"):
            link = act.select_one("a.aalink[href], a[href*='/mod/']")
            if not link:
                continue
            href = (link.get("href") or "").strip()
            if not href or href in seen_urls:
                continue
            seen_urls.add(href)

            full_url = f"{LMS_URL}{href}" if href.startswith("/") else href
            mod_type, cmid = _parse_cm_url(full_url)
            name = _clean_activity_link_text(link) or _clean_text(link)

            comp_el = act.select_one(
                ".completion-info, .automatic-completion-conditions, "
                "button[data-action='toggle-manual-completion']"
            )
            comp_text = _clean_text(comp_el) or None
            completed: bool | None = None
            if comp_text:
                low = comp_text.lower()
                if "выполнено" in low and "надо сделать" not in low and "не выполнено" not in low:
                    completed = True
                elif "надо сделать" in low or "отметить как выполненный" in low or "не выполнено" in low:
                    completed = False

            activities.append(
                LmsActivity(
                    cmid=cmid,
                    mod_type=mod_type,
                    name=name,
                    url=full_url,
                    completion=comp_text,
                    completed=completed,
                )
            )

        sections.append(
            LmsSection(
                section_num=sec_num,
                title=sec_title,
                summary=summary,
                activities=activities,
            )
        )

    return LmsCourseDetail(
        course_id=course_id,
        title=title,
        url=f"{LMS_URL}/course/view.php?id={course_id}",
        sections=sections,
    )


def parse_lms_events_payload(data: dict[str, Any]) -> list[LmsEvent]:
    events: list[LmsEvent] = []
    for raw in data.get("events", []):
        eid = raw.get("id")
        if eid is None:
            continue
        ts = raw.get("timesort") or raw.get("timestart")
        due_ts = int(ts) if isinstance(ts, (int, float)) else None
        due_iso = (
            datetime.fromtimestamp(due_ts, tz=UTC).isoformat().replace("+00:00", "Z")
            if due_ts is not None
            else None
        )
        formatted_html = str(raw.get("formattedtime") or "")
        due_text = (
            re.sub(
                r"\s+,",
                ",",
                re.sub(r"\s+", " ", BeautifulSoup(formatted_html, "lxml").get_text(" ", strip=True)),
            ).strip()
            if formatted_html
            else ""
        )

        course = raw.get("course") or {}
        action = raw.get("action") or {}
        url = str(action.get("url") or raw.get("url") or "")

        events.append(
            LmsEvent(
                event_id=int(eid),
                name=str(raw.get("name") or "").strip(),
                course_id=int(course["id"]) if course.get("id") is not None else None,
                course_name=str(course.get("fullname") or "").strip(),
                mod_type=str(raw.get("modulename") or raw.get("eventtype") or "").strip(),
                due_timestamp=due_ts,
                due_iso=due_iso,
                due_text=due_text,
                url=url,
                action_name=str(action.get("name") or "").strip() or None,
                overdue=bool(raw.get("overdue")),
            )
        )
    return events


def parse_lms_grades_overview_html(html: str) -> list[LmsGradeOverview]:
    soup = BeautifulSoup(html, "lxml")
    results: list[LmsGradeOverview] = []
    table = soup.select_one("table#overview-grade")
    if not table:
        return results

    for tr in table.select("tbody tr"):
        tds = tr.select("td")
        if len(tds) < 2:
            continue
        course_link = tds[0].select_one("a[href]")
        course_name = _clean_text(course_link or tds[0])
        if not course_name:
            continue
        href = (course_link.get("href") or "").strip() if course_link else ""
        full_url = (f"{LMS_URL}{href}" if href.startswith("/") else href) if href else None
        course_id = None
        if full_url:
            qs = parse_qs(urlparse(full_url).query)
            ids = qs.get("id", [])
            if ids and ids[0].isdigit():
                course_id = int(ids[0])
        grade = _clean_text(tds[1]) or "-"
        results.append(
            LmsGradeOverview(
                course_id=course_id,
                course_name=course_name,
                grade=grade,
                url=full_url,
            )
        )
    return results


def parse_lms_course_grades_html(html: str, course_id: int) -> LmsCourseGrades:
    soup = BeautifulSoup(html, "lxml")
    title_el = soup.select_one("h1.h2, .page-header-headings h1, h1")
    course_name = _clean_text(title_el)

    table = soup.select_one("table.user-grade")
    items: list[LmsGradeItem] = []
    if not table:
        return LmsCourseGrades(course_id=course_id, course_name=course_name, items=items)

    headers = [_clean_text(th).lower() for th in table.select("thead th")]

    def _col_index(*keywords: str) -> int | None:
        for i, h in enumerate(headers):
            if any(k in h for k in keywords):
                return i
        return None

    idx_weight = _col_index("вес", "weight")
    idx_grade = _col_index("оценка", "grade")
    idx_range = _col_index("диапазон", "range")
    idx_pct = _col_index("процент", "percentage")
    idx_feedback = _col_index("отзыв", "feedback")
    idx_contrib = _col_index("вклад", "contribution")

    for tr in table.select("tbody tr"):
        # Skip spacer/category header rows that have no grade cells
        cells = tr.select("th, td")
        if len(cells) < 2:
            continue

        # Remove .accesshide icons/labels inside item name
        name_cell = cells[0]
        name = _clean_activity_link_text(name_cell)
        if not name:
            continue

        def _val(col: int | None, row_cells: list[Tag] = cells) -> str | None:
            if col is None or col >= len(row_cells):
                return None
            txt = _clean_text(row_cells[col])
            return txt if txt and txt != "-" else None

        is_total = "baggt" in (tr.get("class") or []) or "итоговая оценка" in name.lower()
        items.append(
            LmsGradeItem(
                name=name,
                weight=_val(idx_weight),
                grade=_val(idx_grade),
                grade_range=_val(idx_range),
                percentage=_val(idx_pct),
                feedback=_val(idx_feedback),
                contribution=_val(idx_contrib),
                is_total=is_total,
            )
        )

    return LmsCourseGrades(course_id=course_id, course_name=course_name, items=items)


def parse_lms_quiz_html(html: str, cmid: int, url: str) -> LmsQuizDetail:
    soup = BeautifulSoup(html, "lxml")

    title_el = soup.select_one("h1.h2, .page-header-headings h1, h2, h1")
    title = _clean_text(title_el)

    intro_el = soup.select_one("#intro, .activity-description")
    description = _clean_text(intro_el)

    dates = [
        _clean_text(d)
        for d in soup.select(".activity-dates div")
        if _clean_text(d) and not d.select("div")
    ]
    info = [_clean_text(p) for p in soup.select(".quizinfo p") if _clean_text(p)]

    attempts: list[dict[str, str]] = []
    tbl = soup.select_one("table.quizattemptsummary")
    if tbl:
        headers = [_clean_text(th) for th in tbl.select("thead th")]
        for tr in tbl.select("tbody tr"):
            tds = [_clean_text(td) for td in tr.select("td")]
            if not any(tds):
                continue
            entry: dict[str, str] = {}
            for i, val in enumerate(tds):
                key = headers[i] if i < len(headers) and headers[i] else f"col_{i}"
                entry[key] = val
            attempts.append(entry)

    fb_el = soup.select_one("#feedback, .quizgradefeedback")
    final_grade = _clean_text(fb_el) or None

    return LmsQuizDetail(
        cmid=cmid,
        title=title,
        url=url,
        description=description,
        dates=dates,
        info=info,
        attempts=attempts,
        final_grade=final_grade,
    )


def parse_lms_assignment_html(html: str, cmid: int, url: str) -> LmsAssignmentDetail:
    soup = BeautifulSoup(html, "lxml")

    title_el = soup.select_one("h1.h2, .page-header-headings h1, h2, h1")
    title = _clean_text(title_el)

    intro_el = soup.select_one(".activity-description, #intro")
    description = _clean_text(intro_el)

    attachments: list[dict[str, str]] = []
    seen_att: set[str] = set()
    if intro_el:
        for a in intro_el.select("a[href*='pluginfile.php']"):
            href = (a.get("href") or "").strip()
            if href and href not in seen_att:
                seen_att.add(href)
                attachments.append({"name": _clean_text(a) or href, "url": href})

    status_fields: dict[str, str] = {}
    submission_files: list[dict[str, str]] = []
    seen_sub: set[str] = set()
    grade: str | None = None
    feedback: str | None = None

    for tr in soup.select("table.generaltable tr"):
        th = tr.select_one("th")
        td = tr.select_one("td")
        if not th or not td:
            continue
        key = _clean_text(th)
        if not key or "комментарии к ответу" in key.lower():
            continue

        # Collect submitted file links
        for a in td.select("a[href*='pluginfile.php']"):
            href = (a.get("href") or "").strip()
            if href and href not in seen_sub:
                seen_sub.add(href)
                submission_files.append({"name": _clean_text(a) or href, "url": href})

        val = _clean_text(td)
        if not val or "___picture___" in val:
            continue

        status_fields[key] = val
        low_key = key.lower()
        if low_key in ("оценка", "grade") and grade is None:
            grade = val
        elif any(k in low_key for k in ("отзыв", "feedback")) and feedback is None:
            feedback = val

    return LmsAssignmentDetail(
        cmid=cmid,
        title=title,
        url=url,
        description=description,
        attachments=attachments,
        status_fields=status_fields,
        submission_files=submission_files,
        grade=grade,
        feedback=feedback,
    )


def parse_lms_notifications_payload(
    notif_data: dict[str, Any] | None,
    conv_data: dict[str, Any] | None,
) -> dict[str, Any]:
    notifications: list[dict[str, Any]] = []
    unread_notifications = 0
    if isinstance(notif_data, dict):
        unread_notifications = int(notif_data.get("unreadcount") or 0)
        for n in notif_data.get("notifications", []):
            body_html = str(n.get("fullmessagehtml") or n.get("smallmessage") or "")
            body_text = re.sub(
                r"\s+", " ", BeautifulSoup(body_html, "lxml").get_text(" ", strip=True)
            ).strip()
            notifications.append(
                {
                    "id": n.get("id"),
                    "subject": str(n.get("subject") or "").strip(),
                    "text": body_text,
                    "time": str(n.get("timecreatedpretty") or "").strip(),
                    "read": bool(n.get("read")),
                    "url": n.get("contexturl"),
                }
            )

    conversations: list[dict[str, Any]] = []
    unread_conversations = 0
    if isinstance(conv_data, dict):
        for cv in conv_data.get("conversations", []):
            unread_cnt = int(cv.get("unreadcount") or 0)
            if unread_cnt > 0:
                unread_conversations += 1
            members = [
                str(m.get("fullname") or "").strip()
                for m in cv.get("members", [])
                if m.get("fullname")
            ]
            msgs = cv.get("messages") or []
            last_msg_text = ""
            last_msg_iso = None
            if msgs:
                last = msgs[0]
                raw_html = str(last.get("text") or "")
                last_msg_text = re.sub(
                    r"\s+", " ", BeautifulSoup(raw_html, "lxml").get_text(" ", strip=True)
                ).strip()
                ts = last.get("timecreated")
                if isinstance(ts, (int, float)):
                    last_msg_iso = datetime.fromtimestamp(int(ts), tz=UTC).isoformat().replace("+00:00", "Z")
            conversations.append(
                {
                    "id": cv.get("id"),
                    "members": members,
                    "unread_count": unread_cnt,
                    "last_message": last_msg_text,
                    "last_message_at": last_msg_iso,
                }
            )

    return {
        "unread_notifications": unread_notifications,
        "unread_conversations": unread_conversations,
        "notifications": notifications,
        "conversations": conversations,
    }


# ---------------------------------------------------------------------------
# Async API
# ---------------------------------------------------------------------------


async def lms_get_courses_async(
    cookie_string: str | None = None,
    *,
    classification: str = "all",
    limit: int = 50,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LmsCourse]:
    """List enrolled Moodle courses via Moodle AJAX API."""
    async with open_lms_session(cookie_string, transport=transport) as (client, sesskey, _):
        if not sesskey:
            raise LmsError("Could not extract Moodle sesskey from lms.guap.ru.")
        responses = await _moodle_ajax(
            client,
            sesskey,
            [
                {
                    "methodname": "core_course_get_enrolled_courses_by_timeline_classification",
                    "args": {
                        "offset": 0,
                        "limit": limit,
                        "classification": classification,
                        "sort": "fullname",
                    },
                }
            ],
        )
        entry = responses[0]
        if entry.get("error"):
            raise LmsError(f"Moodle API error: {entry.get('exception') or entry}")
        return parse_lms_courses_payload(entry.get("data") or {})


async def lms_get_course_async(
    course_id: int,
    cookie_string: str | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LmsCourseDetail:
    """Fetch course sections and activities from /course/view.php?id=<course_id>."""
    async with open_lms_session(cookie_string, transport=transport) as (client, _, _):
        r = await client.get("/course/view.php", params={"id": course_id})
        _ensure_lms_authenticated(r)
        return parse_lms_course_html(r.text, course_id)


async def lms_get_events_async(
    cookie_string: str | None = None,
    *,
    limit: int = 30,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LmsEvent]:
    """Fetch upcoming and overdue action events (deadlines, quizzes, assignments) from Moodle."""
    async with open_lms_session(cookie_string, transport=transport) as (client, sesskey, _):
        if not sesskey:
            raise LmsError("Could not extract Moodle sesskey from lms.guap.ru.")
        responses = await _moodle_ajax(
            client,
            sesskey,
            [
                {
                    "methodname": "core_calendar_get_action_events_by_timesort",
                    "args": {"limitnum": limit},
                }
            ],
        )
        entry = responses[0]
        if entry.get("error"):
            raise LmsError(f"Moodle API error: {entry.get('exception') or entry}")
        return parse_lms_events_payload(entry.get("data") or {})


async def lms_get_grades_overview_async(
    cookie_string: str | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[LmsGradeOverview]:
    """Fetch overview grades across all enrolled Moodle courses."""
    async with open_lms_session(cookie_string, transport=transport) as (client, _, _):
        r = await client.get("/grade/report/overview/index.php")
        _ensure_lms_authenticated(r)
        return parse_lms_grades_overview_html(r.text)


async def lms_get_course_grades_async(
    course_id: int,
    cookie_string: str | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LmsCourseGrades:
    """Fetch detailed gradebook items for a single Moodle course."""
    async with open_lms_session(cookie_string, transport=transport) as (client, _, _):
        r = await client.get("/grade/report/user/index.php", params={"id": course_id})
        _ensure_lms_authenticated(r)
        return parse_lms_course_grades_html(r.text, course_id)


async def lms_get_quiz_async(
    cmid: int,
    cookie_string: str | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LmsQuizDetail:
    """Fetch Moodle quiz info, open/close dates, rules, and attempt history."""
    async with open_lms_session(cookie_string, transport=transport) as (client, _, _):
        r = await client.get("/mod/quiz/view.php", params={"id": cmid})
        _ensure_lms_authenticated(r)
        return parse_lms_quiz_html(r.text, cmid, str(r.url))


async def lms_get_assignment_async(
    cmid: int,
    cookie_string: str | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> LmsAssignmentDetail:
    """Fetch Moodle assignment instructions, attachments, submission status, and grade."""
    async with open_lms_session(cookie_string, transport=transport) as (client, _, _):
        r = await client.get("/mod/assign/view.php", params={"id": cmid})
        _ensure_lms_authenticated(r)
        return parse_lms_assignment_html(r.text, cmid, str(r.url))


async def lms_get_notifications_async(
    cookie_string: str | None = None,
    *,
    limit: int = 20,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Fetch popup notifications and conversations/messages from Moodle."""
    async with open_lms_session(cookie_string, transport=transport) as (client, sesskey, userid):
        if not sesskey or not userid:
            raise LmsError("Could not extract Moodle sesskey or userId from lms.guap.ru.")
        responses = await _moodle_ajax(
            client,
            sesskey,
            [
                {
                    "methodname": "message_popup_get_popup_notifications",
                    "args": {
                        "useridto": userid,
                        "newestfirst": True,
                        "limit": limit,
                        "offset": 0,
                    },
                },
                {
                    "methodname": "core_message_get_conversations",
                    "args": {
                        "userid": userid,
                        "limitfrom": 0,
                        "limitnum": limit,
                    },
                },
            ],
        )
        notif_data = responses[0].get("data") if not responses[0].get("error") else None
        conv_data = responses[1].get("data") if len(responses) > 1 and not responses[1].get("error") else None
        return parse_lms_notifications_payload(notif_data, conv_data)


def _validate_lms_url(url: str) -> str:
    url = url.strip()
    if url.startswith("/"):
        url = LMS_URL + url
    parsed = urlparse(url)
    if parsed.scheme != "https" or (parsed.hostname or "").lower() != LMS_HOST:
        raise ValueError(f"LMS download URL must be https://{LMS_HOST}/..., got: {url}")
    return url


async def lms_download_file_async(
    url: str,
    save_dir: str | None = None,
    cookie_string: str | None = None,
    *,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Download a file from lms.guap.ru (pluginfile.php or mod/resource/view.php)."""
    norm_url = _validate_lms_url(url)
    out_dir = Path(save_dir).expanduser() if save_dir else LMS_DOWNLOAD_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    async with open_lms_session(cookie_string, timeout=60.0, transport=transport) as (client, _, _):
        async with client.stream("GET", norm_url) as r:
            _ensure_lms_authenticated(r)
            content_type = r.headers.get("content-type", "")

            if "text/html" not in content_type.lower():
                content = await _read_stream_limited(r, max_bytes)
                fallback = unquote(urlparse(str(r.url)).path.split("/")[-1]) or "lms_file"
                filename = _filename_from_response(r, fallback=fallback)
            else:
                # Some Moodle resources render an intermediate page with a pluginfile.php link
                html_bytes = await _read_stream_limited(r, min(max_bytes, 5 * 1024 * 1024))
                soup = BeautifulSoup(html_bytes.decode("utf-8", errors="replace"), "lxml")
                file_a = soup.select_one(
                    ".resourceworkaround a[href*='pluginfile.php'], "
                    "a[href*='pluginfile.php'], "
                    "object[data*='pluginfile.php'], "
                    "iframe[src*='pluginfile.php']"
                )
                target_href = None
                if file_a:
                    target_href = file_a.get("href") or file_a.get("data") or file_a.get("src")
                if not target_href:
                    raise GuapDownloadError(
                        "lms.guap.ru returned HTML without a downloadable pluginfile.php link."
                    )
                target_url = _validate_lms_url(str(target_href))
                async with client.stream("GET", target_url) as r2:
                    _ensure_lms_authenticated(r2)
                    content_type = r2.headers.get("content-type", "")
                    if "text/html" in content_type.lower():
                        raise GuapDownloadError(
                            "lms.guap.ru returned HTML instead of a file after following resource link."
                        )
                    content = await _read_stream_limited(r2, max_bytes)
                    fallback = unquote(urlparse(str(r2.url)).path.split("/")[-1]) or "lms_file"
                    filename = _filename_from_response(r2, fallback=fallback)

    path = _write_file(out_dir, filename, content)
    return {
        "path": str(path),
        "filename": path.name,
        "size": len(content),
        "content_type": content_type,
        "source": LMS_HOST,
    }


# ---------------------------------------------------------------------------
# Sync compatibility wrappers (for CLI)
# ---------------------------------------------------------------------------


def lms_get_courses(cookie_string: str | None = None, classification: str = "all") -> list[LmsCourse]:
    return asyncio.run(lms_get_courses_async(cookie_string, classification=classification))


def lms_get_course(course_id: int, cookie_string: str | None = None) -> LmsCourseDetail:
    return asyncio.run(lms_get_course_async(course_id, cookie_string))


def lms_get_events(cookie_string: str | None = None, limit: int = 30) -> list[LmsEvent]:
    return asyncio.run(lms_get_events_async(cookie_string, limit=limit))


def lms_get_grades_overview(cookie_string: str | None = None) -> list[LmsGradeOverview]:
    return asyncio.run(lms_get_grades_overview_async(cookie_string))


def lms_get_course_grades(course_id: int, cookie_string: str | None = None) -> LmsCourseGrades:
    return asyncio.run(lms_get_course_grades_async(course_id, cookie_string))


def lms_get_quiz(cmid: int, cookie_string: str | None = None) -> LmsQuizDetail:
    return asyncio.run(lms_get_quiz_async(cmid, cookie_string))


def lms_get_assignment(cmid: int, cookie_string: str | None = None) -> LmsAssignmentDetail:
    return asyncio.run(lms_get_assignment_async(cmid, cookie_string))


def lms_get_notifications(cookie_string: str | None = None, limit: int = 20) -> dict[str, Any]:
    return asyncio.run(lms_get_notifications_async(cookie_string, limit=limit))


def lms_download_file(
    url: str,
    save_dir: str | None = None,
    cookie_string: str | None = None,
) -> dict[str, Any]:
    return asyncio.run(lms_download_file_async(url, save_dir=save_dir, cookie_string=cookie_string))
