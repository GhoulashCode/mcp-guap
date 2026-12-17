"""Async-first HTTP client and HTML parsers for pro.guap.ru."""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import date as date_cls
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

import httpx
from bs4 import BeautifulSoup, Tag

from .auth import (
    DEFAULT_USER_AGENT,
    GUAP_HOST,
    GUAP_URL,
    build_cookie_jar,
    get_saved_cookie,
    is_authenticated_response,
)

BASE_URL = GUAP_URL
DOWNLOAD_DIR = Path.home() / "Downloads" / "guap-materials"
MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024  # 200 MiB safety cap
MAX_MATERIAL_PAGES = 100

GDRIVE_HOSTS = frozenset({
    "drive.google.com",
    "docs.google.com",
    "drive.usercontent.google.com",
})


class GuapError(Exception):
    """Base exception for GUAP client errors."""


class AuthError(GuapError):
    """Raised when GUAP session cookies are missing, invalid, or expired."""


class GuapDownloadError(GuapError):
    """Raised when downloading a material fails or violates safety checks."""


class GuapSubmitError(GuapError):
    """Raised when submitting a task report fails."""


@dataclass
class Task:
    task_id: int
    discipline: str
    discipline_id: int | None
    name: str
    status: str | None
    points_earned: str | None
    points_max: str | None
    task_type: str
    deadline: str | None
    updated_at: str
    teacher: str
    teacher_id: int | None


@dataclass
class TaskDetail:
    task_id: int
    name: str
    discipline: str
    discipline_id: int | None
    task_type: str
    semester: str
    teacher: str
    teacher_id: int | None
    points_max: str | None
    order_num: str | None
    added_at: str | None
    allowed_extensions: str
    deadline: str | None
    description: str
    extra_materials: list[dict]
    reports: list[dict]
    csrf_token: str


@dataclass
class Material:
    download_url: str
    external_url: str | None
    discipline: str
    discipline_id: int | None
    name: str
    added_at: str
    teacher: str
    teacher_id: int | None


@dataclass
class Profile:
    full_name: str
    group: str
    student_id: str
    institute: str | None
    specialty: str | None
    direction: str | None
    study_form: str | None
    education_level: str | None
    status: str | None


@dataclass
class TeacherProfile:
    teacher_id: int
    full_name: str
    degree: str | None
    positions: list[dict]


@dataclass
class SubjectDetail:
    subject_id: int
    name: str
    department: str | None
    year_semester: str | None
    control_type: str | None
    grade: str | None
    hours: str | None
    teacher: str | None
    teacher_id: int | None
    teacher_position: str | None
    lesson_types: str | None
    groups: str | None
    teachers: list[dict] = field(default_factory=list)


@dataclass
class Semester:
    semester_id: int
    name: str
    is_current: bool


@dataclass
class SubjectItem:
    subject_id: int
    name: str
    control_type: str
    semester: str
    teachers: list[dict]


@dataclass
class ScheduleLesson:
    pair_num: str
    time_range: str
    lesson_type: str | None
    discipline: str
    teacher: str | None
    groups: list[str]
    room: str | None


@dataclass
class DaySchedule:
    date: str
    lessons: list[ScheduleLesson]


@dataclass
class SessionExam:
    date: str
    discipline: str
    exam_type: str
    time: str
    room: str | None
    teacher: str | None
    group: str | None
    department: str | None


@dataclass
class Notice:
    notice_id: int | None
    title: str
    subject: str | None
    subject_id: int | None
    author: str
    author_id: int | None
    published_at: str
    body: str
    level: str
    unread: bool


@dataclass
class MarkRecord:
    subject_id: int | None
    subject: str
    semester: str
    control_type: str
    grade: str
    teachers: list[dict]


@dataclass
class JournalRecord:
    subject: str
    status: str | None
    avg_score: str | None
    attendance_pct: str | None
    entries: list[dict[str, str]]


@dataclass
class ReportItem:
    report_id: int | None
    task_id: int | None
    task_name: str
    teacher: str
    teacher_id: int | None
    status: str
    points: str | None
    uploaded_at: str
    download_url: str | None
    can_remove: bool


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------


def _href_id(href: str | None, prefix: str) -> int | None:
    if not href:
        return None
    m = re.search(rf"{re.escape(prefix)}(\d+)", href)
    return int(m.group(1)) if m else None


def _normalize_guap_href(href: str) -> str:
    if href.startswith("/"):
        return BASE_URL + href
    return href


def make_async_client(
    cookie: str | None = None,
    *,
    timeout: float = 30.0,
    transport: httpx.AsyncBaseTransport | None = None,
) -> httpx.AsyncClient:
    headers = {"User-Agent": DEFAULT_USER_AGENT}
    jar: httpx.Cookies | None = None

    if cookie is None:
        jar = build_cookie_jar()
    else:
        saved = get_saved_cookie()
        if saved and cookie == saved:
            jar = build_cookie_jar()
        else:
            headers["Cookie"] = cookie

    return httpx.AsyncClient(
        base_url=BASE_URL,
        cookies=jar,
        headers=headers,
        follow_redirects=True,
        timeout=timeout,
        transport=transport,
    )


def _ensure_authenticated(response: httpx.Response) -> None:
    if response.status_code in (401, 403):
        raise AuthError(
            f"Authentication failed (HTTP {response.status_code}). "
            "Please re-authenticate using 'authenticate' or 'guap pro auth'."
        )
    response.raise_for_status()
    if not is_authenticated_response(response):
        raise AuthError(
            "GUAP session expired or cookies are invalid "
            f"(landed on {response.url}). "
            "Please re-authenticate using 'authenticate' or 'guap pro auth'."
        )


# ---------------------------------------------------------------------------
# Pure HTML parsers
# ---------------------------------------------------------------------------


def parse_tasks_html(html: str) -> list[Task]:
    soup = BeautifulSoup(html, "lxml")
    tasks: list[Task] = []
    table = soup.select_one("table")
    if not table:
        return tasks

    for row in table.select("tr"):
        cells = row.select("td, th")
        if not cells or cells[0].name == "th":
            continue
        # Layout (10 columns):
        # 0: icon+link  1: Дисциплина  2: №в сем  3: Название  4: Статус
        # 5: Баллы  6: Тип  7: Предельная дата  8: Дата изменения  9: Преподаватель
        tds = row.select("td")
        if len(tds) < 4:
            continue

        task_link = tds[0].select_one("a")
        task_id_val = _href_id(
            task_link.get("href") if task_link else None,
            "/inside/student/tasks/",
        )
        if task_id_val is None:
            continue

        disc_link = tds[1].select_one("a")
        discipline = disc_link.get_text(strip=True) if disc_link else tds[1].get_text(strip=True)
        discipline_id = _href_id(
            disc_link.get("href") if disc_link else None,
            "/inside/students/subjects/",
        )

        name_link = tds[3].select_one("a")
        name = name_link.get_text(strip=True) if name_link else tds[3].get_text(strip=True)

        raw_status = tds[4].get_text(strip=True) if len(tds) > 4 else ""
        status = None if raw_status in ("", "-", "—") else raw_status
        points_raw = tds[5].get_text(strip=True) if len(tds) > 5 else ""
        task_type = tds[6].get_text(strip=True) if len(tds) > 6 else ""
        deadline = (tds[7].get_text(strip=True) or None) if len(tds) > 7 else None
        updated_at = tds[8].get_text(strip=True) if len(tds) > 8 else ""
        teacher_td = tds[9] if len(tds) > 9 else None

        points_earned: str | None = None
        points_max: str | None = None
        if "/" in points_raw:
            parts = points_raw.split("/", 1)
            points_earned = parts[0].strip() or None
            points_max = parts[1].strip() or None
        elif points_raw:
            points_earned = points_raw

        teacher_link = teacher_td.select_one("a") if teacher_td else None
        teacher = (
            teacher_link.get_text(strip=True)
            if teacher_link
            else (teacher_td.get_text(strip=True) if teacher_td else "")
        )
        teacher_id = _href_id(
            teacher_link.get("href") if teacher_link else None,
            "/inside/profile/",
        )

        tasks.append(
            Task(
                task_id=task_id_val,
                discipline=discipline,
                discipline_id=discipline_id,
                name=name,
                status=status,
                points_earned=points_earned,
                points_max=points_max,
                task_type=task_type,
                deadline=deadline if deadline and deadline != "Не указана" else None,
                updated_at=updated_at,
                teacher=teacher,
                teacher_id=teacher_id,
            )
        )

    return tasks


