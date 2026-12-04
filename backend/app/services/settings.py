from copy import deepcopy
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.orm import Session

from app.core.errors import Invalid, NotFound
from app.models import AppSetting


class ModelSettings(BaseModel):
    """Model ids (rows of llm_models), never model names."""

    model_config = ConfigDict(extra="forbid")
    default: str = ""
    fallback: str = ""
    embedding: str = ""
    profiles: dict[str, str] = {"reasoning": "", "conversational": "", "economy": "", "structured": "", "research": ""}


class LimitSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    max_tasks_per_run: int = Field(12, ge=1, le=40)
    max_parallel_tasks: int = Field(3, ge=1, le=10)
    max_follow_up_rounds: int = Field(1, ge=0, le=3)
    run_timeout_seconds: int = Field(1800, ge=60, le=14400)
    run_token_budget: int = Field(400_000, ge=0)
    context_characters: int = Field(24_000, ge=4_000, le=400_000)
    document_batch_characters: int = Field(12_000, ge=2_000, le=200_000)


class ResearchSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str = Field("none", pattern="^(none|tavily|brave|searxng|model)$")
    url: str = ""
    api_key_encrypted: str = ""
    max_queries: int = Field(4, ge=1, le=10)
    max_pages: int = Field(5, ge=0, le=15)


SCHEMAS: dict[str, type[BaseModel]] = {"models": ModelSettings, "limits": LimitSettings, "research": ResearchSettings}


def get_setting(db: Session, key: str) -> dict[str, Any]:
    if key not in SCHEMAS:
        raise NotFound("Unknown setting")
    defaults = SCHEMAS[key]().model_dump()
    row = db.get(AppSetting, key)
    value = {**defaults, **(deepcopy(row.value) if row else {})}
    if key == "models":
        value["profiles"] = {**defaults["profiles"], **value["profiles"]}
    return value


def put_setting(db: Session, key: str, changes: dict[str, Any]) -> dict[str, Any]:
    try:
        value = SCHEMAS[key].model_validate({**get_setting(db, key), **changes}).model_dump()
    except ValidationError as exc:
        e = exc.errors()[0]
        raise Invalid(f"{'.'.join(map(str, e['loc']))}: {e['msg']}") from None
    row = db.get(AppSetting, key)
    if row:
        row.value = value
    else:
        db.add(AppSetting(key=key, value=value))
    db.flush()
    return value
