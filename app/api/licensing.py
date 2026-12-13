"""Licence enforcement.

The account is the licence: a user carries a plan and an optional expiry, and
`User.license_active` decides whether the studio may be opened. Routes that
serve licensed functionality depend on `require_active_license` rather than
re-deriving that rule.
"""

from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, status

from app.api.dependencies import get_current_user
from app.core.config import get_settings
from app.models import User

# 402 rather than 403: the account is authenticated and valid, the licence is
# simply not current. The client uses this to route to the renewal screen.
LICENSE_REQUIRED_STATUS = status.HTTP_402_PAYMENT_REQUIRED


def initial_license_expiry() -> datetime | None:
    """Expiry stamped on a newly registered account, or None for perpetual."""
    days = get_settings().trial_period_days
    if days <= 0:
        return None
    return datetime.now(timezone.utc) + timedelta(days=days)


def require_active_license(current_user: User = Depends(get_current_user)) -> User:
    if not current_user.license_active:
        raise HTTPException(
            status_code=LICENSE_REQUIRED_STATUS,
            detail=(
                "Your Thanthrajnana licence has expired. "
                f"Renew at {get_settings().license_purchase_url} to keep using the studio."
            ),
        )
    return current_user
