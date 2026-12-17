"""Tests for Stage 3: document reader (PDF/DOCX/PPTX/HTML/TXT) and unified study dashboard."""

from datetime import UTC, date, datetime

import pytest
from docx import Document
from pptx import Presentation
from pypdf import PdfWriter

from mcp_guap import dashboard, reader
from mcp_guap import guap_client as gc
from mcp_guap import lms_client as lms


def test_extract_text_docx_pptx_txt_html_and_truncation(tmp_path):
    # 1. DOCX with paragraph + table
    docx_path = tmp_path / "sample.docx"
    doc = Document()
    doc.add_paragraph("Методические указания к ЛР1")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Вариант"
    tbl.cell(0, 1).text = "Задание"
    tbl.cell(1, 0).text = "3"
    tbl.cell(1, 1).text = "Решить интеграл"
    doc.save(str(docx_path))

    res_docx = reader.extract_text_from_file(docx_path)
    assert res_docx["format"] == "docx"
    assert "Методические указания к ЛР1" in res_docx["text"]
    assert "3 | Решить интеграл" in res_docx["text"]
    assert res_docx["truncated"] is False

    # 2. PPTX with slide text + notes
    pptx_path = tmp_path / "slides.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "Защита проекта"
    slide.placeholders[1].text = "Актуальность и цель"
    slide.notes_slide.notes_text_frame.text = "Выступление 5 минут"
    prs.save(str(pptx_path))

    res_pptx = reader.extract_text_from_file(pptx_path)
    assert res_pptx["format"] == "pptx"
    assert res_pptx["metadata"]["slides"] == 1
    assert "Защита проекта" in res_pptx["text"]
    assert "Актуальность и цель" in res_pptx["text"]
    assert "[Notes] Выступление 5 минут" in res_pptx["text"]

    # 3. PDF (valid blank page structure)
    pdf_path = tmp_path / "empty.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with open(pdf_path, "wb") as f:
        writer.write(f)
    res_pdf = reader.extract_text_from_file(pdf_path)
    assert res_pdf["format"] == "pdf"
    assert res_pdf["metadata"]["pages"] == 1

    # 4. HTML strips scripts
    html_path = tmp_path / "page.html"
    html_path.write_text(
        "<html><script>bad()</script><body><p>Привет ГУАП</p></body></html>",
        encoding="utf-8",
    )
    res_html = reader.extract_text_from_file(html_path)
    assert res_html["text"] == "Привет ГУАП"

    # 5. TXT with truncation
    txt_path = tmp_path / "notes.txt"
    txt_path.write_text("A" * 500, encoding="utf-8")
    res_txt = reader.extract_text_from_file(txt_path, max_chars=100)
    assert res_txt["truncated"] is True
    assert res_txt["total_chars"] == 500
    assert len(res_txt["text"]) == 100

    # 6. Unsupported extension
    bin_path = tmp_path / "archive.zip"
    bin_path.write_bytes(b"PK\x03\x04")
    with pytest.raises(reader.MaterialReadError):
        reader.extract_text_from_file(bin_path)


def test_dashboard_classify_tasks():
    today = date(2026, 12, 18)
    tasks = [
        gc.Task(1, "АиГ", 1, "Долг", None, "0", "10", "КР", "10.12.2026", "", "Т1", 1),
        gc.Task(2, "ОПД", 2, "Отчет", None, "0", "0", "Пр", "20.12.2026", "", "Т2", 2),
        gc.Task(3, "Физика", 3, "Лаба", None, "0", "10", "ЛР", "28.12.2026", "", "Т3", 3),
        gc.Task(4, "Матан", 4, "Интеграл", "ожидает проверки", "0", "0", "Пр", "17.12.2026", "", "Т4", 4),
        gc.Task(5, "ОРГ", 5, "Проект", "принят", "9", "10", "ИЗ", "20.12.2026", "", "Т5", 5),
        gc.Task(6, "Инф", 6, "Лаба 2", "не принят", "0", "10", "ЛР", "19.12.2026", "", "Т6", 6),
    ]
    block = dashboard._classify_tasks(tasks, today=today, days_ahead=7)
    assert block["summary"]["total"] == 6
    assert block["summary"]["accepted"] == 1
    assert block["summary"]["waiting_review"] == 1
    assert block["summary"]["overdue"] == 1
    assert block["summary"]["due_soon"] == 2  # tasks 2 and 6
    assert block["summary"]["rejected"] == 1
    assert [t["task_id"] for t in block["overdue"]] == [1]
    assert [t["task_id"] for t in block["due_soon"]] == [6, 2]
    assert [t["task_id"] for t in block["other_pending"]] == [3]


@pytest.mark.asyncio
async def test_get_study_dashboard_partial_failure_resilience(monkeypatch):
    async def fake_tasks(cookie):
        return [gc.Task(10, "АиГ", 1, "КР 1", None, "0", "12", "КР", "19.12.2026", "", "Т", 1)]

    async def fake_schedule(cookie, target_date=None, mode="day"):
        return [gc.DaySchedule(date=target_date or "2026-12-18", lessons=[])]

    async def fake_session(cookie):
        return [gc.SessionExam("30.12.2026", "НГ", "Экзамен", "10:00", "13-10", "Преп", "1638", "Каф 2")]

    async def fake_notices(cookie, unread_only=False):
        return [gc.Notice(1, "Защита", "ОПД", 2, "Автор", 3, "11.12.2026", "Текст", "danger", True)]

    async def fake_lms_events(limit=25):
        now_ts = int(datetime.now(tz=UTC).timestamp())
        return [
            lms.LmsEvent(
                event_id=99,
                name="КР2 закрывается",
                course_id=3041,
                course_name="АиГ",
                mod_type="quiz",
                due_timestamp=now_ts + 3600,
                due_iso="2026-12-20T20:59:00Z",
                due_text="20 декабря, 23:59",
                url="https://lms.guap.ru/mod/quiz/view.php?id=1",
                action_name="Перейти",
                overdue=False,
            )
        ]

    async def broken_lms_notifs(limit=10):
        raise RuntimeError("LMS notifications temporarily unavailable")

    async def fake_lms_courses():
        return [
            lms.LmsCourse(
                3096,
                "Физика",
                "phys",
                "",
                11,
                True,
                "https://lms.guap.ru/course/view.php?id=3096",
                False,
                False,
            )
        ]

    monkeypatch.setattr(gc, "get_tasks_async", fake_tasks)
    monkeypatch.setattr(gc, "get_schedule_async", fake_schedule)
    monkeypatch.setattr(gc, "get_session_schedule_async", fake_session)
    monkeypatch.setattr(gc, "get_notices_async", fake_notices)
    monkeypatch.setattr(lms, "lms_get_events_async", fake_lms_events)
    monkeypatch.setattr(lms, "lms_get_notifications_async", broken_lms_notifs)
    monkeypatch.setattr(lms, "lms_get_courses_async", fake_lms_courses)

    res = await dashboard.get_study_dashboard_async(
        "PHPSESSID=ok",
        days_ahead=7,
        include_lms=True,
        today=date(2026, 12, 18),
    )
    assert res["pro_tasks"]["summary"]["due_soon"] == 1
    assert len(res["session_exams"]) == 1
    assert len(res["unread_notices"]) == 1
    assert len(res["lms"]["events_due_soon"]) == 1
    assert len(res["lms"]["courses"]) == 1
    assert any("LMS notifications failed" in w for w in res["warnings"])
