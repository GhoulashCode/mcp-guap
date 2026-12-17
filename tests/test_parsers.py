"""Tests for pro.guap.ru HTML parsers and pagination."""

import httpx
import pytest

from mcp_guap import guap_client as gc

TASKS_HTML = """
<html><body>
<select name="semester"><option value="27" selected>2025/2026 весенний</option></select>
<table>
  <tr><th>#</th><th>Дисциплина</th><th>№</th><th>Название</th><th>Статус</th><th>Баллы</th><th>Тип</th><th>Дедлайн</th><th>Изм.</th><th>Преподаватель</th></tr>
  <tr>
    <td><a href="/inside/student/tasks/181395">open</a></td>
    <td><a href="/inside/students/subjects/4201">Вычислительная математика</a></td>
    <td>1</td>
    <td><a href="/inside/student/tasks/181395">Лабораторная работа 1</a></td>
    <td>Принят</td>
    <td>18 / 20</td>
    <td>Лабораторная работа</td>
    <td>25.03.2026</td>
    <td>20.03.2026</td>
    <td><a href="/inside/profile/9001">Иванов И.И.</a></td>
  </tr>
  <tr>
    <td><a href="/inside/student/tasks/181396">open</a></td>
    <td><a href="/inside/students/subjects/4202">Операционные системы</a></td>
    <td>2</td>
    <td><a href="/inside/student/tasks/181396">Практика 2</a></td>
    <td></td>
    <td>0 / 15</td>
    <td>Практические задания</td>
    <td>Не указана</td>
    <td>21.03.2026</td>
    <td><a href="/inside/profile/9002">Петров П.П.</a></td>
  </tr>
</table>
</body></html>
"""

TASK_DETAIL_HTML = """
<html><body>
<h3 class="page__title">Лабораторная работа 1</h3>
<h5>Дисциплина: <a href="/inside/students/subjects/4201">Вычислительная математика</a></h5>
<h5>Преподаватель: <a href="/inside/profile/9001">Иванов И.И.</a></h5>
<h5>Тип: <span>Лабораторная работа</span></h5>
<h5>Семестр: <span>2025/2026 весенний</span></h5>
<h5>Баллы: <span>20</span></h5>
<h5>№ задания: <span>1</span></h5>
<h5>Дата добавления: <span>01.03.2026</span></h5>
<h5>Доступные расширения файлов отчета: <span>pdf, docx</span></h5>
<h5>Предельная дата выполнения: <span>25.03.2026</span></h5>
<h5>Описание задания</h5>
<p>Первый абзац условия задания.</p>
<p>Второй абзац с важными требованиями.</p>
<ul><li>Пункт А</li><li>Пункт Б</li></ul>
<h5>Доп. материалы <a href="/inside/student/materials/55/download">Методичка.pdf</a></h5>
<div><a href="https://drive.google.com/file/d/abc123/view">Доп. архив</a></div>
<h4>Мои отчеты</h4>
<table>
  <tr>
    <td>Не принят</td>
    <td><a href="/inside/student/reports/777/download">report.pdf</a></td>
    <td>19.03.2026</td>
    <td>20.03.2026</td>
    <td>Первая попытка</td>
    <td>Исправьте график на стр. 3</td>
  </tr>
</table>
<form id="add-report-form" action="/inside/student/reports/181395/store" method="post">
  <input type="hidden" name="token" value="csrf-secret-123" />
</form>
</body></html>
"""

PROFILE_HTML = """
<html><body>
<h3 class="text-center">Смирнов Алексей Сергеевич</h3>
<h5>Группа: <span>4231</span></h5>
<h5>Номер студенческого билета/ зачетной книжки: <span>2201234</span></h5>
<h5>Институт/факультет: <span>Институт информационных технологий</span></h5>
<h5>Специальность: <span>09.03.01 Информатика и ВТ</span></h5>
<h5>Направленность: <span>Программное обеспечение</span></h5>
<h5>Форма обучения: <span>Очная</span></h5>
<h5>Уровень профессионального образования: <span>Бакалавриат</span></h5>
<h5>Статус: <span>Обучается</span></h5>
</body></html>
"""

TEACHER_HTML = """
<html><body>
<h3 class="text-center">Иванов Иван Иванович</h3>
<h4 class="text-center">к.т.н. , доцент</h4>
<ul class="list-group">
  <li class="list-group-item fw-semibold">Позиции</li>
  <li class="list-group-item">
    <h5>Доцент</h5>
    <div>Кафедра 43</div>
    <div>ГУАП</div>
  </li>
  <li class="list-group-item fw-semibold">Контакты</li>
</ul>
</body></html>
"""

SUBJECT_HTML = """
<html><body>
<h3 class="page__title">Вычислительная математика</h3>
<h5>Кафедра: <span class="fw-light">Кафедра 43</span></h5>
<h5>Год / семестр: <span class="fw-light">2025/2026 весенний</span></h5>
<h5>Тип контроля: <span class="fw-light">Экзамен</span></h5>
<h5>Оценка за аттестацию: <span class="fw-light">5</span></h5>
<h5>Количество часов: <span class="fw-light">144</span></h5>
<div class="card">
  <div class="card-header">Преподаватель</div>
  <div class="card-body">
    <a href="/inside/profile/9001"><h5>Иванов Иван Иванович</h5></a>
    <div>Доцент</div>
    <div>Типы занятий:</div>
    <div>Лекции, Лабораторные</div>
    <div>Группы:</div>
    <div>4231, 4232</div>
  </div>
</div>
</body></html>
"""

