import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["DATABASE_URL"] = "sqlite:///./thantrajnana_test.db"
os.environ["SECRET_KEY"] = "test-secret-key-with-at-least-32-characters"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, func, select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app.core.security import hash_password  # noqa: E402
from app.db.database import Base, SessionLocal, engine  # noqa: E402
from app.learning.catalog import CATALOG, install_catalog  # noqa: E402
from app.learning.service import PASS_PERCENT, normalise_teacher_code  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Certificate, Course, Enrollment, Project, QuizQuestion, User  # noqa: E402

TEST_DB = Path("thantrajnana_test.db")
API = "/api/v1"


def login(client, email, password):
    response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]


_counter = iter(range(1, 10_000))


def new_student(client):
    """A student who has just signed up: no teacher, so nothing to see."""
    n = next(_counter)
    response = client.post(
        f"{API}/auth/register",
        json={"first_name": "Pupil", "last_name": f"Number{n}", "email": f"pupil{n}@example.com", "phone": f"98{n:08d}", "password": "a-long-password"},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body["user"]


def new_teacher(client):
    """A second teacher, made straight in the database (there is no sign-up for teachers)."""
    n = next(_counter)
    with SessionLocal() as db:
        from app.learning.service import give_teacher_code

        teacher = User(
            first_name="Other", last_name=f"Teacher{n}", email=f"teacher{n}@example.com",
            password_hash=hash_password("Teacher@456"), role="TEACHER", avatar_initials="OT",
        )
        db.add(teacher)
        db.flush()
        give_teacher_code(db, teacher)
        db.commit()
        email = teacher.email
    return login(client, email, "Teacher@456")


def _fresh_database():
    """Starts from empty tables, whichever database file this run of the suite is using.

    The test files share one process and so one engine; deleting a file name here
    would not reset it.
    """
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
def teacher(client):
    return login(client, "teacher@thantrajnana.com", "Teacher@123")


@pytest.fixture(scope="module")
def projects(client, teacher):
    """slug of course -> list of its projects, as the teacher's catalog shows them."""
    catalog = client.get(f"{API}/teacher/projects", headers=teacher[0]).json()
    return {course["title"]: course["projects"] for course in catalog}


def join(client, student, teacher_user):
    response = client.put(f"{API}/student/teacher", headers=student[0], json={"teacher_code": teacher_user["teacher_code"]})
    assert response.status_code == 200, response.text
    return response.json()


def give(client, teacher, project_ids, student_ids=(), group_ids=(), due_at=None):
    return client.post(
        f"{API}/teacher/project-assignments",
        headers=teacher[0],
        json={"project_ids": list(project_ids), "student_ids": list(student_ids), "group_ids": list(group_ids), "due_at": due_at},
    )


def mine(client, student):
    response = client.get(f"{API}/student/assigned-projects", headers=student[0])
    assert response.status_code == 200, response.text
    return response.json()


def finish(client, student, project_id, finished=True):
    response = client.put(
        f"{API}/student/assigned-projects/{project_id}/finished", headers=student[0], json={"finished": finished}
    )
    assert response.status_code == 200, response.text
    return response.json()


def add_quiz(project_id, questions=5, correct_index=1):
    with SessionLocal() as db:
        for number in range(1, questions + 1):
            db.add(
                QuizQuestion(
                    project_id=project_id, order_no=number, question=f"Question {number}?",
                    options=["wrong", "right", "also wrong"], correct_index=correct_index,
                    explanation=f"Because {number}.",
                )
            )
        db.commit()
        return [q.id for q in db.scalars(select(QuizQuestion).where(QuizQuestion.project_id == project_id).order_by(QuizQuestion.order_no))]


# -- The catalog -------------------------------------------------------------


def test_the_four_courses_and_45_projects_are_there(client, projects):
    assert {title: len(items) for title, items in projects.items()} == {
        "Robotics": 10, "IoT": 7, "Automation": 10, "Web Development": 18,
    }
    assert list(projects) == ["Robotics", "IoT", "Automation", "Web Development"]  # the order they were listed in
    web = projects["Web Development"]
    sections = [(p["section"], p["section_tools"]) for p in web]
    assert sections.count(("Beginner", "HTML + CSS")) == 5
    assert sections.count(("Intermediate", "HTML + CSS + JavaScript")) == 7
    assert sections.count(("Advanced", "HTML + CSS + JavaScript + APIs")) == 6
    assert "Automation Irrigation System" in {p["title"] for p in projects["IoT"]}  # the typo in the list is fixed
    weather = next(p for p in web if p["title"] == "Weather Application")
    assert weather["description"] == "Display temperature, humidity, and weather conditions using a weather API."


def test_the_old_placeholder_courses_are_gone(client):
    slugs = {course["slug"] for course in client.get(f"{API}/courses").json()}
    assert slugs == {"robotics", "iot", "automation", "web-development"}


def test_the_public_course_page_shows_only_a_preview_of_the_projects(client):
    detail = client.get(f"{API}/courses/web-development").json()
    assert "modules" not in detail
    assert [p["order_no"] for p in detail["projects"]] == [1, 2, 3]
    assert detail["project_count"] == 18
    assert [(s["title"], s["tools"], s["project_count"]) for s in detail["sections"]] == [
        ("Beginner", "HTML + CSS", 5),
        ("Intermediate", "HTML + CSS + JavaScript", 7),
        ("Advanced", "HTML + CSS + JavaScript + APIs", 6),
    ]
    robotics = client.get(f"{API}/courses/robotics").json()
    assert len(robotics["projects"]) == 3
    assert [(s["title"], s["project_count"]) for s in robotics["sections"]] == [(None, robotics["project_count"])]
    assert client.get(f"{API}/courses/nope").status_code == 404


def test_every_project_of_a_course_is_only_for_students_enrolled_in_it(client):
    everything = f"{API}/courses/web-development/projects"
    assert client.get(everything).status_code == 401

    student = new_student(client)
    refused = client.get(everything, headers=student[0])
    assert refused.status_code == 403
    assert refused.json()["detail"] == "Enroll in this course to see all of its projects"

    course_id = client.get(f"{API}/courses/web-development").json()["id"]
    assert client.post(f"{API}/orders/checkout", headers=student[0], json={"course_id": course_id}).status_code == 201
    listed = client.get(everything, headers=student[0])
    assert listed.status_code == 200
    assert [p["order_no"] for p in listed.json()] == list(range(1, 19))
    # Enrolling in one course does not open another.
    assert client.get(f"{API}/courses/robotics/projects", headers=student[0]).status_code == 403
    assert client.get(f"{API}/courses/nope/projects", headers=student[0]).status_code == 404


def test_a_student_given_projects_by_a_teacher_sees_all_of_that_course(client, projects):
    other = new_teacher(client)  # not the demo teacher, whose class another test counts
    student = new_student(client)
    join(client, student, other[1])
    assert client.get(f"{API}/courses/iot/projects", headers=student[0]).status_code == 403
    assert give(client, other, [projects["IoT"][0]["id"]], student_ids=[student[1]["id"]]).status_code == 201
    listed = client.get(f"{API}/courses/iot/projects", headers=student[0])
    assert listed.status_code == 200
    assert len(listed.json()) == len(projects["IoT"])
    assert client.get(f"{API}/courses/automation/projects", headers=student[0]).status_code == 403


def test_installing_the_catalog_twice_changes_nothing_and_keeps_loaded_content(client):
    with SessionLocal() as db:
        project = db.scalar(select(Project).where(Project.title == "Line Following Robot"))
        project.video_url = "https://www.youtube.com/watch?v=abc"
        project.notebook = "Step one."
        db.commit()
        result = install_catalog(db)
        db.commit()
        assert result["projects_created"] == 0 and result["courses_renamed"] == 0
        db.refresh(project)
        assert project.video_url == "https://www.youtube.com/watch?v=abc" and project.notebook == "Step one."
        assert db.scalar(select(func.count(Project.id))) == 45
        project.video_url = project.notebook = None
        db.commit()


def test_an_older_database_with_lessons_is_moved_over_in_place():
    old = create_engine("sqlite://")
    Base.metadata.create_all(old)
    with old.begin() as connection:
        for statement in (
            "CREATE TABLE course_modules (id VARCHAR(36) PRIMARY KEY, course_id VARCHAR(36), title VARCHAR(200))",
            "CREATE TABLE lessons (id VARCHAR(36) PRIMARY KEY, module_id VARCHAR(36), title VARCHAR(200))",
            "CREATE TABLE lesson_progress (id VARCHAR(36) PRIMARY KEY, student_id VARCHAR(36), lesson_id VARCHAR(36))",
            "INSERT INTO course_modules VALUES ('m1', 'c1', 'Foundations')",
            "INSERT INTO lessons VALUES ('l1', 'm1', 'Course orientation')",
            "INSERT INTO lesson_progress VALUES ('p1', 's1', 'l1')",
        ):
            connection.execute(text(statement))
    with Session(old) as db:
        db.add(Course(id="00000000-0000-0000-0000-0000000000c1", title="Robotics with Arduino", slug="robotics-with-arduino",
                      category="Robotics", description="old", platform_type="ROBOTICS_BUILDER", price=0))
        db.commit()
        result = install_catalog(db)
        db.commit()
        assert result["courses_renamed"] == 1 and result["lesson_rows_retired"] == 3
        course = db.scalar(select(Course).where(Course.id == "00000000-0000-0000-0000-0000000000c1"))
        assert (course.slug, course.title) == ("robotics", "Robotics")  # same course, so students and certificates stay with it
        assert db.scalar(select(func.count(Project.id)).where(Project.course_id == course.id)) == 10
        for table in ("lessons", "course_modules", "lesson_progress"):
            assert db.execute(text(f"SELECT COUNT(*) FROM {table}")).scalar() == 0
        assert install_catalog(db)["lesson_rows_retired"] == 0


# -- The demo class (first, before the other tests add students and groups) ----


def test_the_demo_accounts_come_with_a_class(client, teacher):
    stats = client.get(f"{API}/teacher/dashboard", headers=teacher[0]).json()["stats"]
    assert (stats["total_groups"], stats["total_students"], stats["projects_assigned"]) == (2, 7, 20)
    groups = {g["name"]: g for g in client.get(f"{API}/teacher/groups", headers=teacher[0]).json()}
    assert groups["Robotics club"]["member_count"] == 4 and groups["Robotics club"]["project_count"] == 10
    demo = login(client, "student@thantrajnana.com", "Student@123")
    titles = {p["course_title"] for p in mine(client, demo)}
    assert titles == {"Robotics", "Web Development", "IoT"}
    assert client.get(f"{API}/student/teacher", headers=demo[0]).json()["teacher"]["name"] == "Prathiksha Shetty"
    with SessionLocal() as db:
        assert db.scalar(select(func.count(Certificate.id)).where(Certificate.course_title == "Robotics")) == 1
        robotics = db.scalar(select(Enrollment).join(Course).where(Course.slug == "robotics", Enrollment.progress_percent == 100))
        assert robotics is not None and robotics.completed_projects == 10
    assert sum(len(c.projects) for c in CATALOG) == 45


# -- Teacher IDs -------------------------------------------------------------


def test_teachers_have_an_id_and_students_do_not(client, teacher):
    _, user = teacher
    assert user["teacher_code"].startswith("T-") and len(user["teacher_code"]) == 8
    assert new_student(client)[1]["teacher_code"] is None


@pytest.mark.parametrize("typed", ["T-B2C86M", "t-b2c86m", " T B2C86M ", "tb2c86m", "b2c86m"])
def test_the_id_is_forgiving_about_how_it_is_typed(typed):
    assert normalise_teacher_code(typed) == "T-B2C86M"


@pytest.mark.parametrize("typed", ["", "T-123", "T-B2C86M9", "T-0O1ILL", "!!!!!!"])
def test_things_that_cannot_be_an_id_are_refused(typed):
    assert normalise_teacher_code(typed) is None


def test_a_new_student_sees_no_projects_until_a_teacher_gives_them(client, teacher, projects):
    student = new_student(client)
    assert mine(client, student) == []
    assert client.get(f"{API}/student/teacher", headers=student[0]).json() == {"teacher": None}
    assert client.get(f"{API}/student/courses", headers=student[0]).json() == []
    # Joining a teacher alone does not give projects either.
    join(client, student, teacher[1])
    assert mine(client, student) == []


def test_a_wrong_id_is_not_found_and_changes_nothing(client, teacher):
    student = new_student(client)
    for typed in ("T-ZZZZZZ", "nonsense", "T-0000000"):
        response = client.put(f"{API}/student/teacher", headers=student[0], json={"teacher_code": typed})
        assert response.status_code == 404
        assert "could not find a teacher" in response.json()["detail"]
    assert client.get(f"{API}/student/teacher", headers=student[0]).json() == {"teacher": None}


def test_joining_shows_the_teacher_and_the_teacher_sees_the_student(client, teacher):
    student = new_student(client)
    before = len(client.get(f"{API}/teacher/students", headers=teacher[0]).json())
    body = join(client, student, teacher[1])
    assert body["teacher"]["name"] == "Prathiksha Shetty"
    assert body["teacher"]["teacher_code"] == teacher[1]["teacher_code"]
    class_list = client.get(f"{API}/teacher/students", headers=teacher[0]).json()
    assert len(class_list) == before + 1
    me = next(item for item in class_list if item["id"] == student[1]["id"])
    assert me["assigned_projects"] == 0 and me["progress_percent"] == 0 and me["group_names"] == []
    dashboard = client.get(f"{API}/teacher/dashboard", headers=teacher[0]).json()
    assert dashboard["stats"]["total_students"] == len(class_list)
    # Typing it again is harmless and keeps the original join date.
    again = join(client, student, teacher[1])
    assert again["teacher"]["linked_at"].rstrip("Z") == body["teacher"]["linked_at"].rstrip("Z")


def test_a_teacher_only_sees_their_own_students(client, teacher):
    other = new_teacher(client)
    student = new_student(client)
    join(client, student, other[1])
    assert student[1]["id"] not in {s["id"] for s in client.get(f"{API}/teacher/students", headers=teacher[0]).json()}
    assert [s["id"] for s in client.get(f"{API}/teacher/students", headers=other[0]).json()] == [student[1]["id"]]
    assert client.get(f"{API}/teacher/students/{student[1]['id']}", headers=teacher[0]).status_code == 404


def test_switching_teacher_takes_the_old_teachers_projects_and_groups_away(client, teacher, projects):
    first = new_teacher(client)
    second = new_teacher(client)
    student = new_student(client)
    join(client, student, first[1])
    group = client.post(f"{API}/teacher/groups", headers=first[0], json={"name": "Team", "student_ids": [student[1]["id"]]}).json()
    assert give(client, first, [projects["IoT"][0]["id"]], group_ids=[group["id"]]).status_code == 201
    assert give(client, first, [projects["IoT"][1]["id"]], student_ids=[student[1]["id"]]).status_code == 201
    assert len(mine(client, student)) == 2

    join(client, student, second[1])
    assert mine(client, student) == []
    assert client.get(f"{API}/teacher/students", headers=first[0]).json() == []
    assert client.get(f"{API}/teacher/groups", headers=first[0]).json()[0]["member_count"] == 0
    assert [s["id"] for s in client.get(f"{API}/teacher/students", headers=second[0]).json()] == [student[1]["id"]]

    left = client.delete(f"{API}/student/teacher", headers=student[0])
    assert left.status_code == 200 and left.json() == {"teacher": None}
    assert client.get(f"{API}/teacher/students", headers=second[0]).json() == []

    # Coming back to the first teacher starts clean: the old group and personal projects stay gone.
    join(client, student, first[1])
    assert mine(client, student) == []
    assert client.get(f"{API}/teacher/groups", headers=first[0]).json()[0]["member_count"] == 0


def test_a_teacher_cannot_join_a_teacher_and_students_cannot_use_teacher_routes(client, teacher):
    student = new_student(client)
    assert client.put(f"{API}/student/teacher", headers=teacher[0], json={"teacher_code": teacher[1]["teacher_code"]}).status_code == 403
    for path in ("students", "groups", "projects", "project-assignments"):
        assert client.get(f"{API}/teacher/{path}", headers=student[0]).status_code == 403
    assert client.get(f"{API}/student/assigned-projects", headers=teacher[0]).status_code == 403
    assert client.get(f"{API}/teacher/groups").status_code == 401


# -- Groups ------------------------------------------------------------------


def test_a_teacher_makes_and_changes_a_group(client, teacher):
    a, b = new_student(client), new_student(client)
    join(client, a, teacher[1])
    join(client, b, teacher[1])
    made = client.post(
        f"{API}/teacher/groups", headers=teacher[0],
        json={"name": "  Evening   batch ", "description": "Thursdays", "student_ids": [a[1]["id"]]},
    )
    assert made.status_code == 201, made.text
    group = made.json()
    assert group["name"] == "Evening batch" and group["member_count"] == 1 and group["members"][0]["email"] == a[1]["email"]

    assert client.post(f"{API}/teacher/groups", headers=teacher[0], json={"name": "Evening batch"}).status_code == 409
    # the same name in other letters, or with extra spaces, is the same name to a teacher
    assert client.post(f"{API}/teacher/groups", headers=teacher[0], json={"name": "evening  BATCH"}).status_code == 409

    changed = client.patch(f"{API}/teacher/groups/{group['id']}", headers=teacher[0],
                           json={"name": "Night batch", "student_ids": [b[1]["id"]]}).json()
    assert changed["name"] == "Night batch" and [m["id"] for m in changed["members"]] == [b[1]["id"]]
    student_row = next(s for s in client.get(f"{API}/teacher/students", headers=teacher[0]).json() if s["id"] == b[1]["id"])
    assert student_row["group_names"] == ["Night batch"]

    assert client.patch(f"{API}/teacher/groups/{group['id']}", headers=teacher[0], json={"description": "Fridays"}).json()["member_count"] == 1
    assert client.delete(f"{API}/teacher/groups/{group['id']}", headers=teacher[0]).status_code == 204
    assert group["id"] not in {g["id"] for g in client.get(f"{API}/teacher/groups", headers=teacher[0]).json()}


def test_groups_only_take_the_teachers_own_students_and_belong_to_one_teacher(client, teacher):
    mine_student, stranger = new_student(client), new_student(client)
    join(client, mine_student, teacher[1])
    refused = client.post(f"{API}/teacher/groups", headers=teacher[0], json={"name": "Mixed", "student_ids": [stranger[1]["id"]]})
    assert refused.status_code == 422
    assert client.post(f"{API}/teacher/groups", headers=teacher[0], json={"name": "Mixed", "student_ids": ["not-an-id"]}).status_code == 422

    other = new_teacher(client)
    group = client.post(f"{API}/teacher/groups", headers=teacher[0], json={"name": "Private"}).json()
    assert client.patch(f"{API}/teacher/groups/{group['id']}", headers=other[0], json={"name": "Stolen"}).status_code == 404
    assert client.delete(f"{API}/teacher/groups/{group['id']}", headers=other[0]).status_code == 404
    assert client.get(f"{API}/teacher/groups", headers=other[0]).json() == []
    # Two teachers may both have a group with the same name.
    assert client.post(f"{API}/teacher/groups", headers=other[0], json={"name": "Private"}).status_code == 201


# -- Giving projects ---------------------------------------------------------


def test_a_project_given_to_one_student_shows_for_that_student_only(client, teacher, projects):
    a, b = new_student(client), new_student(client)
    join(client, a, teacher[1])
    join(client, b, teacher[1])
    project = projects["Robotics"][0]
    due = (datetime.now(timezone.utc) + timedelta(days=5)).isoformat()
    result = give(client, teacher, [project["id"]], student_ids=[a[1]["id"]], due_at=due)
    assert result.status_code == 201 and result.json() == {"created": 1, "already_assigned": 0, "students_reached": 1}

    [item] = mine(client, a)
    assert (item["id"], item["title"], item["course_title"], item["status"]) == (project["id"], "Defence Robot", "Robotics", "NOT_STARTED")
    assert item["due_at"] is not None and not item["has_quiz"] and not item["has_video"] and not item["has_notebook"]
    assert mine(client, b) == []
    # A project nobody gave you is exactly as missing as one that does not exist.
    assert client.get(f"{API}/student/assigned-projects/{project['id']}", headers=b[0]).status_code == 404
    assert client.put(f"{API}/student/assigned-projects/{project['id']}/finished", headers=b[0], json={"finished": True}).status_code == 404
    assert client.post(f"{API}/student/assigned-projects/{project['id']}/quiz", headers=b[0], json={"answers": {}}).status_code == 404
    assert client.get(f"{API}/student/assigned-projects/not-an-id", headers=a[0]).status_code == 404

    # Handing it over again does not double it.
    again = give(client, teacher, [project["id"]], student_ids=[a[1]["id"]])
    assert again.json()["created"] == 0 and again.json()["already_assigned"] == 1
    assert len(mine(client, a)) == 1


def test_giving_a_project_also_puts_the_student_in_its_course(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    assert client.get(f"{API}/student/courses", headers=student[0]).json() == []
    give(client, teacher, [projects["IoT"][0]["id"], projects["IoT"][1]["id"]], student_ids=[student[1]["id"]])
    [card] = client.get(f"{API}/student/courses", headers=student[0]).json()
    assert card["course"]["title"] == "IoT"
    assert (card["assigned_projects"], card["total_projects"], card["completed_projects"], card["progress_percent"]) == (2, 7, 0, 0)
    assert card["next_project"]["title"] == "Vehicle Fall Detection"
    detail = client.get(f"{API}/student/courses/{card['course']['id']}", headers=student[0]).json()
    assert [p["title"] for p in detail["projects"]] == ["Vehicle Fall Detection", "Home Automation"]  # only what was given


def test_a_group_gives_its_projects_to_members_now_and_later(client, teacher, projects):
    a, b, outsider = new_student(client), new_student(client), new_student(client)
    for s in (a, b, outsider):
        join(client, s, teacher[1])
    group = client.post(f"{API}/teacher/groups", headers=teacher[0], json={"name": f"Class {next(_counter)}", "student_ids": [a[1]["id"]]}).json()
    chosen = [projects["Automation"][0]["id"], projects["Automation"][1]["id"]]
    result = give(client, teacher, chosen, group_ids=[group["id"]])
    assert result.json() == {"created": 2, "already_assigned": 0, "students_reached": 1}
    assert len(mine(client, a)) == 2 and mine(client, b) == [] and mine(client, outsider) == []

    # Adding someone later gives them the group's projects, and their course.
    client.patch(f"{API}/teacher/groups/{group['id']}", headers=teacher[0], json={"student_ids": [a[1]["id"], b[1]["id"]]})
    assert len(mine(client, b)) == 2
    assert [c["course"]["title"] for c in client.get(f"{API}/student/courses", headers=b[0]).json()] == ["Automation"]
    # Taking someone out takes the projects back.
    client.patch(f"{API}/teacher/groups/{group['id']}", headers=teacher[0], json={"student_ids": [b[1]["id"]]})
    assert mine(client, a) == [] and len(mine(client, b)) == 2

    # The same project through a group and on their own is still one project.
    give(client, teacher, [chosen[0]], student_ids=[b[1]["id"]])
    assert len(mine(client, b)) == 2


def test_the_earliest_due_date_wins_when_given_two_ways(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    group = client.post(f"{API}/teacher/groups", headers=teacher[0], json={"name": f"Due {next(_counter)}", "student_ids": [student[1]["id"]]}).json()
    soon = datetime.now(timezone.utc) + timedelta(days=2)
    later = datetime.now(timezone.utc) + timedelta(days=9)
    project = projects["Automation"][2]["id"]
    give(client, teacher, [project], group_ids=[group["id"]], due_at=later.isoformat())
    give(client, teacher, [project], student_ids=[student[1]["id"]], due_at=soon.isoformat())
    [item] = mine(client, student)
    assert datetime.fromisoformat(item["due_at"]).replace(tzinfo=timezone.utc).date() == soon.date()


def test_bad_requests_to_give_projects(client, teacher, projects):
    mine_student, stranger = new_student(client), new_student(client)
    join(client, mine_student, teacher[1])
    project = projects["Robotics"][1]["id"]
    assert give(client, teacher, [project]).status_code == 422  # nobody chosen
    assert client.post(f"{API}/teacher/project-assignments", headers=teacher[0], json={"project_ids": [], "student_ids": [mine_student[1]["id"]]}).status_code == 422
    assert give(client, teacher, [project], student_ids=[stranger[1]["id"]]).status_code == 422  # not joined
    assert give(client, teacher, [project], student_ids=["nope"]).status_code == 422
    assert give(client, teacher, ["00000000-0000-0000-0000-000000000000"], student_ids=[mine_student[1]["id"]]).status_code == 404
    other = new_teacher(client)
    foreign = client.post(f"{API}/teacher/groups", headers=other[0], json={"name": "Theirs"}).json()
    assert give(client, teacher, [project], group_ids=[foreign["id"]]).status_code == 422
    assert mine(client, mine_student) == []  # nothing half-done


def test_taking_a_project_back_keeps_what_the_student_did(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    project = projects["Robotics"][2]["id"]
    give(client, teacher, [project], student_ids=[student[1]["id"]])
    finish(client, student, project)
    row = next(a for a in client.get(f"{API}/teacher/project-assignments", headers=teacher[0]).json() if a["target_id"] == student[1]["id"])
    assert (row["target_type"], row["project_title"], row["student_count"], row["completed_count"]) == ("STUDENT", "AI Robot", 1, 1)

    assert client.delete(f"{API}/teacher/project-assignments/{row['id']}", headers=teacher[0]).status_code == 204
    assert mine(client, student) == []
    give(client, teacher, [project], student_ids=[student[1]["id"]])  # given again: the work is still there
    assert mine(client, student)[0]["status"] == "COMPLETED"
    other = new_teacher(client)
    assert client.delete(f"{API}/teacher/project-assignments/{row['id']}", headers=other[0]).status_code == 404


def test_the_teacher_sees_how_many_students_have_each_project(client, teacher, projects):
    a, b = new_student(client), new_student(client)
    join(client, a, teacher[1])
    join(client, b, teacher[1])
    group = client.post(f"{API}/teacher/groups", headers=teacher[0], json={"name": f"Count {next(_counter)}", "student_ids": [b[1]["id"]]}).json()
    target = projects["Web Development"][5]["id"]

    def reach():
        catalog = client.get(f"{API}/teacher/projects", headers=teacher[0]).json()
        return next(p for c in catalog for p in c["projects"] if p["id"] == target)["student_count"]

    start = reach()
    give(client, teacher, [target], student_ids=[a[1]["id"]], group_ids=[group["id"]])
    assert reach() == start + 2
    group_row = next(g for g in client.get(f"{API}/teacher/groups", headers=teacher[0]).json() if g["id"] == group["id"])
    assert group_row["project_count"] == 1


# -- Finishing projects and quizzes -----------------------------------------


def test_a_project_without_a_quiz_is_done_when_the_student_says_so(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    project = projects["Robotics"][3]["id"]
    give(client, teacher, [project], student_ids=[student[1]["id"]])

    done = finish(client, student, project)
    assert done["project"]["status"] == "COMPLETED" and done["project"]["finished"] and not done["certificate_earned"]
    undone = finish(client, student, project, finished=False)
    assert undone["project"]["status"] == "NOT_STARTED" and not undone["project"]["finished"]
    card = client.get(f"{API}/student/courses", headers=student[0]).json()[0]
    assert card["completed_projects"] == 0
    finish(client, student, project)
    card = client.get(f"{API}/student/courses", headers=student[0]).json()[0]
    assert (card["completed_projects"], card["progress_percent"]) == (1, 10)  # one of ten


def test_a_quiz_needs_the_pass_mark_and_the_student_may_try_again(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    project = projects["Robotics"][4]["id"]
    give(client, teacher, [project], student_ids=[student[1]["id"]])
    question_ids = add_quiz(project, questions=5, correct_index=1)

    detail = client.get(f"{API}/student/assigned-projects/{project}", headers=student[0]).json()
    assert detail["has_quiz"] and detail["pass_percent"] == PASS_PERCENT == 60
    assert len(detail["questions"]) == 5
    assert set(detail["questions"][0]) == {"id", "question", "options"}  # the answer is not sent
    assert "correct_index" not in str(detail) and "Because" not in str(detail)

    def attempt(right):
        answers = {qid: (1 if index < right else 0) for index, qid in enumerate(question_ids)}
        response = client.post(f"{API}/student/assigned-projects/{project}/quiz", headers=student[0], json={"answers": answers})
        assert response.status_code == 200, response.text
        return response.json()

    # Marked finished but no quiz yet: not done.
    assert finish(client, student, project)["project"]["status"] == "IN_PROGRESS"

    failed = attempt(2)  # 40%
    assert (failed["correct"], failed["total"], failed["percent"], failed["passed"]) == (2, 5, 40, False)
    assert failed["project"]["status"] == "IN_PROGRESS" and failed["project"]["quiz_best_percent"] == 40
    assert [r["correct"] for r in failed["results"]] == [True, True, False, False, False]
    assert failed["results"][2]["explanation"] == "Because 3."
    assert "correct_index" not in str(failed)

    passed = attempt(3)  # exactly 60% is a pass
    assert (passed["percent"], passed["passed"]) == (60, True)
    assert passed["project"]["status"] == "COMPLETED" and passed["project"]["quiz_passed"]

    worse = attempt(0)  # a bad try later does not undo a pass or lower the best score
    assert worse["passed"] is False and worse["project"]["quiz_best_percent"] == 60
    assert worse["project"]["status"] == "COMPLETED"


def test_passing_the_quiz_alone_is_not_enough(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    project = projects["Robotics"][5]["id"]
    give(client, teacher, [project], student_ids=[student[1]["id"]])
    ids = add_quiz(project, questions=2)
    result = client.post(f"{API}/student/assigned-projects/{project}/quiz", headers=student[0], json={"answers": {i: 1 for i in ids}}).json()
    assert result["passed"] and result["project"]["status"] == "IN_PROGRESS"  # still has to say it is built
    assert finish(client, student, project)["project"]["status"] == "COMPLETED"
    assert finish(client, student, project, finished=False)["project"]["status"] == "IN_PROGRESS"


def test_unanswered_and_unknown_questions_count_as_wrong(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    project = projects["Robotics"][6]["id"]
    give(client, teacher, [project], student_ids=[student[1]["id"]])
    ids = add_quiz(project, questions=3)
    result = client.post(
        f"{API}/student/assigned-projects/{project}/quiz", headers=student[0],
        json={"answers": {ids[0]: 1, "made-up-id": 1}},
    ).json()
    assert (result["correct"], result["total"], result["passed"]) == (1, 3, False)
    assert client.post(f"{API}/student/assigned-projects/{project}/quiz", headers=student[0], json={}).json()["correct"] == 0


def test_a_quiz_that_has_not_been_written_cannot_be_taken(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    project = projects["IoT"][2]["id"]
    give(client, teacher, [project], student_ids=[student[1]["id"]])
    response = client.post(f"{API}/student/assigned-projects/{project}/quiz", headers=student[0], json={"answers": {}})
    assert response.status_code == 409 and "not ready" in response.json()["detail"]


def test_empty_content_comes_through_as_empty_and_loaded_content_shows(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    project = projects["IoT"][3]["id"]
    give(client, teacher, [project], student_ids=[student[1]["id"]])
    empty = client.get(f"{API}/student/assigned-projects/{project}", headers=student[0]).json()
    assert (empty["video_url"], empty["notebook"], empty["questions"], empty["has_quiz"]) == (None, None, [], False)

    with SessionLocal() as db:
        row = db.get(Project, project)
        row.video_url, row.notebook = "https://example.com/video", "Wire the sensor.\n\nUpload the sketch."
        db.commit()
    loaded = client.get(f"{API}/student/assigned-projects/{project}", headers=student[0]).json()
    assert loaded["video_url"] == "https://example.com/video" and loaded["has_video"] and loaded["has_notebook"]
    assert loaded["notebook"].startswith("Wire the sensor.")
    with SessionLocal() as db:
        row = db.get(Project, project)
        row.video_url = row.notebook = None
        db.commit()


def test_finishing_every_project_of_a_course_earns_the_certificate_once(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    course = projects["IoT"]
    give(client, teacher, [p["id"] for p in course], student_ids=[student[1]["id"]])
    earned = []
    for project in course:
        earned.append(finish(client, student, project["id"])["certificate_earned"])
    assert earned == [False] * 6 + [True]
    [card] = client.get(f"{API}/student/courses", headers=student[0]).json()
    assert (card["status"], card["progress_percent"], card["completed_projects"]) == ("COMPLETED", 100, 7)
    [certificate] = client.get(f"{API}/student/certificates", headers=student[0]).json()
    assert certificate["course_title"] == "IoT"
    assert client.get(f"{API}/certificates/verify/{certificate['verification_code']}").json()["project_count"] == 7
    assert finish(client, student, course[0]["id"])["certificate_earned"] is False  # not twice
    assert len(client.get(f"{API}/student/certificates", headers=student[0]).json()) == 1
    pdf = client.get(f"{API}/student/certificates/{certificate['id']}/pdf", headers=student[0])
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


def test_part_of_a_course_is_not_a_certificate(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    some = projects["Automation"][:3]
    give(client, teacher, [p["id"] for p in some], student_ids=[student[1]["id"]])
    for project in some:
        finish(client, student, project["id"])
    assert client.get(f"{API}/student/certificates", headers=student[0]).json() == []
    assert client.get(f"{API}/student/courses", headers=student[0]).json()[0]["progress_percent"] == 30


def test_the_teacher_sees_where_each_student_is(client, teacher, projects):
    student = new_student(client)
    join(client, student, teacher[1])
    one, two = projects["Robotics"][7]["id"], projects["Robotics"][8]["id"]
    give(client, teacher, [one, two], student_ids=[student[1]["id"]])
    finish(client, student, one)
    ids = add_quiz(two, questions=2)
    client.post(f"{API}/student/assigned-projects/{two}/quiz", headers=student[0], json={"answers": {ids[0]: 1, ids[1]: 0}})

    detail = client.get(f"{API}/teacher/students/{student[1]['id']}", headers=teacher[0]).json()
    assert (detail["assigned_projects"], detail["completed_projects"], detail["progress_percent"]) == (2, 1, 50)
    by_title = {p["title"]: p for p in detail["projects"]}
    assert by_title["Line Following Robot"]["status"] == "COMPLETED"
    assert by_title["Object Following Robot"]["status"] == "IN_PROGRESS"
    assert by_title["Object Following Robot"]["quiz_best_percent"] == 50 and not by_title["Object Following Robot"]["quiz_passed"]
    assert detail["last_active_at"] is not None
