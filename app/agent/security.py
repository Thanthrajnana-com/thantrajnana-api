"""Agent credential issuing and verification.

Agent tokens are long-lived (unlike the 24h user tokens) because a paired
desktop install should keep working without a human present. To keep that
safe the token carries role=AGENT and a per-issue jti, and only a hash of it
is stored server-side, so database contents alone cannot impersonate an agent.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

import jwt
from jwt import InvalidTokenError

from app.core.config import settings
from app.core.security import ALGORITHM

AGENT_ROLE = "AGENT"
AGENT_TOKEN_TTL_DAYS = 365

# Unambiguous alphabet: no O/0/I/1 so a student reading a code off a screen
# and typing it into the web app does not fail on lookalike characters.
_PAIRING_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
PAIRING_CODE_LENGTH = 8
PAIRING_CODE_TTL_MINUTES = 10
PAIRING_MAX_POLL_ATTEMPTS = 600


def generate_pairing_code() -> str:
    body = "".join(secrets.choice(_PAIRING_ALPHABET) for _ in range(PAIRING_CODE_LENGTH))
    return f"{body[:4]}-{body[4:]}"


def normalize_pairing_code(value: str) -> str:
    """Accept user typing: lowercase, missing dash, stray spaces."""
    cleaned = "".join(ch for ch in value.upper() if ch.isalnum())
    if len(cleaned) != PAIRING_CODE_LENGTH:
        return cleaned
    return f"{cleaned[:4]}-{cleaned[4:]}"


def generate_secret() -> str:
    return secrets.token_urlsafe(32)


def hash_secret(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def verify_secret(value: str, expected_hash: str) -> bool:
    return hmac.compare_digest(hash_secret(value), expected_hash)


def pairing_expiry() -> datetime:
    return datetime.now(timezone.utc) + timedelta(minutes=PAIRING_CODE_TTL_MINUTES)


def create_agent_token(agent_id: str, owner_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": agent_id,
        "role": AGENT_ROLE,
        "owner_id": owner_id,
        "jti": secrets.token_hex(16),
        "iat": now,
        "exp": now + timedelta(days=AGENT_TOKEN_TTL_DAYS),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=ALGORITHM)


def decode_agent_token(token: str) -> dict[str, Any]:
    try:
        payload = jwt.decode(token, settings.secret_key, algorithms=[ALGORITHM])
    except InvalidTokenError as exc:
        raise ValueError("Invalid or expired agent token") from exc

    if payload.get("role") != AGENT_ROLE:
        raise ValueError("Token is not an agent token")
    if not payload.get("sub"):
        raise ValueError("Agent token is missing a subject")
    return payload
