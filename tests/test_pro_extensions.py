"""Tests for extended pro.guap.ru parsers (semesters, schedule, notices, marks, journal, reports)."""

import httpx
import pytest

from mcp_guap import guap_client as gc

SUBJECTS_HTML = """
<html><body>
<select name="semester">
  <option value="29">2026/2027 весенний</option>
  <option value="28" selected>2026/2027 осенний</option>
</select>
<div class="card card-filter"><div class="card-body">Filters</div></div>
<div class="card shadow-sm mb-2">
  <div class="card-body clearfix">
    <div class="float-end">
      <small>Зачет</small>
      <div><span>2026/2027 осенний</span></div>
    </div>
    <h5><a href="/inside/students/subjects/3444133">Иностранный язык</a></h5>
    <p>Преподаватели:
      <a href="/inside/profile/60873">Шудегова Дарья Владимировна</a>
      <a href="/inside/profile/14811">Новицкая Екатерина Владимировна</a>
    </p>
  </div>
</div>
</body></html>
"""

MULTI_TEACHER_SUBJECT_HTML = """
<html><body>
<h3 class="page__title">Иностранный язык</h3>
<h5>Кафедра: <span class="fw-light">Кафедра 63</span></h5>
<div class="card">
  <div class="card-header">Преподаватель</div>
  <div class="card-body">
    <a href="/inside/profile/60873"><h5>Шудегова Дарья Владимировна</h5></a>
    <div>преподаватель</div>
    <div>Типы занятий:</div><div>Пр</div>
    <div>Группы:</div><div>1638</div>
    <a href="/inside/profile/14811"><h5>Новицкая Екатерина Владимировна</h5></a>
    <div>старший преподаватель</div>
    <div>Типы занятий:</div><div>З</div>
    <div>Группы:</div><div>1638</div>
  </div>
</div>
</body></html>
"""

SCHEDULE_DAY_HTML = """
<html><body>
<table>
  <thead><tr><th>Пара</th><th>Время</th><th>Дисциплина</th></tr></thead>
  <tbody>
    <tr>
      <td>1</td>
      <td>09:30 - 11:00</td>
      <td>
        <div class="pb-2"><span class="badge bg-info" title="Практическая работа">Пр</span></div>
        <span class="fw-bolder">Математика. Математический анализ</span><br/>
        <div class="short-teacher-86636">Марченко А.С. <span>(ассистент)</span></div>
        <p><span class="badge bg-dark">1638</span></p>
        <i class="bi bi-geo-alt"></i> Гастелло 15 лит А, 24-06
      </td>
    </tr>
    <tr><td>2</td><td>11:10 - 12:40</td><td></td></tr>
  </tbody>
</table>
</body></html>
"""

SCHEDULE_WEEK_HTML = """
<html><body>
<table>
  <thead>
    <tr><th>Пара</th><th>Время</th><th>Пн - 14.12</th><th>Вт - 15.12</th></tr>
  </thead>
  <tbody>
    <tr>
      <td>1</td>
      <td>09:30 - 11:00</td>
      <td>
        <div class="pb-2"><span class="badge bg-info" title="Лекция">Л</span></div>
        <span class="fw-bolder">Физика</span>
      </td>
      <td></td>
    </tr>
  </tbody>
</table>
</body></html>
"""

SESSION_HTML = """
<html><body>
<div class="card shadow border">
  <div class="card-header"><span class="fw-bold">среда, 30 декабря 2026 г.</span></div>
  <div class="card-body">
    <div class="card shadow-sm border">
      <div class="card-header">
        <h4><span class="badge">Начертательная геометрия</span></h4>
        <h5><span class="badge">Экзамен</span></h5>
        <div class="text-sm-end fw-semibold fs-6">10:00 (1 смена)</div>
      </div>
      <div class="card-body">
        <a href="/inside/session/schedule?room=209&teacher=0&chair=0&group=0">13-10 (Гастелло 15)</a>
        <a href="/inside/session/schedule?room=0&teacher=669&chair=0&group=0">Федоренко А.Г. (доцент)</a>
        <a href="/inside/session/schedule?room=0&teacher=0&chair=0&group=1076">1638</a>
        <a href="/inside/session/schedule?room=0&teacher=0&group=0&chair=27">Кафедра 2</a>
      </div>
    </div>
  </div>
</div>
</body></html>
"""

