"""What a student does with their projects: join a teacher, see what was given,
finish projects and take their quizzes."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import get_student_user
from app.db.database import get_db
from app.learning.service import (
    PASS_PERCENT,
    get_progress,
    grade_quiz,
    leave_teacher,
    normalise_teacher_code,
    refresh_enrollment,
)
from app.learning.views import assigned_detail, assigned_items
from app.models import Certificate, Project, QuizAttempt, User
from app.schemas import (
    AssignedProjectDetail,
    AssignedProjectItem,
    FinishProjectRequest,
    FinishResult,
    JoinTeacherRequest,
    QuizQuestionResult,
    QuizResult,
    QuizSubmitRequest,
    StudentTeacherResponse,
    TeacherInfo,
)

router = APIRouter(prefix="/student", tags=["Student Dashboard"])


def _teacher_response(db: Session, student: User) -> StudentTeacherResponse:
    teacher = db.get(User, student.teacher_id) if student.teacher_id else None
    if teacher is None:
        return StudentTeacherResponse(teacher=None)
    return StudentTeacherResponse(
        teacher=TeacherInfo(
            name=f"{teacher.first_name} {teacher.last_name}".strip(),
            teacher_code=teacher.teacher_code or "",
            linked_at=student.teacher_linked_at,
        )
    )


@router.get("/teacher", response_model=StudentTeacherResponse)
def my_teacher(current_user: User = Depends(get_student_user), db: Session = Depends(get_db)):
    return _teacher_response(db, current_user)


@router.put("/teacher", response_model=StudentTeacherResponse)
def join_teacher(
    payload: JoinTeacherRequest,
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
):
    """Joins the teacher with this ID. Joining another teacher moves the student over."""
    code = normalise_teacher_code(payload.teacher_code)
    teacher = (
        db.scalar(select(User).where(User.teacher_code == code, User.role == "TEACHER", User.is_active.is_(True)))
        if code
        else None
    )
    if teacher is None:
        raise HTTPException(
            status_code=404,
            detail="We could not find a teacher with that ID. Check it with your teacher and try again.",
        )
    if current_user.teacher_id != teacher.id:
        leave_teacher(db, current_user)
        current_user.teacher_id = teacher.id
        current_user.teacher_linked_at = datetime.now(timezone.utc)
        db.commit()
    return _teacher_response(db, current_user)


@router.delete("/teacher", response_model=StudentTeacherResponse)
def leave_my_teacher(current_user: User = Depends(get_student_user), db: Session = Depends(get_db)):
    """Leaves the teacher. Projects they gave stop showing; finished work is kept."""
    leave_teacher(db, current_user)
    db.commit()
    return StudentTeacherResponse(teacher=None)


@router.get("/assigned-projects", response_model=list[AssignedProjectItem])
def my_assigned_projects(current_user: User = Depends(get_student_user), db: Session = Depends(get_db)):
    return assigned_items(db, current_user)


def _detail_or_404(db: Session, student: User, project_id: str) -> AssignedProjectDetail:
    # A project nobody gave you looks exactly like one that does not exist.
    detail = assigned_detail(db, student, project_id)
    if detail is None:
        raise HTTPException(status_code=404, detail="Project not found")
    return detail


@router.get("/assigned-projects/{project_id}", response_model=AssignedProjectDetail)
def assigned_project(project_id: str, current_user: User = Depends(get_student_user), db: Session = Depends(get_db)):
    return _detail_or_404(db, current_user, project_id)


def _has_certificate(db: Session, student: User, course_id: str) -> bool:
    return db.scalar(
        select(Certificate.id).where(Certificate.student_id == student.id, Certificate.course_id == course_id)
    ) is not None


@router.put("/assigned-projects/{project_id}/finished", response_model=FinishResult)
def set_finished(
    project_id: str,
    payload: FinishProjectRequest,
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
):
    """"I finished this project", or take it back."""
    _detail_or_404(db, current_user, project_id)
    project = db.scalar(select(Project).where(Project.id == project_id).options(selectinload(Project.course)))
    had_certificate = _has_certificate(db, current_user, project.course_id)
    progress = get_progress(db, current_user.id, project_id, create=True)
    progress.finished_at = datetime.now(timezone.utc) if payload.finished else None
    db.flush()
    refresh_enrollment(db, current_user, project.course)
    earned = not had_certificate and _has_certificate(db, current_user, project.course_id)
    db.commit()
    return FinishResult(project=_detail_or_404(db, current_user, project_id), certificate_earned=earned)


@router.post("/assigned-projects/{project_id}/quiz", response_model=QuizResult)
def submit_quiz(
    project_id: str,
    payload: QuizSubmitRequest,
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
):
    """Marks one go at the project's quiz. Students can try as often as they like."""
    _detail_or_404(db, current_user, project_id)
    project = db.scalar(
        select(Project)
        .where(Project.id == project_id)
        .options(selectinload(Project.course), selectinload(Project.questions))
    )
    if not project.questions:
        raise HTTPException(status_code=409, detail="This project's quiz is not ready yet.")

    correct, total, percent, passed = grade_quiz(project.questions, payload.answers)
    had_certificate = _has_certificate(db, current_user, project.course_id)
    progress = get_progress(db, current_user.id, project_id, create=True)
    db.add(
        QuizAttempt(
            student_id=current_user.id, project_id=project_id, correct=correct, total=total, percent=percent, passed=passed
        )
    )
    progress.quiz_best_percent = max(progress.quiz_best_percent or 0, percent)
    if passed and progress.quiz_passed_at is None:
        progress.quiz_passed_at = datetime.now(timezone.utc)
    db.flush()
    refresh_enrollment(db, current_user, project.course)
    earned = not had_certificate and _has_certificate(db, current_user, project.course_id)
    db.commit()
    return QuizResult(
        correct=correct,
        total=total,
        percent=percent,
        passed=passed,
        pass_percent=PASS_PERCENT,
        results=[
            QuizQuestionResult(
                question_id=question.id,
                correct=payload.answers.get(question.id) == question.correct_index,
                explanation=question.explanation,
            )
            for question in project.questions
        ],
        project=_detail_or_404(db, current_user, project_id),
        certificate_earned=earned,
    )