GROUPS_HTML = """
<html><body>
<table>
  <tr><td>1</td><td>Абрамов А.А.</td><td>4231</td><td>2201001</td></tr>
  <tr><td>2</td><td>Смирнов Алексей Сергеевич</td><td>4231</td><td>2201234</td></tr>
  <tr><td>3</td><td>Яковлев Я.Я.</td><td>4231</td><td>2201999</td></tr>
</table>
</body></html>
"""


def test_parse_tasks_html():
    tasks = gc.parse_tasks_html(TASKS_HTML)
    assert len(tasks) == 2

    t0 = tasks[0]
    assert t0.task_id == 181395
    assert t0.discipline == "Вычислительная математика"
    assert t0.discipline_id == 4201
    assert t0.name == "Лабораторная работа 1"
    assert t0.status == "Принят"
    assert t0.points_earned == "18"
    assert t0.points_max == "20"
    assert t0.deadline == "25.03.2026"
    assert t0.teacher == "Иванов И.И."
    assert t0.teacher_id == 9001

    t1 = tasks[1]
    assert t1.status is None
    assert t1.deadline is None


def test_parse_task_detail_multi_paragraph_and_materials():
    detail = gc.parse_task_detail_html(TASK_DETAIL_HTML, 181395)
    assert detail.name == "Лабораторная работа 1"
    assert detail.discipline_id == 4201
    assert detail.teacher_id == 9001
    assert detail.csrf_token == "csrf-secret-123"

    # Regression: all description paragraphs and list items must be preserved
    assert "Первый абзац условия задания." in detail.description
    assert "Второй абзац с важными требованиями." in detail.description
    assert "Пункт А" in detail.description
    assert "Пункт Б" in detail.description

    # Extra materials both inside h5 and in following sibling div
    assert len(detail.extra_materials) == 2
    assert detail.extra_materials[0]["url"] == "https://pro.guap.ru/inside/student/materials/55/download"
    assert detail.extra_materials[1]["url"] == "https://drive.google.com/file/d/abc123/view"

    assert len(detail.reports) == 1
    assert detail.reports[0]["teacher_comment"] == "Исправьте график на стр. 3"
    assert detail.reports[0]["file_url"] == "https://pro.guap.ru/inside/student/reports/777/download"


def test_parse_profile_teacher_subject_group():
    profile = gc.parse_profile_html(PROFILE_HTML)
    assert profile.full_name == "Смирнов Алексей Сергеевич"
    assert profile.group == "4231"
    assert profile.student_id == "2201234"

    teacher = gc.parse_teacher_profile_html(TEACHER_HTML, 9001)
    assert teacher.full_name == "Иванов Иван Иванович"
    assert teacher.degree == "к.т.н., доцент"
    assert teacher.positions == [{"position": "Доцент", "department": "Кафедра 43", "organization": "ГУАП"}]

    subj = gc.parse_subject_html(SUBJECT_HTML, 4201)
    assert subj.name == "Вычислительная математика"
    assert subj.teacher_id == 9001
    assert subj.teacher_position == "Доцент"
    assert subj.lesson_types == "Лекции, Лабораторные"
    assert subj.groups == "4231, 4232"
    assert subj.hours == "144"

    order = gc.parse_group_order_html(GROUPS_HTML, profile)
    assert order == {
        "order_num": 2,
        "total": 3,
        "full_name": "Смирнов Алексей Сергеевич",
        "group": "4231",
    }


@pytest.mark.asyncio
async def test_materials_pagination_terminates_on_last_page():
    """Regression test: pagination must stop on page 2 even though page 2 has a link to page=1."""
    page1_html = """
    <html><body>
    <table>
      <tr>
        <td><a href="/inside/student/materials/10/download">dl</a></td>
        <td><a href="/inside/students/subjects/4201">Математика</a></td>
        <td>Лекция 1</td>
        <td>01.03.2026</td>
        <td><a href="/inside/profile/9001">Иванов И.И.</a></td>
      </tr>
    </table>
    <nav><a href="/inside/student/materials?page=2">2</a></nav>
    </body></html>
    """
    page2_html = """
    <html><body>
    <table>
      <tr>
        <td><a href="https://drive.google.com/file/d/xyz/view">ext</a></td>
        <td><a href="/inside/students/subjects/4202">ОС</a></td>
        <td>Лекция 2</td>
        <td>02.03.2026</td>
        <td><a href="/inside/profile/9002">Петров П.П.</a></td>
      </tr>
    </table>
    <nav><a href="/inside/student/materials?page=1">1</a></nav>
    </body></html>
    """

    requested_pages: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page", "1")
        requested_pages.append(page)
        if page == "1":
            return httpx.Response(200, text=page1_html, headers={"content-type": "text/html"})
        if page == "2":
            return httpx.Response(200, text=page2_html, headers={"content-type": "text/html"})
        raise AssertionError(f"Unexpected request for page {page} — infinite loop!")

    transport = httpx.MockTransport(handler)
    materials = await gc.get_materials_async("PHPSESSID=ok", transport=transport)

    assert requested_pages == ["1", "2"]
    assert len(materials) == 2
    assert materials[0].discipline_id == 4201
    assert materials[0].teacher_id == 9001
    assert materials[0].download_url == "https://pro.guap.ru/inside/student/materials/10/download"
    assert materials[1].external_url == "https://drive.google.com/file/d/xyz/view"
