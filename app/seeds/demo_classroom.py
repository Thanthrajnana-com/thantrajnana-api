"""A demo class for the demo teacher, so the dashboards have something to show.

Runs once: only when the demo teacher has no students, groups or projects yet.
Works on a brand new database and on an older one that already has the demo
accounts.
"""

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.certificates.service import issue_certificate
from app.learning.service import ensure_enrollment, give_teacher_code, refresh_enrollment
from app.models import (
    Course,
    Project,
    ProjectAssignment,
    ProjectProgress,
    StudentGroup,
    StudentGroupMember,
    User,
)

TEACHER_EMAIL = "teacher@thantrajnana.com"


def _projects(db: Session, course_slug: str) -> list[Project]:
    return list(
        db.scalars(
            select(Project).join(Course).where(Course.slug == course_slug).order_by(Project.order_no)
        )
    )


def seed_demo_classroom(db: Session) -> bool:
    teacher = db.scalar(select(User).where(User.email == TEACHER_EMAIL))
    if teacher is None:
        return False
    if (
        db.scalar(select(User.id).where(User.teacher_id == teacher.id))
        or db.scalar(select(StudentGroup.id).where(StudentGroup.teacher_id == teacher.id))
        or db.scalar(select(ProjectAssignment.id).where(ProjectAssignment.teacher_id == teacher.id))
    ):
        return False

    by_email = {
        user.email: user
        for user in db.scalars(select(User).where(User.role == "STUDENT", User.email.like("%@thantrajnana.com")))
    }
    # Found by email, which stays the same when a demo account is renamed.
    needed = [f"{name}@thantrajnana.com" for name in ("student", "aarav", "diya", "rohan", "meera", "kabir", "isha")]
    if any(email not in by_email for email in needed):
        return False
    demo, aarav, diya, rohan, meera, kabir, isha = (by_email[email] for email in needed)

    give_teacher_code(db, teacher)
    now = datetime.now(timezone.utc)

    # They joined over the last months, so the "new students" chart has a shape.
    for student, days_ago in [(demo, 150), (aarav, 118), (diya, 96), (rohan, 63), (meera, 41), (kabir, 18), (isha, 4)]:
        student.teacher_id = teacher.id
        student.teacher_linked_at = now - timedelta(days=days_ago)
    db.flush()

    robotics, iot, automation, web = (_projects(db, slug) for slug in ("robotics", "iot", "automation", "web-development"))
    beginner_web = [project for project in web if project.section == "Beginner"]

    robotics_club = StudentGroup(teacher_id=teacher.id, name="Robotics club", description="Meets on Thursdays to build robots.")
    web_team = StudentGroup(teacher_id=teacher.id, name="Web team", description="Learning to build websites.")
    db.add_all([robotics_club, web_team])
    db.flush()
    for group, members in [(robotics_club, [demo, rohan, meera, kabir]), (web_team, [demo, aarav, diya, isha])]:
        db.add_all(StudentGroupMember(group_id=group.id, student_id=member.id) for member in members)

    # Whole groups get whole sets; a few students also get projects of their own.
    for project in robotics:
        db.add(ProjectAssignment(teacher_id=teacher.id, project_id=project.id, group_id=robotics_club.id))
    for project in beginner_web:
        db.add(
            ProjectAssignment(
                teacher_id=teacher.id, project_id=project.id, group_id=web_team.id, due_at=now + timedelta(days=10)
            )
        )
    for project in iot[:3]:
        db.add(ProjectAssignment(teacher_id=teacher.id, project_id=project.id, student_id=demo.id))
    for project in (automation[1], automation[4]):
        db.add(ProjectAssignment(teacher_id=teacher.id, project_id=project.id, student_id=meera.id))
    db.flush()

    # How far each student got, in finished projects, per list of the course.
    finished = {
        demo.id: [(robotics, 10), (beginner_web, 3), (iot[:3], 1)],
        rohan.id: [(robotics, 6)],
        meera.id: [(robotics, 9), ([automation[1], automation[4]], 1)],
        kabir.id: [(robotics, 2)],
        aarav.id: [(beginner_web, 4)],
        diya.id: [(beginner_web, 5)],
        isha.id: [(beginner_web, 2)],
    }
    touched: dict[tuple[str, str], tuple[User, Course]] = {}
    users = {user.id: user for user in (demo, aarav, diya, rohan, meera, kabir, isha)}
    for student_id, parts in finished.items():
        for projects, count in parts:
            for offset, project in enumerate(projects[:count]):
                when = now - timedelta(days=count - offset + 1, hours=offset)
                db.add(ProjectProgress(student_id=student_id, project_id=project.id, finished_at=when, updated_at=when))
            if projects:
                course = db.get(Course, projects[0].course_id)
                ensure_enrollment(db, users[student_id], course.id)
                touched[(student_id, course.id)] = (users[student_id], course)
    # Everyone gets a place in the courses of the projects they were given, even with nothing done yet.
    for student, projects in [(aarav, beginner_web), (diya, beginner_web), (isha, beginner_web), (demo, beginner_web + iot[:3] + robotics)]:
        for course_id in {project.course_id for project in projects}:
            ensure_enrollment(db, student, course_id)
    for student in (rohan, meera, kabir):
        ensure_enrollment(db, student, robotics[0].course_id)
    db.flush()

    # Demo student finished all of Robotics a fortnight ago.
    robotics_course = db.get(Course, robotics[0].course_id)
    issue_certificate(db, demo, robotics_course, issued_at=now - timedelta(days=14), project_count=len(robotics))
    for student, course in touched.values():
        refresh_enrollment(db, student, course, touch=False)
    db.commit()
    return True
