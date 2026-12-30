from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

from app.core.phone import normalise_mobile


class UserLogin(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class UserPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    first_name: str
    last_name: str
    email: EmailStr
    role: str
    avatar_initials: str
    headline: str | None
    bio: str | None

    # Only teachers have one: the ID students type to join them.
    teacher_code: str | None = None

    # Licensing. `license_active` is computed on the model, so the client never
    # has to reimplement the expiry rule.
    license_plan: str
    license_expires_at: datetime | None
    license_active: bool


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserPublic


class CourseCompact(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    slug: str
    category: str
    description: str
    platform_type: str
    accent: str
    level: str
    duration_weeks: int


class ProjectCompact(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    section: str | None
    order_no: int


class StudentCourseCard(BaseModel):
    id: str
    course: CourseCompact
    status: str
    # Out of every project in the course, which is what the certificate needs.
    progress_percent: int
    completed_projects: int
    total_projects: int
    # How many of them this student's teacher has given them.
    assigned_projects: int
    last_accessed_at: datetime | None
    next_project: ProjectCompact | None


class AssignedProjectItem(BaseModel):
    """A project a teacher gave to the student, with where the student is."""

    id: str
    course_id: str
    course_title: str
    course_accent: str
    title: str
    description: str
    section: str | None
    section_tools: str | None
    order_no: int
    status: str  # NOT_STARTED, IN_PROGRESS or COMPLETED
    finished: bool
    has_quiz: bool
    quiz_passed: bool
    quiz_best_percent: int | None
    has_video: bool
    has_notebook: bool
    due_at: datetime | None


class QuizQuestionPublic(BaseModel):
    """A question as the student sees it. The right answer is not in here."""

    id: str
    question: str
    options: list[str]


class AssignedProjectDetail(AssignedProjectItem):
    video_url: str | None
    notebook: str | None
    questions: list[QuizQuestionPublic]
    pass_percent: int


class StudentCourseDetail(StudentCourseCard):
    projects: list[AssignedProjectItem]


class FinishProjectRequest(BaseModel):
    finished: bool = True


class FinishResult(BaseModel):
    project: "AssignedProjectDetail"
    certificate_earned: bool


class QuizSubmitRequest(BaseModel):
    # question id -> index of the chosen option; a missing question counts as wrong.
    answers: dict[str, int] = Field(default_factory=dict)


class QuizQuestionResult(BaseModel):
    question_id: str
    correct: bool
    explanation: str | None


class QuizResult(BaseModel):
    correct: int
    total: int
    percent: int
    passed: bool
    pass_percent: int
    results: list[QuizQuestionResult]
    project: AssignedProjectDetail
    certificate_earned: bool


class TeacherInfo(BaseModel):
    name: str
    teacher_code: str
    linked_at: datetime | None


class StudentTeacherResponse(BaseModel):
    teacher: TeacherInfo | None


class JoinTeacherRequest(BaseModel):
    teacher_code: str = Field(min_length=1, max_length=40)


class StudentAssignmentItem(BaseModel):
    id: str
    course_id: str
    course_title: str
    title: str
    description: str
    due_at: datetime
    max_score: int
    submission_status: str
    score: int | None
    feedback: str | None
    submitted_at: datetime | None


class SubmitAssignmentRequest(BaseModel):
    submission_text: str = Field(min_length=10, max_length=8000)
    project_url: str | None = Field(default=None, max_length=500)


class ProjectCreate(BaseModel):
    course_id: str
    title: str = Field(min_length=3, max_length=220)
    description: str = Field(default="", max_length=2000)
    platform_type: str = Field(min_length=2, max_length=60)


class ProjectUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=220)
    description: str | None = Field(default=None, max_length=2000)
    status: str | None = None
    progress_percent: int | None = Field(default=None, ge=0, le=100)


class ProjectItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    course_id: str
    title: str
    description: str
    platform_type: str
    status: str
    progress_percent: int
    updated_at: datetime
    created_at: datetime
    course_title: str | None = None


class CertificateItem(BaseModel):
    id: str
    certificate_number: str
    issued_at: datetime
    course: CourseCompact
    recipient_name: str
    course_title: str
    verification_code: str
    # Where the QR code on the certificate points, so apps do not build it.
    verify_url: str


class CertificateVerification(BaseModel):
    """What anyone holding a certificate's code may see: nothing more."""

    valid: bool
    certificate_number: str
    recipient_name: str
    course_title: str
    project_count: int
    issued_at: datetime


class AnnouncementItem(BaseModel):
    id: str
    title: str
    body: str
    priority: str
    published_at: datetime
    course_title: str | None
    teacher_name: str


class ScheduleItem(BaseModel):
    id: str
    title: str
    event_type: str
    starts_at: datetime
    ends_at: datetime
    meeting_url: str | None
    course_title: str | None


class WeeklyActivity(BaseModel):
    day: str
    minutes: int


class StudentDashboardStats(BaseModel):
    active_courses: int
    average_progress: int
    pending_assignments: int
    certificates: int
    learning_streak_days: int
    learning_minutes_this_week: int
    assigned_projects: int
    completed_projects: int


class StudentDashboardResponse(BaseModel):
    user: UserPublic
    stats: StudentDashboardStats
    teacher: TeacherInfo | None
    # Projects the teacher gave that are not finished yet, next ones first.
    assigned_projects: list[AssignedProjectItem]
    courses: list[StudentCourseCard]
    assignments: list[StudentAssignmentItem]
    announcements: list[AnnouncementItem]
    schedule: list[ScheduleItem]
    projects: list[ProjectItem]
    weekly_activity: list[WeeklyActivity]


class TeacherCourseCard(BaseModel):
    id: str
    course: CourseCompact
    project_count: int
    # Students of this teacher who were given at least one project of the course.
    student_count: int
    average_progress: int
    pending_reviews: int
    assignment_count: int
    at_risk_count: int


class TeacherStudentItem(BaseModel):
    """A student who joined the teacher, and how they are doing overall."""

    id: str
    first_name: str
    last_name: str
    email: EmailStr
    linked_at: datetime | None
    group_names: list[str]
    assigned_projects: int
    completed_projects: int
    progress_percent: int
    last_active_at: datetime | None


class TeacherStudentProject(BaseModel):
    project_id: str
    title: str
    course_title: str
    section: str | None
    status: str
    finished: bool
    quiz_passed: bool
    quiz_best_percent: int | None
    due_at: datetime | None


class TeacherStudentDetail(TeacherStudentItem):
    projects: list[TeacherStudentProject]


class GroupMemberItem(BaseModel):
    id: str
    name: str
    email: EmailStr


class GroupItem(BaseModel):
    id: str
    name: str
    description: str
    created_at: datetime
    members: list[GroupMemberItem]
    member_count: int
    project_count: int


class GroupCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=300)
    student_ids: list[str] = Field(default_factory=list, max_length=500)


class GroupUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    # When given, this is the whole new member list.
    student_ids: list[str] | None = Field(default=None, max_length=500)


class CatalogProjectItem(BaseModel):
    id: str
    course_id: str
    course_title: str
    title: str
    description: str
    section: str | None
    section_tools: str | None
    order_no: int
    # Students of this teacher who can see the project right now.
    student_count: int


class CatalogCourseItem(BaseModel):
    id: str
    title: str
    category: str
    accent: str
    projects: list[CatalogProjectItem]


class ProjectAssignmentCreate(BaseModel):
    project_ids: list[str] = Field(min_length=1, max_length=60)
    student_ids: list[str] = Field(default_factory=list, max_length=500)
    group_ids: list[str] = Field(default_factory=list, max_length=100)
    due_at: datetime | None = None


class ProjectAssignmentItem(BaseModel):
    id: str
    project_id: str
    project_title: str
    course_title: str
    target_type: str  # STUDENT or GROUP
    target_id: str
    target_name: str
    student_count: int
    completed_count: int
    due_at: datetime | None
    assigned_at: datetime


class ProjectAssignmentResult(BaseModel):
    created: int
    already_assigned: int
    students_reached: int


class TeacherAssignmentItem(BaseModel):
    id: str
    course_id: str
    course_title: str
    title: str
    description: str
    due_at: datetime
    max_score: int
    status: str
    submission_count: int
    graded_count: int
    pending_count: int


class AssignmentCreate(BaseModel):
    course_id: str
    title: str = Field(min_length=3, max_length=220)
    description: str = Field(min_length=10, max_length=8000)
    due_at: datetime
    max_score: int = Field(default=100, ge=1, le=1000)


class SubmissionItem(BaseModel):
    id: str
    assignment_id: str
    assignment_title: str
    course_title: str
    student_id: str
    student_name: str
    submission_text: str
    project_url: str | None
    status: str
    score: int | None
    feedback: str | None
    submitted_at: datetime
    graded_at: datetime | None
    max_score: int


class GradeSubmissionRequest(BaseModel):
    score: int = Field(ge=0)
    feedback: str = Field(min_length=3, max_length=4000)


class AnnouncementCreate(BaseModel):
    course_id: str | None = None
    title: str = Field(min_length=3, max_length=220)
    body: str = Field(min_length=10, max_length=8000)
    priority: str = "NORMAL"


class ScheduleCreate(BaseModel):
    course_id: str | None = None
    title: str = Field(min_length=3, max_length=220)
    event_type: str = "LIVE_CLASS"
    starts_at: datetime
    ends_at: datetime
    meeting_url: str | None = Field(default=None, max_length=500)


class TeacherDashboardStats(BaseModel):
    active_courses: int
    total_students: int
    total_groups: int
    projects_assigned: int
    pending_reviews: int
    average_completion: int
    assignments_due_this_week: int


class TrendPoint(BaseModel):
    label: str
    value: int


class TeacherDashboardResponse(BaseModel):
    user: UserPublic
    stats: TeacherDashboardStats
    courses: list[TeacherCourseCard]
    recent_submissions: list[SubmissionItem]
    at_risk_students: list[TeacherStudentItem]
    announcements: list[AnnouncementItem]
    schedule: list[ScheduleItem]
    enrollment_trend: list[TrendPoint]


# Public website / commerce schemas
from decimal import Decimal

class UserRegister(BaseModel):
    first_name: str = Field(min_length=2, max_length=100)
    last_name: str | None = Field(default=None, max_length=100)
    email: EmailStr
    phone: str
    password: str = Field(min_length=8, max_length=128)

    @field_validator("phone")
    @classmethod
    def check_phone(cls, value: str) -> str:
        return normalise_mobile(value)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    first_name: str
    last_name: str | None
    email: EmailStr
    phone: str | None
    role: str
    is_active: bool


class ProjectSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    description: str
    section: str | None
    section_tools: str | None
    order_no: int


class CourseSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    title: str
    slug: str
    short_description: str
    category: str
    price: Decimal
    duration: str
    level: str
    has_kit: bool
    kit_name: str | None
    platform_type: str
    is_published: bool


class CourseSection(BaseModel):
    """A level of a course, like "Beginner", and how many projects it has."""
    title: str | None
    tools: str | None
    project_count: int


class CourseDetail(CourseSummary):
    description: str
    # Only a preview: the first few projects. Enrolled students get them all from /courses/{slug}/projects.
    projects: list[ProjectSummary]
    project_count: int
    sections: list[CourseSection]


class CheckoutRequest(BaseModel):
    course_id: str
    payment_method: str = "MOCK"


class OrderResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    order_number: str
    status: str
    total_amount: Decimal
    course_id: str
    enrollment_id: str


class EnrollmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    status: str
    progress_percent: int
    course: CourseSummary
