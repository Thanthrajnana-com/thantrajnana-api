"""A teacher's whole class, loaded once so each screen answers from memory.

A class is small (tens to a few hundred students), so loading the students,
groups, assignments and progress together costs less than asking per student.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.learning.service import is_complete, project_status
from app.learning.views import question_counts
from app.models import (
    Project,
    ProjectAssignment,
    ProjectProgress,
    StudentGroup,
    StudentGroupMember,
    User,
)


@dataclass
class Classroom:
    teacher: User
    students: dict[str, User]
    groups: dict[str, StudentGroup]
    group_members: dict[str, set[str]]  # group id -> student ids
    groups_of: dict[str, set[str]]  # student id -> group ids
    assignments: list[ProjectAssignment]
    projects: dict[str, Project]
    quiz_size: dict[str, int]
    progress: dict[tuple[str, str], ProjectProgress] = field(default_factory=dict)

    def audience(self, assignment: ProjectAssignment) -> set[str]:
        """The students an assignment reaches today."""
        if assignment.student_id:
            return {assignment.student_id} & self.students.keys()
        return self.group_members.get(assignment.group_id or "", set())

    def assigned_ids(self, student_id: str) -> set[str]:
        mine = self.groups_of.get(student_id, set())
        return {
            a.project_id
            for a in self.assignments
            if a.student_id == student_id or (a.group_id is not None and a.group_id in mine)
        }

    def due_at(self, student_id: str, project_id: str) -> datetime | None:
        mine = self.groups_of.get(student_id, set())
        dates = [
            a.due_at
            for a in self.assignments
            if a.project_id == project_id and (a.student_id == student_id or (a.group_id is not None and a.group_id in mine))
        ]
        known = [date for date in dates if date is not None]
        return min(known) if known else None

    def complete(self, student_id: str, project_id: str) -> bool:
        return is_complete(self.progress.get((student_id, project_id)), self.quiz_size.get(project_id, 0) > 0)

    def status(self, student_id: str, project_id: str) -> str:
        return project_status(self.progress.get((student_id, project_id)), self.quiz_size.get(project_id, 0) > 0)

    def counts(self, student_id: str) -> tuple[int, int]:
        """(assigned, completed) over every project the student was given."""
        ids = {pid for pid in self.assigned_ids(student_id) if pid in self.projects}
        return len(ids), sum(1 for pid in ids if self.complete(student_id, pid))

    def last_active(self, student_id: str) -> datetime | None:
        times = [row.updated_at for (sid, _), row in self.progress.items() if sid == student_id and row.updated_at]
        return max(times) if times else None


def load_classroom(db: Session, teacher: User) -> Classroom:
    students = {
        student.id: student
        for student in db.scalars(
            select(User)
            .where(User.teacher_id == teacher.id, User.role == "STUDENT", User.is_active.is_(True))
            .order_by(User.first_name, User.last_name)
        )
    }
    groups = {
        group.id: group
        for group in db.scalars(
            select(StudentGroup).where(StudentGroup.teacher_id == teacher.id).order_by(StudentGroup.name)
        )
    }
    group_members: dict[str, set[str]] = {group_id: set() for group_id in groups}
    groups_of: dict[str, set[str]] = defaultdict(set)
    if groups:
        for member in db.scalars(select(StudentGroupMember).where(StudentGroupMember.group_id.in_(groups))):
            if member.student_id in students:  # someone who left is not in the class any more
                group_members[member.group_id].add(member.student_id)
                groups_of[member.student_id].add(member.group_id)
    assignments = list(
        db.scalars(
            select(ProjectAssignment)
            .where(ProjectAssignment.teacher_id == teacher.id)
            .order_by(ProjectAssignment.assigned_at.desc())
        )
    )
    project_ids = {a.project_id for a in assignments}
    projects = {
        project.id: project
        for project in db.scalars(
            select(Project).where(Project.id.in_(list(project_ids))).options(selectinload(Project.course))
        )
    }
    progress = {}
    if students and project_ids:
        progress = {
            (row.student_id, row.project_id): row
            for row in db.scalars(
                select(ProjectProgress).where(
                    ProjectProgress.student_id.in_(students), ProjectProgress.project_id.in_(project_ids)
                )
            )
        }
    return Classroom(
        teacher=teacher,
        students=students,
        groups=groups,
        group_members=group_members,
        groups_of=dict(groups_of),
        assignments=assignments,
        projects=projects,
        quiz_size=question_counts(db, list(project_ids)),
        progress=progress,
    )