def _collect_section_siblings(heading: Tag) -> list[Tag]:
    """Collect sibling tags following a section heading until the next heading/form/table/hr."""
    stop_tags = {"h1", "h2", "h3", "h4", "h5", "h6", "hr", "form", "table"}
    collected: list[Tag] = []
    sibling = heading.find_next_sibling()
    while sibling is not None:
        if isinstance(sibling, Tag):
            if sibling.name in stop_tags:
                break
            if sibling.get("id") == "add-report-form":
                break
            if sibling.select_one("#add-report-form") is not None:
                break
            collected.append(sibling)
        sibling = sibling.find_next_sibling()
    return collected


def parse_task_detail_html(html: str, task_id: int) -> TaskDetail:
    soup = BeautifulSoup(html, "lxml")

    name_el = soup.select_one("h3.page__title")
    task_name = name_el.get_text(strip=True) if name_el else ""

    disc_link = soup.select_one("h5 a[href*='/inside/students/subjects/']")
    discipline = disc_link.get_text(strip=True) if disc_link else ""
    discipline_id = _href_id(
        disc_link.get("href") if disc_link else None,
        "/inside/students/subjects/",
    )

    teacher_link = soup.select_one("h5 a[href*='/inside/profile/']")
    teacher = teacher_link.get_text(strip=True) if teacher_link else ""
    teacher_id = _href_id(
        teacher_link.get("href") if teacher_link else None,
        "/inside/profile/",
    )

    info: dict[str, str] = {}
    for h in soup.select("h5"):
        text = re.sub(r"\s+", " ", h.get_text(" ", strip=True))
        for key in (
            "Тип:",
            "Семестр:",
            "Баллы:",
            "№ задания:",
            "Дата добавления:",
            "Доступные расширения файлов отчета:",
            "Предельная дата выполнения:",
        ):
            if text.startswith(key):
                val_el = h.select_one("span")
                info[key] = (
                    val_el.get_text(strip=True)
                    if val_el
                    else text[len(key):].strip()
                )

    # Description: collect all sibling blocks after h5 "Описание задания"
    desc_parts: list[str] = []
    for h in soup.select("h5"):
        if "Описание задания" in h.get_text():
            for sib in _collect_section_siblings(h):
                t = re.sub(r"\s+", " ", sib.get_text(" ", strip=True))
                if t:
                    desc_parts.append(t)
            break
    desc = "\n\n".join(desc_parts)

    # Extra materials: links inside h5 "Доп. материалы" and its following section siblings
    extra_materials: list[dict] = []
    seen_urls: set[str] = set()
    for h in soup.select("h5"):
        if "Доп. материалы" in h.get_text():
            containers: list[Tag] = [h, *_collect_section_siblings(h)]
            for container in containers:
                for a in container.select("a"):
                    href = (a.get("href") or "").strip()
                    if not href:
                        continue
                    norm_url = _normalize_guap_href(href)
                    if norm_url in seen_urls:
                        continue
                    seen_urls.add(norm_url)
                    extra_materials.append(
                        {"text": a.get_text(strip=True) or norm_url, "url": norm_url}
                    )
            break

    # Reports table: after h4 "Мои отчеты"
    reports: list[dict] = []
    for h in soup.select("h4"):
        if "Мои отчеты" in h.get_text():
            table = h.find_next("table")
            if table:
                for row in table.select("tr"):
                    tds = row.select("td")
                    if not tds:
                        continue
                    status = tds[0].get_text(strip=True)
                    file_link = tds[1].select_one("a") if len(tds) > 1 else None
                    href = (file_link.get("href") or "").strip() if file_link else ""
                    file_url = _normalize_guap_href(href) if href else None
                    uploaded_at = tds[2].get_text(strip=True) if len(tds) > 2 else ""
                    checked_at = tds[3].get_text(strip=True) if len(tds) > 3 else ""
                    student_comment = tds[4].get_text(strip=True) if len(tds) > 4 else ""
                    teacher_comment = tds[5].get_text(strip=True) if len(tds) > 5 else ""
                    if status:
                        reports.append(
                            {
                                "status": status,
                                "file_url": file_url,
                                "uploaded_at": uploaded_at,
                                "checked_at": checked_at,
                                "student_comment": student_comment,
                                "teacher_comment": teacher_comment,
                            }
                        )
            break

    csrf_input = soup.select_one("#add-report-form input[name='token']")
    if not csrf_input:
        for form in soup.select("form"):
            if f"reports/{task_id}/store" in (form.get("action") or ""):
                csrf_input = form.select_one("input[name='token']")
                break
    csrf_token = (csrf_input.get("value") or "") if csrf_input else ""

    raw_deadline = info.get("Предельная дата выполнения:")
    deadline = raw_deadline if raw_deadline and raw_deadline != "Не указана" else None

    return TaskDetail(
        task_id=task_id,
        name=task_name,
        discipline=discipline,
        discipline_id=discipline_id,
        task_type=info.get("Тип:", ""),
        semester=info.get("Семестр:", ""),
        teacher=teacher,
        teacher_id=teacher_id,
        points_max=info.get("Баллы:"),
        order_num=info.get("№ задания:"),
        added_at=info.get("Дата добавления:"),
        allowed_extensions=info.get("Доступные расширения файлов отчета:", "Все"),
        deadline=deadline,
        description=desc,
        extra_materials=extra_materials,
        reports=reports,
        csrf_token=csrf_token,
    )


def _extract_pagination_pages(soup: BeautifulSoup) -> set[int]:
    """Extract all numeric page targets referenced by pagination links inside <nav>."""
    pages: set[int] = set()
    for a in soup.select("nav a[href]"):
        href = a.get("href") or ""
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        for val in qs.get("page", []):
            if val.isdigit():
                pages.add(int(val))
    return pages


def parse_materials_html(html: str) -> tuple[list[Material], set[int]]:
    """Parse one page of materials and return (materials, available_page_numbers)."""
    soup = BeautifulSoup(html, "lxml")
    materials: list[Material] = []
    table = soup.select_one("table")
    if not table:
        return materials, set()

    for row in table.select("tr"):
        tds = row.select("td")
        if not tds:
            continue

        links_in_first = tds[0].select("a")
        download_url = ""
        external_url: str | None = None
        for a in links_in_first:
            href = (a.get("href") or "").strip()
            if "/inside/student/materials/" in href and "/download" in href:
                download_url = _normalize_guap_href(href)
            elif href.startswith(("http://", "https://")):
                external_url = href

        if not external_url and len(tds) > 1:
            ext_a = tds[1].select_one("a")
            ext_href = (ext_a.get("href") or "").strip() if ext_a else ""
            if ext_href.startswith(("http://", "https://")) and "/inside/students/subjects/" not in ext_href:
                external_url = ext_href

        # Layout: 0=Файл/Ссылки, 1=Дисциплина, 2=Название, 3=Дата, 4=Преподаватель
        disc_link = tds[1].select_one("a[href*='/inside/students/subjects/']") if len(tds) > 1 else None
        if disc_link is None and len(tds) > 1:
            disc_link = tds[1].select_one("a")
        if disc_link:
            discipline = disc_link.get_text(strip=True)
        elif len(tds) > 1:
            discipline = tds[1].get_text(strip=True)
        else:
            discipline = ""
        discipline_id = _href_id(
            disc_link.get("href") if disc_link else None,
            "/inside/students/subjects/",
        )

        name = tds[2].get_text(strip=True) if len(tds) > 2 else ""
        added_at = tds[3].get_text(strip=True) if len(tds) > 3 else ""
        teacher_td = tds[4] if len(tds) > 4 else None
        teacher_link = teacher_td.select_one("a") if teacher_td else None
        teacher = (
            teacher_link.get_text(strip=True)
            if teacher_link
            else (teacher_td.get_text(strip=True) if teacher_td else "")
        )
        teacher_id = _href_id(
            teacher_link.get("href") if teacher_link else None,
            "/inside/profile/",
        )

        if not name:
            continue

        materials.append(
            Material(
                download_url=download_url,
                external_url=external_url,
                discipline=discipline,
                discipline_id=discipline_id,
                name=name,
                added_at=added_at,
                teacher=teacher,
                teacher_id=teacher_id,
            )
        )

    return materials, _extract_pagination_pages(soup)


