"""The rules of learning by projects.

* A student sees a project only when their teacher gave it to them, directly or
  through a group. Without a teacher a student sees no projects.
* A project is complete when the student has marked it finished AND passed its
  quiz. A project whose quiz has not been written yet only needs the first.
* A course is complete, and its certificate issued, when every project in it is.
"""

import re
import secrets
from datetime import datetime, timezone
from math import floor

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.certificates.service import ALPHABET, issue_certificate
from app.models import (
    Course,
    Enrollment,
    Project,
    ProjectAssignment,
    ProjectProgress,
    QuizQuestion,
    StudentGroup,
    StudentGroupMember,
    User,
)

PASS_PERCENT = 60

TEACHER_CODE_LENGTH = 6
TEACHER_CODE_PREFIX = "T-"


# -- Teacher IDs -------------------------------------------------------------


def format_teacher_code(code: str) -> str:
    """8K3M2Q -> T-8K3M2Q."""
    return f"{TEACHER_CODE_PREFIX}{code}"


def normalise_teacher_code(raw: str) -> str | None:
    """Turns what a student typed into the stored form, or None if it cannot be one.

    "t-8k3m2q", "T8K3M2Q" and "8k3m2q" all mean T-8K3M2Q.
    """
    letters = re.sub(r"[^A-Za-z0-9]", "", raw).upper()
    if len(letters) == TEACHER_CODE_LENGTH + 1 and letters.startswith("T"):
        letters = letters[1:]
    if len(letters) != TEACHER_CODE_LENGTH or any(char not in ALPHABET for char in letters):
        return None
    return format_teacher_code(letters)


def _new_teacher_code(db: Session) -> str:
    for _ in range(30):
        code = format_teacher_code("".join(secrets.choice(ALPHABET) for _ in range(TEACHER_CODE_LENGTH)))
        if not db.scalar(select(User.id).where(User.teacher_code == code)):
            return code
    raise RuntimeError("Could not find a free teacher ID")


def give_teacher_code(db: Session, teacher: User) -> str:
    if not teacher.teacher_code:
        teacher.teacher_code = _new_teacher_code(db)
    return teacher.teacher_code


def ensure_teacher_codes(db: Session) -> int:
    """Gives every teacher without an ID one. Safe to run on every start."""
    teachers = list(db.scalars(select(User).where(User.role == "TEACHER", User.teacher_code.is_(None))))
    for teacher in teachers:
        give_teacher_code(db, teacher)
        db.flush()
    if teachers:
        db.commit()
    return len(teachers)


# -- Joining a teacher -------------------------------------------------------


def leave_teacher(db: Session, student: User) -> None:
    """Drops the student's ties to their teacher: groups and personal assignments."""
    teacher_id = student.teacher_id
    if teacher_id:
        group_ids = select(StudentGroup.id).where(StudentGroup.teacher_id == teacher_id)
        for member in db.scalars(
            select(StudentGroupMember).where(
                StudentGroupMember.student_id == student.id, StudentGroupMember.group_id.in_(group_ids)
            )
        ):
            db.delete(member)
        for assignment in db.scalars(
            select(ProjectAssignment).where(
                ProjectAssignment.teacher_id == teacher_id, ProjectAssignment.student_id == student.id
            )
        ):
            db.delete(assignment)
    student.teacher_id = None
    student.teacher_linked_at = None


# -- What a student can see --------------------------------------------------


def assigned_project_ids(db: Session, student: User) -> set[str]:
    if not student.teacher_id:
        return set()
    my_groups = select(StudentGroupMember.group_id).where(StudentGroupMember.student_id == student.id)
    rows = db.scalars(
        select(ProjectAssignment.project_id).where(
            ProjectAssignment.teacher_id == student.teacher_id,
            or_(ProjectAssignment.student_id == student.id, ProjectAssignment.group_id.in_(my_groups)),
        )
    )
    return set(rows)


def assigned_due_dates(db: Session, student: User) -> dict[str, datetime | None]:
    """project id -> the earliest due date among the ways it was given, or None."""
    if not student.teacher_id:
        return {}
    my_groups = select(StudentGroupMember.group_id).where(StudentGroupMember.student_id == student.id)
    result: dict[str, datetime | None] = {}
    for project_id, due_at in db.execute(
        select(ProjectAssignment.project_id, ProjectAssignment.due_at).where(
            ProjectAssignment.teacher_id == student.teacher_id,
            or_(ProjectAssignment.student_id == student.id, ProjectAssignment.group_id.in_(my_groups)),
        )
    ):
        if project_id not in result or (due_at and (result[project_id] is None or due_at < result[project_id])):
            result[project_id] = due_at
    return result


