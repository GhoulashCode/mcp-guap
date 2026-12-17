"""Tests for lms.guap.ru parsers, Moodle AJAX API, downloads, and headless SSO login."""

import json

import httpx
import pytest

from mcp_guap import auth, server
from mcp_guap import guap_client as gc
from mcp_guap import lms_client as lms

LMS_COURSE_HTML = """
<html><body>
<div class="page-header-headings"><h1>Физика 1 трехсеместровый курс</h1></div>
<ul class="topics">
  <li class="section course-section" id="section-0" data-sectionid="0">
    <h3 class="sectionname">Тренировочные тесты</h3>
    <ul class="section">
      <li class="activity modtype_forum">
        <div class="activity-item">
          <a class="aalink" href="https://lms.guap.ru/mod/forum/view.php?id=62993">
            Объявления <span class="accesshide">Форум</span>
          </a>
        </div>
      </li>
      <li class="activity modtype_quiz">
        <div class="activity-item">
          <a class="aalink" href="https://lms.guap.ru/mod/quiz/view.php?id=63137">
            Тренировочный ТЕСТ <span class="accesshide">Тест</span>
          </a>
          <div class="automatic-completion-conditions">Надо сделать: Сделать попытки: 4</div>
        </div>
      </li>
      <li class="activity modtype_resource">
        <div class="activity-item">
          <a class="aalink" href="https://lms.guap.ru/mod/resource/view.php?id=63888">
            Расписание Тестов <span class="accesshide">Файл</span>
          </a>
          <button data-action="toggle-manual-completion">Выполнено</button>
        </div>
      </li>
    </ul>
  </li>
</ul>
</body></html>
"""

LMS_GRADES_OVERVIEW_HTML = """
<html><body>
<table id="overview-grade">
  <tbody>
    <tr>
      <td><a href="https://lms.guap.ru/grade/report/user/index.php?id=1996">Начертательная геометрия</a></td>
      <td>100,00</td>
    </tr>
    <tr>
      <td><a href="https://lms.guap.ru/grade/report/user/index.php?id=3096">Физика 1</a></td>
      <td>-</td>
    </tr>
  </tbody>
</table>
</body></html>
"""

LMS_COURSE_GRADES_HTML = """
<html><body>
<h1>Начертательная геометрия</h1>
<table class="user-grade">
  <thead>
    <tr>
      <th>Элемент оценивания</th>
      <th>Рассчитанный вес</th>
      <th>Оценка</th>
      <th>Диапазон</th>
      <th>Проценты</th>
      <th>Отзыв</th>
      <th>Вклад в итог курса</th>
    </tr>
  </thead>
  <tbody>
    <tr>
      <th><span class="accesshide">Тест</span> Тест Часть 1</th>
      <td>50,00 %</td>
      <td>10,00</td>
      <td>0–10</td>
      <td>100,00 %</td>
      <td>Отлично</td>
      <td>50,00 %</td>
    </tr>
    <tr class="baggt">
      <th>Итоговая оценка за курс</th>
      <td>-</td>
      <td>100,00</td>
      <td>0–100</td>
      <td>100,00 %</td>
      <td></td>
      <td>-</td>
    </tr>
  </tbody>
</table>
</body></html>
"""

LMS_QUIZ_HTML = """
<html><body>
<h1>ТЕСТ по ФИЗИКЕ</h1>
<div class="activity-dates">
  <div>Открывается: понедельник, 1 декабря 2026, 00:00</div>
  <div>Закрывается: суббота, 19 декабря 2026, 23:59</div>
</div>
<div class="quizinfo">
  <p>Разрешено попыток: 1</p>
  <p>Ограничение по времени: 40 мин.</p>
</div>
<table class="quizattemptsummary">
  <thead><tr><th>Состояние</th><th>Баллы / 20,0</th><th>Оценка / 10,0</th></tr></thead>
  <tbody><tr><td>Завершены</td><td>11,0</td><td>5,5</td></tr></tbody>
</table>
<div id="feedback">Ваша итоговая оценка за этот тест: 5,5/10,0</div>
</body></html>
"""

LMS_ASSIGN_HTML = """
<html><body>
<h1>Лабораторная работа 1</h1>
<div class="activity-description">
  <p>Написать деловое письмо.</p>
  <a href="https://lms.guap.ru/pluginfile.php/123/mod_assign/intro/task.pdf">task.pdf</a>
</div>
<table class="generaltable">
  <tr><th>Состояние ответа на задание</th><td>Отправлено для оценивания</td></tr>
  <tr><th>Состояние оценивания</th><td>Оценено</td></tr>
  <tr><th>Ответ в виде файла</th><td><a href="https://lms.guap.ru/pluginfile.php/456/assign/sub.pdf">sub.pdf</a></td></tr>
  <tr><th>Комментарии к ответу</th><td>___picture___ ___name___</td></tr>
  <tr><th>Оценка</th><td>Зачтено</td></tr>
  <tr><th>Отзыв в виде комментария</th><td>Хорошая работа</td></tr>
</table>
</body></html>
"""


