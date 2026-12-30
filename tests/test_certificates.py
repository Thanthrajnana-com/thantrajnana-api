import os
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///./thantrajnana_test.db"
os.environ["SECRET_KEY"] = "test-secret-key-with-at-least-32-characters"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, inspect, select, text  # noqa: E402

from app.certificates.service import (  # noqa: E402
    CODE_LENGTH,
    complete_missing_details,
    format_code,
    issue_certificate,
    normalise_code,
)
from app.db.database import Base, SessionLocal, engine  # noqa: E402
from app.db.migrate import run_additive_migrations  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Certificate, Course, Project, User  # noqa: E402


TEST_DB = Path("thantrajnana_test.db")
API = "/api/v1"


def login(client: TestClient, email: str, password: str) -> dict[str, str]:
    response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _fresh_database():
    """Starts from empty tables, whichever database file this run of the suite is using."""
    engine.dispose()
    Base.metadata.drop_all(engine)
    engine.dispose()  # before deleting the file, or a pooled connection keeps writing to the deleted one
    if TEST_DB.exists():
        TEST_DB.unlink()


@pytest.fixture(scope="module")
def client():
    _fresh_database()
    with TestClient(app) as test_client:
        yield test_client
    engine.dispose()
    if TEST_DB.exists():
        TEST_DB.unlink()


@pytest.fixture(scope="module")
def student(client):
    return login(client, "student@thantrajnana.com", "Student@123")


@pytest.fixture(scope="module")
def teacher(client):
    return login(client, "teacher@thantrajnana.com", "Teacher@123")


def certificates(client, headers):
    response = client.get(f"{API}/student/certificates", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def complete_a_course(client, headers, teacher) -> dict:
    """Has the teacher give the student a whole course, then finishes every project."""
    have = {item["course"]["id"] for item in certificates(client, headers)}
    catalog = client.get(f"{API}/teacher/projects", headers=teacher).json()
    course = next(item for item in catalog if item["id"] not in have)
    me = client.get(f"{API}/auth/me", headers=headers).json()
    given = client.post(
        f"{API}/teacher/project-assignments",
        headers=teacher,
        json={"project_ids": [project["id"] for project in course["projects"]], "student_ids": [me["id"]]},
    )
    assert given.status_code == 201, given.text
    assert course["projects"], "the demo course has no projects to finish"
    for project in course["projects"]:
        response = client.put(
            f"{API}/student/assigned-projects/{project['id']}/finished", headers=headers, json={"finished": True}
        )
        assert response.status_code == 200, response.text
    return {"id": course["id"], "projects": course["projects"]}


def test_code_helpers_accept_what_people_type():
    assert format_code("K7M4Q92WZC8X") == "K7M4-Q92W-ZC8X"
    assert normalise_code(" k7m4-q92w zc8x ") == "K7M4Q92WZC8X"
    assert len(normalise_code("K7M4-Q92W-ZC8X")) == CODE_LENGTH


def test_seeded_certificate_has_a_code_and_the_details(client, student):
    [item] = certificates(client, student)
    assert len(normalise_code(item["verification_code"])) == CODE_LENGTH
    assert item["verification_code"] == format_code(normalise_code(item["verification_code"]))  # K7M4-Q92W-ZC8X
    assert item["recipient_name"] == "Abhilash Shetty"
    assert item["course_title"] == item["course"]["title"] == "Robotics"
    assert item["verify_url"].endswith("/verify/" + item["verification_code"])


def test_a_student_can_download_the_pdf(client, student):
    [item] = certificates(client, student)
    response = client.get(f"{API}/student/certificates/{item['id']}/pdf", headers=student)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-disposition"] == f'attachment; filename="{item["course"]["slug"]}-certificate.pdf"'
    assert response.headers["cache-control"] == "private, no-store"
    assert response.content.startswith(b"%PDF")
    assert len(response.content) > 20_000  # fonts, logo and QR code are in there


def test_the_pdf_needs_the_right_student(client, student):
    [item] = certificates(client, student)
    url = f"{API}/student/certificates/{item['id']}/pdf"

    assert client.get(url).status_code == 401

    teacher = login(client, "teacher@thantrajnana.com", "Teacher@123")
    assert client.get(url, headers=teacher).status_code == 403

    registered = client.post(
        f"{API}/auth/register",
        json={"first_name": "Other", "last_name": "Pupil", "email": "other.pupil@example.com", "phone": "9000000001", "password": "a-long-password"},
    )
    assert registered.status_code in (200, 201), registered.text
    other = {"Authorization": f"Bearer {registered.json()['access_token']}"}
    # Somebody else's certificate looks exactly like one that does not exist.
    assert client.get(url, headers=other).status_code == 404

    assert client.get(f"{API}/student/certificates/not-an-id/pdf", headers=student).status_code == 422


def test_anyone_can_verify_with_the_code_and_sees_only_whats_printed(client, student):
    [item] = certificates(client, student)
    code = normalise_code(item["verification_code"])
    for typed in (format_code(code), code, format_code(code).lower(), f" {format_code(code)} "):
        response = client.get(f"{API}/certificates/verify/{typed.strip()}")  # no login
        assert response.status_code == 200, typed
    body = response.json()
    assert body == {
        "valid": True,
        "certificate_number": item["certificate_number"],
        "recipient_name": "Abhilash Shetty",
        "course_title": item["course_title"],
        "project_count": 10,
        "issued_at": body["issued_at"],
    }


@pytest.mark.parametrize("code", ["AAAA-BBBB-CCCC", "K7M4", "x" * 40, "!!!!", "0000-0000-0000"])
def test_unknown_codes_are_not_found(client, code):
    response = client.get(f"{API}/certificates/verify/{code}")
    assert response.status_code == 404
    assert response.json()["detail"] == "We could not find a certificate with that code."


def test_the_certificate_number_alone_cannot_verify(client, student):
    [item] = certificates(client, student)
    assert client.get(f"{API}/certificates/verify/{item['certificate_number']}").status_code == 404


def test_finishing_a_course_issues_one_certificate_with_a_random_code(client, student, teacher):
    before = certificates(client, student)
    course = complete_a_course(client, student, teacher)
    after = certificates(client, student)
    assert len(after) == len(before) + 1
    issued = next(item for item in after if item["course"]["id"] == course["id"])
    assert issued["certificate_number"].startswith("TJ-")
    assert len(normalise_code(issued["verification_code"])) == CODE_LENGTH
    assert issued["verification_code"] not in {item["verification_code"] for item in before}
    # What it says it was for is what the student did.
    shown = client.get(f"{API}/certificates/verify/{issued['verification_code']}").json()
    assert shown["project_count"] == len(course["projects"])

    # Finishing the last project again must not issue a second one.
    last = course["projects"][-1]["id"]
    client.put(f"{API}/student/assigned-projects/{last}/finished", headers=student, json={"finished": True})
    assert len(certificates(client, student)) == len(after)


def test_a_certificate_keeps_the_name_and_title_it_was_issued_with(client, student):
    issued = certificates(client, student)[0]
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == "student@thantrajnana.com"))
        course = db.get(Course, issued["course"]["id"])
        owner.first_name, course.title = "Renamed", "A Different Course Title"
        db.commit()
    try:
        again = next(item for item in certificates(client, student) if item["id"] == issued["id"])
        assert again["recipient_name"] == issued["recipient_name"] == "Abhilash Shetty"
        assert again["course_title"] == issued["course_title"]
        assert client.get(f"{API}/certificates/verify/{issued['verification_code']}").json()["course_title"] == issued["course_title"]
    finally:
        with SessionLocal() as db:
            db.scalar(select(User).where(User.email == "student@thantrajnana.com")).first_name = "Abhilash"
            db.get(Course, issued["course"]["id"]).title = issued["course"]["title"]
            db.commit()


