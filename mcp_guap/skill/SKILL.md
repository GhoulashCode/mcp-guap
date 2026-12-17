---
name: guap
description: Access GUAP university personal cabinet (pro.guap.ru) and Moodle LMS (lms.guap.ru) to manage student tasks, deadlines, schedules, notices, grades, courses, materials, and reports. Use when the user asks about GUAP assignments, LMS tests/courses, schedules, exams, or study materials.
license: MIT
compatibility: Requires Python 3.12+, httpx, beautifulsoup4, lxml, pypdf, python-docx, python-pptx, and playwright for optional browser authentication.
metadata:
  author: GhoulashCode
  version: "0.3.0"
  repository: https://github.com/GhoulashCode/mcp-guap
---

# GUAP Personal Cabinet & LMS Access

This skill provides full access to both **pro.guap.ru** and **lms.guap.ru** (Moodle LMS) via shared SSO authentication.

## Quick Start

1. Check session status: `guap pro check` (or MCP tool `check_auth_status`)
2. If not authenticated, run `guap pro login` (headless SSO) or `guap pro auth` (browser login)
3. Get an instant overview of everything urgent: `guap dashboard` (or MCP tool `get_study_dashboard`)

## Key Commands

### Unified Dashboard & Document Reader
```bash
guap dashboard --days 7            # Unified pro.guap.ru + lms.guap.ru overview
guap read <URL_or_local_path>      # Extract text from PDF/DOCX/PPTX/TXT
```

### pro.guap.ru
```bash
guap pro tasks --status 1          # Tasks without reports
guap pro task <ID>                 # Full task description and submitted reports
guap pro subjects                  # Disciplines list with IDs
guap pro semesters                 # Semesters list with IDs
guap pro schedule --week           # Weekly class schedule
guap pro session                   # Exam session schedule
guap pro notices --unread          # Unread announcements
guap pro marks                     # Record-book marks
guap pro journal                   # Attendance and score journals
guap pro reports                   # All submitted reports
guap pro materials --urls          # Study materials with download URLs
guap pro profile                   # Student profile
```

### lms.guap.ru (Moodle LMS)
```bash
guap lms courses                   # Enrolled Moodle courses with progress
guap lms course <COURSE_ID>        # Sections and activities with cmid
guap lms events                    # Upcoming LMS test/assignment deadlines
guap lms grades [COURSE_ID]        # Overview or detailed course gradebook
guap lms quiz <CMID>               # Quiz dates, rules, attempts, final grade
guap lms assign <CMID>             # Assignment description, files, grade
guap lms notifications             # LMS notifications and teacher messages
guap lms download <URL>            # Download LMS resource/pluginfile
```
