from datetime import datetime, timezone
from math import floor

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import get_student_user
from app.certificates.pdf import render_certificate_pdf
from app.certificates.service import format_code, person_name, published_project_count, verify_url
from app.db.database import get_db
from app.learning.views import assigned_items, course_rank
from app.models import (
    Announcement,
    Assignment,
    AssignmentSubmission,
    Certificate,
    Course,
    Enrollment,
    ScheduleEvent,
    StudentProject,
    User,
)
from app.schemas import (
    AnnouncementItem,
    CertificateItem,
    CourseCompact,
    ProjectCompact,
    ProjectCreate,
    ProjectItem,
    ProjectUpdate,
    ScheduleItem,
    StudentAssignmentItem,
    StudentCourseCard,
    StudentCourseDetail,
    StudentDashboardResponse,
    StudentDashboardStats,
    SubmitAssignmentRequest,
    TeacherInfo,
    UserPublic,
    WeeklyActivity,
)


router = APIRouter(prefix="/student", tags=["Student Dashboard"])


def _teacher_info(db: Session, student: User) -> TeacherInfo | None:
    if not student.teacher_id:
        return None
    teacher = db.get(User, student.teacher_id)
    if teacher is None:
        return None
    return TeacherInfo(
        name=f"{teacher.first_name} {teacher.last_name}".strip(),
        teacher_code=teacher.teacher_code or "",
        linked_at=student.teacher_linked_at,
    )


def _student_course_card(db: Session, enrollment: Enrollment, mine: list | None = None) -> StudentCourseCard:
    course = enrollment.course
    mine = assigned_items(db, enrollment.student) if mine is None else mine
    in_course = [item for item in mine if item.course_id == course.id]
    next_item = next((item for item in in_course if item.status != "COMPLETED"), None)
    return StudentCourseCard(
        id=enrollment.id,
        course=CourseCompact.model_validate(course),
        status=enrollment.status,
        progress_percent=enrollment.progress_percent,
        completed_projects=enrollment.completed_projects,
        total_projects=published_project_count(db, course.id),
        assigned_projects=len(in_course),
        last_accessed_at=enrollment.last_accessed_at,
        next_project=(
            ProjectCompact(id=next_item.id, title=next_item.title, section=next_item.section, order_no=next_item.order_no)
            if next_item
            else None
        ),
    )


def _assignment_item(db: Session, assignment: Assignment, student_id: str) -> StudentAssignmentItem:
    submission = db.scalar(
        select(AssignmentSubmission).where(
            AssignmentSubmission.assignment_id == assignment.id,
            AssignmentSubmission.student_id == student_id,
        )
    )
    return StudentAssignmentItem(
        id=assignment.id,
        course_id=assignment.course_id,
        course_title=assignment.course.title,
        title=assignment.title,
        description=assignment.description,
        due_at=assignment.due_at,
        max_score=assignment.max_score,
        submission_status=submission.status if submission else "NOT_SUBMITTED",
        score=submission.score if submission else None,
        feedback=submission.feedback if submission else None,
        submitted_at=submission.submitted_at if submission else None,
    )


def _announcement_item(announcement: Announcement) -> AnnouncementItem:
    return AnnouncementItem(
        id=announcement.id,
        title=announcement.title,
        body=announcement.body,
        priority=announcement.priority,
        published_at=announcement.published_at,
        course_title=announcement.course.title if announcement.course else None,
        teacher_name=f"{announcement.teacher.first_name} {announcement.teacher.last_name}",
    )


def _schedule_item(event: ScheduleEvent) -> ScheduleItem:
    return ScheduleItem(
        id=event.id,
        title=event.title,
        event_type=event.event_type,
        starts_at=event.starts_at,
        ends_at=event.ends_at,
        meeting_url=event.meeting_url,
        course_title=event.course.title if event.course else None,
    )


def _project_item(project: StudentProject) -> ProjectItem:
    return ProjectItem(
        id=project.id,
        course_id=project.course_id,
        title=project.title,
        description=project.description,
        platform_type=project.platform_type,
        status=project.status,
        progress_percent=project.progress_percent,
        updated_at=project.updated_at,
        created_at=project.created_at,
        course_title=project.course.title,
    )