def parse_profile_html(html: str) -> Profile:
    soup = BeautifulSoup(html, "lxml")

    name_el = soup.select_one("h3.text-center")
    full_name = name_el.get_text(strip=True) if name_el else ""

    info: dict[str, str] = {}
    for h in soup.select("h5"):
        text = re.sub(r"\s+", " ", h.get_text(" ", strip=True))
        for key in (
            "Группа:",
            "Номер студенческого билета/ зачетной книжки:",
            "Институт/факультет:",
            "Специальность:",
            "Направленность:",
            "Форма обучения:",
            "Уровень профессионального образования:",
            "Статус:",
        ):
            if text.startswith(key):
                val_el = h.select_one("span")
                val = (
                    val_el.get_text(strip=True)
                    if val_el
                    else re.sub(r"\s+", " ", text[len(key):]).strip()
                )
                info[key] = val

    return Profile(
        full_name=full_name,
        group=info.get("Группа:", ""),
        student_id=info.get("Номер студенческого билета/ зачетной книжки:", ""),
        institute=info.get("Институт/факультет:"),
        specialty=info.get("Специальность:"),
        direction=info.get("Направленность:"),
        study_form=info.get("Форма обучения:"),
        education_level=info.get("Уровень профессионального образования:"),
        status=info.get("Статус:"),
    )


def parse_teacher_profile_html(html: str, teacher_id: int) -> TeacherProfile:
    soup = BeautifulSoup(html, "lxml")

    name_el = soup.select_one("h3.text-center")
    full_name = name_el.get_text(strip=True) if name_el else ""

    degree_el = soup.select_one("h4.text-center")
    if degree_el:
        raw = re.sub(r"\s+", " ", degree_el.get_text(" ", strip=True))
        degree: str | None = re.sub(r"\s*,\s*", ", ", raw).strip(", ") or None
    else:
        degree = None

    positions: list[dict] = []
    items = soup.select(".list-group-item")
    pos_idx = next(
        (i for i, item in enumerate(items) if item.get_text(strip=True) == "Позиции"),
        None,
    )
    if pos_idx is not None:
        for item in items[pos_idx + 1:]:
            if "fw-semibold" in (item.get("class") or []):
                break
            h5_el = item.select_one("h5")
            if not h5_el:
                continue
            divs = [
                d.get_text(strip=True)
                for d in item.find_all("div", recursive=False)
                if d.get_text(strip=True)
            ]
            positions.append(
                {
                    "position": h5_el.get_text(strip=True),
                    "department": divs[0] if divs else None,
                    "organization": divs[1] if len(divs) > 1 else None,
                }
            )

    return TeacherProfile(
        teacher_id=teacher_id,
        full_name=full_name,
        degree=degree,
        positions=positions,
    )


def parse_subject_html(html: str, subject_id: int) -> SubjectDetail:
    soup = BeautifulSoup(html, "lxml")

    name_el = soup.select_one("h3.page__title")
    name = name_el.get_text(strip=True) if name_el else ""

    info: dict[str, str] = {}
    for h in soup.select("h5"):
        text = re.sub(r"\s+", " ", h.get_text(" ", strip=True))
        for key in (
            "Кафедра:",
            "Год / семестр:",
            "Тип контроля:",
            "Оценка за аттестацию:",
            "Количество часов:",
        ):
            if text.startswith(key):
                val_el = h.select_one("span.fw-light")
                val = (
                    re.sub(r"\s+", " ", val_el.get_text(" ", strip=True)).strip()
                    if val_el
                    else re.sub(r"\s+", " ", text[len(key):]).strip()
                )
                info[key] = val

    teachers: list[dict] = []

    for card in soup.select(".card"):
        header = card.select_one(".card-header")
        if not (header and "Преподаватель" in header.get_text()):
            continue
        body = card.select_one(".card-body")
        if not body:
            continue

        # Parse all teachers in the card (a subject often has multiple teachers)
        profile_links = body.select("a[href*='/inside/profile/']")
        lines = [line.strip() for line in body.get_text("\n").split("\n") if line.strip()]
        link_by_name: dict[str, int | None] = {}
        for a in profile_links:
            t_name = a.get_text(strip=True)
            if t_name:
                link_by_name[t_name] = _href_id(a.get("href"), "/inside/profile/")

        # Group lines by each teacher heading (h5)
        h5_names = [h.get_text(strip=True) for h in body.select("h5") if h.get_text(strip=True)]
        if h5_names:
            current: dict | None = None
            i = 0
            while i < len(lines):
                line = lines[i]
                if line in h5_names:
                    current = {
                        "name": line,
                        "teacher_id": link_by_name.get(line),
                        "position": None,
                        "lesson_types": None,
                        "groups": None,
                    }
                    teachers.append(current)
                    if i + 1 < len(lines):
                        nxt = lines[i + 1]
                        if (
                            nxt not in h5_names
                            and not nxt.startswith("Типы")
                            and not nxt.startswith("Группы")
                        ):
                            current["position"] = nxt
                            i += 1
                elif current is not None and line.startswith("Типы занятий:"):
                    val = line[len("Типы занятий:"):].strip()
                    if (
                        not val
                        and i + 1 < len(lines)
                        and not lines[i + 1].startswith("Группы:")
                        and lines[i + 1] not in h5_names
                    ):
                        val = lines[i + 1]
                        i += 1
                    current["lesson_types"] = val or None
                elif current is not None and line.startswith("Группы:"):
                    val = line[len("Группы:"):].strip()
                    if not val and i + 1 < len(lines) and lines[i + 1] not in h5_names:
                        val = lines[i + 1]
                        i += 1
                    current["groups"] = val or None
                i += 1
        break

    first_t = teachers[0] if teachers else {}

    return SubjectDetail(
        subject_id=subject_id,
        name=name,
        department=info.get("Кафедра:"),
        year_semester=info.get("Год / семестр:"),
        control_type=info.get("Тип контроля:"),
        grade=info.get("Оценка за аттестацию:"),
        hours=info.get("Количество часов:"),
        teacher=first_t.get("name"),
        teacher_id=first_t.get("teacher_id"),
        teacher_position=first_t.get("position"),
        lesson_types=first_t.get("lesson_types"),
        groups=first_t.get("groups"),
        teachers=teachers,
    )


def parse_group_order_html(html: str, profile: Profile) -> dict:
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table")
    if not table:
        return {
            "order_num": None,
            "total": 0,
            "full_name": profile.full_name,
            "group": profile.group,
        }

    order_num: str | None = None
    total = 0
    for row in table.select("tr"):
        tds = row.select("td")
        if len(tds) < 4:
            continue
        total += 1
        student_id_match = bool(profile.student_id) and tds[3].get_text(strip=True) == profile.student_id
        full_name_match = bool(profile.full_name) and tds[1].get_text(strip=True) == profile.full_name
        if student_id_match or full_name_match:
            order_num = tds[0].get_text(strip=True)

    return {
        "order_num": int(order_num) if order_num and order_num.isdigit() else order_num,
        "total": total,
        "full_name": profile.full_name,
        "group": profile.group,
    }


