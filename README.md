# mcp-guap

MCP-сервер и CLI для личного кабинета ГУАП ([pro.guap.ru](https://pro.guap.ru)) и СДО Moodle ([lms.guap.ru](https://lms.guap.ru)).
Позволяет ИИ-агентам работать с заданиями, отчётами, расписанием, зачёткой, объявлениями, курсами ЛМС, оценками и методичками (включая чтение PDF/DOCX/PPTX).

## Возможности (30 MCP-инструментов)

### Авторизация (единый SSO для `pro.guap.ru` и `lms.guap.ru`)
| Инструмент | Описание |
|---|---|
| `authenticate_sso` | Быстрый headless-вход через `sso.guap.ru` без браузера (логин/пароль или `GUAP_USERNAME`/`GUAP_PASSWORD`), сразу поднимает сессии `pro` + `lms` |
| `authenticate` | Интерактивный вход через браузер (Playwright) — на случай CAPTCHA / 2FA |
| `check_auth_status` | Проверка валидности сессии одновременно на `pro.guap.ru` и `lms.guap.ru` |

### Личный кабинет (`pro.guap.ru`)
| Инструмент | Описание |
|---|---|
| `list_tasks` | Все задания семестра (полная пагинация, фильтры по семестру, предмету, типу, статусу) |
| `get_task` | Детали задания: полное описание, доп. материалы, расширения, сданные отчёты, `can_submit` |
| `list_materials` | Учебные материалы семестра (с `discipline_id`, `teacher_id`, ссылками) |
| `download_material` | Скачивание с `pro.guap.ru`, `lms.guap.ru`, Google Drive или прямой ссылки |
| `submit_report` | Отправка файла отчёта к заданию с комментарием |
| `list_reports` | Сводка всех отправленных отчётов, статусов и баллов |
| `list_semesters` | Справочник семестров с ID и отметкой текущего |
| `list_subjects` | Дисциплины семестра с ID, формой контроля и преподавателями |
| `get_subject_info` | Детали дисциплины и список всех её преподавателей |
| `get_teacher_info` | Профиль преподавателя, учёная степень и должности |
| `get_schedule` | Расписание пар на день (`mode="day"`) или ISO-неделю (`mode="week"`) |
| `get_session_schedule` | Расписание экзаменационной сессии (даты, смены, аудитории, преподаватели) |
| `get_notices` | Объявления деканата и преподавателей (с фильтром `unread_only`) |
| `get_marks` | Зачётная книжка по семестрам |
| `get_journal` | Журналы посещаемости и среднего балла |
| `get_my_profile` | Профиль студента (ФИО, группа, зачётка, институт, специальность) |
| `get_my_group_order` | Порядковый номер студента в списке группы |

### СДО / ЛМС (`lms.guap.ru`)
| Инструмент | Описание |
|---|---|
| `lms_list_courses` | Список курсов в Moodle с процентом прохождения |
| `lms_get_course` | Разделы и активности курса (`quiz`, `assign`, `resource`, `forum`, отметки выполнения) |
| `lms_list_events` | Ближайшие и просроченные события/дедлайны календаря ЛМС |
| `lms_get_grades` | Общий обзор оценок по всем курсам или детальный журнал конкретного курса |
| `lms_get_quiz` | Информация о тесте, сроки, правила, история попыток и итоговый балл |
| `lms_get_assignment` | Описание задания ЛМС, вложения, статус ответа, оценка и отзыв |
| `lms_get_notifications` | Уведомления и личные переписки/сообщения от преподавателей |
| `lms_download_file` | Скачивание файлов и ресурсов с `lms.guap.ru` |

### Агрегация и чтение документов
| Инструмент | Описание |
|---|---|
| `get_study_dashboard` | Единый дашборд: просроченные и горящие задания `pro.guap.ru`, дедлайны/тесты ЛМС, пары на сегодня/завтра, экзамены сессии, непрочитанные объявления и чаты |
| `read_material` | Извлечение текста из `.pdf`, `.docx`, `.pptx`, `.html`, `.txt` — по локальному пути или по URL (с автоматическим скачиванием) |

---

## Подключение MCP-сервера

### Вариант 1: Локальное `.venv` (рекомендуется для разработки)

```bash
python -m venv .venv
.venv/Scripts/pip install -e ".[dev]"
```

Добавьте в конфиг MCP-клиента (Antigravity / Claude Desktop / Cursor):

```json
{
  "mcpServers": {
    "guap": {
      "command": "/path/to/mcp-guap/.venv/Scripts/mcp-guap.exe"
    }
  }
}
```

### Вариант 2: Через `uvx`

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

> Cookies сохраняются в пользовательской директории (`%APPDATA%\mcp-guap\cookie.json` на Windows, `~/.config/mcp-guap/cookie.json` на Linux/macOS; путь можно переопределить через `GUAP_COOKIE_FILE`, либо передать куки напрямую через `GUAP_COOKIE`).

---

## CLI-режим (`guap`)

```bash
# Авторизация
guap pro login                     # Быстрый headless SSO (pro + lms)
guap pro auth                      # Вход через браузер (Playwright)
guap pro check                     # Проверка сессии pro + lms

# Единый дашборд и чтение методичек
guap dashboard --days 7            # Сводка pro + lms
guap read <URL_или_путь_к_файлу>   # Извлечь текст из PDF/DOCX/PPTX/TXT

# pro.guap.ru
guap pro tasks [--status 1] [--format json|csv]
guap pro task <ID>
guap pro subjects [--semester 28]
guap pro semesters
guap pro schedule [--date 2026-12-14] [--week]
guap pro session
guap pro notices [--unread]
guap pro marks [--semester 1]
guap pro journal
guap pro reports
guap pro materials [--urls]
guap pro profile

# lms.guap.ru
guap lms courses
guap lms course <COURSE_ID>
guap lms events
guap lms grades [COURSE_ID]
guap lms quiz <CMID>
guap lms assign <CMID>
guap lms notifications
guap lms download <URL>
```

## Разработка и тесты

```bash
pytest -v
ruff check mcp_guap tests
```
