from __future__ import annotations

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.agent.security import decode_agent_token, verify_secret
from app.db.database import get_db
from app.models.models import Agent

agent_scheme = HTTPBearer(auto_error=False)


def resolve_agent(token: str, db: Session) -> Agent:
    """Shared by the REST dependency and the WebSocket handshake."""
    invalid = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid agent credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = decode_agent_token(token)
    except ValueError as exc:
        raise invalid from exc

    agent = db.get(Agent, payload["sub"])
    if agent is None or agent.is_revoked or agent.owner_id is None:
        raise invalid

    # A revoked-and-reissued token must not keep working: the stored hash is
    # the authority, not the signature alone.
    if not agent.token_hash or not verify_secret(token, agent.token_hash):
        raise invalid
    return agent


def get_current_agent(
    credentials: HTTPAuthorizationCredentials | None = Depends(agent_scheme),
    db: Session = Depends(get_db),
) -> Agent:
    if credentials is None or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing agent credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return resolve_agent(credentials.credentials, db)
