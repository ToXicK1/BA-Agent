import shutil
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Conflict, Forbidden, Invalid, NotFound
from app.models import AgentRun, Project, ProjectMember, User
from app.security.principal import ROLE_PERMISSIONS, Principal
from app.services.audit import audit

EDITABLE = {"name": 200, "client": 200, "industry": 120, "description": 20_000, "business_problem": 20_000, "scope_summary": 20_000}


def create_project(db: Session, actor: Principal, *, name: str, client: str = "", industry: str = "", description: str = "") -> Project:
    actor.require_human("Creating a project")
    if len(name.strip()) < 2:
        raise Invalid("Give the project a name.")
    project = Project(name=name.strip()[:200], client=client.strip()[:200], industry=industry.strip()[:120],
                      description=description.strip()[:20_000], created_by=actor.id)
    db.add(project)
    db.flush()
    db.add(ProjectMember(project_id=project.id, user_id=actor.id, role="owner"))
    db.flush()
    audit(db, actor, "project.created", project_id=project.id, entity_type="project", entity_id=project.id, summary=project.name)
    return project


def update_project(db: Session, actor: Principal, project_id: str, changes: dict[str, Any]) -> Project:
    project = db.get(Project, project_id)
    if project is None:
        raise NotFound("Project not found")
    for key, value in changes.items():
        if key in EDITABLE:
            if key == "name" and len(value.strip()) < 2:
                raise Invalid("Give the project a name.")
            setattr(project, key, value.strip()[: EDITABLE[key]])
        elif key == "status":
            if value not in ("active", "on_hold", "closed"):
                raise Invalid("Status must be active, on_hold or closed.")
            project.status = value
        elif key == "token_budget":
            if not actor.can(project_id, "manage"):
                raise Forbidden("Only the project owner can change the token budget.")
            project.token_budget = max(0, int(value))
    audit(db, actor, "project.updated", project_id=project_id, entity_type="project", entity_id=project_id, summary=", ".join(changes))
    return project


def delete_project(db: Session, actor: Principal, project_id: str, confirm_name: str) -> None:
    actor.require_human("Deleting a project")
    project = db.get(Project, project_id)
    if project is None:
        raise NotFound("Project not found")
    if confirm_name.strip() != project.name:
        raise Invalid("Type the project name exactly to delete it.")
    if db.scalar(select(func.count()).select_from(AgentRun).where(
            AgentRun.project_id == project_id, AgentRun.status.in_(("planning", "running", "consolidating")))):
        raise Conflict("An agent run is active. Cancel it first.")
    audit(db, actor, "project.deleted", project_id=project_id, entity_type="project", entity_id=project_id, summary=project.name)
    # A core delete, so the database cascades remove the project's rows in one statement.
    db.execute(delete(Project).where(Project.id == project_id))
    shutil.rmtree(get_settings().resolved_data_dir() / "uploads" / project_id, ignore_errors=True)


def members(db: Session, project_id: str) -> list[dict[str, Any]]:
    rows = db.execute(select(ProjectMember, User).join(User, User.id == ProjectMember.user_id).where(ProjectMember.project_id == project_id))
    return [{"user_id": u.id, "name": u.name, "email": u.email, "role": m.role} for m, u in rows]


def set_member(db: Session, actor: Principal, project_id: str, email: str, role: str | None) -> None:
    """role=None removes the member."""
    if role is not None and role not in ROLE_PERMISSIONS:
        raise Invalid(f"Role must be one of: {', '.join(ROLE_PERMISSIONS)}")
    user = db.scalar(select(User).where(User.email == email.strip().lower(), User.is_active))
    if user is None:
        raise NotFound("No active user has this email. An administrator must add them first.")
    row = db.scalar(select(ProjectMember).where(ProjectMember.project_id == project_id, ProjectMember.user_id == user.id))
    owners = db.scalar(select(func.count()).select_from(ProjectMember).where(ProjectMember.project_id == project_id, ProjectMember.role == "owner"))
    if row and row.role == "owner" and role != "owner" and owners == 1:
        raise Conflict("A project needs at least one owner.")
    if role is None:
        if row:
            db.delete(row)
    elif row:
        row.role = role
    else:
        db.add(ProjectMember(project_id=project_id, user_id=user.id, role=role))
    audit(db, actor, "project.member_changed", project_id=project_id, entity_type="user", entity_id=user.id, summary=f"{user.email}: {role or 'removed'}")
