"""Thanthrajnana Device Agent wire protocol.

Every frame exchanged over the agent WebSocket uses one versioned envelope:

    {
      "protocol_version": "1.0",
      "message_type": "UPLOAD",
      "request_id": "...",
      "device_id": "...",
      "payload": {}
    }

The message type vocabulary below is a closed set. Anything outside it is
rejected before it reaches a handler, which is what keeps the cloud from
asking an agent to do something the agent did not opt into. In particular
there is deliberately no "run this command" message: the cloud can only ask
for operations named here, and the agent maps each name to a fixed
arduino-cli invocation it builds itself.
"""

from __future__ import annotations

from typing import Any, Final

PROTOCOL_VERSION: Final = "1.0"

# --- Agent -> Cloud -------------------------------------------------------
CONNECT: Final = "CONNECT"
PAIR: Final = "PAIR"
HEARTBEAT: Final = "HEARTBEAT"
DEVICE_LIST: Final = "DEVICE_LIST"
DEVICE_CONNECTED: Final = "DEVICE_CONNECTED"
DEVICE_DISCONNECTED: Final = "DEVICE_DISCONNECTED"
JOB_STARTED: Final = "JOB_STARTED"
JOB_PROGRESS: Final = "JOB_PROGRESS"
JOB_SUCCESS: Final = "JOB_SUCCESS"
JOB_FAILED: Final = "JOB_FAILED"
SERIAL_DATA: Final = "SERIAL_DATA"

# --- Cloud -> Agent -------------------------------------------------------
CONNECT_ACK: Final = "CONNECT_ACK"
HEARTBEAT_ACK: Final = "HEARTBEAT_ACK"
COMPILE: Final = "COMPILE"
UPLOAD: Final = "UPLOAD"
SERIAL_START: Final = "SERIAL_START"
SERIAL_STOP: Final = "SERIAL_STOP"
RESET_BOARD: Final = "RESET_BOARD"
ERROR: Final = "ERROR"

#: Messages an agent is allowed to send to the cloud.
AGENT_TO_CLOUD: Final[frozenset[str]] = frozenset(
    {
        CONNECT,
        PAIR,
        HEARTBEAT,
        DEVICE_LIST,
        DEVICE_CONNECTED,
        DEVICE_DISCONNECTED,
        JOB_STARTED,
        JOB_PROGRESS,
        JOB_SUCCESS,
        JOB_FAILED,
        SERIAL_DATA,
    }
)

#: Operations the cloud may ask an agent to perform. This is the security
#: whitelist referenced by the agent; adding to it is an explicit decision.
CLOUD_TO_AGENT_OPERATIONS: Final[frozenset[str]] = frozenset(
    {COMPILE, UPLOAD, SERIAL_START, SERIAL_STOP, RESET_BOARD}
)

CLOUD_TO_AGENT: Final[frozenset[str]] = CLOUD_TO_AGENT_OPERATIONS | {
    CONNECT_ACK,
    HEARTBEAT_ACK,
    ERROR,
}

#: Job operations that may be created through the REST jobs endpoint.
JOB_OPERATIONS: Final[frozenset[str]] = frozenset({COMPILE, UPLOAD, RESET_BOARD})

JOB_PENDING: Final = "PENDING"
JOB_DISPATCHED: Final = "DISPATCHED"
JOB_RUNNING: Final = "RUNNING"
JOB_SUCCEEDED: Final = "SUCCEEDED"
JOB_FAILED_STATUS: Final = "FAILED"

TERMINAL_JOB_STATUSES: Final[frozenset[str]] = frozenset({JOB_SUCCEEDED, JOB_FAILED_STATUS})


def envelope(
    message_type: str,
    payload: dict[str, Any] | None = None,
    *,
    request_id: str | None = None,
    device_id: str | None = None,
) -> dict[str, Any]:
    """Build a protocol frame. Used for everything the cloud sends."""
    return {
        "protocol_version": PROTOCOL_VERSION,
        "message_type": message_type,
        "request_id": request_id,
        "device_id": device_id,
        "payload": payload or {},
    }


class ProtocolError(ValueError):
    """Raised when a frame is malformed or uses a disallowed message type."""


def parse_agent_frame(raw: Any) -> dict[str, Any]:
    """Validate an inbound agent frame, rejecting anything off-vocabulary."""
    if not isinstance(raw, dict):
        raise ProtocolError("Frame must be a JSON object")

    version = raw.get("protocol_version")
    if version != PROTOCOL_VERSION:
        raise ProtocolError(f"Unsupported protocol_version: {version!r}")

    message_type = raw.get("message_type")
    if not isinstance(message_type, str) or message_type not in AGENT_TO_CLOUD:
        raise ProtocolError(f"Unsupported message_type: {message_type!r}")

    payload = raw.get("payload", {})
    if payload is None:
        payload = {}
    if not isinstance(payload, dict):
        raise ProtocolError("payload must be an object")

    request_id = raw.get("request_id")
    device_id = raw.get("device_id")
    if request_id is not None and not isinstance(request_id, str):
        raise ProtocolError("request_id must be a string")
    if device_id is not None and not isinstance(device_id, str):
        raise ProtocolError("device_id must be a string")

    return {
        "message_type": message_type,
        "request_id": request_id,
        "device_id": device_id,
        "payload": payload,
    }