def parse_semesters_html(html: str) -> list[Semester]:
    soup = BeautifulSoup(html, "lxml")
    semesters: list[Semester] = []
    sel = soup.select_one("select[name='semester']")
    if not sel:
        return semesters
    for opt in sel.select("option"):
        val = (opt.get("value") or "").strip()
        if not val.isdigit():
            continue
        semesters.append(
            Semester(
                semester_id=int(val),
                name=opt.get_text(" ", strip=True),
                is_current=opt.has_attr("selected"),
            )
        )
    return semesters


def parse_subjects_list_html(html: str) -> list[SubjectItem]:
    soup = BeautifulSoup(html, "lxml")
    subjects: list[SubjectItem] = []
    seen_ids: set[int] = set()

    for card in soup.select(".card"):
        if "card-filter" in (card.get("class") or []):
            continue
        subj_link = card.select_one("h5 a[href*='/inside/students/subjects/']")
        if not subj_link:
            continue
        sid = _href_id(subj_link.get("href"), "/inside/students/subjects/")
        if sid is None or sid in seen_ids:
            continue
        seen_ids.add(sid)

        name = subj_link.get_text(" ", strip=True)
        meta_box = card.select_one(".float-end")
        control_type = ""
        semester = ""
        if meta_box:
            small_el = meta_box.select_one("small")
            span_el = meta_box.select_one("span")
            control_type = small_el.get_text(" ", strip=True) if small_el else ""
            semester = span_el.get_text(" ", strip=True) if span_el else ""

        teachers: list[dict] = []
        for a in card.select("a[href*='/inside/profile/']"):
            tid = _href_id(a.get("href"), "/inside/profile/")
            tname = a.get_text(" ", strip=True)
            if tname:
                teachers.append({"teacher_id": tid, "name": tname})

        subjects.append(
            SubjectItem(
                subject_id=sid,
                name=name,
                control_type=control_type,
                semester=semester,
                teachers=teachers,
            )
        )
    return subjects


def _parse_schedule_cell(cell: Tag, pair_num: str, time_range: str) -> ScheduleLesson | None:
    if not cell.get_text(strip=True):
        return None

    type_badge = cell.select_one("span.badge.bg-info, div.pb-2 span.badge")
    lesson_type: str | None = None
    if type_badge:
        short = type_badge.get_text(strip=True)
        full = (type_badge.get("title") or "").strip()
        lesson_type = f"{short} ({full})" if full and full != short else short

    disc_el = cell.select_one("span.fw-bolder")
    discipline = disc_el.get_text(" ", strip=True) if disc_el else ""

    teacher_el = cell.select_one("div[class*='short-teacher'], div[class*='teacher']")
    teacher = re.sub(r"\s+", " ", teacher_el.get_text(" ", strip=True)) if teacher_el else None

    groups = [
        b.get_text(strip=True)
        for b in cell.select("p span.badge.bg-dark, span.badge.bg-dark")
        if b.get_text(strip=True)
    ]

    room: str | None = None
    geo_icon = cell.select_one("i.bi-geo-alt")
    if geo_icon and geo_icon.next_sibling:
        raw_room = str(geo_icon.next_sibling).strip()
        if raw_room:
            room = re.sub(r"\s+", " ", raw_room)

    if not discipline:
        # Fallback plain text extraction if markup differs
        discipline = re.sub(r"\s+", " ", cell.get_text(" ", strip=True))

    return ScheduleLesson(
        pair_num=pair_num,
        time_range=time_range,
        lesson_type=lesson_type,
        discipline=discipline,
        teacher=teacher,
        groups=groups,
        room=room,
    )


def parse_schedule_day_html(html: str, date_label: str = "") -> DaySchedule:
    soup = BeautifulSoup(html, "lxml")
    lessons: list[ScheduleLesson] = []
    table = soup.select_one("table")
    if not table:
        return DaySchedule(date=date_label, lessons=lessons)

    for tr in table.select("tbody tr"):
        tds = tr.select("td")
        if len(tds) < 3:
            continue
        pair_num = tds[0].get_text(strip=True)
        time_range = tds[1].get_text(strip=True)
        lesson = _parse_schedule_cell(tds[2], pair_num, time_range)
        if lesson is not None:
            lessons.append(lesson)

    return DaySchedule(date=date_label, lessons=lessons)


def parse_schedule_week_html(html: str) -> list[DaySchedule]:
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table")
    if not table:
        return []

    headers = [th.get_text(" ", strip=True) for th in table.select("thead th")]
    if len(headers) < 3:
        return []

    day_labels = headers[2:]
    days = [DaySchedule(date=lbl, lessons=[]) for lbl in day_labels]

    for tr in table.select("tbody tr"):
        tds = tr.select("td")
        if len(tds) < 3:
            continue
        pair_num = tds[0].get_text(strip=True)
        time_range = tds[1].get_text(strip=True)
        for idx, td in enumerate(tds[2:]):
            if idx >= len(days):
                break
            lesson = _parse_schedule_cell(td, pair_num, time_range)
            if lesson is not None:
                days[idx].lessons.append(lesson)

    return days


def parse_session_schedule_html(html: str) -> list[SessionExam]:
    soup = BeautifulSoup(html, "lxml")
    exams: list[SessionExam] = []

    for date_card in soup.select(".card.shadow.border"):
        date_header = date_card.select_one(":scope > .card-header")
        date_text = date_header.get_text(" ", strip=True) if date_header else ""
        if not date_text:
            continue

        for exam_card in date_card.select(".card-body > .card"):
            disc_el = exam_card.select_one("h4 span.badge, h4")
            type_el = exam_card.select_one("h5 span.badge, h5")
            time_el = exam_card.select_one(".card-header .text-sm-end, .card-header .fw-semibold.fs-6")

            discipline = disc_el.get_text(" ", strip=True) if disc_el else ""
            if not discipline:
                continue
            exam_type = type_el.get_text(" ", strip=True) if type_el else ""
            time_str = re.sub(r"\s+", " ", time_el.get_text(" ", strip=True)) if time_el else ""

            body = exam_card.select_one(".card-body")
            room = teacher = group = department = None
            if body:
                for a in body.select("a[href*='session/schedule']"):
                    href = a.get("href") or ""
                    txt = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
                    txt = re.sub(r"\s+,", ",", txt)
                    qs = parse_qs(urlparse(href).query)
                    if qs.get("room", ["0"])[0] != "0":
                        room = txt
                    elif qs.get("teacher", ["0"])[0] != "0":
                        teacher = txt
                    elif qs.get("group", ["0"])[0] != "0":
                        group = txt
                    elif qs.get("chair", ["0"])[0] != "0":
                        department = txt

            exams.append(
                SessionExam(
                    date=date_text,
                    discipline=discipline,
                    exam_type=exam_type,
                    time=time_str,
                    room=room,
                    teacher=teacher,
                    group=group,
                    department=department,
                )
            )

    return exams