def test_parse_lms_course_deduplicates_and_strips_accesshide():
    detail = lms.parse_lms_course_html(LMS_COURSE_HTML, 3096)
    assert detail.title == "Физика 1 трехсеместровый курс"
    assert len(detail.sections) == 1
    acts = detail.sections[0].activities
    assert len(acts) == 3

    assert acts[0].name == "Объявления"
    assert acts[0].mod_type == "forum"
    assert acts[0].cmid == 62993
    assert acts[0].completed is None

    assert acts[1].name == "Тренировочный ТЕСТ"
    assert acts[1].mod_type == "quiz"
    assert acts[1].completed is False

    assert acts[2].name == "Расписание Тестов"
    assert acts[2].mod_type == "resource"
    assert acts[2].completed is True


def test_parse_lms_grades_quiz_and_assignment():
    overview = lms.parse_lms_grades_overview_html(LMS_GRADES_OVERVIEW_HTML)
    assert len(overview) == 2
    assert overview[0].course_id == 1996
    assert overview[0].grade == "100,00"

    course_grades = lms.parse_lms_course_grades_html(LMS_COURSE_GRADES_HTML, 1996)
    assert len(course_grades.items) == 2
    assert course_grades.items[0].name == "Тест Часть 1"
    assert course_grades.items[0].feedback == "Отлично"
    assert course_grades.items[1].is_total is True
    assert course_grades.items[1].grade == "100,00"

    quiz = lms.parse_lms_quiz_html(LMS_QUIZ_HTML, 62996, "https://lms.guap.ru/mod/quiz/view.php?id=62996")
    assert quiz.title == "ТЕСТ по ФИЗИКЕ"
    assert len(quiz.dates) == 2
    assert len(quiz.attempts) == 1
    assert quiz.attempts[0]["Оценка / 10,0"] == "5,5"
    assert "5,5/10,0" in (quiz.final_grade or "")

    assign = lms.parse_lms_assignment_html(
        LMS_ASSIGN_HTML, 54314, "https://lms.guap.ru/mod/assign/view.php?id=54314"
    )
    assert assign.grade == "Зачтено"
    assert assign.feedback == "Хорошая работа"
    assert "Комментарии к ответу" not in assign.status_fields
    assert len(assign.attachments) == 1
    assert len(assign.submission_files) == 1


def test_parse_lms_events_and_notifications():
    events = lms.parse_lms_events_payload(
        {
            "events": [
                {
                    "id": 42,
                    "name": "Контрольная работа №2 закрывается",
                    "modulename": "quiz",
                    "timesort": 1797800340,
                    "formattedtime": '<a href="https://lms.guap.ru/cal">воскресенье 20 декабря</a>, 23:59',
                    "course": {"id": 3041, "fullname": "АиГ"},
                    "action": {"name": "Перейти к элементу", "url": "https://lms.guap.ru/mod/quiz/view.php?id=1"},
                    "overdue": False,
                }
            ]
        }
    )
    assert len(events) == 1
    assert events[0].course_id == 3041
    assert events[0].due_text == "воскресенье 20 декабря, 23:59"
    assert events[0].due_iso is not None and events[0].due_iso.endswith("Z")

    notifs = lms.parse_lms_notifications_payload(
        {
            "unreadcount": 1,
            "notifications": [
                {"id": 1, "subject": "Тест", "smallmessage": "<p>Привет</p>", "read": False}
            ],
        },
        {
            "conversations": [
                {
                    "id": 9,
                    "unreadcount": 2,
                    "members": [{"fullname": "Преподаватель"}],
                    "messages": [{"text": "<p>Тестирование до 19.12</p>", "timecreated": 1797000000}],
                }
            ]
        },
    )
    assert notifs["unread_notifications"] == 1
    assert notifs["unread_conversations"] == 1
    assert notifs["conversations"][0]["last_message"] == "Тестирование до 19.12"


@pytest.mark.asyncio
async def test_lms_ajax_courses_and_sso_bootstrap():
    """Verify automatic OAuth2 login redirect from /login/index.php and Moodle AJAX call."""
    logged_in = False

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal logged_in
        url = str(request.url)
        if request.url.path == "/my/courses.php":
            if not logged_in:
                return httpx.Response(302, headers={"location": "https://lms.guap.ru/login/index.php"})
            return httpx.Response(
                200,
                text='<html><script>M.cfg={"sesskey":"abc123","userId":25053};</script></html>',
                headers={"content-type": "text/html"},
            )
        if request.url.path == "/login/index.php":
            return httpx.Response(
                200,
                text='<a href="https://lms.guap.ru/auth/oauth2/login.php?id=1">SSO</a>',
                headers={"content-type": "text/html"},
            )
        if request.url.path == "/auth/oauth2/login.php":
            logged_in = True
            return httpx.Response(
                302,
                headers={
                    "location": "https://lms.guap.ru/my/courses.php",
                    "set-cookie": "MoodleSessionLMS4=fresh; Domain=.guap.ru; Path=/",
                },
            )
        if request.url.path == "/lib/ajax/service.php":
            assert request.url.params.get("sesskey") == "abc123"
            body = json.loads(request.content.decode("utf-8"))
            assert body[0]["methodname"] == "core_course_get_enrolled_courses_by_timeline_classification"
            return httpx.Response(
                200,
                json=[
                    {
                        "error": False,
                        "data": {
                            "courses": [
                                {"id": 3096, "fullname": "Физика", "shortname": "phys", "progress": 11}
                            ]
                        },
                    }
                ],
            )
        raise AssertionError(f"Unexpected LMS request: {url}")

    courses = await lms.lms_get_courses_async(
        "KEYCLOAK_IDENTITY=sso_ok",
        transport=httpx.MockTransport(handler),
    )
    assert len(courses) == 1
    assert courses[0].course_id == 3096
    assert courses[0].progress == 11


