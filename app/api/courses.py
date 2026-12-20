from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import get_current_user
from app.db.database import get_db
from app.models import Course, Enrollment, Project, User
from app.schemas import CourseDetail, CourseSection, CourseSummary, ProjectSummary

router = APIRouter(prefix="/courses", tags=["Courses"])

# How many projects anyone may see on a course page. The rest are for students enrolled in the course.
PREVIEW_PROJECTS = 3


def _published_course(db: Session, slug: str) -> Course:
    course = db.scalar(
        select(Course)
        .where(Course.slug == slug, Course.is_published.is_(True))
        .options(selectinload(Course.projects.and_(Project.is_published.is_(True))))
    )
    if not course:
        raise HTTPException(status_code=404, detail="Course not found")
    return course


def _sections(projects: list[Project]) -> list[CourseSection]:
    """The course's levels in order, each with its project count. Projects come sorted by order_no."""
    sections: list[CourseSection] = []
    for project in projects:
        last = sections[-1] if sections else None
        if last and last.title == project.section:
            last.project_count += 1
        else:
            sections.append(CourseSection(title=project.section, tools=project.section_tools, project_count=1))
    return sections


@router.get("", response_model=list[CourseSummary])
def list_courses(db: Session = Depends(get_db)):
    return db.scalars(select(Course).where(Course.is_published.is_(True)).order_by(Course.title)).all()


@router.get("/{slug}", response_model=CourseDetail)
def get_course(slug: str, db: Session = Depends(get_db)):
    course = _published_course(db, slug)
    projects = course.projects
    return CourseDetail(
        **CourseSummary.model_validate(course).model_dump(),
        description=course.description,
        projects=[ProjectSummary.model_validate(project) for project in projects[:PREVIEW_PROJECTS]],
        project_count=len(projects),
        sections=_sections(projects),
    )


@router.get("/{slug}/projects", response_model=list[ProjectSummary])
def get_projects(slug: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Every project of the course, for a student enrolled in it."""
    course = _published_course(db, slug)
    enrolled = db.scalar(
        select(Enrollment.id).where(Enrollment.student_id == current_user.id, Enrollment.course_id == course.id)
    )
    if not enrolled:
        raise HTTPException(status_code=403, detail="Enroll in this course to see all of its projects")
    return course.projects
