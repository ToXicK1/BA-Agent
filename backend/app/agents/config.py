"""Agent configuration: YAML defaults plus edits stored in the database."""

from functools import lru_cache
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.errors import Invalid, NotFound
from app.models import AgentConfigOverride


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    key: str
    name: str
    description: str
    responsibilities: list[str] = []
    when_to_use: str = ""
    instructions: str
    enabled: bool = True
    model_profile: Literal["reasoning", "conversational", "economy", "structured", "research"] = "structured"
    model_id: str = ""
    fallback_model_id: str = ""
    max_output_tokens: int = Field(0, ge=0, le=128_000)  # 0 = the model's own limit
    timeout_seconds: int = Field(300, ge=10, le=1800)
    transport_retries: int = Field(2, ge=0, le=5)
    max_attempts: int = Field(2, ge=1, le=5)
    max_revisions: int = Field(1, ge=0, le=3)
    peer_review: bool = False
    read: list[str] = []
    write: list[str] = []
    tools: list[Literal["documents", "conversation", "research"]] = []


# Editable in Settings. Identity is not: it ties an agent to its code.
EDITABLE = set(AgentConfig.model_fields) - {"key"}


@lru_cache
def defaults() -> dict[str, AgentConfig]:
    out = {}
    for path in sorted((get_settings().config_root / "agent_configs").glob("**/*.yaml")):
        config = AgentConfig.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))
        out[config.key] = config
    if "supervisor" not in out:
        raise RuntimeError("agent_configs/supervisor is missing")
    return out


def load_all(db: Session) -> dict[str, AgentConfig]:
    out = dict(defaults())
    for row in db.query(AgentConfigOverride):
        if row.agent_key in out:
            out[row.agent_key] = out[row.agent_key].model_copy(update=row.values)
    return out


def load(db: Session, key: str) -> AgentConfig:
    configs = load_all(db)
    if key not in configs:
        raise NotFound(f"Unknown agent '{key}'")
    return configs[key]


def save(db: Session, key: str, changes: dict, user_id: str) -> AgentConfig:
    from app.services.entities import ENTITIES

    current = load(db, key)
    unknown = set(changes) - EDITABLE
    if unknown:
        raise Invalid(f"Cannot edit: {', '.join(sorted(unknown))}")
    if key == "supervisor" and changes.get("enabled") is False:
        raise Invalid("The Lead BA Supervisor cannot be disabled.")
    try:
        updated = AgentConfig.model_validate({**current.model_dump(), **changes})
    except ValidationError as exc:
        e = exc.errors()[0]
        raise Invalid(f"{'.'.join(map(str, e['loc']))}: {e['msg']}") from None
    for kind in ("read", "write"):
        bad = [t for t in getattr(updated, kind) if t not in ENTITIES and t != "project_profile"]
        if bad:
            raise Invalid(f"Unknown record types: {', '.join(bad)}")
    widened = set(updated.write) - set(defaults()[key].write)
    if widened:
        raise Invalid(f"An agent's write access can be narrowed, not widened: {', '.join(sorted(widened))}")
    base = defaults()[key].model_dump()
    values = {k: v for k, v in updated.model_dump().items() if v != base[k]}
    row = db.get(AgentConfigOverride, key)
    if row:
        row.values, row.updated_by = values, user_id
    else:
        db.add(AgentConfigOverride(agent_key=key, values=values, updated_by=user_id))
    db.flush()
    return updated


def reset(db: Session, key: str) -> AgentConfig:
    row = db.get(AgentConfigOverride, key)
    if row:
        db.delete(row)
        db.flush()
    return defaults()[key]
