# Thanthrajnana Unified API

A single FastAPI backend containing:

- Public website authentication, course catalog, checkout and enrollments
- Student dashboard
- Teacher dashboard
- Arduino and ESP32 visual coding Studio
- Web Scratch visual coding Studio and website ZIP export

## Run locally

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
python -m uvicorn app.main:app --reload
```

Swagger: `http://127.0.0.1:8000/docs`

## Main route groups

- `/api/v1/auth`
- `/api/v1/courses`
- `/api/v1/catalog`
- `/api/v1/orders`
- `/api/v1/enrollments`
- `/api/v1/student`
- `/api/v1/teacher`
- `/api/v1/studio/projects` — Arduino/ESP32 projects
- `/api/v1/studio/toolchain` — boards, serial ports, compile and upload
- `/api/v1/studio/web-projects` — web Scratch projects and ZIP export

## Demo accounts

Created for local development only. With `ENVIRONMENT=production` they are never created.

- Student: `student@thantrajnana.com` / `Student@123`
- Teacher: `teacher@thantrajnana.com` / `Teacher@123`

## Production

The Docker image runs with `ENVIRONMENT=production`. Pass these when starting it:

- `SECRET_KEY`: at least 32 random characters. The API will not start without one.
- `DATABASE_URL`: a PostgreSQL database.
- `CORS_ORIGINS`, `FRONTEND_URL`, `STUDENT_FRONTEND_URL`, `TEACHER_FRONTEND_URL`: your site addresses.

Create the first teacher account inside the running container:

```bash
docker exec -it <container> python -m app.create_teacher
```

A database copied from development still holds the demo accounts; start production on an empty one.

## PostgreSQL

The `.env.example` uses:

```env
DATABASE_URL=postgresql+psycopg://postgres:Thanthrajnana@localhost:5432/thanthrajnana
```

Generate a secret key:

```powershell
python -c "import secrets; print(secrets.token_hex(32))"
```

## Existing database warning

This merge unifies model definitions from three previously separate APIs. SQLAlchemy `create_all()` creates missing tables but does not add missing columns to existing tables. For an existing development database, back it up and either:

1. create a new empty database for this merged API, or
2. create proper Alembic migrations before using it with production data.

A fresh empty database is recommended for the first run.
