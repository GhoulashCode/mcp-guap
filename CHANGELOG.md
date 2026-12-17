# Changelog

All notable changes to this project will be documented in this file.

## [0.4.0] - 2026-12-18

### Added
- **Personal Telegram Bot (`guap-bot`, `mcp_guap/bot/`)** powered by `aiogram 3`:
  - Strict single-user access control (`AllowedUserMiddleware` via `TELEGRAM_ALLOWED_USER_ID`).
  - Background push monitor (`monitor.py` + persistent `state.py`) detecting new `pro.guap.ru` tasks, report status/points changes, new announcements, new unread LMS teacher chats, and <24h deadline alerts without first-run spam.
  - Scheduled daily evening digest (tomorrow's class schedule + urgent 3-day tasks & LMS events).
  - Full inline keyboard UI and commands (`/dashboard`, `/schedule`, `/tomorrow`, `/week`, `/session`, `/tasks`, `/lms`, `/notices`, `/marks`, `/check`, `/clear`).
  - Direct document-to-report submission flow from Telegram (send PDF/DOCX/ZIP -> pick task button -> uploads straight to `pro.guap.ru`).
  - **Pluggable AI Chat engine (`ai_chat.py`)** supporting Gemini (OpenAI-compatible endpoint), OpenAI, OpenRouter, or local Ollama with multi-step GUAP tool calling across 18 read-only tools.
  - Transparent SSO auto-relogin (`GuapSessionManager`) when cookies expire.
- Added `.env.example` template and `bot` optional dependency group in `pyproject.toml`.

## [0.3.0] - 2026-12-18

### Added
- **Moodle LMS (`lms.guap.ru`) integration** via shared SSO (`lms_client.py`):
  - `lms_list_courses`, `lms_get_course`, `lms_list_events`, `lms_get_grades`, `lms_get_quiz`, `lms_get_assignment`, `lms_get_notifications`, `lms_download_file`
  - Full CLI subcommand group `guap lms ...`
- **Fast headless SSO authentication** (`authenticate_sso` / `guap pro login`) via `httpx` against Keycloak (`sso.guap.ru`), bootstrapping both `pro.guap.ru` and `lms.guap.ru` in one session without launching a browser.
- **Extended `pro.guap.ru` coverage**:
  - `list_semesters`, `list_subjects`, `get_schedule` (day & ISO week), `get_session_schedule`, `get_notices` (with unread filtering), `get_marks`, `get_journal`, `list_reports`
  - Multi-teacher support in `get_subject_info` (`teachers` list)
- **Unified Study Dashboard** (`get_study_dashboard` / `guap dashboard`) aggregating `pro.guap.ru` + `lms.guap.ru` deadlines, schedules, exam session, unread notices, and LMS chats in parallel with graceful degradation.
- **Document Reader** (`read_material` / `guap read`) extracting text from `.pdf`, `.docx`, `.pptx`, `.html`, and plain-text/code files from local paths or remote URLs.
- Comprehensive `pytest` test suite (35 unit tests) and `ruff` linting configuration.

### Fixed
- Fixed task pagination on `pro.guap.ru` (`perPage=100` + multi-page traversal) so tasks beyond the first 25 are no longer dropped.
- Added compatibility with MCP Python SDK 2.x (`MCPServer`, `MCPError`) alongside 1.x (`FastMCP`, `McpError`).
- Fixed MCP stdio corruption caused by `print()` calls in `auth.py`.
- Fixed infinite pagination loop in `get_materials`.
- Fixed cookie leak vulnerability in `_classify_url` by enforcing strict hostname & scheme validation.
- Fixed expired session silent empty responses by validating authenticated `/inside/` endpoints.
- Moved default `cookie.json` storage out of package directory into user config directory (`%APPDATA%\mcp-guap` / `~/.config/mcp-guap`).

## [0.1.0] - 2026-03-26

### Added
- Initial MCP server, CLI, Playwright auth, and Agent Skill for `pro.guap.ru` (upstream `evvyraine/mcp-guap`).