@pytest.mark.asyncio
async def test_lms_download_rejects_foreign_host_and_follows_html_wrapper(tmp_path):
    with pytest.raises(ValueError):
        await lms.lms_download_file_async("https://evil.example/pluginfile.php/1", save_dir=str(tmp_path))

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/my/courses.php":
            return httpx.Response(
                200,
                text='<script>{"sesskey":"sk","userId":1}</script>',
                headers={"content-type": "text/html"},
            )
        if request.url.path == "/mod/resource/view.php":
            return httpx.Response(
                200,
                text='<div class="resourceworkaround"><a href="https://lms.guap.ru/pluginfile.php/10/file.pdf">dl</a></div>',
                headers={"content-type": "text/html"},
            )
        if request.url.path == "/pluginfile.php/10/file.pdf":
            return httpx.Response(
                200,
                content=b"%PDF-1.7 lms",
                headers={
                    "content-type": "application/pdf",
                    "content-disposition": 'inline; filename="guide.pdf"',
                },
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    res = await lms.lms_download_file_async(
        "https://lms.guap.ru/mod/resource/view.php?id=10",
        save_dir=str(tmp_path),
        cookie_string="MoodleSessionLMS4=ok",
        transport=httpx.MockTransport(handler),
    )
    assert res["filename"] == "guide.pdf"
    assert res["size"] == len(b"%PDF-1.7 lms")
    assert res["source"] == "lms.guap.ru"


@pytest.mark.asyncio
async def test_authenticate_with_credentials_detects_captcha_and_succeeds(tmp_path):
    def captcha_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text='<form id="kc-form-login" action="/auth"><div class="g-recaptcha"></div></form>',
            headers={"content-type": "text/html"},
        )

    res_cap = await auth.authenticate_with_credentials(
        "user@example.com",
        "secret",
        save_path=tmp_path / "cookie.json",
        transport=httpx.MockTransport(captcha_handler),
    )
    assert res_cap["success"] is False
    assert "captcha" in res_cap["error"].lower()

    logged_in = False

    def ok_handler(request: httpx.Request) -> httpx.Response:
        nonlocal logged_in
        if request.url.host == "pro.guap.ru" and request.method == "GET":
            if not logged_in:
                return httpx.Response(302, headers={"location": "https://sso.guap.ru/realms/master/auth"})
            return httpx.Response(
                200,
                text='<h3 class="text-center">Студент</h3>',
                headers={
                    "content-type": "text/html",
                    "set-cookie": "PHPSESSID=abc; Domain=pro.guap.ru; Path=/",
                },
            )
        if request.url.host == "sso.guap.ru" and request.method == "GET":
            form_html = (
                '<form id="kc-form-login" action="https://sso.guap.ru/login">'
                '<input name="tab" value="1"/></form>'
            )
            return httpx.Response(200, text=form_html, headers={"content-type": "text/html"})
        if request.url.host == "sso.guap.ru" and request.method == "POST":
            logged_in = True
            return httpx.Response(
                302,
                headers={
                    "location": "https://pro.guap.ru/inside/profile",
                    "set-cookie": "KEYCLOAK_IDENTITY=sso; Domain=sso.guap.ru; Path=/",
                },
            )
        raise AssertionError(f"Unexpected request: {request.url}")

    save_file = tmp_path / "cookie.json"
    res_ok = await auth.authenticate_with_credentials(
        "user@example.com",
        "secret",
        save_path=save_file,
        include_lms=False,
        transport=httpx.MockTransport(ok_handler),
    )
    assert res_ok["success"] is True
    assert save_file.exists()


@pytest.mark.asyncio
async def test_mcp_download_material_routes_lms_urls(monkeypatch):
    called = {}

    async def fake_lms_dl(url, save_dir=None):
        called["url"] = url
        return {
            "path": "/tmp/a.pdf",
            "filename": "a.pdf",
            "size": 10,
            "content_type": "application/pdf",
            "source": "lms.guap.ru",
        }

    monkeypatch.setattr(lms, "lms_download_file_async", fake_lms_dl)
    res = await server.download_material("https://lms.guap.ru/mod/resource/view.php?id=123")
    assert res["source"] == "lms.guap.ru"
    assert called["url"] == "https://lms.guap.ru/mod/resource/view.php?id=123"


def test_lms_error_hierarchy():
    assert issubclass(lms.LmsError, gc.GuapError)
