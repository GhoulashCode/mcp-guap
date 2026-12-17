# GUAP CLI Command Reference (v0.3.0)

## Authentication

- `guap pro login [--username USER] [--no-lms]` — Fast headless SSO login via `sso.guap.ru` (authenticates both `pro.guap.ru` and `lms.guap.ru`). Reads `GUAP_USERNAME` / `GUAP_PASSWORD` env vars or prompts interactively.
- `guap pro auth [--timeout SECONDS]` — Interactive browser login via Playwright (fallback for CAPTCHA / 2FA).
- `guap pro check [--no-lms]` — Validate saved session cookies on `pro.guap.ru` and `lms.guap.ru`.

## Unified Dashboard & Document Reader

- `guap dashboard [--days 7] [--no-lms] [--format table|json]` — Combined overview of overdue/upcoming `pro.guap.ru` tasks, LMS deadlines/events, today/tomorrow classes, exam session, unread notices, and LMS teacher chats.
- `guap read <URL_or_path> [--max-chars 25000] [--dir PATH] [--format text|json]` — Extract text from `.pdf`, `.docx`, `.pptx`, `.html`, or plain-text files from a local path or remote URL (`pro.guap.ru`, `lms.guap.ru`, Google Drive, direct URL).

## `pro.guap.ru` Commands

- `guap pro tasks [--semester ID] [--subject ID] [--type 0..16] [--status 0..5] [--format table|json|csv]`
- `guap pro task <ID> [--format table|json]`
- `guap pro materials [--semester ID] [--subject ID] [--urls] [--format table|json|csv]`
- `guap pro subjects [--semester ID] [--format table|json|csv]`
- `guap pro semesters [--format table|json]`
- `guap pro schedule [--date YYYY-MM-DD] [--week] [--format table|json]`
- `guap pro session [--format table|json]`
- `guap pro notices [--subject ID] [--unread] [--format table|json]`
- `guap pro marks [--semester N] [--format table|json|csv]`
- `guap pro journal [--semester ID] [--format table|json]`
- `guap pro reports [--semester ID] [--subject ID] [--status 1|2|3] [--format table|json|csv]`
- `guap pro profile [--format table|json]`

## `lms.guap.ru` (Moodle LMS) Commands

- `guap lms courses [--classification all|inprogress|future|past|favourites|hidden] [--format table|json|csv]`
- `guap lms course <COURSE_ID> [--format table|json]`
- `guap lms events [--limit 30] [--format table|json]`
- `guap lms grades [COURSE_ID] [--format table|json]`
- `guap lms quiz <CMID> [--format table|json]`
- `guap lms assign <CMID> [--format table|json]`
- `guap lms notifications [--limit 20] [--format table|json]`
- `guap lms download <URL> [--dir PATH]`

## Skill Installation

- `guap skill [--path DIR]` — Install the bundled Agent Skill into `agents/skills/guap/`.