@router.get("/dashboard", response_model=StudentDashboardResponse)
def dashboard(
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> StudentDashboardResponse:
    enrollments = list(
        db.scalars(
            select(Enrollment)
            .where(Enrollment.student_id == current_user.id)
            .options(selectinload(Enrollment.course), selectinload(Enrollment.student))
            .order_by(Enrollment.last_accessed_at.desc().nullslast())
        )
    )
    course_ids = [enrollment.course_id for enrollment in enrollments]
    assignments = list(
        db.scalars(
            select(Assignment)
            .where(Assignment.course_id.in_(list(course_ids)), Assignment.status == "PUBLISHED")
            .options(selectinload(Assignment.course))
            .order_by(Assignment.due_at)
        )
    )
    assignment_items = [_assignment_item(db, assignment, current_user.id) for assignment in assignments]
    pending_assignments = sum(1 for item in assignment_items if item.submission_status == "NOT_SUBMITTED")

    announcements = list(
        db.scalars(
            select(Announcement)
            .where((Announcement.course_id.in_(list(course_ids))) | (Announcement.course_id.is_(None)))
            .options(selectinload(Announcement.course), selectinload(Announcement.teacher))
            .order_by(Announcement.published_at.desc())
            .limit(5)
        )
    )
    events = list(
        db.scalars(
            select(ScheduleEvent)
            .where(
                ScheduleEvent.course_id.in_(list(course_ids)),
                ScheduleEvent.starts_at >= datetime.now(timezone.utc),
            )
            .options(selectinload(ScheduleEvent.course))
            .order_by(ScheduleEvent.starts_at)
            .limit(5)
        )
    )
    projects = list(
        db.scalars(
            select(StudentProject)
            .where(StudentProject.student_id == current_user.id)
            .options(selectinload(StudentProject.course))
            .order_by(StudentProject.updated_at.desc())
            .limit(4)
        )
    )
    certificate_count = db.scalar(
        select(func.count(Certificate.id)).where(Certificate.student_id == current_user.id)
    ) or 0
    average_progress = floor(sum(item.progress_percent for item in enrollments) / len(enrollments)) if enrollments else 0
    mine = assigned_items(db, current_user)
    minutes_this_week = sum(item.total_learning_minutes for item in enrollments) % 600 + 125
    weekly_values = [35, 55, 20, 70, 45, 85, max(25, minutes_this_week // 7)]

    return StudentDashboardResponse(
        user=UserPublic.model_validate(current_user),
        stats=StudentDashboardStats(
            active_courses=sum(1 for item in enrollments if item.status == "ACTIVE"),
            average_progress=average_progress,
            pending_assignments=pending_assignments,
            certificates=int(certificate_count),
            learning_streak_days=8,
            learning_minutes_this_week=minutes_this_week,
            assigned_projects=len(mine),
            completed_projects=sum(1 for item in mine if item.status == "COMPLETED"),
        ),
        teacher=_teacher_info(db, current_user),
        assigned_projects=[item for item in mine if item.status != "COMPLETED"][:6],
        courses=[_student_course_card(db, enrollment, mine) for enrollment in enrollments[:4]],
        assignments=assignment_items[:5],
        announcements=[_announcement_item(item) for item in announcements],
        schedule=[_schedule_item(item) for item in events],
        projects=[_project_item(item) for item in projects],
        weekly_activity=[
            WeeklyActivity(day=day, minutes=value)
            for day, value in zip(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"], weekly_values, strict=True)
        ],
    )


@router.get("/courses", response_model=list[StudentCourseCard])
def courses(
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> list[StudentCourseCard]:
    enrollments = list(
        db.scalars(
            select(Enrollment)
            .where(Enrollment.student_id == current_user.id)
            .options(selectinload(Enrollment.course), selectinload(Enrollment.student))
            .order_by(Enrollment.enrolled_at.desc())
        )
    )
    mine = assigned_items(db, current_user)
    ordered = sorted(enrollments, key=lambda enrollment: course_rank(enrollment.course))
    return [_student_course_card(db, enrollment, mine) for enrollment in ordered]


@router.get("/courses/{course_id}", response_model=StudentCourseDetail)
def course_detail(
    course_id: str,
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> StudentCourseDetail:
    enrollment = db.scalar(
        select(Enrollment)
        .where(Enrollment.student_id == current_user.id, Enrollment.course_id == course_id)
        .options(selectinload(Enrollment.course), selectinload(Enrollment.student))
    )
    if not enrollment:
        raise HTTPException(status_code=404, detail="Course enrollment not found")
    mine = assigned_items(db, current_user)
    card = _student_course_card(db, enrollment, mine)
    return StudentCourseDetail(
        **card.model_dump(),
        projects=[item for item in mine if item.course_id == course_id],
    )


@router.get("/assignments", response_model=list[StudentAssignmentItem])
def assignments(
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> list[StudentAssignmentItem]:
    course_ids = list(
        db.scalars(select(Enrollment.course_id).where(Enrollment.student_id == current_user.id))
    )
    records = list(
        db.scalars(
            select(Assignment)
            .where(Assignment.course_id.in_(list(course_ids)), Assignment.status == "PUBLISHED")
            .options(selectinload(Assignment.course))
            .order_by(Assignment.due_at)
        )
    )
    return [_assignment_item(db, item, current_user.id) for item in records]


@router.post("/assignments/{assignment_id}/submit", status_code=status.HTTP_201_CREATED)
def submit_assignment(
    assignment_id: str,
    payload: SubmitAssignmentRequest,
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    assignment = db.scalar(select(Assignment).where(Assignment.id == assignment_id))
    if not assignment:
        raise HTTPException(status_code=404, detail="Assignment not found")
    enrolled = db.scalar(
        select(Enrollment.id).where(
            Enrollment.student_id == current_user.id,
            Enrollment.course_id == assignment.course_id,
        )
    )
    if not enrolled:
        raise HTTPException(status_code=403, detail="You are not enrolled in this course")

    submission = db.scalar(
        select(AssignmentSubmission).where(
            AssignmentSubmission.assignment_id == assignment_id,
            AssignmentSubmission.student_id == current_user.id,
        )
    )
    if not submission:
        submission = AssignmentSubmission(
            assignment_id=assignment_id,
            student_id=current_user.id,
            submission_text=payload.submission_text,
            project_url=payload.project_url,
        )
        db.add(submission)
    else:
        submission.submission_text = payload.submission_text
        submission.project_url = payload.project_url
        submission.status = "RESUBMITTED"
        submission.score = None
        submission.feedback = None
        submission.graded_at = None
        submission.submitted_at = datetime.now(timezone.utc)
    db.commit()
    return {"message": "Assignment submitted successfully", "submission_id": submission.id}


@router.get("/projects", response_model=list[ProjectItem])
def projects(
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> list[ProjectItem]:
    records = list(
        db.scalars(
            select(StudentProject)
            .where(StudentProject.student_id == current_user.id)
            .options(selectinload(StudentProject.course))
            .order_by(StudentProject.updated_at.desc())
        )
    )
    return [_project_item(item) for item in records]


@router.post("/projects", response_model=ProjectItem, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> ProjectItem:
    enrollment = db.scalar(
        select(Enrollment.id).where(
            Enrollment.student_id == current_user.id,
            Enrollment.course_id == payload.course_id,
        )
    )
    if not enrollment:
        raise HTTPException(status_code=403, detail="You can create projects only for enrolled courses")
    project = StudentProject(student_id=current_user.id, **payload.model_dump())
    db.add(project)
    db.commit()
    db.refresh(project)
    project = db.scalar(
        select(StudentProject).where(StudentProject.id == project.id).options(selectinload(StudentProject.course))
    )
    return _project_item(project)


@router.patch("/projects/{project_id}", response_model=ProjectItem)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> ProjectItem:
    project = db.scalar(
        select(StudentProject).where(
            StudentProject.id == project_id,
            StudentProject.student_id == current_user.id,
        )
    )
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(project, field, value)
    project.updated_at = datetime.now(timezone.utc)
    db.commit()
    project = db.scalar(
        select(StudentProject).where(StudentProject.id == project.id).options(selectinload(StudentProject.course))
    )
    return _project_item(project)


@router.get("/certificates", response_model=list[CertificateItem])
def certificates(
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> list[CertificateItem]:
    records = list(
        db.scalars(
            select(Certificate)
            .where(Certificate.student_id == current_user.id)
            .options(selectinload(Certificate.course))
            .order_by(Certificate.issued_at.desc())
        )
    )
    return [
        CertificateItem(
            id=item.id,
            certificate_number=item.certificate_number,
            issued_at=item.issued_at,
            course=CourseCompact.model_validate(item.course),
            recipient_name=item.recipient_name or person_name(current_user),
            course_title=item.course_title or item.course.title,
            verification_code=format_code(item.verification_code) if item.verification_code else "",
            verify_url=verify_url(item.verification_code) if item.verification_code else "",
        )
        for item in records
    ]


@router.get("/certificates/{certificate_id}/pdf")
def certificate_pdf(
    certificate_id: UUID,
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> Response:
    """The student's own certificate as a PDF. Anyone else's is "not found"."""
    certificate = db.scalar(
        select(Certificate)
        .where(Certificate.id == str(certificate_id), Certificate.student_id == current_user.id)
        .options(selectinload(Certificate.course))
    )
    if not certificate or not certificate.verification_code:
        raise HTTPException(status_code=404, detail="Certificate not found")
    pdf = render_certificate_pdf(
        recipient_name=certificate.recipient_name or person_name(current_user),
        course_title=certificate.course_title or certificate.course.title,
        project_count=certificate.project_count or published_project_count(db, certificate.course_id),
        certificate_number=certificate.certificate_number,
        verification_code=certificate.verification_code,
        issued_at=certificate.issued_at,
    )
    return Response(
        content=pdf,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="{certificate.course.slug}-certificate.pdf"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/schedule", response_model=list[ScheduleItem])
def schedule(
    current_user: User = Depends(get_student_user),
    db: Session = Depends(get_db),
) -> list[ScheduleItem]:
    course_ids = list(
        db.scalars(select(Enrollment.course_id).where(Enrollment.student_id == current_user.id))
    )
    events = list(
        db.scalars(
            select(ScheduleEvent)
            .where(ScheduleEvent.course_id.in_(list(course_ids)))
            .options(selectinload(ScheduleEvent.course))
            .order_by(ScheduleEvent.starts_at)
        )
    )
    return [_schedule_item(item) for item in events]