def student_ids_of_group(db: Session, group_id: str) -> list[str]:
    return list(db.scalars(select(StudentGroupMember.student_id).where(StudentGroupMember.group_id == group_id)))


# -- Progress ----------------------------------------------------------------


def _aware(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def is_complete(progress: ProjectProgress | None, has_quiz: bool) -> bool:
    if progress is None or progress.finished_at is None:
        return False
    return progress.quiz_passed_at is not None if has_quiz else True


def project_status(progress: ProjectProgress | None, has_quiz: bool) -> str:
    if is_complete(progress, has_quiz):
        return "COMPLETED"
    if progress is not None and (progress.finished_at is not None or progress.quiz_best_percent is not None):
        return "IN_PROGRESS"
    return "NOT_STARTED"


def get_progress(db: Session, student_id: str, project_id: str, create: bool = False) -> ProjectProgress | None:
    row = db.scalar(
        select(ProjectProgress).where(
            ProjectProgress.student_id == student_id, ProjectProgress.project_id == project_id
        )
    )
    if row is None and create:
        row = ProjectProgress(student_id=student_id, project_id=project_id)
        db.add(row)
        db.flush()
    return row


def grade_quiz(questions: list[QuizQuestion], answers: dict[str, int]) -> tuple[int, int, int, bool]:
    """Returns (correct, total, percent, passed). An unanswered question is wrong."""
    total = len(questions)
    correct = sum(1 for question in questions if answers.get(question.id) == question.correct_index)
    percent = round(correct * 100 / total) if total else 0
    return correct, total, percent, bool(total) and correct * 100 >= PASS_PERCENT * total


def ensure_enrollment(db: Session, student: User, course_id: str) -> Enrollment:
    enrollment = db.scalar(
        select(Enrollment).where(Enrollment.student_id == student.id, Enrollment.course_id == course_id)
    )
    if enrollment:
        return enrollment
    enrollment = Enrollment(student_id=student.id, course_id=course_id, status="ACTIVE")
    try:
        with db.begin_nested():
            db.add(enrollment)
            db.flush()
    except IntegrityError:
        enrollment = db.scalar(
            select(Enrollment).where(Enrollment.student_id == student.id, Enrollment.course_id == course_id)
        )
        if enrollment is None:
            raise
    return enrollment


def refresh_enrollment(db: Session, student: User, course: Course, touch: bool = True) -> Enrollment:
    """Recounts the student's finished projects in a course.

    Progress is out of every project in the course, not only the ones given so
    far, so a certificate always means the whole course.
    """
    enrollment = ensure_enrollment(db, student, course.id)
    projects = list(db.scalars(select(Project).where(Project.course_id == course.id, Project.is_published.is_(True))))
    project_ids = [project.id for project in projects]
    quizzed = set(
        db.scalars(select(QuizQuestion.project_id).where(QuizQuestion.project_id.in_(list(project_ids))).distinct())
    )
    progress = {
        row.project_id: row
        for row in db.scalars(
            select(ProjectProgress).where(
                ProjectProgress.student_id == student.id,
                ProjectProgress.project_id.in_(list(project_ids)),
            )
        )
    }
    done = sum(1 for project in projects if is_complete(progress.get(project.id), project.id in quizzed))
    enrollment.completed_projects = done
    enrollment.progress_percent = floor(done * 100 / len(projects)) if projects else 0
    enrollment.total_learning_minutes = 0
    if touch:
        enrollment.last_accessed_at = datetime.now(timezone.utc)
    if projects and done == len(projects):
        enrollment.status = "COMPLETED"
        issue_certificate(db, student, course, project_count=len(projects))
    else:
        enrollment.status = "ACTIVE"
    return enrollment


def refresh_all_enrollments(db: Session) -> int:
    """Recounts every enrollment, for after the course layout changed."""
    enrollments = list(db.scalars(select(Enrollment)))
    for enrollment in enrollments:
        refresh_enrollment(db, enrollment.student, enrollment.course, touch=False)
    return len(enrollments)
