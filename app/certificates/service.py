"""Issuing and looking up course certificates.

Every certificate has two identifiers:

* ``certificate_number`` is the short ID printed on the certificate.
* ``verification_code`` is a long random code that goes into the QR code and the
  public verify page. It cannot be guessed, so nobody can browse other
  students' certificates by trying numbers.
"""

import re
import secrets
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import Certificate, Course, Project, User

# No 0, O, 1 or I, so a code read off a printout is not ambiguous.
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
CODE_LENGTH = 12
NUMBER_SUFFIX_LENGTH = 6


def _random(length: int) -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(length))


def new_verification_code() -> str:
    return _random(CODE_LENGTH)


def format_code(code: str) -> str:
    """K7M4Q9XB2WZC -> K7M4-Q9XB-2WZC, which is easier to read and type."""
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


def normalise_code(raw: str) -> str:
    """Accepts a code with dashes, spaces or any letter case."""
    return re.sub(r"[^A-Za-z0-9]", "", raw).upper()


def verify_url(code: str) -> str:
    return f"{settings.frontend_url.rstrip('/')}/verify/{format_code(code)}"


def person_name(user: User) -> str:
    return " ".join(f"{user.first_name} {user.last_name}".split())


def _new_number(db: Session, year: int) -> str:
    for _ in range(20):
        number = f"TJ-{year}-{_random(NUMBER_SUFFIX_LENGTH)}"
        if not db.scalar(select(Certificate.id).where(Certificate.certificate_number == number)):
            return number
    raise RuntimeError("Could not find a free certificate number")


def published_project_count(db: Session, course_id: str) -> int:
    return int(
        db.scalar(
            select(func.count(Project.id)).where(Project.course_id == course_id, Project.is_published.is_(True))
        )
        or 0
    )


def issue_certificate(
    db: Session,
    student: User,
    course: Course,
    issued_at: datetime | None = None,
    project_count: int | None = None,
) -> Certificate:
    """Returns the student's certificate for the course, creating it if needed.

    Safe to call twice, even at the same moment from two requests: the unique
    (student, course) constraint decides, and the loser gets the winner's row.
    """
    lookup = select(Certificate).where(
        Certificate.student_id == student.id, Certificate.course_id == course.id
    )
    existing = db.scalar(lookup)
    if existing:
        return existing

    certificate = Certificate(
        student_id=student.id,
        course_id=course.id,
        certificate_number=_new_number(db, (issued_at or datetime.now()).year),
        verification_code=new_verification_code(),
        # Kept as they are today, so renaming the student or the course later
        # does not change a certificate that has already been handed out.
        recipient_name=person_name(student),
        course_title=course.title,
        project_count=project_count if project_count is not None else published_project_count(db, course.id),
    )
    if issued_at:
        certificate.issued_at = issued_at
    try:
        with db.begin_nested():
            db.add(certificate)
            db.flush()
    except IntegrityError:
        existing = db.scalar(lookup)
        if existing:
            return existing
        raise
    return certificate


def complete_missing_details(db: Session) -> int:
    """Gives certificates issued before these fields existed their code and snapshot.

    Runs at startup and is safe to repeat: it only touches rows that are missing
    something. Numbers already printed or shared are left exactly as they are.
    """
    rows = db.execute(
        select(Certificate, User, Course)
        .join(User, User.id == Certificate.student_id)
        .join(Course, Course.id == Certificate.course_id)
        .where(
            or_(
                Certificate.verification_code.is_(None),
                Certificate.recipient_name.is_(None),
                Certificate.course_title.is_(None),
                Certificate.project_count.is_(None),
            )
        )
    ).all()
    for certificate, student, course in rows:
        if not certificate.verification_code:
            certificate.verification_code = new_verification_code()
        if not certificate.recipient_name:
            certificate.recipient_name = person_name(student)
        if not certificate.course_title:
            certificate.course_title = course.title
        if certificate.project_count is None:
            certificate.project_count = published_project_count(db, course.id)
    if rows:
        db.commit()
    return len(rows)
