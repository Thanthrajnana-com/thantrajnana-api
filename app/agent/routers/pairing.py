"""First-run pairing: agent shows a code, a signed-in user claims it.

The agent is unauthenticated when it starts, so `request` is open. That is
safe because a code on its own grants nothing -- credentials are only issued
to the caller that also holds the poll_secret, which never leaves the agent
and is never shown to the claiming user. So knowing (or guessing) somebody
else's on-screen code does not let an attacker collect their agent token.
"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.schemas import (
    PairingClaim,
    PairingClaimResponse,
    PairingPoll,
    PairingPollResponse,
    PairingRequest,
    PairingRequestResponse,
)
from app.agent.security import (
    PAIRING_MAX_POLL_ATTEMPTS,
    create_agent_token,
    generate_pairing_code,
    generate_secret,
    hash_secret,
    normalize_pairing_code,
    pairing_expiry,
    verify_secret,
)
from app.api.dependencies import get_current_user
from app.db.database import get_db
from app.models.models import Agent, PairingCode, User

router = APIRouter(prefix="/agent/pairing", tags=["Device Agent Pairing"])


def _as_aware(value: datetime | None) -> datetime | None:
    """SQLite hands back naive datetimes; compare everything in UTC."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


@router.post("/request", response_model=PairingRequestResponse, status_code=status.HTTP_201_CREATED)
def request_pairing(payload: PairingRequest, db: Session = Depends(get_db)) -> PairingRequestResponse:
    agent = Agent(
        name=payload.name.strip() or "Thanthrajnana Agent",
        platform=payload.platform,
        arch=payload.arch,
        agent_version=payload.agent_version,
    )
    db.add(agent)
    db.flush()

    poll_secret = generate_secret()

    # Retry on the (vanishingly unlikely) collision with a live code rather
    # than returning a code that already belongs to somebody else's agent.
    for _ in range(10):
        code = generate_pairing_code()
        if db.scalar(select(PairingCode).where(PairingCode.code == code)) is None:
            break
    else:
        raise HTTPException(status_code=503, detail="Could not allocate a pairing code. Try again.")

    entry = PairingCode(
        code=code,
        agent_id=agent.id,
        poll_secret_hash=hash_secret(poll_secret),
        expires_at=pairing_expiry(),
    )
    db.add(entry)
    db.commit()
    db.refresh(entry)

    return PairingRequestResponse(
        agent_id=agent.id,
        pairing_code=entry.code,
        poll_secret=poll_secret,
        expires_at=entry.expires_at,
    )


@router.post("/claim", response_model=PairingClaimResponse)
def claim_pairing(
    payload: PairingClaim,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> PairingClaimResponse:
    code = normalize_pairing_code(payload.code)
    entry = db.scalar(select(PairingCode).where(PairingCode.code == code))
    if entry is None:
        raise HTTPException(status_code=404, detail="That pairing code is not valid.")

    now = datetime.now(timezone.utc)
    if _as_aware(entry.expires_at) < now:
        raise HTTPException(status_code=410, detail="That pairing code has expired. Restart pairing in the desktop app.")
    if entry.claimed_by_id is not None:
        raise HTTPException(status_code=409, detail="That pairing code has already been used.")

    agent = db.get(Agent, entry.agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="The agent for that code no longer exists.")

    entry.claimed_by_id = current_user.id
    entry.claimed_at = now
    agent.owner_id = current_user.id
    agent.paired_at = now
    db.commit()

    return PairingClaimResponse(
        agent_id=agent.id,
        agent_name=agent.name,
        claimed=True,
        message=f"{agent.name} is now linked to your account.",
    )


@router.post("/poll", response_model=PairingPollResponse)
def poll_pairing(payload: PairingPoll, db: Session = Depends(get_db)) -> PairingPollResponse:
    entry = db.scalar(select(PairingCode).where(PairingCode.agent_id == payload.agent_id))
    if entry is None:
        raise HTTPException(status_code=404, detail="No pairing in progress for this agent.")

    if not verify_secret(payload.poll_secret, entry.poll_secret_hash):
        raise HTTPException(status_code=403, detail="Invalid pairing secret.")

    # Bound polling so an abandoned agent cannot hold a code open forever.
    entry.attempts += 1
    if entry.attempts > PAIRING_MAX_POLL_ATTEMPTS:
        db.delete(entry)
        db.commit()
        return PairingPollResponse(status="EXPIRED", message="Pairing timed out. Restart pairing.")

    now = datetime.now(timezone.utc)
    if _as_aware(entry.expires_at) < now:
        db.delete(entry)
        db.commit()
        return PairingPollResponse(status="EXPIRED", message="Pairing code expired. Restart pairing.")

    if entry.claimed_by_id is None:
        db.commit()
        return PairingPollResponse(status="PENDING", message="Waiting for the code to be entered.")

    agent = db.get(Agent, entry.agent_id)
    owner = db.get(User, entry.claimed_by_id)
    if agent is None or owner is None:
        raise HTTPException(status_code=404, detail="Pairing target no longer exists.")

    token = create_agent_token(agent.id, owner.id)
    agent.token_hash = hash_secret(token)

    # The code is single-use: consume it the moment credentials are handed out.
    db.delete(entry)
    db.commit()

    return PairingPollResponse(
        status="PAIRED",
        agent_token=token,
        owner_id=owner.id,
        owner_email=owner.email,
        message=f"Paired with {owner.email}.",
    )
