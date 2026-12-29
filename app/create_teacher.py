"""Creates a teacher account. There is no sign-up for teachers.

    python -m app.create_teacher
"""

from getpass import getpass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.database import SessionLocal
from app.learning.service import give_teacher_code
from app.models import Course, TeacherCourse, User


def create_teacher(db: Session, email: str, first_name: str, last_name: str, password: str) -> User:
    email, first_name, last_name = email.strip().lower(), first_name.strip(), last_name.strip()
    if "@" not in email or not first_name:
        raise ValueError("An email address and a first name are required.")
    if len(password) < 8:
        raise ValueError("The password needs at least 8 characters.")
    if db.scalar(select(User).where(User.email == email)):
        raise ValueError("That email is already registered.")

    teacher = User(
        first_name=first_name,
        last_name=last_name,
        email=email,
        password_hash=hash_password(password),
        role="TEACHER",
        avatar_initials=(first_name[:1] + last_name[:1]).upper(),
    )
    db.add(teacher)
    db.flush()
    give_teacher_code(db, teacher)
    db.add_all(TeacherCourse(teacher_id=teacher.id, course_id=course.id) for course in db.scalars(select(Course)))
    db.commit()
    return teacher


def main() -> None:
    email = input("Email: ")
    first_name = input("First name: ")
    last_name = input("Last name: ")
    password = getpass("Password (8 characters or more): ")
    if password != getpass("Password again: "):
        raise SystemExit("The passwords do not match.")
    with SessionLocal() as db:
        try:
            teacher = create_teacher(db, email, first_name, last_name, password)
        except ValueError as error:
            raise SystemExit(str(error)) from error
        print(f"Created {teacher.email}. Teacher ID: {teacher.teacher_code}")


if __name__ == "__main__":
    main()