def parse_notices_html(html: str) -> tuple[list[Notice], set[int]]:
    soup = BeautifulSoup(html, "lxml")
    notices: list[Notice] = []

    for card in soup.select(".card"):
        header = card.select_one(".card-header")
        body_wrap = card.select_one(".card-body")
        if not header or not body_wrap or "Опубликовал" not in header.get_text():
            continue

        chk = card.select_one("input[name='checks[]']")
        nid_str = (chk.get("value") or "").strip() if chk else ""
        notice_id = int(nid_str) if nid_str.isdigit() else None

        author_link = header.select_one("a.fw-semibold[href*='/inside/profile/']")
        author = author_link.get_text(" ", strip=True) if author_link else ""
        author_id = _href_id(author_link.get("href") if author_link else None, "/inside/profile/")

        pub_span = header.select_one("small.text-muted span.fw-semibold")
        published_at = pub_span.get_text(" ", strip=True) if pub_span else ""

        header_cls = " ".join(header.get("class") or [])
        level = "info"
        for lvl in ("danger", "warning", "success", "info"):
            if f"bg-{lvl}" in header_cls:
                level = lvl
                break

        # Detect unread state from the visibility of #noticeNewTitle<id> / #noticeRead<id>
        unread = False
        new_badge = header.select_one("[id^='noticeNewTitle']")
        if new_badge:
            style = (new_badge.get("style") or "").replace(" ", "").lower()
            unread = "display:none" not in style

        title_el = body_wrap.select_one("h4")
        title = title_el.get_text(" ", strip=True) if title_el else ""

        subj_link = body_wrap.select_one("h5 a[href*='/inside/students/subjects/']")
        subject = subj_link.get_text(" ", strip=True) if subj_link else None
        subject_id = _href_id(
            subj_link.get("href") if subj_link else None,
            "/inside/students/subjects/",
        )

        news_el = body_wrap.select_one(".extersNews")
        if news_el:
            lines = [
                re.sub(r"\s+", " ", line).strip()
                for line in news_el.get_text("\n").split("\n")
            ]
            body_text = "\n".join(line for line in lines if line)
        else:
            body_text = ""

        notices.append(
            Notice(
                notice_id=notice_id,
                title=title,
                subject=subject,
                subject_id=subject_id,
                author=author,
                author_id=author_id,
                published_at=published_at,
                body=body_text,
                level=level,
                unread=unread,
            )
        )

    return notices, _extract_pagination_pages(soup)


def parse_marks_html(html: str) -> list[MarkRecord]:
    soup = BeautifulSoup(html, "lxml")
    records: list[MarkRecord] = []

    for card in soup.select(".card"):
        if "card-filter" in (card.get("class") or []):
            continue
        subj_link = card.select_one("h5 a[href*='/inside/students/subjects/']")
        if not subj_link:
            continue
        subject = subj_link.get_text(" ", strip=True)
        subject_id = _href_id(subj_link.get("href"), "/inside/students/subjects/")

        teachers: list[dict] = []
        for a in card.select("a[href*='/inside/profile/']"):
            tid = _href_id(a.get("href"), "/inside/profile/")
            raw_t = re.sub(r"\s+", " ", a.get_text(" ", strip=True))
            # Strip trailing "- не имеет" degree placeholder
            clean_t = re.sub(r"\s*-\s*не имеет\s*$", "", raw_t).strip()
            if clean_t:
                teachers.append({"teacher_id": tid, "name": clean_t})

        semester = ""
        control_type = ""
        grade = ""

        for div in card.select(".card-body .col-12"):
            txt = re.sub(r"\s+", " ", div.get_text(" ", strip=True))
            if "семестр" in txt and not semester and "Тип контроля" not in txt:
                semester = txt
            lbl = div.select_one("label")
            span = div.select_one("span")
            if lbl and span:
                lbl_txt = lbl.get_text(" ", strip=True)
                if "Тип контроля" in lbl_txt:
                    control_type = span.get_text(" ", strip=True)
                elif "Оценка" in lbl_txt:
                    grade = span.get_text(" ", strip=True)

        records.append(
            MarkRecord(
                subject_id=subject_id,
                subject=subject,
                semester=semester,
                control_type=control_type,
                grade=grade or "нет",
                teachers=teachers,
            )
        )

    return records


def parse_journal_html(html: str) -> list[JournalRecord]:
    soup = BeautifulSoup(html, "lxml")
    records: list[JournalRecord] = []

    # Only inspect leaf tables (not outer wrapper tables that contain nested tables)
    leaf_tables = [t for t in soup.select("table") if not t.find("table")]
    for table in leaf_tables:
        headers = [
            re.sub(r"\s+", " ", th.get_text(" ", strip=True))
            for th in table.select("thead th, tr:first-child th")
        ]
        if not headers or "Предмет" not in headers[0]:
            continue

        for tr in table.select("tbody tr"):
            tds = [td.get_text(" ", strip=True) for td in tr.select("td")]
            if not tds or not tds[0]:
                continue

            subject = tds[0]
            status: str | None = None
            avg_score: str | None = None
            attendance_pct: str | None = None
            entries: list[dict[str, str]] = []

            for col_idx in range(1, min(len(headers), len(tds))):
                h = headers[col_idx]
                v = tds[col_idx]
                if h == "Статус":
                    status = v or None
                elif "Ср. балл" in h:
                    avg_score = None if v in ("", "-", "—") else v
                elif "% посещ" in h:
                    attendance_pct = None if v in ("", "-", "—") else v
                else:
                    if v:
                        entries.append({"date": h, "value": v})

            records.append(
                JournalRecord(
                    subject=subject,
                    status=status,
                    avg_score=avg_score,
                    attendance_pct=attendance_pct,
                    entries=entries,
                )
            )

    return records


def parse_reports_html(html: str) -> tuple[list[ReportItem], set[int]]:
    soup = BeautifulSoup(html, "lxml")
    reports: list[ReportItem] = []
    table = soup.select_one("table")
    if not table:
        return reports, set()

    for row in table.select("tbody tr"):
        tds = row.select("td")
        if len(tds) < 7:
            continue

        dl_link = tds[0].select_one("a[href*='/download']")
        rm_link = tds[0].select_one("a[href*='/remove']")
        dl_href = (dl_link.get("href") or "").strip() if dl_link else ""
        download_url = _normalize_guap_href(dl_href) if dl_href else None
        report_id = _href_id(dl_href, "/inside/student/reports/")

        task_link = tds[2].select_one("a[href*='/inside/student/tasks/']")
        task_name = task_link.get_text(" ", strip=True) if task_link else tds[2].get_text(" ", strip=True)
        task_id = _href_id(
            task_link.get("href") if task_link else None,
            "/inside/student/tasks/",
        )

        teacher_link = tds[3].select_one("a[href*='/inside/profile/']")
        teacher = teacher_link.get_text(" ", strip=True) if teacher_link else tds[3].get_text(" ", strip=True)
        teacher_id = _href_id(
            teacher_link.get("href") if teacher_link else None,
            "/inside/profile/",
        )

        status = tds[4].get_text(" ", strip=True)
        raw_pts = tds[5].get_text(" ", strip=True)
        points = None if raw_pts in ("", "-", "—", "―") else raw_pts
        uploaded_at = tds[6].get_text(" ", strip=True)

        reports.append(
            ReportItem(
                report_id=report_id,
                task_id=task_id,
                task_name=task_name,
                teacher=teacher,
                teacher_id=teacher_id,
                status=status,
                points=points,
                uploaded_at=uploaded_at,
                download_url=download_url,
                can_remove=rm_link is not None,
            )
        )

    return reports, _extract_pagination_pages(soup)


def parse_submit_result_html(html: str, final_url: str) -> dict:
    soup = BeautifulSoup(html, "lxml")
    error_els = soup.select(".alert-danger, .error, .alert-error, .invalid-feedback")
    success_els = soup.select(".alert-success, .success")

    errors = [e.get_text(strip=True) for e in error_els if e.get_text(strip=True)]
    successes = [e.get_text(strip=True) for e in success_els if e.get_text(strip=True)]

    return {
        "success": not errors,
        "errors": errors,
        "messages": successes,
        "final_url": final_url,
    }


# ---------------------------------------------------------------------------
# Async API
# ---------------------------------------------------------------------------


