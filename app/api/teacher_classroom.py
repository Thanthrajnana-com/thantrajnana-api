"""A teacher's class: the students who joined them, groups, and giving projects."""

from math import floor
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.api.dependencies import get_teacher_user
from app.db.database import get_db
from app.learning.classroom import Classroom, load_classroom
from app.learning.service import ensure_enrollment
from app.learning.views import course_rank
from app.models import (
    Course,
    Project,
    ProjectAssignment,
    StudentGroup,
    StudentGroupMember,
    User,
)
from app.schemas import (
    CatalogCourseItem,
    CatalogProjectItem,
    GroupCreate,
    GroupItem,
    GroupMemberItem,
    GroupUpdate,
    ProjectAssignmentCreate,
    ProjectAssignmentItem,
    ProjectAssignmentResult,
    TeacherStudentDetail,
    TeacherStudentItem,
    TeacherStudentProject,
)

router = APIRouter(prefix="/teacher", tags=["Teacher Dashboard"])


def _full_name(user: User) -> str:
    return f"{user.first_name} {user.last_name}".strip()


def _ids(values: list[str], what: str) -> list[str]:
    """Checks every id looks like an id, so a typo is a 422 and not a server error."""
    cleaned: list[str] = []
    for value in values:
        try:
            cleaned.append(str(UUID(value)))
        except (ValueError, AttributeError, TypeError):
            raise HTTPException(status_code=422, detail=f"One of the {what} is not valid.") from None
    return list(dict.fromkeys(cleaned))  # without repeats, in the order given


def _own_students(room: Classroom, student_ids: list[str]) -> list[str]:
    missing = [sid for sid in student_ids if sid not in room.students]
    if missing:
        raise HTTPException(status_code=422, detail="Some of these students have not joined you with your teacher ID.")
    return student_ids


def _enroll(db: Session, room: Classroom, student_ids: set[str], project_ids: set[str]) -> None:
    """Gives each student a place in the courses of the projects they were given,
    so their progress is counted and a certificate can follow."""
    if not student_ids or not project_ids:
        return
    course_ids = set(db.scalars(select(Project.course_id).where(Project.id.in_(project_ids))))
    for student_id in student_ids:
        for course_id in course_ids:
            ensure_enrollment(db, room.students[student_id], course_id)


def _percent(done: int, total: int) -> int:
    return floor(done * 100 / total) if total else 0


def student_item(room: Classroom, student: User) -> TeacherStudentItem:
    assigned, completed = room.counts(student.id)
    return TeacherStudentItem(
        id=student.id,
        first_name=student.first_name,
        last_name=student.last_name,
        email=student.email,
        linked_at=student.teacher_linked_at,
        group_names=sorted(room.groups[gid].name for gid in room.groups_of.get(student.id, set()) if gid in room.groups),
        assigned_projects=assigned,
        completed_projects=completed,
        progress_percent=_percent(completed, assigned),
        last_active_at=room.last_active(student.id),
    )


# -- Students ----------------------------------------------------------------


@router.get("/students", response_model=list[TeacherStudentItem])
def students(current_user: User = Depends(get_teacher_user), db: Session = Depends(get_db)):
    """Everyone who joined this teacher with their teacher ID."""
    room = load_classroom(db, current_user)
    return [student_item(room, student) for student in room.students.values()]


@router.get("/students/{student_id}", response_model=TeacherStudentDetail)
def student_detail(student_id: UUID, current_user: User = Depends(get_teacher_user), db: Session = Depends(get_db)):
    room = load_classroom(db, current_user)
    student = room.students.get(str(student_id))
    if student is None:
        raise HTTPException(status_code=404, detail="Student not found")
    projects = sorted(
        (room.projects[pid] for pid in room.assigned_ids(student.id) if pid in room.projects),
        key=lambda project: (course_rank(project.course), project.order_no),
    )
    return TeacherStudentDetail(
        **student_item(room, student).model_dump(),
        projects=[
            TeacherStudentProject(
                project_id=project.id,
                title=project.title,
                course_title=project.course.title,
                section=project.section,
                status=room.status(student.id, project.id),
                finished=bool((row := room.progress.get((student.id, project.id))) and row.finished_at),
                quiz_passed=bool(row and row.quiz_passed_at),
                quiz_best_percent=row.quiz_best_percent if row else None,
                due_at=room.due_at(student.id, project.id),
            )
            for project in projects
        ],
    )


# -- Groups ------------------------------------------------------------------


