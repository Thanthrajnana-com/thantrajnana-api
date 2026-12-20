"""Builds the project screens' data: what a student sees of each project."""

from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.learning.catalog import CATALOG
from app.learning.service import (
    PASS_PERCENT,
    assigned_due_dates,
    assigned_project_ids,
    is_complete,
    project_status,
)
from app.models import Course, Project, ProjectProgress, QuizQuestion, User
from app.schemas import AssignedProjectDetail, AssignedProjectItem, QuizQuestionPublic

_COURSE_ORDER = {definition.slug: index for index, definition in enumerate(CATALOG)}


def course_rank(course: Course) -> tuple[int, str]:
    """Robotics, IoT, Automation, Web Development; anything else after, by title."""
    return (_COURSE_ORDER.get(course.slug, len(_COURSE_ORDER)), course.title)


def question_counts(db: Session, project_ids: list[str]) -> dict[str, int]:
    if not project_ids:
        return {}
    rows = db.execute(
        select(QuizQuestion.project_id, func.count(QuizQuestion.id))
        .where(QuizQuestion.project_id.in_(project_ids))
        .group_by(QuizQuestion.project_id)
    )
    return {project_id: count for project_id, count in rows}


def _item(project: Project, progress: ProjectProgress | None, quiz_size: int, due_at) -> dict:
    has_quiz = quiz_size > 0
    return {
        "id": project.id,
        "course_id": project.course_id,
        "course_title": project.course.title,
        "course_accent": project.course.accent,
        "title": project.title,
        "description": project.description or "",
        "section": project.section,
        "section_tools": project.section_tools,
        "order_no": project.order_no,
        "status": project_status(progress, has_quiz),
        "finished": bool(progress and progress.finished_at),
        "has_quiz": has_quiz,
        "quiz_passed": bool(progress and progress.quiz_passed_at),
        "quiz_best_percent": progress.quiz_best_percent if progress else None,
        "has_video": bool(project.video_url),
        "has_notebook": bool(project.notebook and project.notebook.strip()),
        "due_at": due_at,
    }


def assigned_items(db: Session, student: User) -> list[AssignedProjectItem]:
    """Every project the student's teacher gave them, in course then project order."""
    ids = assigned_project_ids(db, student)
    if not ids:
        return []
    projects = list(
        db.scalars(
            select(Project)
            .where(Project.id.in_(ids), Project.is_published.is_(True))
            .options(selectinload(Project.course))
        )
    )
    progress = {
        row.project_id: row
        for row in db.scalars(
            select(ProjectProgress).where(
                ProjectProgress.student_id == student.id, ProjectProgress.project_id.in_(ids)
            )
        )
    }
    sizes = question_counts(db, [project.id for project in projects])
    due = assigned_due_dates(db, student)
    projects.sort(key=lambda project: (course_rank(project.course), project.order_no))
    return [
        AssignedProjectItem(**_item(project, progress.get(project.id), sizes.get(project.id, 0), due.get(project.id)))
        for project in projects
    ]


def assigned_detail(db: Session, student: User, project_id: str) -> AssignedProjectDetail | None:
    """The full project screen, or None if the teacher has not given it to the student."""
    if project_id not in assigned_project_ids(db, student):
        return None
    project = db.scalar(
        select(Project)
        .where(Project.id == project_id, Project.is_published.is_(True))
        .options(selectinload(Project.course), selectinload(Project.questions))
    )
    if project is None:
        return None
    progress = db.scalar(
        select(ProjectProgress).where(
            ProjectProgress.student_id == student.id, ProjectProgress.project_id == project.id
        )
    )
    return AssignedProjectDetail(
        **_item(project, progress, len(project.questions), assigned_due_dates(db, student).get(project.id)),
        video_url=project.video_url or None,
        notebook=project.notebook if project.notebook and project.notebook.strip() else None,
        questions=[
            QuizQuestionPublic(id=question.id, question=question.question, options=list(question.options))
            for question in project.questions
        ],
        pass_percent=PASS_PERCENT,
    )


__all__ = ["assigned_detail", "assigned_items", "course_rank", "is_complete", "question_counts"]
