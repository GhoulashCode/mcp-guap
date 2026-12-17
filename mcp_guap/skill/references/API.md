# GUAP Ecosystem Technical Reference (`pro.guap.ru` & `lms.guap.ru`)

## Domains & Shared SSO

Both portals share Keycloak OIDC single sign-on at `https://sso.guap.ru/realms/master/protocol/openid-connect/auth`:
- **`pro.guap.ru`** (`client_id=prosuai`, callback `/oauth/callback`, PHP session cookie `PHPSESSID`).
- **`lms.guap.ru`** (`client_id=lms4`, Moodle OAuth2 endpoint `/auth/oauth2/login.php?id=1`, Moodle session cookie `MoodleSessionLMS4` on `.guap.ru`).

Cookies are stored in a domain-aware JSON file in the user's config directory (`%APPDATA%\mcp-guap\cookie.json` on Windows, `~/.config/mcp-guap/cookie.json` on Linux/macOS; override via `GUAP_COOKIE_FILE`, or pass a raw cookie header via `GUAP_COOKIE`).

## `pro.guap.ru` Endpoints

| Endpoint | Purpose |
|---|---|
| `/inside/profile` & `/inside/profile/{id}` | Student and teacher profiles |
| `/inside/student/groups` | Group roster & student order number |
| `/inside/student/tasks/` & `/inside/student/tasks/{id}` | Paginated tasks (`perPage=100`) and task details + CSRF token |
| `/inside/student/reports/{task_id}/store` | Report upload (`token`, `comment`, `file`) |
| `/inside/student/reports` | Paginated submitted reports summary |
| `/inside/student/materials` | Paginated learning materials |
| `/inside/students/subjects/new` & `/inside/students/subjects/{id}` | Semesters, subject list, and multi-teacher subject details |
| `/inside/students/classes/schedule/day/{YYYY-MM-DD}` | Daily class schedule |
| `/inside/students/classes/schedule/week/{YYYY}/{ISO_WEEK}` | Weekly class schedule |
| `/inside/session/schedule` | Exam session schedule |
| `/inside/student/notice` | Paginated announcements with unread indicators |
| `/inside/student/marks/new` | Student record-book marks |
| `/inside/student/journal` | Attendance and score journals |

## `lms.guap.ru` (Moodle) Endpoints

- **AJAX JSON API:** `POST /lib/ajax/service.php?sesskey={sesskey}`
  - `core_course_get_enrolled_courses_by_timeline_classification`
  - `core_calendar_get_action_events_by_timesort`
  - `message_popup_get_popup_notifications`
  - `core_message_get_conversations`
- **HTML Pages:**
  - `/course/view.php?id={course_id}` — Course sections & activities
  - `/grade/report/overview/index.php` & `/grade/report/user/index.php?id={course_id}` — Grades
  - `/mod/quiz/view.php?id={cmid}` — Quiz info & attempts
  - `/mod/assign/view.php?id={cmid}` — Assignment details & submission status
  - `/mod/resource/view.php?id={cmid}` & `/pluginfile.php/...` — File downloads