def group_item(room: Classroom, group: StudentGroup) -> GroupItem:
    members = [room.students[sid] for sid in room.group_members.get(group.id, set())]
    members.sort(key=lambda student: (student.first_name.lower(), student.last_name.lower()))
    return GroupItem(
        id=group.id,
        name=group.name,
        description=group.description or "",
        created_at=group.created_at,
        members=[GroupMemberItem(id=m.id, name=_full_name(m), email=m.email) for m in members],
        member_count=len(members),
        project_count=len({a.project_id for a in room.assignments if a.group_id == group.id}),
    )


def _own_group(db: Session, teacher: User, group_id: UUID) -> StudentGroup:
    group = db.scalar(select(StudentGroup).where(StudentGroup.id == str(group_id), StudentGroup.teacher_id == teacher.id))
    if group is None:
        raise HTTPException(status_code=404, detail="Group not found")
    return group


def _name_taken(db: Session, teacher: User, name: str, ignoring: str | None = None) -> bool:
    query = select(StudentGroup.id).where(StudentGroup.teacher_id == teacher.id, func.lower(StudentGroup.name) == name.lower())
    if ignoring:
        query = query.where(StudentGroup.id != ignoring)
    return db.scalar(query) is not None


@router.get("/groups", response_model=list[GroupItem])
def groups(current_user: User = Depends(get_teacher_user), db: Session = Depends(get_db)):
    room = load_classroom(db, current_user)
    return [group_item(room, group) for group in room.groups.values()]


@router.post("/groups", response_model=GroupItem, status_code=status.HTTP_201_CREATED)
def create_group(payload: GroupCreate, current_user: User = Depends(get_teacher_user), db: Session = Depends(get_db)):
    name = " ".join(payload.name.split())
    room = load_classroom(db, current_user)
    student_ids = _own_students(room, _ids(payload.student_ids, "students"))
    if _name_taken(db, current_user, name):
        raise HTTPException(status_code=409, detail="You already have a group with that name.")
    group = StudentGroup(teacher_id=current_user.id, name=name, description=payload.description.strip())
    db.add(group)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="You already have a group with that name.") from None
    for student_id in student_ids:
        db.add(StudentGroupMember(group_id=group.id, student_id=student_id))
    db.commit()
    return group_item(load_classroom(db, current_user), group)


@router.patch("/groups/{group_id}", response_model=GroupItem)
def update_group(
    group_id: UUID,
    payload: GroupUpdate,
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
):
    group = _own_group(db, current_user, group_id)
    room = load_classroom(db, current_user)
    if payload.name is not None:
        name = " ".join(payload.name.split())
        if _name_taken(db, current_user, name, ignoring=group.id):
            raise HTTPException(status_code=409, detail="You already have a group with that name.")
        group.name = name
    if payload.description is not None:
        group.description = payload.description.strip()
    if payload.student_ids is not None:
        wanted = set(_own_students(room, _ids(payload.student_ids, "students")))
        have = set(room.group_members.get(group.id, set()))
        for member in db.scalars(select(StudentGroupMember).where(StudentGroupMember.group_id == group.id)):
            if member.student_id not in wanted:
                db.delete(member)
        for student_id in wanted - have:
            db.add(StudentGroupMember(group_id=group.id, student_id=student_id))
        # New members now see the group's projects, so they need those courses.
        given = {a.project_id for a in room.assignments if a.group_id == group.id}
        _enroll(db, room, wanted - have, given)
    db.commit()
    return group_item(load_classroom(db, current_user), group)