NOTICES_HTML = """
<html><body>
<div class="card shadow-sm">
  <div class="card-header bg-danger bg-opacity-25">
    <input name="checks[]" value="52156" />
    <small>Опубликовал: <a class="fw-semibold" href="/inside/profile/26535">Лезова И.Е.</a></small>
    <small class="text-muted">Дата публикации: <span class="fw-semibold">14:19 11.12.2026</span></small>
    <span id="noticeNewTitle52156" style="font-size: .75rem;">Новое</span>
  </div>
  <div class="card-body">
    <h4>Защиты проектов</h4>
    <h5><a href="/inside/students/subjects/3444126">ОПД</a></h5>
    <div class="extersNews">Защита 18.12 на БМ.<br/>До 13:00!</div>
  </div>
</div>
<div class="card shadow-sm">
  <div class="card-header bg-info bg-opacity-25">
    <input name="checks[]" value="52100" />
    <small>Опубликовал: <a class="fw-semibold" href="/inside/profile/100">Деканат</a></small>
    <small class="text-muted">Дата публикации: <span class="fw-semibold">10:00 01.12.2026</span></small>
    <span id="noticeNewTitle52100" style="display: none;">Новое</span>
  </div>
  <div class="card-body">
    <h4>Старое объявление</h4>
    <div class="extersNews">Уже прочитано.</div>
  </div>
</div>
</body></html>
"""

MARKS_HTML = """
<html><body>
<div class="card card-filter"><div>Filters</div></div>
<div class="card shadow-sm mb-2">
  <div class="card-body">
    <div class="row">
      <div class="col-12 col-md-3">
        <h5><a href="/inside/students/subjects/3444133">Иностранный язык</a></h5>
        <p>Преподаватель:
          <a href="/inside/profile/14811">Новицкая Е. В - не имеет</a>,
          <a href="/inside/profile/60873">Шудегова Д. В - не имеет</a>
        </p>
      </div>
      <div class="col-12 col-md-1"><div>1 семестр</div></div>
      <div class="col-12 col-md-2"><label>Тип контроля:</label><span>Зачет</span></div>
      <div class="col-12 col-md-1"><label>Оценка:</label><span>Зачтено</span></div>
    </div>
  </div>
</div>
</body></html>
"""

JOURNAL_HTML = """
<html><body>
<table class="outer">
  <tr><td>
    <table>
      <thead>
        <tr>
          <th>Предмет</th><th>01.09.2026 (Пр)</th><th>15.09.2026 (Пр)</th>
          <th>Ср. балл</th><th>% посещ.</th>
        </tr>
      </thead>
      <tbody><tr><td>ОПД</td><td></td><td>Нб</td><td>0</td><td>75%</td></tr></tbody>
    </table>
  </td></tr>
  <tr><td>
    <table>
      <thead><tr><th>Предмет</th><th>Статус</th><th>Ср. балл</th><th>% посещ.</th></tr></thead>
      <tbody><tr><td>Информатика</td><td>Журнал еще не заполнен</td><td>—</td><td>—</td></tr></tbody>
    </table>
  </td></tr>
</table>
</body></html>
"""

REPORTS_HTML = """
<html><body>
<table>
  <thead>
    <tr>
      <th>Действия</th><th>№</th><th>Задание</th><th>Преподаватель</th>
      <th>Статус</th><th>Баллы</th><th>Дата загрузки</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <td>
        <a href="/inside/student/reports/5956191/download">dl</a>
        <a href="/inside/student/reports/5956191/remove">rm</a>
      </td>
      <td>1</td>
      <td><a href="/inside/student/tasks/196514">Интеграл</a></td>
      <td><a href="/inside/profile/52497">Марченко А.С.</a></td>
      <td>ожидает проверки</td>
      <td>―</td>
      <td>17.12.2026 18:11:05</td>
    </tr>
    <tr>
      <td><a href="/inside/student/reports/5938988/download">dl</a></td>
      <td>2</td>
      <td><a href="/inside/student/tasks/188560">Проект 2</a></td>
      <td><a href="/inside/profile/609">Выжлецова Н.В.</a></td>
      <td>принят</td>
      <td>9/10</td>
      <td>15.12.2026 19:41:07</td>
    </tr>
  </tbody>
</table>
</body></html>
"""