async def get_tasks_async(
    cookie: str,
    semester: int | None = None,
    subject: int | None = None,
    task_type: int | None = None,
    show_status: int | None = None,
    *,
    max_pages: int = MAX_MATERIAL_PAGES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[Task]:
    """Fetch all tasks across paginated pages for the given (or current) semester."""
    base_params: dict[str, int] = {"perPage": 100}
    if semester is not None:
        base_params["semester"] = semester
    if subject is not None:
        base_params["subject"] = subject
    if task_type is not None:
        base_params["type"] = task_type
    if show_status is not None:
        base_params["showStatus"] = show_status

    all_tasks: list[Task] = []
    seen_ids: set[int] = set()

    async with make_async_client(cookie, transport=transport) as client:
        page = 1
        while page <= max_pages:
            params = {**base_params, **({"page": page} if page > 1 else {})}
            r = await client.get("/inside/student/tasks/", params=params)
            _ensure_authenticated(r)

            page_tasks = parse_tasks_html(r.text)
            if not page_tasks:
                break

            added_new = 0
            for t in page_tasks:
                if t.task_id in seen_ids:
                    continue
                seen_ids.add(t.task_id)
                all_tasks.append(t)
                added_new += 1

            available_pages = _extract_pagination_pages(BeautifulSoup(r.text, "lxml"))
            if added_new == 0 or (page + 1) not in available_pages:
                break
            page += 1

    return all_tasks


async def get_task_async(
    cookie: str,
    task_id: int,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> TaskDetail:
    """Fetch full details for a single task."""
    async with make_async_client(cookie, transport=transport) as client:
        r = await client.get(f"/inside/student/tasks/{task_id}")
        _ensure_authenticated(r)

    return parse_task_detail_html(r.text, task_id)


async def get_materials_async(
    cookie: str,
    semester: int | None = None,
    subject: int | None = None,
    *,
    max_pages: int = MAX_MATERIAL_PAGES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[Material]:
    """Fetch all learning materials across paginated pages with optional filters."""
    all_materials: list[Material] = []
    seen_signatures: set[tuple[str, str, str, str]] = set()
    base_params: dict[str, int] = {}
    if semester is not None:
        base_params["semester"] = semester
    if subject is not None:
        base_params["subject"] = subject

    async with make_async_client(cookie, transport=transport) as client:
        page = 1
        while page <= max_pages:
            r = await client.get("/inside/student/materials", params={**base_params, "page": page})
            _ensure_authenticated(r)

            page_materials, available_pages = parse_materials_html(r.text)
            if not page_materials:
                break

            added_new = 0
            for m in page_materials:
                sig = (m.discipline, m.name, m.download_url, m.external_url or "")
                if sig in seen_signatures:
                    continue
                seen_signatures.add(sig)
                all_materials.append(m)
                added_new += 1

            # Stop if the server repeated an already-seen page or has no link to page + 1
            if added_new == 0 or (page + 1) not in available_pages:
                break
            page += 1

    return all_materials


async def get_profile_async(
    cookie: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> Profile:
    """Fetch the current student's own profile page."""
    async with make_async_client(cookie, transport=transport) as client:
        r = await client.get("/inside/profile")
        _ensure_authenticated(r)

    return parse_profile_html(r.text)


async def get_teacher_profile_async(
    cookie: str,
    teacher_id: int,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> TeacherProfile:
    """Fetch a teacher's profile page."""
    async with make_async_client(cookie, transport=transport) as client:
        r = await client.get(f"/inside/profile/{teacher_id}")
        _ensure_authenticated(r)

    return parse_teacher_profile_html(r.text, teacher_id)


async def get_subject_async(
    cookie: str,
    subject_id: int,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> SubjectDetail:
    """Fetch a subject/discipline detail page."""
    async with make_async_client(cookie, transport=transport) as client:
        r = await client.get(f"/inside/students/subjects/{subject_id}")
        _ensure_authenticated(r)

    return parse_subject_html(r.text, subject_id)


async def get_group_order_async(
    cookie: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    """Return the current student's order number in their group list."""
    async with make_async_client(cookie, transport=transport) as client:
        r_profile = await client.get("/inside/profile")
        _ensure_authenticated(r_profile)
        profile = parse_profile_html(r_profile.text)

        r_groups = await client.get("/inside/student/groups")
        _ensure_authenticated(r_groups)

    return parse_group_order_html(r_groups.text, profile)


async def get_semesters_async(
    cookie: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[Semester]:
    """Fetch all available semesters with numeric IDs and current semester marker."""
    async with make_async_client(cookie, transport=transport) as client:
        r = await client.get("/inside/students/subjects/new")
        _ensure_authenticated(r)
    return parse_semesters_html(r.text)


async def get_subjects_async(
    cookie: str,
    semester: int | None = None,
    control_type: int | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[SubjectItem]:
    """Fetch the student's list of subjects for a given (or current) semester."""
    params: dict[str, int] = {}
    if semester is not None:
        params["semester"] = semester
    if control_type is not None:
        params["controltype"] = control_type

    async with make_async_client(cookie, transport=transport) as client:
        r = await client.get("/inside/students/subjects/new", params=params)
        _ensure_authenticated(r)
    return parse_subjects_list_html(r.text)


async def get_schedule_async(
    cookie: str,
    target_date: str | None = None,
    mode: str = "day",
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[DaySchedule]:
    """Fetch class schedule for a single day or full ISO week from pro.guap.ru.

    Args:
        target_date: ISO date string 'YYYY-MM-DD' (defaults to today).
        mode: 'day' or 'week'.
    """
    if mode not in ("day", "week"):
        raise ValueError(f"mode must be 'day' or 'week', got: {mode!r}")

    if target_date:
        try:
            dt = date_cls.fromisoformat(target_date.strip())
        except ValueError as exc:
            raise ValueError(f"date must be YYYY-MM-DD, got: {target_date!r}") from exc
    else:
        dt = date_cls.today()

    async with make_async_client(cookie, transport=transport) as client:
        if mode == "week":
            iso_year, iso_week, _ = dt.isocalendar()
            r = await client.get(f"/inside/students/classes/schedule/week/{iso_year}/{iso_week:02d}")
            _ensure_authenticated(r)
            return parse_schedule_week_html(r.text)

        r = await client.get(f"/inside/students/classes/schedule/day/{dt.isoformat()}")
        _ensure_authenticated(r)
        return [parse_schedule_day_html(r.text, date_label=dt.isoformat())]


async def get_session_schedule_async(
    cookie: str,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[SessionExam]:
    """Fetch the upcoming exam session schedule from /inside/session/schedule."""
    async with make_async_client(cookie, transport=transport) as client:
        r = await client.get("/inside/session/schedule")
        _ensure_authenticated(r)
    return parse_session_schedule_html(r.text)


async def get_notices_async(
    cookie: str,
    subject: int | None = None,
    notice_type: str | None = None,
    unread_only: bool = False,
    *,
    max_pages: int = MAX_MATERIAL_PAGES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[Notice]:
    """Fetch announcements/notices from /inside/student/notice across paginated pages."""
    base_params: dict[str, int | str] = {"perPage": 100}
    if subject is not None:
        base_params["subject"] = subject
    if notice_type:
        base_params["type"] = notice_type

    all_notices: list[Notice] = []
    seen_keys: set[tuple[int | None, str, str]] = set()

    async with make_async_client(cookie, transport=transport) as client:
        page = 1
        while page <= max_pages:
            params = {**base_params, **({"page": page} if page > 1 else {})}
            r = await client.get("/inside/student/notice", params=params)
            _ensure_authenticated(r)

            page_notices, available_pages = parse_notices_html(r.text)
            if not page_notices:
                break

            added_new = 0
            for n in page_notices:
                key = (n.notice_id, n.title, n.published_at)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                if not unread_only or n.unread:
                    all_notices.append(n)
                added_new += 1

            if added_new == 0 or (page + 1) not in available_pages:
                break
            page += 1

    return all_notices


async def get_marks_async(
    cookie: str,
    semester: int | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[MarkRecord]:
    """Fetch gradebook / record-book marks from /inside/student/marks/new.

    Note: `semester` here is the student's ordinal semester number (1, 2, 3, ...).
    """
    params: dict[str, int] = {}
    if semester is not None:
        params["semester"] = semester

    async with make_async_client(cookie, transport=transport) as client:
        r = await client.get("/inside/student/marks/new", params=params)
        _ensure_authenticated(r)
    return parse_marks_html(r.text)


async def get_journal_async(
    cookie: str,
    semester: int | None = None,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[JournalRecord]:
    """Fetch attendance & score journals from /inside/student/journal."""
    params: dict[str, int] = {"perPage": 100}
    if semester is not None:
        params["semester"] = semester

    async with make_async_client(cookie, transport=transport) as client:
        r = await client.get("/inside/student/journal", params=params)
        _ensure_authenticated(r)
    return parse_journal_html(r.text)


async def get_reports_async(
    cookie: str,
    semester: int | None = None,
    subject: int | None = None,
    status: int | None = None,
    *,
    max_pages: int = MAX_MATERIAL_PAGES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> list[ReportItem]:
    """Fetch submitted reports summary from /inside/student/reports."""
    base_params: dict[str, int] = {"perPage": 100}
    if semester is not None:
        base_params["semester"] = semester
    if subject is not None:
        base_params["subject"] = subject
    if status is not None:
        base_params["status"] = status

    all_reports: list[ReportItem] = []
    seen_keys: set[tuple[int | None, int | None, str]] = set()

    async with make_async_client(cookie, transport=transport) as client:
        page = 1
        while page <= max_pages:
            params = {**base_params, **({"page": page} if page > 1 else {})}
            r = await client.get("/inside/student/reports", params=params)
            _ensure_authenticated(r)

            page_reports, available_pages = parse_reports_html(r.text)
            if not page_reports:
                break

            added_new = 0
            for rep in page_reports:
                key = (rep.report_id, rep.task_id, rep.uploaded_at)
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                all_reports.append(rep)
                added_new += 1

            if added_new == 0 or (page + 1) not in available_pages:
                break
            page += 1

    return all_reports


async def submit_report_async(
    cookie: str,
    task_id: int,
    file_path: str,
    comment: str = "",
    *,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    """Submit a report file for a task and return the parsed server response."""
    path = Path(file_path).expanduser()
    if not path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")
    if not path.is_file():
        raise ValueError(f"Path is not a regular file: {file_path}")

    file_bytes = path.read_bytes()

    async with make_async_client(cookie, timeout=60.0, transport=transport) as client:
        r = await client.get(f"/inside/student/tasks/{task_id}")
        _ensure_authenticated(r)

        detail = parse_task_detail_html(r.text, task_id)
        if not detail.csrf_token:
            raise GuapSubmitError(
                f"Could not find CSRF token on task {task_id}. "
                "The task may already have a pending/accepted report or submissions may be closed."
            )

        r2 = await client.post(
            f"/inside/student/reports/{task_id}/store",
            data={"token": detail.csrf_token, "comment": comment},
            files={"file": (path.name, file_bytes, _guess_mime(path))},
        )
        _ensure_authenticated(r2)

    return parse_submit_result_html(r2.text, str(r2.url))


# ---------------------------------------------------------------------------
# Downloads
# ---------------------------------------------------------------------------


def _validate_download_url(url: str) -> str:
    url = url.strip()
    if url.startswith("/"):
        url = BASE_URL + url
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError(f"Unsupported or invalid download URL: {url}")
    return url


def _classify_url(url: str) -> str:
    """Classify URL strictly by parsed hostname (never substring match)."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    if host == GUAP_HOST and parsed.scheme == "https":
        return "guap"
    if host in GDRIVE_HOSTS and parsed.scheme == "https":
        return "gdrive"
    return "direct"


def _safe_filename(name: str) -> str:
    """Sanitize a filename while preserving Cyrillic and Latin characters."""
    # Drop any path components first
    name = name.replace("\\", "/").split("/")[-1]
    name = re.sub(r'[\\/*?:"<>|\x00-\x1f]', "_", name).strip(". ")
    if not name or name in (".", ".."):
        return "file"
    return name[:200]


def _filename_from_response(r: httpx.Response, fallback: str = "file") -> str:
    cd = r.headers.get("content-disposition", "")
    # RFC 5987 filename*=UTF-8''...
    m = re.search(r"filename\*\s*=\s*UTF-8''([^\s;]+)", cd, re.IGNORECASE)
    if m:
        return _safe_filename(unquote(m.group(1)))

    # Standard filename=...
    m = re.search(r'filename\s*=\s*["\']?([^"\';\r\n]+)', cd, re.IGNORECASE)
    if m:
        name = m.group(1).strip().strip("\"'")
        try:
            name = name.encode("latin-1").decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass
        return _safe_filename(name)

    # Guess from URL path
    url_path = r.url.path if hasattr(r.url, "path") else urlparse(str(r.url)).path
    name = unquote(url_path.rstrip("/").split("/")[-1])
    if "." in name and name not in (".", ".."):
        return _safe_filename(name)

    # Fallback: use supplied name + extension from Content-Type
    ct = r.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    ext_map = {
        "application/pdf": ".pdf",
        "application/msword": ".doc",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
        "application/vnd.ms-excel": ".xls",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": ".xlsx",
        "application/vnd.ms-powerpoint": ".ppt",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
        "application/zip": ".zip",
        "application/x-rar-compressed": ".rar",
        "application/vnd.rar": ".rar",
        "application/x-7z-compressed": ".7z",
        "text/plain": ".txt",
        "image/png": ".png",
        "image/jpeg": ".jpg",
    }
    ext = ext_map.get(ct, "")
    base = _safe_filename(fallback)
    if ext and not base.lower().endswith(ext):
        return base + ext
    return base


def _write_file(out_dir: Path, filename: str, content: bytes) -> Path:
    resolved_dir = out_dir.resolve()
    safe_name = _safe_filename(filename)
    target = (resolved_dir / safe_name).resolve()
    if not target.is_relative_to(resolved_dir):
        raise GuapDownloadError(f"Unsafe target path resolved outside download directory: {filename}")

    if target.exists():
        stem, suffix = target.stem, target.suffix
        i = 1
        while target.exists():
            target = resolved_dir / f"{stem}_{i}{suffix}"
            i += 1
    target.write_bytes(content)
    return target


async def _read_stream_limited(response: httpx.Response, max_bytes: int) -> bytes:
    cl_header = response.headers.get("content-length")
    if cl_header and cl_header.isdigit() and int(cl_header) > max_bytes:
        raise GuapDownloadError(
            f"File size ({int(cl_header)} bytes) exceeds maximum allowed limit ({max_bytes} bytes)."
        )

    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise GuapDownloadError(
                f"Downloaded stream exceeded maximum allowed limit ({max_bytes} bytes)."
            )
        chunks.append(chunk)
    return b"".join(chunks)


async def download_material_async(
    cookie: str,
    url: str,
    save_dir: str | None = None,
    *,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    """Download a material file from pro.guap.ru, Google Drive, or a direct URL."""
    norm_url = _validate_download_url(url)
    out_dir = Path(save_dir).expanduser() if save_dir else DOWNLOAD_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    source = _classify_url(norm_url)
    if source == "guap":
        return await _download_guap_async(cookie, norm_url, out_dir, max_bytes=max_bytes, transport=transport)
    if source == "gdrive":
        return await _download_gdrive_async(norm_url, out_dir, max_bytes=max_bytes, transport=transport)
    return await _download_direct_async(norm_url, out_dir, max_bytes=max_bytes, transport=transport)


async def _download_guap_async(
    cookie: str,
    url: str,
    out_dir: Path,
    *,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    async with make_async_client(cookie, timeout=60.0, transport=transport) as client:
        async with client.stream("GET", url) as r:
            if r.status_code in (401, 403):
                raise AuthError(f"Authentication failed (HTTP {r.status_code}). Please re-authenticate.")
            r.raise_for_status()

            final_parsed = urlparse(str(r.url))
            if final_parsed.hostname != GUAP_HOST or not final_parsed.path.startswith("/inside/"):
                raise AuthError(
                    f"GUAP session expired or cookies are invalid (redirected to {r.url})."
                )

            content_type = r.headers.get("content-type", "")
            if "text/html" in content_type.lower():
                raise GuapDownloadError(
                    "pro.guap.ru returned an HTML page instead of a file. "
                    "Your session may have expired or the material URL is invalid."
                )

            content = await _read_stream_limited(r, max_bytes)
            filename = _filename_from_response(r, fallback="guap_material")

    path = _write_file(out_dir, filename, content)
    return {
        "path": str(path),
        "filename": path.name,
        "size": len(content),
        "content_type": content_type,
        "source": GUAP_HOST,
    }


def _gdrive_file_id(url: str) -> str | None:
    m = re.search(r"/file/d/([a-zA-Z0-9_-]+)", url)
    if m:
        return m.group(1)
    m = re.search(r"[?&]id=([a-zA-Z0-9_-]+)", url)
    return m.group(1) if m else None


async def _download_gdrive_async(
    url: str,
    out_dir: Path,
    *,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    file_id = _gdrive_file_id(url)
    if not file_id:
        raise ValueError(f"Could not extract Google Drive file ID from: {url}")

    download_url = f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t"

    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=60.0,
        headers={"User-Agent": DEFAULT_USER_AGENT},
        transport=transport,
    ) as client:
        async with client.stream("GET", download_url) as r:
            r.raise_for_status()
            content_type = r.headers.get("content-type", "")

            if "text/html" not in content_type.lower():
                content = await _read_stream_limited(r, max_bytes)
                filename = _filename_from_response(r, fallback=f"gdrive_{file_id}")
            else:
                html_bytes = await _read_stream_limited(r, min(max_bytes, 5 * 1024 * 1024))
                soup = BeautifulSoup(html_bytes.decode("utf-8", errors="replace"), "lxml")
                confirm_url = None
                for a in soup.select("a"):
                    href = a.get("href") or ""
                    if "confirm" in href and ("uc?" in href or "usercontent" in href):
                        confirm_url = href if href.startswith("http") else "https://drive.google.com" + href
                        break
                if not confirm_url:
                    confirm_url = f"https://drive.google.com/uc?export=download&id={file_id}&confirm=t"

                async with client.stream("GET", confirm_url) as r2:
                    r2.raise_for_status()
                    content_type = r2.headers.get("content-type", "")
                    if "text/html" in content_type.lower():
                        raise GuapDownloadError(
                            f"Google Drive returned HTML instead of a file for ID {file_id}. "
                            "The file may be restricted or require sign-in."
                        )
                    content = await _read_stream_limited(r2, max_bytes)
                    filename = _filename_from_response(r2, fallback=f"gdrive_{file_id}")

    path = _write_file(out_dir, filename, content)
    return {
        "path": str(path),
        "filename": path.name,
        "size": len(content),
        "content_type": content_type,
        "source": "Google Drive",
    }


async def _download_direct_async(
    url: str,
    out_dir: Path,
    *,
    max_bytes: int = MAX_DOWNLOAD_BYTES,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict:
    async with httpx.AsyncClient(
        follow_redirects=True,
        timeout=60.0,
        headers={"User-Agent": DEFAULT_USER_AGENT},
        transport=transport,
    ) as client:
        async with client.stream("GET", url) as r:
            r.raise_for_status()
            content_type = r.headers.get("content-type", "")
            if "text/html" in content_type.lower():
                raise GuapDownloadError(
                    "URL returned HTML instead of a file. "
                    "This may be a web page rather than a direct download link."
                )
            content = await _read_stream_limited(r, max_bytes)
            fallback = unquote(urlparse(url).path.split("/")[-1]) or "file"
            filename = _filename_from_response(r, fallback=fallback)

    path = _write_file(out_dir, filename, content)
    return {
        "path": str(path),
        "filename": path.name,
        "size": len(content),
        "content_type": content_type,
        "source": url,
    }


def _guess_mime(path: Path) -> str:
    ext = path.suffix.lower()
    types = {
        ".pdf": "application/pdf",
        ".doc": "application/msword",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xls": "application/vnd.ms-excel",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".ppt": "application/vnd.ms-powerpoint",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".zip": "application/zip",
        ".rar": "application/x-rar-compressed",
        ".7z": "application/x-7z-compressed",
        ".py": "text/x-python",
        ".txt": "text/plain",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }
    return types.get(ext, "application/octet-stream")


# ---------------------------------------------------------------------------
# Sync compatibility wrappers (for CLI and scripting)
# ---------------------------------------------------------------------------


def get_tasks(
    cookie: str,
    semester: int | None = None,
    subject: int | None = None,
    task_type: int | None = None,
    show_status: int | None = None,
) -> list[Task]:
    return asyncio.run(
        get_tasks_async(
            cookie,
            semester=semester,
            subject=subject,
            task_type=task_type,
            show_status=show_status,
        )
    )


def get_task(cookie: str, task_id: int) -> TaskDetail:
    return asyncio.run(get_task_async(cookie, task_id))


def get_materials(
    cookie: str,
    semester: int | None = None,
    subject: int | None = None,
) -> list[Material]:
    return asyncio.run(get_materials_async(cookie, semester=semester, subject=subject))


def get_profile(cookie: str) -> Profile:
    return asyncio.run(get_profile_async(cookie))


def get_teacher_profile(cookie: str, teacher_id: int) -> TeacherProfile:
    return asyncio.run(get_teacher_profile_async(cookie, teacher_id))


def get_subject(cookie: str, subject_id: int) -> SubjectDetail:
    return asyncio.run(get_subject_async(cookie, subject_id))


def get_group_order(cookie: str) -> dict:
    return asyncio.run(get_group_order_async(cookie))


def get_semesters(cookie: str) -> list[Semester]:
    return asyncio.run(get_semesters_async(cookie))


def get_subjects(
    cookie: str,
    semester: int | None = None,
    control_type: int | None = None,
) -> list[SubjectItem]:
    return asyncio.run(get_subjects_async(cookie, semester=semester, control_type=control_type))


def get_schedule(cookie: str, target_date: str | None = None, mode: str = "day") -> list[DaySchedule]:
    return asyncio.run(get_schedule_async(cookie, target_date=target_date, mode=mode))


def get_session_schedule(cookie: str) -> list[SessionExam]:
    return asyncio.run(get_session_schedule_async(cookie))


def get_notices(
    cookie: str,
    subject: int | None = None,
    notice_type: str | None = None,
    unread_only: bool = False,
) -> list[Notice]:
    return asyncio.run(
        get_notices_async(cookie, subject=subject, notice_type=notice_type, unread_only=unread_only)
    )


def get_marks(cookie: str, semester: int | None = None) -> list[MarkRecord]:
    return asyncio.run(get_marks_async(cookie, semester=semester))


def get_journal(cookie: str, semester: int | None = None) -> list[JournalRecord]:
    return asyncio.run(get_journal_async(cookie, semester=semester))


def get_reports(
    cookie: str,
    semester: int | None = None,
    subject: int | None = None,
    status: int | None = None,
) -> list[ReportItem]:
    return asyncio.run(get_reports_async(cookie, semester=semester, subject=subject, status=status))


def submit_report(cookie: str, task_id: int, file_path: str, comment: str = "") -> dict:
    return asyncio.run(submit_report_async(cookie, task_id, file_path, comment))


def download_material(cookie: str, url: str, save_dir: str | None = None) -> dict:
    return asyncio.run(download_material_async(cookie, url, save_dir))