@router.delete("/groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_group(group_id: UUID, current_user: User = Depends(get_teacher_user), db: Session = Depends(get_db)):
    """Deletes the group and what was given through it. Individual assignments stay."""
    group = _own_group(db, current_user, group_id)
    for assignment in db.scalars(select(ProjectAssignment).where(ProjectAssignment.group_id == group.id)):
        db.delete(assignment)
    db.delete(group)
    db.commit()


# -- Projects and giving them out --------------------------------------------


@router.get("/projects", response_model=list[CatalogCourseItem])
def catalog(current_user: User = Depends(get_teacher_user), db: Session = Depends(get_db)):
    """Every course and project a teacher can give, and how many of their students have each."""
    room = load_classroom(db, current_user)
    reach: dict[str, set[str]] = {}
    for assignment in room.assignments:
        reach.setdefault(assignment.project_id, set()).update(room.audience(assignment))
    courses = sorted(
        db.scalars(
            select(Course)
            .where(Course.is_published.is_(True))
            .options(selectinload(Course.projects.and_(Project.is_published.is_(True))))
        ),
        key=course_rank,
    )
    return [
        CatalogCourseItem(
            id=course.id,
            title=course.title,
            category=course.category,
            accent=course.accent,
            projects=[
                CatalogProjectItem(
                    id=project.id,
                    course_id=course.id,
                    course_title=course.title,
                    title=project.title,
                    description=project.description or "",
                    section=project.section,
                    section_tools=project.section_tools,
                    order_no=project.order_no,
                    student_count=len(reach.get(project.id, set())),
                )
                for project in course.projects
            ],
        )
        for course in courses
    ]


def assignment_item(room: Classroom, assignment: ProjectAssignment) -> ProjectAssignmentItem | None:
    project = room.projects.get(assignment.project_id)
    if project is None:
        return None
    audience = room.audience(assignment)
    if assignment.student_id:
        student = room.students.get(assignment.student_id)
        target_type, target_id, target_name = "STUDENT", assignment.student_id, _full_name(student) if student else "Student"
    else:
        group = room.groups.get(assignment.group_id or "")
        target_type, target_id, target_name = "GROUP", assignment.group_id or "", group.name if group else "Group"
    return ProjectAssignmentItem(
        id=assignment.id,
        project_id=project.id,
        project_title=project.title,
        course_title=project.course.title,
        target_type=target_type,
        target_id=target_id,
        target_name=target_name,
        student_count=len(audience),
        completed_count=sum(1 for sid in audience if room.complete(sid, project.id)),
        due_at=assignment.due_at,
        assigned_at=assignment.assigned_at,
    )


@router.get("/project-assignments", response_model=list[ProjectAssignmentItem])
def project_assignments(current_user: User = Depends(get_teacher_user), db: Session = Depends(get_db)):
    room = load_classroom(db, current_user)
    items = (assignment_item(room, assignment) for assignment in room.assignments)
    return [item for item in items if item is not None]


@router.post("/project-assignments", response_model=ProjectAssignmentResult, status_code=status.HTTP_201_CREATED)
def give_projects(
    payload: ProjectAssignmentCreate,
    current_user: User = Depends(get_teacher_user),
    db: Session = Depends(get_db),
):
    """Gives every chosen project to every chosen student and group."""
    if not payload.student_ids and not payload.group_ids:
        raise HTTPException(status_code=422, detail="Choose at least one student or group.")
    room = load_classroom(db, current_user)
    project_ids = _ids(payload.project_ids, "projects")
    student_ids = _own_students(room, _ids(payload.student_ids, "students"))
    group_ids = _ids(payload.group_ids, "groups")
    if any(gid not in room.groups for gid in group_ids):
        raise HTTPException(status_code=422, detail="One of the groups is not yours.")
    found = set(db.scalars(select(Project.id).where(Project.id.in_(project_ids), Project.is_published.is_(True))))
    if found != set(project_ids):
        raise HTTPException(status_code=404, detail="One of the projects was not found.")

    existing = {(a.project_id, a.student_id, a.group_id) for a in room.assignments}
    created = already = 0
    reached: set[str] = set()
    for project_id in project_ids:
        for student_id in student_ids:
            reached.add(student_id)
            if (project_id, student_id, None) in existing:
                already += 1
                continue
            db.add(ProjectAssignment(teacher_id=current_user.id, project_id=project_id, student_id=student_id, due_at=payload.due_at))
            created += 1
        for group_id in group_ids:
            reached |= room.group_members.get(group_id, set())
            if (project_id, None, group_id) in existing:
                already += 1
                continue
            db.add(ProjectAssignment(teacher_id=current_user.id, project_id=project_id, group_id=group_id, due_at=payload.due_at))
            created += 1
    _enroll(db, room, reached, set(project_ids))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()  # the same request arrived twice at once; the first one won
        raise HTTPException(status_code=409, detail="These projects were just given. Refresh and check.") from None
    return ProjectAssignmentResult(created=created, already_assigned=already, students_reached=len(reached))


@router.delete("/project-assignments/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT)
def take_back_assignment(
    assignment_id: UUID, current_user: User = Depends(get_teacher_user), db: Session = Depends(get_db)
):
    """Stops giving a project to a student or group. What students already did is kept."""
    assignment = db.scalar(
        select(ProjectAssignment).where(
            ProjectAssignment.id == str(assignment_id), ProjectAssignment.teacher_id == current_user.id
        )
    )
    if assignment is None:
        raise HTTPException(status_code=404, detail="Assignment not found")
    db.delete(assignment)
    db.commit()

