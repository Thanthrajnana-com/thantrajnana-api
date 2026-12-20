from datetime import datetime, timedelta, timezone
from math import floor

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import get_teacher_user
from app.api.teacher_classroom import student_item
from app.db.database import get_db
from app.learning.classroom import Classroom, load_classroom
from app.learning.views import course_rank
from app.models import (
    Announcement,
    Assignment,
    AssignmentSubmission,
    Course,
    Project,
    ScheduleEvent,
    TeacherCourse,
    User,
)
from app.schemas import (
    AnnouncementCreate,
    AnnouncementItem,
    AssignmentCreate,
    CourseCompact,
    GradeSubmissionRequest,
    ScheduleCreate,
    ScheduleItem,
    SubmissionItem,
    TeacherAssignmentItem,
    TeacherCourseCard,
    TeacherDashboardResponse,
    TeacherDashboardStats,
    TrendPoint,
    UserPublic,
)


router = APIRouter(prefix="/teacher", tags=["Teacher Dashboard"])


def _teacher_course_ids(db: Session, teacher_id: str) -> list[str]:
    return list(db.scalars(select(TeacherCourse.course_id).where(TeacherCourse.teacher_id == teacher_id)))


def _assert_teacher_course(db: Session, teacher_id: str, course_id: str) -> None:
    link = db.scalar(
        select(TeacherCourse.id).where(
            TeacherCourse.teacher_id == teacher_id,
            TeacherCourse.course_id == course_id,
        )
    )
    if not link:
        raise HTTPException(status_code=403, detail="You are not assigned to this course")


def _assignment_item(db: Session, assignment: Assignment) -> TeacherAssignmentItem:
    submission_count = int(
        db.scalar(
            select(func.count(AssignmentSubmission.id)).where(
                AssignmentSubmission.assignment_id == assignment.id
            )
        )
        or 0
    )
    graded_count = int(
        db.scalar(
            select(func.count(AssignmentSubmission.id)).where(
                AssignmentSubmission.assignment_id == assignment.id,
                AssignmentSubmission.status == "GRADED",
            )
        )
        or 0
    )
    return TeacherAssignmentItem(
        id=assignment.id,
        course_id=assignment.course_id,
        course_title=assignment.course.title,
        title=assignment.title,
        description=assignment.description,
        due_at=assignment.due_at,
        max_score=assignment.max_score,
        status=assignment.status,
        submission_count=submission_count,
        graded_count=graded_count,
        pending_count=max(0, submission_count - graded_count),
    )


def _submission_item(submission: AssignmentSubmission) -> SubmissionItem:
    return SubmissionItem(
        id=submission.id,
        assignment_id=submission.assignment_id,
        assignment_title=submission.assignment.title,
        course_title=submission.assignment.course.title,
        student_id=submission.student_id,
        student_name=f"{submission.student.first_name} {submission.student.last_name}",
        submission_text=submission.submission_text,
        project_url=submission.project_url,
        status=submission.status,
        score=submission.score,
        feedback=submission.feedback,
        submitted_at=submission.submitted_at,
        graded_at=submission.graded_at,
        max_score=submission.assignment.max_score,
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


def _teacher_course_card(db: Session, course: Course, room: Classroom) -> TeacherCourseCard:
    """One course, seen through the projects this teacher gave out from it."""
    project_ids = {pid for pid, project in room.projects.items() if project.course_id == course.id}
    # Per student: how much of what they were given from this course is done.
    shares: list[int] = []
    for student_id in room.students:
        given = room.assigned_ids(student_id) & project_ids
        if given:
            shares.append(floor(sum(1 for pid in given if room.complete(student_id, pid)) * 100 / len(given)))
    assignment_ids = list(db.scalars(select(Assignment.id).where(Assignment.course_id == course.id)))
    pending_reviews = int(
        db.scalar(
            select(func.count(AssignmentSubmission.id)).where(
                AssignmentSubmission.assignment_id.in_(list(assignment_ids)),
                AssignmentSubmission.status.in_(["SUBMITTED", "RESUBMITTED"]),
            )
        )
        or 0
    )
    project_count = int(
        db.scalar(select(func.count(Project.id)).where(Project.course_id == course.id, Project.is_published.is_(True))) or 0
    )
    return TeacherCourseCard(
        id=course.id,
        course=CourseCompact.model_validate(course),
        project_count=project_count,
        student_count=len(shares),
        average_progress=floor(sum(shares) / len(shares)) if shares else 0,
        pending_reviews=pending_reviews,
        assignment_count=int(db.scalar(select(func.count(Assignment.id)).where(Assignment.course_id == course.id)) or 0),
        at_risk_count=sum(1 for share in shares if share < 40),
    )


def _last_months(now: datetime, count: int) -> list[tuple[tuple[int, int], str]]:
    """The last `count` months, oldest first, as ((year, month), "Jul")."""
    names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    year, month = now.year, now.month
    result = []
    for _ in range(count):
        result.append(((year, month), names[month - 1]))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(result))


