import json

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.licensing import require_active_license
from app.db.database import get_db
from app.models.models import StudioProject, User
from app.studio.schemas import ProjectCreate, ProjectResponse

router = APIRouter(prefix="/projects", tags=["Studio Projects"])


def to_response(project: StudioProject) -> ProjectResponse:
    return ProjectResponse(
        id=project.id,
        name=project.name,
        board_id=project.board_id,
        workspace=json.loads(project.workspace_json),
        generated_code=project.generated_code,
        created_at=project.created_at,
        updated_at=project.updated_at,
    )


def owned_project(project_id: str, user: User, db: Session) -> StudioProject:
    """Loads a project the caller owns, or 404s.

    A project belonging to someone else is reported as missing rather than
    forbidden, so ids cannot be probed for existence.
    """
    project = db.get(StudioProject, project_id)
    if project is None or project.user_id != user.id:
        raise HTTPException(status_code=404, detail="Project not found")
    return project


@router.get("", response_model=list[ProjectResponse])
def list_projects(
    current_user: User = Depends(require_active_license),
    db: Session = Depends(get_db),
) -> list[ProjectResponse]:
    projects = db.scalars(
        select(StudioProject)
        .where(StudioProject.user_id == current_user.id)
        .order_by(StudioProject.updated_at.desc())
    ).all()
    return [to_response(project) for project in projects]


@router.get("/{project_id}", response_model=ProjectResponse)
def get_project(
    project_id: str,
    current_user: User = Depends(require_active_license),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    return to_response(owned_project(project_id, current_user, db))


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    current_user: User = Depends(require_active_license),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    project = StudioProject(
        user_id=current_user.id,
        name=payload.name.strip(),
        board_id=payload.board_id,
        workspace_json=json.dumps(payload.workspace, separators=(",", ":")),
        generated_code=payload.generated_code,
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return to_response(project)


@router.put("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: str,
    payload: ProjectCreate,
    current_user: User = Depends(require_active_license),
    db: Session = Depends(get_db),
) -> ProjectResponse:
    project = owned_project(project_id, current_user, db)

    project.name = payload.name.strip()
    project.board_id = payload.board_id
    project.workspace_json = json.dumps(payload.workspace, separators=(",", ":"))
    project.generated_code = payload.generated_code
    db.commit()
    db.refresh(project)
    return to_response(project)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: str,
    current_user: User = Depends(require_active_license),
    db: Session = Depends(get_db),
) -> Response:
    db.delete(owned_project(project_id, current_user, db))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