def test_issuing_twice_gives_back_the_same_certificate(client):
    with SessionLocal() as db:
        owner = db.scalar(select(User).where(User.email == "student@thantrajnana.com"))
        course = db.scalar(select(Course))
        first = issue_certificate(db, owner, course)
        second = issue_certificate(db, owner, course)
        assert first.id == second.id
        assert db.query(Certificate).filter_by(student_id=owner.id, course_id=course.id).count() == 1
        db.commit()


def test_certificates_from_before_the_codes_existed_are_completed_not_renumbered(client, student):
    [first, *_] = certificates(client, student)
    with SessionLocal() as db:
        row = db.get(Certificate, first["id"])
        row.verification_code = row.recipient_name = row.course_title = row.project_count = None
        db.commit()
        assert complete_missing_details(db) == 1
        db.refresh(row)
        assert len(row.verification_code) == CODE_LENGTH
        assert row.recipient_name == "Abhilash Shetty"
        assert row.course_title == first["course"]["title"]
        assert row.project_count == db.query(Project).filter_by(course_id=row.course_id).count()
        assert row.certificate_number == first["certificate_number"]  # what was printed stays valid
        assert complete_missing_details(db) == 0  # and running it again changes nothing


def test_an_older_database_is_upgraded_in_place():
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE certificates (id VARCHAR(36) PRIMARY KEY, student_id VARCHAR(36), "
                "course_id VARCHAR(36), certificate_number VARCHAR(80), issued_at TIMESTAMP)"
            )
        )
        connection.execute(text("INSERT INTO certificates VALUES ('c1', 's1', 'k1', 'TJ-2026-OLD', '2026-12-01 10:00:00')"))

    applied = run_additive_migrations(engine)
    assert any("verification_code" in statement for statement in applied)
    columns = {column["name"] for column in inspect(engine).get_columns("certificates")}
    assert {"verification_code", "recipient_name", "course_title", "project_count"} <= columns
    unique = {index["name"] for index in inspect(engine).get_indexes("certificates") if index["unique"]}
    assert "ix_certificates_verification_code" in unique
    with engine.connect() as connection:
        assert connection.execute(text("SELECT certificate_number FROM certificates")).scalar() == "TJ-2026-OLD"

    assert run_additive_migrations(engine) == []  # a second start does nothing
