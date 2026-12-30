# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

The one FastAPI backend for every Thanthrajnana app. All routes live under `/api/v1` (`API_PREFIX`); Swagger is at `http://127.0.0.1:8000/docs`.

| Client (sibling repo) | Port | Routes it uses |
|---|---|---|
| `thanthrajnana-website` | 3000 | `/auth`, `/courses`, `/orders/checkout`, `/enrollments/me`, `/certificates/verify` |
| `thanthrajnana-teacher-dashboard` | 3001 | `/teacher/*` |
| `thantrajnana-web-coding` | 3002 | `/auth` only (projects are saved in the browser) |
| `thanthrajnana-student-dashboard` | 3003 | `/student/*`, `/agents`, `/devices`, `/agent/pairing/claim` |
| `thantrajnana-arduino-esp` | 3004 | `/auth`, `/studio/projects`, `/studio/toolchain/*`, `/agent/pairing/*`, `/agent/ws` |

A browser origin must be listed in `CORS_ORIGINS`. The code default and `.env.example` only list ports 3000–3003.

## Commands

```bash
.venv/bin/python -m uvicorn app.main:app --reload          # run on :8000
.venv/bin/python -m pytest                                  # all tests
.venv/bin/python -m pytest tests/test_projects.py::test_the_public_course_page_shows_only_a_preview_of_the_projects
.venv/bin/python -m pytest -k certificate                   # tests whose name matches
```

There is no linter or formatter configured.

Settings come from `.env` (see `app/core/config.py`). `DATABASE_URL` is Postgres; a plain `postgresql://` URL is rewritten to use psycopg v3. Without `.env` the API falls back to SQLite (`thantrajnana.db`).

## Startup does the schema work

There is no Alembic. On every start, `app/main.py`'s lifespan runs these steps, each safe to repeat:

1. `Base.metadata.create_all`: creates missing **tables** only.
2. `app/db/migrate.py`: adds missing **columns** and their indexes to existing tables. A new column on an existing model must be added to `ADDITIVE_COLUMNS` (and `ADDITIVE_INDEXES` if indexed), or it will be missing on existing databases. Renames, type changes and real backfills need a proper migration, not an entry here.
3. `app/seeds/seed.py`: demo accounts, only if the demo teacher does not exist yet. Skipped, like the demo class, when `ENVIRONMENT=production`.
4. `app/learning/catalog.py` `prepare_learning`: installs the course catalog, gives teachers a teacher ID, and builds the demo class (`app/seeds/demo_classroom.py`).
5. `app/certificates/service.py` `complete_missing_details`: gives older certificates a verification code.

Some names are older than their meaning. `Enrollment.completed_projects` is stored in the column `completed_lessons`.

## Learning model

Courses are lists of projects; there are no lessons. `app/learning/catalog.py` is the source of truth for the four courses (Robotics, IoT, Automation, Web Development) and their 45 projects.

- `install_catalog` refreshes titles and descriptions on every start. It never overwrites a project's video, notebook or quiz, so content loaded into the database later is kept.
- Some courses have levels (`Project.section`, `section_tools`), such as Beginner, Intermediate and Advanced.

The rules are in `app/learning/service.py`:

- A student sees a project only when their teacher gave it to them, directly or through a group. Students join a teacher with the teacher's `teacher_code`.
- Giving a project enrolls the student in its course (`ensure_enrollment`). Website checkout (`/orders/checkout`) is the other way to enroll.
- A project is complete when it is marked finished **and** its quiz is passed. A project with no quiz only needs to be finished.
- A course is complete, and its certificate is issued, when every project in it is complete.

Related code:

- `app/learning/classroom.py` loads a teacher's whole class in one go.
- `app/learning/views.py` builds what a student sees of each project.
- Teacher routes are split between `app/api/teacher.py` (dashboard, assignments, submissions, announcements, schedule) and `app/api/teacher_classroom.py` (students, groups, project catalog, giving projects).
- Student routes are split the same way between `app/api/student.py` and `app/api/student_learning.py`.

Public course data is a preview:

- `GET /courses/{slug}` returns the first `PREVIEW_PROJECTS` (3) projects, plus `project_count` and `sections`.
- `GET /courses/{slug}/projects` needs a login, and returns 403 unless the user is enrolled in that course (`app/api/courses.py`).

## Auth, roles and licences

- Users log in with JWT bearer tokens (`app/api/dependencies.py`), valid for 24h by default. Use `get_current_user`, `get_student_user` or `get_teacher_user` (`role` is `STUDENT` or `TEACHER`).
- `/auth/register` needs a mobile number (`app/core/phone.py`). The website and both studios repeat the rule in their `mobile.ts`. Accounts made before this rule may have no number, so the column stays nullable.
- Studio features also depend on `require_active_license` (`app/api/licensing.py`), which answers 402 once a user's `license_plan`/`license_expires_at` lapses. New accounts start on a `TRIAL_PERIOD_DAYS` trial.

## Device agent and studios

`app/agent/` is the Thanthrajnana Device Agent channel used by the desktop studio.

- The desktop agent pairs with a code (`/agent/pairing/*`): the agent shows the code and a signed-in user claims it, for example from the student dashboard. After that, the agent holds a WebSocket at `/agent/ws`.
- Frames use the versioned envelope in `app/agent/protocol.py`.
- Agent tokens are long-lived with `role=AGENT`; only their hash is stored.
- `app/agent/manager.py` keeps live sockets in memory, so this only works with a single process. More workers would need Redis pub/sub behind the same interface.
- In the socket handler, database work runs in a worker thread, because sessions are synchronous.

The other studio code:

- `app/studio/`: Arduino/ESP32 projects, plus compile and upload through `arduino-cli` (`ARDUINO_CLI_PATH`, `ENABLE_DEVICE_UPLOAD`).
- `app/web_studio/`: web Scratch projects and ZIP export.

## Tests

- Each test file points `DATABASE_URL` at a SQLite file before importing the app, starts from an empty database and deletes the file afterwards. `test_api.py`, `test_projects.py` and `test_certificates.py` share `thantrajnana_test.db`.
- `test_projects.py` checks the demo class's exact counts in its first tests. Tests that add students or groups should use their own teacher (`new_teacher(client)`), not the demo teacher.
- SQLite hides Postgres-only problems (UUID columns, timezone-aware timestamps, `ON DELETE`, strict typing). Check new queries and migrations against Postgres too.

## Demo accounts

- Student: `student@thantrajnana.com` / `Student@123`
- Teacher: `teacher@thantrajnana.com` / `Teacher@123`
