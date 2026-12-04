from sqlalchemy import event
from sqlalchemy.orm import Session

from app.models.identity import AuditEvent
from app.security.principal import Principal


def audit(db: Session, actor: Principal, action: str, *, project_id: str | None = None, entity_type: str = "",
          entity_id: str = "", summary: str = "", detail: dict | None = None) -> None:
    db.add(AuditEvent(
        actor_kind=actor.kind, actor_id=actor.id, actor_name=actor.name, action=action, project_id=project_id,
        entity_type=entity_type, entity_id=entity_id, summary=summary[:1000], detail=detail or {},
    ))


@event.listens_for(AuditEvent, "before_update")
@event.listens_for(AuditEvent, "before_delete")
def _immutable(_mapper, _connection, _target):
    raise RuntimeError("Audit events are append-only")
