"""User-facing views of paired agents, their boards, and job submission."""

from __future__ import annotations

import anyio
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent import protocol
from app.agent.manager import agent_manager
from app.agent.schemas import AgentPublic, DevicePublic, JobCreate, JobPublic
from app.api.dependencies import get_current_user
from app.db.database import get_db
from app.models.models import Agent, Device, Job, User
from app.studio.boards import SUPPORTED_BOARDS

router = APIRouter(tags=["Device Agents"])


def _to_agent_public(agent: Agent) -> AgentPublic:
    return AgentPublic(
        id=agent.id,
        name=agent.name,
        platform=agent.platform,
        arch=agent.arch,
        agent_version=agent.agent_version,
        # Live socket state wins over the stored flag, which can go stale if a
        # process died without running its disconnect handler.
        is_online=agent_manager.is_online(agent.id),
        last_seen_at=agent.last_seen_at,
        paired_at=agent.paired_at,
    )


def _owned_agent(agent_id: str, user: User, db: Session) -> Agent:
    agent = db.get(Agent, agent_id)
    if agent is None or agent.owner_id != user.id or agent.is_revoked:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@router.get("/agents", response_model=list[AgentPublic])
def list_agents(
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
) -> list[AgentPublic]:
    agents = db.scalars(
        select(Agent)
        .where(Agent.owner_id == current_user.id, Agent.is_revoked.is_(False))
        .order_by(Agent.created_at.desc())
    ).all()
    return [_to_agent_public(agent) for agent in agents]


@router.delete("/agents/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_agent(
    agent_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
) -> None:
    agent = _owned_agent(agent_id, current_user, db)
    agent.is_revoked = True
    agent.token_hash = None
    agent.is_online = False
    db.commit()


@router.get("/devices", response_model=list[DevicePublic])
def list_devices(
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
) -> list[DevicePublic]:
    devices = db.scalars(
        select(Device)
        .join(Agent, Agent.id == Device.agent_id)
        .where(Agent.owner_id == current_user.id, Agent.is_revoked.is_(False))
        .order_by(Device.last_seen_at.desc())
    ).all()
    return [DevicePublic.model_validate(device) for device in devices]


@router.post("/jobs", response_model=JobPublic, status_code=status.HTTP_201_CREATED)
def create_job(
    payload: JobCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> JobPublic:
    agent = _owned_agent(payload.agent_id, current_user, db)

    if payload.operation in {protocol.COMPILE, protocol.UPLOAD} and not payload.board_id:
        raise HTTPException(status_code=422, detail="board_id is required for compile and upload")
    if payload.operation in {protocol.COMPILE, protocol.UPLOAD} and not payload.code.strip():
        raise HTTPException(status_code=422, detail="code is required for compile and upload")
    if payload.operation in {protocol.UPLOAD, protocol.RESET_BOARD} and not payload.port:
        raise HTTPException(status_code=422, detail="port is required for upload and reset")

    device = None
    if payload.device_id:
        device = db.get(Device, payload.device_id)
        if device is None or device.agent_id != agent.id:
            raise HTTPException(status_code=404, detail="Device not found for this agent")

    job = Job(
        owner_id=current_user.id,
        agent_id=agent.id,
        device_id=device.id if device else None,
        operation=payload.operation,
        board_id=payload.board_id,
        port=payload.port,
        source_code=payload.code,
        status=protocol.JOB_PENDING,
    )
    db.add(job)
    db.commit()
    db.refresh(job)

    fqbn = SUPPORTED_BOARDS[payload.board_id].fqbn if payload.board_id else None
    frame = protocol.envelope(
        payload.operation,
        {
            "job_id": job.id,
            "board_id": job.board_id,
            "fqbn": fqbn,
            "port": job.port,
            "code": job.source_code,
        },
        request_id=job.id,
        device_id=job.device_id,
    )

    delivered = anyio.from_thread.run(agent_manager.dispatch, agent.id, frame)
    if delivered:
        job.status = protocol.JOB_DISPATCHED
    else:
        job.status = protocol.JOB_FAILED_STATUS
        job.error = "The desktop agent is offline. Open the Thanthrajnana desktop app and try again."
    db.commit()
    db.refresh(job)

    return JobPublic.model_validate(job)


@router.get("/jobs/{job_id}", response_model=JobPublic)
def get_job(
    job_id: str, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
) -> JobPublic:
    job = db.get(Job, job_id)
    if job is None or job.owner_id != current_user.id:
        raise HTTPException(status_code=404, detail="Job not found")
    return JobPublic.model_validate(job)


@router.get("/jobs", response_model=list[JobPublic])
def list_jobs(
    db: Session = Depends(get_db), current_user: User = Depends(get_current_user)
) -> list[JobPublic]:
    jobs = db.scalars(
        select(Job).where(Job.owner_id == current_user.id).order_by(Job.created_at.desc()).limit(50)
    ).all()
    return [JobPublic.model_validate(job) for job in jobs]
