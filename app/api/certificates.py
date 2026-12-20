"""Public certificate verification: the page a certificate's QR code opens."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.certificates.service import CODE_LENGTH, normalise_code, published_project_count
from app.db.database import get_db
from app.models import Certificate
from app.schemas import CertificateVerification

router = APIRouter(prefix="/certificates", tags=["Certificates"])


@router.get("/verify/{code}", response_model=CertificateVerification)
def verify_certificate(code: str, db: Session = Depends(get_db)) -> CertificateVerification:
    """No login needed. Shows only what is printed on the certificate itself.

    The code is long and random, so it cannot be guessed, and there is no way to
    list or search certificates.
    """
    normalised = normalise_code(code)
    certificate = (
        db.scalar(
            select(Certificate)
            .where(Certificate.verification_code == normalised)
            .options(selectinload(Certificate.course))
        )
        if len(normalised) == CODE_LENGTH
        else None
    )
    if not certificate:
        raise HTTPException(status_code=404, detail="We could not find a certificate with that code.")
    return CertificateVerification(
        valid=True,
        certificate_number=certificate.certificate_number,
        recipient_name=certificate.recipient_name or "",
        course_title=certificate.course_title or certificate.course.title,
        project_count=certificate.project_count or published_project_count(db, certificate.course_id),
        issued_at=certificate.issued_at,
    )