@router.get("/dashboard", response_model=TeacherDashboardResponse)
def dashboard(
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> TeacherDashboardResponse:
    course_ids = _teacher_course_ids(db, current_user.id)
    courses = sorted(db.scalars(select(Course).where(Course.id.in_(list(course_ids)))), key=course_rank)
    room = load_classroom(db, current_user)
    assignments = list(
        db.scalars(
            select(Assignment)
            .where(Assignment.teacher_id == current_user.id)
            .options(selectinload(Assignment.course))
        )
    )
    assignment_ids = [item.id for item in assignments]
    submissions = list(
        db.scalars(
            select(AssignmentSubmission)
            .where(AssignmentSubmission.assignment_id.in_(list(assignment_ids)))
            .options(
                selectinload(AssignmentSubmission.student),
                selectinload(AssignmentSubmission.assignment).selectinload(Assignment.course),
            )
            .order_by(AssignmentSubmission.submitted_at.desc())
            .limit(8)
        )
    )
    pending_reviews = sum(1 for item in submissions if item.status in {"SUBMITTED", "RESUBMITTED"})
    items = [student_item(room, student) for student in room.students.values()]
    with_projects = [item for item in items if item.assigned_projects]
    avg_completion = (
        floor(sum(item.progress_percent for item in with_projects) / len(with_projects)) if with_projects else 0
    )
    now = datetime.now(timezone.utc)
    next_week = now + timedelta(days=7)
    assignments_due = int(
        db.scalar(
            select(func.count(Assignment.id)).where(
                Assignment.teacher_id == current_user.id,
                Assignment.due_at >= now,
                Assignment.due_at <= next_week,
            )
        )
        or 0
    )
    announcements = list(
        db.scalars(
            select(Announcement)
            .where(Announcement.teacher_id == current_user.id)
            .options(selectinload(Announcement.course), selectinload(Announcement.teacher))
            .order_by(Announcement.published_at.desc())
            .limit(5)
        )
    )
    events = list(
        db.scalars(
            select(ScheduleEvent)
            .where(ScheduleEvent.owner_id == current_user.id, ScheduleEvent.starts_at >= now)
            .options(selectinload(ScheduleEvent.course))
            .order_by(ScheduleEvent.starts_at)
            .limit(5)
        )
    )
    at_risk = sorted((item for item in with_projects if item.progress_percent < 40), key=lambda item: item.progress_percent)[:6]
    joined = [student.teacher_linked_at for student in room.students.values() if student.teacher_linked_at]
    months = _last_months(now, 6)
    per_month = {key: 0 for key, _ in months}
    for when in joined:
        key = (when.year, when.month)
        if key in per_month:
            per_month[key] += 1

    return TeacherDashboardResponse(
        user=UserPublic.model_validate(current_user),
        stats=TeacherDashboardStats(
            active_courses=len(courses),
            total_students=len(room.students),
            total_groups=len(room.groups),
            projects_assigned=len({a.project_id for a in room.assignments}),
            pending_reviews=pending_reviews,
            average_completion=avg_completion,
            assignments_due_this_week=assignments_due,
        ),
        courses=[_teacher_course_card(db, item, room) for item in courses],
        recent_submissions=[_submission_item(item) for item in submissions[:5]],
        at_risk_students=at_risk,
        announcements=[_announcement_item(item) for item in announcements],
        schedule=[_schedule_item(item) for item in events],
        enrollment_trend=[TrendPoint(label=label, value=per_month[key]) for key, label in months],
    )


@router.get("/courses", response_model=list[TeacherCourseCard])
def courses(
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> list[TeacherCourseCard]:
    course_ids = _teacher_course_ids(db, current_user.id)
    records = sorted(
        db.scalars(select(Course).where(Course.id.in_(list(course_ids)))), key=course_rank
    )
    room = load_classroom(db, current_user)
    return [_teacher_course_card(db, item, room) for item in records]


@router.get("/assignments", response_model=list[TeacherAssignmentItem])
def assignments(
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> list[TeacherAssignmentItem]:
    records = list(
        db.scalars(
            select(Assignment)
            .where(Assignment.teacher_id == current_user.id)
            .options(selectinload(Assignment.course))
            .order_by(Assignment.due_at.desc())
        )
    )
    return [_assignment_item(db, item) for item in records]


@router.post("/assignments", response_model=TeacherAssignmentItem, status_code=status.HTTP_201_CREATED)
def create_assignment(
    payload: AssignmentCreate,
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> TeacherAssignmentItem:
    _assert_teacher_course(db, current_user.id, payload.course_id)
    assignment = Assignment(teacher_id=current_user.id, status="PUBLISHED", **payload.model_dump())
    db.add(assignment)
    db.commit()
    assignment = db.scalar(
        select(Assignment).where(Assignment.id == assignment.id).options(selectinload(Assignment.course))
    )
    return _assignment_item(db, assignment)


@router.get("/submissions", response_model=list[SubmissionItem])
def submissions(
    status_filter: str | None = None,
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> list[SubmissionItem]:
    assignment_ids = list(
        db.scalars(select(Assignment.id).where(Assignment.teacher_id == current_user.id))
    )
    query = (
        select(AssignmentSubmission)
        .where(AssignmentSubmission.assignment_id.in_(list(assignment_ids)))
        .options(
            selectinload(AssignmentSubmission.student),
            selectinload(AssignmentSubmission.assignment).selectinload(Assignment.course),
        )
        .order_by(AssignmentSubmission.submitted_at.desc())
    )
    if status_filter:
        query = query.where(AssignmentSubmission.status == status_filter)
    return [_submission_item(item) for item in db.scalars(query)]


@router.patch("/submissions/{submission_id}/grade", response_model=SubmissionItem)
def grade_submission(
    submission_id: str,
    payload: GradeSubmissionRequest,
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> SubmissionItem:
    submission = db.scalar(
        select(AssignmentSubmission)
        .where(AssignmentSubmission.id == submission_id)
        .options(
            selectinload(AssignmentSubmission.student),
            selectinload(AssignmentSubmission.assignment).selectinload(Assignment.course),
        )
    )
    if not submission:
        raise HTTPException(status_code=404, detail="Submission not found")
    if submission.assignment.teacher_id != current_user.id:
        raise HTTPException(status_code=403, detail="You cannot grade this submission")
    if payload.score > submission.assignment.max_score:
        raise HTTPException(
            status_code=422,
            detail=f"Score cannot be greater than {submission.assignment.max_score}",
        )
    submission.score = payload.score
    submission.feedback = payload.feedback
    submission.status = "GRADED"
    submission.graded_at = datetime.now(timezone.utc)
    db.commit()
    return _submission_item(submission)


@router.get("/announcements", response_model=list[AnnouncementItem])
def announcements(
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> list[AnnouncementItem]:
    records = list(
        db.scalars(
            select(Announcement)
            .where(Announcement.teacher_id == current_user.id)
            .options(selectinload(Announcement.course), selectinload(Announcement.teacher))
            .order_by(Announcement.published_at.desc())
        )
    )
    return [_announcement_item(item) for item in records]


@router.post("/announcements", response_model=AnnouncementItem, status_code=status.HTTP_201_CREATED)
def create_announcement(
    payload: AnnouncementCreate,
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> AnnouncementItem:
    if payload.course_id:
        _assert_teacher_course(db, current_user.id, payload.course_id)
    announcement = Announcement(teacher_id=current_user.id, **payload.model_dump())
    db.add(announcement)
    db.commit()
    announcement = db.scalar(
        select(Announcement)
        .where(Announcement.id == announcement.id)
        .options(selectinload(Announcement.course), selectinload(Announcement.teacher))
    )
    return _announcement_item(announcement)


@router.get("/schedule", response_model=list[ScheduleItem])
def schedule(
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> list[ScheduleItem]:
    records = list(
        db.scalars(
            select(ScheduleEvent)
            .where(ScheduleEvent.owner_id == current_user.id)
            .options(selectinload(ScheduleEvent.course))
            .order_by(ScheduleEvent.starts_at)
        )
    )
    return [_schedule_item(item) for item in records]


@router.post("/schedule", response_model=ScheduleItem, status_code=status.HTTP_201_CREATED)
def create_schedule_event(
    payload: ScheduleCreate,
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
) -> ScheduleItem:
    if payload.course_id:
        _assert_teacher_course(db, current_user.id, payload.course_id)
    if payload.ends_at <= payload.starts_at:
        raise HTTPException(status_code=422, detail="End time must be after start time")
    event = ScheduleEvent(owner_id=current_user.id, **payload.model_dump())
    db.add(event)
    db.commit()
    event = db.scalar(
        select(ScheduleEvent).where(ScheduleEvent.id == event.id).options(selectinload(ScheduleEvent.course))
    )
    return _schedule_item(event)