def test_parse_semesters_subjects_and_multi_teacher():
    sems = gc.parse_semesters_html(SUBJECTS_HTML)
    assert len(sems) == 2
    assert sems[1].semester_id == 28
    assert sems[1].is_current is True

    subjs = gc.parse_subjects_list_html(SUBJECTS_HTML)
    assert len(subjs) == 1
    assert subjs[0].subject_id == 3444133
    assert subjs[0].control_type == "Зачет"
    assert len(subjs[0].teachers) == 2

    detail = gc.parse_subject_html(MULTI_TEACHER_SUBJECT_HTML, 3444133)
    assert len(detail.teachers) == 2
    assert detail.teacher == "Шудегова Дарья Владимировна"
    assert detail.teachers[1]["name"] == "Новицкая Екатерина Владимировна"
    assert detail.teachers[1]["lesson_types"] == "З"


def test_parse_schedule_and_session():
    day = gc.parse_schedule_day_html(SCHEDULE_DAY_HTML, "2026-12-14")
    assert day.date == "2026-12-14"
    assert len(day.lessons) == 1
    les = day.lessons[0]
    assert les.pair_num == "1"
    assert les.lesson_type == "Пр (Практическая работа)"
    assert les.discipline == "Математика. Математический анализ"
    assert les.groups == ["1638"]
    assert les.room == "Гастелло 15 лит А, 24-06"

    week = gc.parse_schedule_week_html(SCHEDULE_WEEK_HTML)
    assert len(week) == 2
    assert week[0].date == "Пн - 14.12"
    assert len(week[0].lessons) == 1
    assert week[1].lessons == []

    exams = gc.parse_session_schedule_html(SESSION_HTML)
    assert len(exams) == 1
    assert exams[0].date == "среда, 30 декабря 2026 г."
    assert exams[0].discipline == "Начертательная геометрия"
    assert exams[0].room == "13-10 (Гастелло 15)"
    assert exams[0].department == "Кафедра 2"


def test_parse_notices_marks_journal_and_reports():
    notices, _ = gc.parse_notices_html(NOTICES_HTML)
    assert len(notices) == 2
    assert notices[0].notice_id == 52156
    assert notices[0].unread is True
    assert notices[0].level == "danger"
    assert notices[0].subject_id == 3444126
    assert "До 13:00!" in notices[0].body
    assert notices[1].unread is False

    marks = gc.parse_marks_html(MARKS_HTML)
    assert len(marks) == 1
    assert marks[0].grade == "Зачтено"
    assert marks[0].teachers[0]["name"] == "Новицкая Е. В"

    journal = gc.parse_journal_html(JOURNAL_HTML)
    assert len(journal) == 2
    assert journal[0].attendance_pct == "75%"
    assert journal[0].entries == [{"date": "15.09.2026 (Пр)", "value": "Нб"}]
    assert journal[1].status == "Журнал еще не заполнен"

    reports, _ = gc.parse_reports_html(REPORTS_HTML)
    assert len(reports) == 2
    assert reports[0].report_id == 5956191
    assert reports[0].can_remove is True
    assert reports[0].points is None
    assert reports[1].points == "9/10"
    assert reports[1].can_remove is False


@pytest.mark.asyncio
async def test_get_tasks_paginates_all_pages():
    page1 = """
    <html><body>
    <table><tr>
      <td><a href="/inside/student/tasks/101">o</a></td>
      <td><a href="/inside/students/subjects/1">Math</a></td>
      <td>1</td><td>Task 1</td><td>—</td><td>0 / 5</td><td>Пр</td>
      <td>—</td><td>today</td><td><a href="/inside/profile/1">T</a></td>
    </tr></table>
    <nav><a href="/inside/student/tasks/?page=2">2</a></nav>
    </body></html>
    """
    page2 = """
    <html><body>
    <table><tr>
      <td><a href="/inside/student/tasks/102">o</a></td>
      <td><a href="/inside/students/subjects/1">Math</a></td>
      <td>2</td><td>Task 2</td><td>принят</td><td>5 / 5</td><td>Пр</td>
      <td>—</td><td>today</td><td><a href="/inside/profile/1">T</a></td>
    </tr></table>
    <nav><a href="/inside/student/tasks/?page=1">1</a></nav>
    </body></html>
    """

    def handler(request: httpx.Request) -> httpx.Response:
        p = request.url.params.get("page", "1")
        return httpx.Response(200, text=page1 if p == "1" else page2, headers={"content-type": "text/html"})

    tasks = await gc.get_tasks_async("PHPSESSID=ok", transport=httpx.MockTransport(handler))
    assert [t.task_id for t in tasks] == [101, 102]
