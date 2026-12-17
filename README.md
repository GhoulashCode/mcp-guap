<div align="center">

# mcp-guap

**MCP-сервер и CLI для экосистемы ГУАП: [pro.guap.ru](https://pro.guap.ru) + СДО [lms.guap.ru](https://lms.guap.ru)**

[![Version](https://img.shields.io/badge/version-0.4.0-blue)](CHANGELOG.md)
[![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![MCP Tools](https://img.shields.io/badge/MCP_tools-30-6B46C1)](https://modelcontextprotocol.io/)
[![Tests](https://img.shields.io/badge/tests-40%20passed-brightgreen)](tests/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://docs.astral.sh/ruff/)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

*Подключает ИИ-ассистента (Antigravity, Claude Desktop, Cursor и любой MCP-клиент) к личному кабинету и Moodle LMS ГУАП: задания, отчёты, расписание, сессия, зачётка, объявления, курсы СДО, дедлайны, оценки и автоматическое чтение методичек.*

</div>

---

## Ключевые возможности

- **Единый SSO-вход без браузера (`authenticate_sso`)** — авторизация через Keycloak (`sso.guap.ru`) за ~0.5 с сразу на оба портала (`pro.guap.ru` + `lms.guap.ru`), плюс fallback через Playwright при CAPTCHA/2FA.
- **Полное покрытие `pro.guap.ru`** — задания (с полной пагинацией), детали и сдача отчётов, материалы, расписание пар (день / неделя), расписание экзаменационной сессии, объявления (включая непрочитанные), зачётная книжка, журналы посещаемости, справочники семестров, дисциплин и преподавателей.
- **Полное покрытие СДО `lms.guap.ru` (Moodle)** — курсы с прогрессом, разделы и активности (`quiz`, `assign`, `resource`, `forum`), календарь дедлайнов, общий и детальный журнал оценок, история попыток тестов, уведомления и чаты с преподавателями, скачивание файлов.
- **Единый учебный дашборд (`get_study_dashboard`)** — одним вызовом параллельно собирает просроченные и горящие задания, тесты ЛМС, пары на сегодня/завтра, экзамены сессии, непрочитанные объявления и сообщения.
- **Встроенный ридер методичек (`read_material`)** — скачивает файлы с `pro.guap.ru`, `lms.guap.ru`, Google Drive или локального диска и извлекает текст из `.pdf`, `.docx`, `.pptx`, `.html` и текстовых файлов.
- **Личный Telegram-бот (`guap-bot`)** — push-уведомления (проверка отчётов, новые объявления, чаты ЛМС, напоминания о дедлайнах за 24 ч, вечерняя сводка в 20:00), inline-меню, загрузка отчётов файлом с телефона и **встроенный ИИ-чат** с вызовом инструментов ГУАП (Gemini / OpenAI / OpenRouter / Ollama).
- **Совместимость с MCP SDK 1.x и 2.x** + автономный CLI (`guap`) с экспортом в `table`, `json` и `csv`.

---

## Архитектура

```mermaid
flowchart LR
    Agent["AI Agent / MCP Client"] <-->|"MCP (stdio)"| Server["mcp_guap.server (30 tools)"]
    User["Терминал"] <--> CLI["guap CLI"]
    Server --> Dash["dashboard.py"]
    Server --> Reader["reader.py (PDF/DOCX/PPTX)"]
    Server --> Pro["guap_client.py"]
    Server --> LMS["lms_client.py"]
    CLI --> Dash
    CLI --> Reader
    CLI --> Pro
    CLI --> LMS
    Pro --> Auth["auth.py (Keycloak SSO / Cookie Jar)"]
    LMS --> Auth
    Auth <-->|"OIDC SSO"| GUAP_PRO["pro.guap.ru"]
    Auth <-->|"OIDC SSO + Moodle AJAX"| GUAP_LMS["lms.guap.ru"]
```

---

## Быстрый старт

### 1. Подключение к MCP-клиенту

#### Вариант A: Через `uvx` (без клонирования)

```json
{
  "mcpServers": {
    "guap": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/GhoulashCode/mcp-guap", "mcp-guap"]
    }
  }
}
```

#### Вариант B: Локальная установка в `.venv`

```bash
git clone https://github.com/GhoulashCode/mcp-guap.git
cd mcp-guap
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\pip.exe install -e ".[dev]"

# Linux / macOS
.venv/bin/pip install -e ".[dev]"
```

Добавьте сервер в конфиг Antigravity / Claude Desktop / Cursor:

```json
{
  "mcpServers": {
    "guap": {
      "command": "/path/to/mcp-guap/.venv/Scripts/mcp-guap.exe"
    }
  }
}
```

*(На Linux/macOS укажите `/path/to/mcp-guap/.venv/bin/mcp-guap`.)*

---

### 2. Авторизация

Доступны три способа (в порядке приоритета):

1. **Быстрый headless SSO (рекомендуется)** — работает без браузера, сразу авторизует `pro.guap.ru` и `lms.guap.ru`:
   - В чате с агентом: попросите вызвать `authenticate_sso` (или задайте `GUAP_USERNAME` / `GUAP_PASSWORD` в `env`).
   - В терминале: `guap pro login`
2. **Через браузер (Playwright)** — если SSO запросит CAPTCHA или 2FA:
   - В чате: `authenticate`
   - В терминале: `guap pro auth` *(предварительно `playwright install chromium`)*
3. **Вручную через переменную окружения**:
   - Передайте `GUAP_COOKIE` в секции `env` конфигурации MCP-сервера.

> Cookies сохраняются вне репозитория в пользовательской папке конфигурации (`%APPDATA%\mcp-guap\cookie.json` на Windows, `~/.config/mcp-guap/cookie.json` с правами `0600` на Linux/macOS; путь переопределяется через `GUAP_COOKIE_FILE`).

---

## Примеры запросов к ИИ-агенту

- *«Сделай утренний брифинг: что горит по дедлайнам в pro и ЛМС, какие пары завтра и есть ли непрочитанные объявления?»* → `get_study_dashboard`
- *«Покажи расписание моих экзаменов в сессию и какие задания ещё не сданы по этим предметам»* → `get_session_schedule`, `list_tasks`
- *«Открой задание №195112 и прочитай методичку по оформлению отчёта»* → `get_task`, `read_material`
- *«Собери данные для титульника (моё ФИО, группа, номер в списке, кафедра и должность преподавателя)»* → `get_my_profile`, `get_my_group_order`, `get_subject_info`, `get_teacher_info`
- *«Залей `~/Documents/report.pdf` как отчёт к заданию `195112`»* → `submit_report`
- *«Какие тесты и задания в курсе Физики в ЛМС у меня ещё не пройдены и какие баллы стоят?»* → `lms_list_courses`, `lms_get_course`, `lms_get_grades`, `lms_get_quiz`

---

## Справочник инструментов (30 MCP Tools)

<details>
<summary><strong>Авторизация (3 инструмента)</strong></summary>

| Инструмент | Описание |
|---|---|
| `authenticate_sso` | Быстрый headless-вход через `sso.guap.ru` сразу в `pro.guap.ru` и `lms.guap.ru` |
| `authenticate` | Интерактивный вход через браузер (Playwright) |
| `check_auth_status` | Проверка валидности сессии одновременно на `pro.guap.ru` и `lms.guap.ru` |

</details>

<details>
<summary><strong>Личный кабинет pro.guap.ru (17 инструментов)</strong></summary>

| Инструмент | Описание |
|---|---|
| `list_tasks` | Все задания семестра (полная пагинация; фильтры: `semester`, `subject_id`, `task_type`, `show_status`) |
| `get_task` | Полные детали задания, описание, доп. материалы, расширения, сданные отчёты, `can_submit` |
| `list_materials` | Учебные материалы семестра (`discipline_id`, `teacher_id`, ссылки на скачивание) |
| `download_material` | Скачивание файла с `pro.guap.ru`, `lms.guap.ru`, Google Drive или прямого URL |
| `submit_report` | Загрузка файла отчёта к заданию с опциональным комментарием |
| `list_reports` | Сводка всех отправленных отчётов, статусов проверки и баллов |
| `list_semesters` | Справочник семестров с ID и флагом текущего |
| `list_subjects` | Дисциплины семестра с ID, формой контроля и преподавателями |
| `get_subject_info` | Детали дисциплины и список всех её преподавателей (`teachers`) |
| `get_teacher_info` | Профиль преподавателя, учёная степень и список должностей |
| `get_schedule` | Расписание пар на день (`mode="day"`) или ISO-неделю (`mode="week"`) |
| `get_session_schedule` | Расписание экзаменационной сессии (даты, смены, аудитории, преподаватели) |
| `get_notices` | Объявления деканата и преподавателей (`subject_id`, `notice_type`, `unread_only`) |
| `get_marks` | Зачётная книжка по семестрам |
| `get_journal` | Журналы посещаемости (`% посещ.`, `Нб`) и среднего балла |
| `get_my_profile` | Профиль студента (ФИО, группа, зачётка, институт, специальность) |
| `get_my_group_order` | Порядковый номер студента в списке группы |

</details>

<details>
<summary><strong>СДО / Moodle LMS lms.guap.ru (8 инструментов)</strong></summary>

| Инструмент | Описание |
|---|---|
| `lms_list_courses` | Список курсов в Moodle с процентом прохождения |
| `lms_get_course` | Разделы и активности курса (`cmid`, `mod_type`, отметки выполнения) |
| `lms_list_events` | Ближайшие и просроченные события/дедлайны календаря ЛМС |
| `lms_get_grades` | Общий обзор оценок по всем курсам или детальный журнал конкретного курса |
| `lms_get_quiz` | Сроки, правила, история попыток и итоговая оценка теста |
| `lms_get_assignment` | Описание задания ЛМС, вложения, статус ответа, оценка и отзыв |
| `lms_get_notifications` | Уведомления и личные переписки/сообщения от преподавателей |
| `lms_download_file` | Скачивание ресурсов и `pluginfile.php` с `lms.guap.ru` |

</details>

<details>
<summary><strong>Агрегация и чтение документов (2 инструмента)</strong></summary>

| Инструмент | Описание |
|---|---|
| `get_study_dashboard` | Единый учебный дашборд `pro.guap.ru` + `lms.guap.ru` |
| `read_material` | Извлечение текста из `.pdf`, `.docx`, `.pptx`, `.html`, `.txt` (по URL или локальному пути) |

</details>

---

## CLI-режим (`guap`)

<details>
<summary><strong>Все команды терминала</strong></summary>

```bash
# Авторизация
guap pro login                              # Быстрый headless SSO (pro + lms)
guap pro auth                               # Вход через браузер (Playwright)
guap pro check                              # Проверка сессии pro + lms

# Единый дашборд и чтение методичек
guap dashboard [--days 7] [--no-lms] [--format table|json]
guap read <URL_или_путь> [--max-chars 25000] [--format text|json]

# pro.guap.ru
guap pro tasks [--semester ID] [--subject ID] [--status 0..5] [--format table|json|csv]
guap pro task <ID> [--format table|json]
guap pro subjects [--semester ID] [--format table|json|csv]
guap pro semesters [--format table|json]
guap pro schedule [--date YYYY-MM-DD] [--week] [--format table|json]
guap pro session [--format table|json]
guap pro notices [--unread] [--subject ID] [--format table|json]
guap pro marks [--semester N] [--format table|json|csv]
guap pro journal [--semester ID] [--format table|json]
guap pro reports [--status 1|2|3] [--format table|json|csv]
guap pro materials [--urls] [--format table|json|csv]
guap pro profile [--format table|json]

# lms.guap.ru
guap lms courses [--classification all|inprogress|past] [--format table|json|csv]
guap lms course <COURSE_ID> [--format table|json]
guap lms events [--limit 30] [--format table|json]
guap lms grades [COURSE_ID] [--format table|json]
guap lms quiz <CMID> [--format table|json]
guap lms assign <CMID> [--format table|json]
guap lms notifications [--format table|json]
guap lms download <URL> [--dir PATH]

# Установка Agent Skill
guap skill [--path ./agents/skills]
```

</details>

---

## Telegram-бот (`guap-bot`)

Персональный Telegram-бот на `aiogram 3` со строгим доступом только по `TELEGRAM_ALLOWED_USER_ID`, фоновыми push-уведомлениями, авто-реавторизацией через SSO и встроенным ИИ-чатом с вызовами инструментов ГУАП.

### Запуск

1. Установите зависимости бота:
   ```bash
   pip install -e ".[bot]"
   ```
2. Скопируйте [.env.example](.env.example) в `.env` и заполните:
   ```env
   TELEGRAM_BOT_TOKEN=123456:your_token_from_BotFather
   TELEGRAM_ALLOWED_USER_ID=123456789
   GUAP_USERNAME=your@mail.ru
   GUAP_PASSWORD=your_password

   # Опционально — включает ИИ-чат в свободном тексте (Gemini / OpenAI / Ollama):
   GEMINI_API_KEY=AIza...
   ```
3. Запустите бота:
   ```bash
   guap-bot
   ```

**Что умеет бот:**
- **Push-мониторинг** (каждые 20 мин): проверка отчёта преподавателем (новый статус + баллы), новые объявления на `pro.guap.ru`, новые сообщения в чатах ЛМС, новые задания и предупреждения о дедлайнах менее чем за 24 часа.
- **Вечерняя сводка** (по умолчанию в 20:00): расписание пар на завтра с аудиториями + горящие дела на 3 дня.
- **Inline-меню и команды:** `/dashboard`, `/schedule`, `/tomorrow`, `/week`, `/session`, `/tasks`, `/lms`, `/notices`, `/marks`, `/check`, `/clear`.
- **Загрузка отчёта с телефона:** отправьте PDF/DOCX/ZIP боту → выберите задание кнопкой → бот сам загрузит отчёт в `pro.guap.ru`.
- **ИИ-чат:** просто напишите любой вопрос текстом — бот сам вызовет нужные инструменты (`get_schedule`, `list_tasks`, `read_material`, `lms_get_grades` и др.) и ответит по делу.

---

## Структура проекта

```text
mcp-guap/
├── mcp_guap/
│   ├── auth.py                # Headless SSO, Playwright fallback, cookie jar
│   ├── guap_client.py         # Async HTTP-клиент и парсеры pro.guap.ru
│   ├── lms_client.py          # Async клиент Moodle AJAX + парсеры lms.guap.ru
│   ├── dashboard.py           # Единый агрегатор pro + lms
│   ├── reader.py              # Извлечение текста из PDF / DOCX / PPTX / HTML / TXT
│   ├── server.py              # MCP-сервер (30 инструментов, MCP SDK 1.x / 2.x)
│   ├── cli.py                 # CLI (guap pro / lms / dashboard / read)
│   ├── bot/                   # Личный Telegram-бот (aiogram 3 + пуши + ИИ-чат)
│   └── skill/                 # Agent Skill (agentskills.io)
├── tests/                     # 40 unit-тестов (pytest + httpx.MockTransport)
├── .env.example
├── CHANGELOG.md
├── LICENSE
└── pyproject.toml
```

## Разработка и тестирование

```bash
ruff check mcp_guap tests
pytest -v
```

### Безопасность
- Сессионные cookies передаются только на проверенные `https://pro.guap.ru` и `https://lms.guap.ru` (строгая валидация хоста и схемы, защита от утечки кук и path traversal).
- Потоковый лимит на скачиваемые файлы (`200 MiB`).
- Логирование ведётся строго в `stderr`, чтобы не нарушать JSON-RPC поверх `stdout` в MCP.

---

## Благодарности

Форк и глубокое расширение оригинального [evvyraine/mcp-guap](https://github.com/evvyraine/mcp-guap). Распространяется под лицензией [MIT](LICENSE).
