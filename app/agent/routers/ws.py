"""The persistent agent channel.

All database work is pushed to a worker thread: the project uses a synchronous
SQLAlchemy session, and doing that inline would block the event loop for every
other agent sharing this worker.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

import anyio
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from sqlalchemy import select

from app.agent import protocol
from app.agent.dependencies import resolve_agent
from app.agent.manager import agent_manager
from app.db.database import SessionLocal
from app.models.models import Agent, Device, Job

logger = logging.getLogger(__name__)

router = APIRouter(tags=["Device Agent Channel"])

WS_UNAUTHORIZED = 4401
WS_PROTOCOL_ERROR = 4400

MAX_LOG_CHARS = 200_000


def _extract_token(websocket: WebSocket) -> str | None:
    """Prefer the Authorization header; fall back to a query param.

    The query param exists because browser WebSocket clients cannot set
    headers. Desktop agents should use the header -- query strings routinely
    end up in proxy and server access logs.
    """
    header = websocket.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip() or None
    token = websocket.query_params.get("token")
    return token.strip() if token else None


def _authenticate(token: str) -> tuple[str, str] | None:
    with SessionLocal() as db:
        try:
            agent = resolve_agent(token, db)
        except Exception:  # noqa: BLE001 - any failure is an auth failure here
            return None
        agent.is_online = True
        agent.last_seen_at = datetime.now(timezone.utc)
        db.commit()
        return agent.id, agent.owner_id or ""


def _mark_offline(agent_id: str) -> None:
    with SessionLocal() as db:
        agent = db.get(Agent, agent_id)
        if agent is not None:
            agent.is_online = False
            agent.last_seen_at = datetime.now(timezone.utc)
            db.commit()


def _touch(agent_id: str) -> None:
    with SessionLocal() as db:
        agent = db.get(Agent, agent_id)
        if agent is not None:
            agent.last_seen_at = datetime.now(timezone.utc)
            db.commit()


def _device_key(entry: dict[str, Any]) -> str:
    hwid = str(entry.get("hwid") or "").strip()
    port = str(entry.get("port") or "").strip()
    # hwid is stable across replug; port alone is not. Fall back to port when a
    # platform gives us no hwid at all.
    return hwid or port


def _sync_devices(agent_id: str, entries: list[dict[str, Any]], replace: bool) -> None:
    """`replace=True` means the payload is a full authoritative device list."""
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        seen: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            key = _device_key(entry)
            port = str(entry.get("port") or "").strip()
            if not key or not port:
                continue
            seen.add(key)

            device = db.scalar(
                select(Device).where(Device.agent_id == agent_id, Device.device_key == key)
            )
            if device is None:
                device = Device(agent_id=agent_id, device_key=key, port=port)
                db.add(device)

            device.port = port
            device.description = str(entry.get("description") or "")[:260]
            device.hwid = str(entry.get("hwid") or "")[:260]
            device.board_id = (entry.get("board_id") or None) and str(entry["board_id"])[:80]
            device.fqbn = (entry.get("fqbn") or None) and str(entry["fqbn"])[:120]
            device.is_connected = True
            device.last_seen_at = now

        if replace:
            # A full DEVICE_LIST is authoritative: anything absent is unplugged.
            others = db.scalars(select(Device).where(Device.agent_id == agent_id)).all()
            for device in others:
                if device.device_key not in seen and device.is_connected:
                    device.is_connected = False
        db.commit()


def _disconnect_device(agent_id: str, entry: dict[str, Any]) -> None:
    key = _device_key(entry)
    if not key:
        return
    with SessionLocal() as db:
        device = db.scalar(
            select(Device).where(Device.agent_id == agent_id, Device.device_key == key)
        )
        if device is not None:
            device.is_connected = False
            device.last_seen_at = datetime.now(timezone.utc)
            db.commit()


def _update_job(agent_id: str, message_type: str, payload: dict[str, Any]) -> None:
    job_id = payload.get("job_id")
    if not isinstance(job_id, str) or not job_id:
        return

    with SessionLocal() as db:
        job = db.get(Job, job_id)
        # Scope the lookup to the reporting agent so one agent cannot write
        # results into another agent's job by guessing an id.
        if job is None or job.agent_id != agent_id:
            return
        if job.status in protocol.TERMINAL_JOB_STATUSES:
            return

        if message_type == protocol.JOB_STARTED:
            job.status = protocol.JOB_RUNNING
        elif message_type == protocol.JOB_PROGRESS:
            job.status = protocol.JOB_RUNNING
            progress = payload.get("progress")
            if isinstance(progress, (int, float)):
                job.progress = max(0, min(100, int(progress)))
        elif message_type == protocol.JOB_SUCCESS:
            job.status = protocol.JOB_SUCCEEDED
            job.progress = 100
        elif message_type == protocol.JOB_FAILED:
            job.status = protocol.JOB_FAILED_STATUS
            job.error = str(payload.get("error") or "The agent reported a failure.")[:4000]

        if isinstance(payload.get("stdout"), str):
            job.stdout = (job.stdout + payload["stdout"])[-MAX_LOG_CHARS:]
        if isinstance(payload.get("stderr"), str):
            job.stderr = (job.stderr + payload["stderr"])[-MAX_LOG_CHARS:]
        if isinstance(payload.get("duration_ms"), int):
            job.duration_ms = payload["duration_ms"]
        db.commit()


@router.websocket("/agent/ws")
async def agent_channel(websocket: WebSocket) -> None:
    token = _extract_token(websocket)
    if not token:
        await websocket.close(code=WS_UNAUTHORIZED, reason="Missing agent token")
        return

    identity = await anyio.to_thread.run_sync(_authenticate, token)
    if identity is None:
        await websocket.close(code=WS_UNAUTHORIZED, reason="Invalid agent token")
        return

    agent_id, owner_id = identity
    await websocket.accept()
    await agent_manager.register(agent_id, websocket)
    await websocket.send_json(
        protocol.envelope(
            protocol.CONNECT_ACK,
            {"agent_id": agent_id, "owner_id": owner_id, "heartbeat_interval_seconds": 30},
        )
    )

    try:
        while True:
            raw = await websocket.receive_json()
            try:
                frame = protocol.parse_agent_frame(raw)
            except protocol.ProtocolError as exc:
                await websocket.send_json(protocol.envelope(protocol.ERROR, {"error": str(exc)}))
                continue

            message_type = frame["message_type"]
            payload = frame["payload"]

            if message_type == protocol.HEARTBEAT:
                await anyio.to_thread.run_sync(_touch, agent_id)
                await websocket.send_json(
                    protocol.envelope(protocol.HEARTBEAT_ACK, request_id=frame["request_id"])
                )
            elif message_type == protocol.CONNECT:
                await anyio.to_thread.run_sync(_touch, agent_id)
            elif message_type == protocol.DEVICE_LIST:
                devices = payload.get("devices")
                if isinstance(devices, list):
                    await anyio.to_thread.run_sync(_sync_devices, agent_id, devices, True)
            elif message_type == protocol.DEVICE_CONNECTED:
                await anyio.to_thread.run_sync(_sync_devices, agent_id, [payload], False)
            elif message_type == protocol.DEVICE_DISCONNECTED:
                await anyio.to_thread.run_sync(_disconnect_device, agent_id, payload)
            elif message_type in {
                protocol.JOB_STARTED,
                protocol.JOB_PROGRESS,
                protocol.JOB_SUCCESS,
                protocol.JOB_FAILED,
            }:
                await anyio.to_thread.run_sync(_update_job, agent_id, message_type, payload)
            elif message_type == protocol.SERIAL_DATA:
                # Serial output is streamed to the local renderer over IPC. The
                # cloud only needs it once it is attached to a job's logs.
                logger.debug("Serial data from agent %s", agent_id)

    except WebSocketDisconnect:
        logger.info("Agent %s disconnected", agent_id)
    except Exception:  # noqa: BLE001 - never let one agent's socket kill the worker
        logger.exception("Agent %s channel failed", agent_id)
        try:
            await websocket.close(code=WS_PROTOCOL_ERROR)
        except Exception:  # noqa: BLE001
            pass
    finally:
        await agent_manager.unregister(agent_id, websocket)
        await anyio.to_thread.run_sync(_mark_offline, agent_id)
