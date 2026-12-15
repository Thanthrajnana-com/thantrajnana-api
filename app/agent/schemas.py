from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent.protocol import JOB_OPERATIONS
from app.studio.boards import SUPPORTED_BOARDS


class PairingRequest(BaseModel):
    """Sent by an unpaired agent to obtain a code the user can type."""

    name: str = Field(default="Thanthrajnana Agent", min_length=1, max_length=160)
    platform: str = Field(default="unknown", max_length=40)
    arch: str = Field(default="unknown", max_length=40)
    agent_version: str = Field(default="0.0.0", max_length=40)


class PairingRequestResponse(BaseModel):
    agent_id: str
    pairing_code: str
    poll_secret: str
    expires_at: datetime


class PairingClaim(BaseModel):
    """Sent by a signed-in user from the web app."""

    code: str = Field(min_length=4, max_length=20)


class PairingClaimResponse(BaseModel):
    agent_id: str
    agent_name: str
    claimed: bool
    message: str


class PairingPoll(BaseModel):
    agent_id: str
    poll_secret: str


class PairingPollResponse(BaseModel):
    status: str
    agent_token: str | None = None
    owner_id: str | None = None
    owner_email: str | None = None
    message: str


class AgentPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    platform: str
    arch: str
    agent_version: str
    is_online: bool
    last_seen_at: datetime | None
    paired_at: datetime | None


class DevicePublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    agent_id: str
    port: str
    description: str
    hwid: str
    board_id: str | None
    fqbn: str | None
    is_connected: bool
    last_seen_at: datetime


class JobCreate(BaseModel):
    agent_id: str
    operation: str
    board_id: str | None = None
    port: str | None = None
    device_id: str | None = None
    code: str = Field(default="", max_length=300_000)

    @field_validator("operation")
    @classmethod
    def validate_operation(cls, value: str) -> str:
        if value not in JOB_OPERATIONS:
            allowed = ", ".join(sorted(JOB_OPERATIONS))
            raise ValueError(f"Unsupported operation. Allowed: {allowed}")
        return value

    @field_validator("board_id")
    @classmethod
    def validate_board(cls, value: str | None) -> str | None:
        if value is not None and value not in SUPPORTED_BOARDS:
            raise ValueError("Unsupported board")
        return value


class JobPublic(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    agent_id: str
    device_id: str | None
    operation: str
    status: str
    board_id: str | None
    port: str | None
    progress: int
    stdout: str
    stderr: str
    error: str | None
    duration_ms: int | None
    created_at: datetime
    updated_at: datetime
