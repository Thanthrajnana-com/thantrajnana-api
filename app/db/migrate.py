"""Adds columns that `Base.metadata.create_all` cannot.

`create_all` only ever creates missing tables, so a column added to an existing
model is silently absent on a database that already has the table. This project
has no Alembic setup, so the few additive columns are reconciled here at
startup. Each step is idempotent and safe to run on every boot.

Anything beyond an additive column -- a rename, a type change, a backfill with
real logic -- needs a proper migration tool rather than another entry here.
"""

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

# (table, column, DDL type). Kept nullable so existing rows stay valid.
ADDITIVE_COLUMNS: list[tuple[str, str, str]] = [
    ("users", "license_plan", "VARCHAR(20)"),
    ("users", "license_expires_at", "TIMESTAMP WITH TIME ZONE"),
    ("scratch_projects", "user_id", "VARCHAR(36)"),
    ("certificates", "verification_code", "VARCHAR(32)"),
    ("certificates", "recipient_name", "VARCHAR(160)"),
    ("certificates", "course_title", "VARCHAR(200)"),
    ("certificates", "project_count", "INTEGER"),
    ("users", "teacher_code", "VARCHAR(12)"),
    ("users", "teacher_id", "UUID REFERENCES users (id) ON DELETE SET NULL"),
    ("users", "teacher_linked_at", "TIMESTAMP WITH TIME ZONE"),
]

# (table, statement). `create_all` only builds indexes together with a new
# table, so an index on a column added above has to be created here. Both
# SQLite and PostgreSQL understand IF NOT EXISTS.
ADDITIVE_INDEXES: list[tuple[str, str]] = [
    (
        "certificates",
        "CREATE UNIQUE INDEX IF NOT EXISTS ix_certificates_verification_code "
        "ON certificates (verification_code)",
    ),
    ("users", "CREATE UNIQUE INDEX IF NOT EXISTS ix_users_teacher_code ON users (teacher_code)"),
    ("users", "CREATE INDEX IF NOT EXISTS ix_users_teacher_id ON users (teacher_id)"),
]

# Applied only to rows that predate the column.
BACKFILLS: list[tuple[str, str]] = [
    ("users", "UPDATE users SET license_plan = 'TRIAL' WHERE license_plan IS NULL"),
]


def _sqlite_type(ddl_type: str) -> str:
    # SQLite has no timezone-aware timestamp type and no UUID type; it stores
    # them as TEXT.
    if ddl_type.startswith("TIMESTAMP"):
        return "TIMESTAMP"
    if ddl_type.startswith("UUID"):
        return "VARCHAR(36)" + ddl_type[len("UUID") :]
    return ddl_type


def run_additive_migrations(engine: Engine) -> list[str]:
    """Returns the DDL statements that were actually applied."""
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    applied: list[str] = []

    with engine.begin() as connection:
        for table, column, ddl_type in ADDITIVE_COLUMNS:
            if table not in tables:
                continue  # create_all will build it with the column already present.
            existing = {col["name"] for col in inspector.get_columns(table)}
            if column in existing:
                continue
            if engine.dialect.name == "sqlite":
                ddl_type = _sqlite_type(ddl_type)
            statement = f"ALTER TABLE {table} ADD COLUMN {column} {ddl_type}"
            connection.execute(text(statement))
            applied.append(statement)

        for table, statement in ADDITIVE_INDEXES:
            if table in tables:
                connection.execute(text(statement))

        for table, statement in BACKFILLS:
            if table in tables:
                connection.execute(text(statement))

    return applied
