from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, IdMixin, JSONType, TimeMixin, UTCDateTime, now


class Conversation(Base, IdMixin, TimeMixin):
    __tablename__ = "conversations"
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(200), default="New conversation")
    mode: Mapped[str] = mapped_column(String(30), default="auto")


class Message(Base, IdMixin):
    __tablename__ = "messages"
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(12))  # user | assistant
    content: Mapped[str] = mapped_column(Text)
    run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, index=True)


class AgentRun(Base, IdMixin, TimeMixin):
    __tablename__ = "agent_runs"
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[str] = mapped_column(String(36), index=True)
    message_id: Mapped[str] = mapped_column(String(36))
    objective: Mapped[str] = mapped_column(Text)
    mode: Mapped[str] = mapped_column(String(30), default="auto")
    options: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(24), default="queued", index=True)
    plan: Mapped[dict] = mapped_column(JSONType, default=dict)
    round: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[dict | None] = mapped_column(JSONType)
    limits: Mapped[dict] = mapped_column(JSONType, default=dict)
    cancel_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    worker_id: Mapped[str] = mapped_column(String(80), default="")
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    recoveries: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AgentTask(Base, IdMixin, TimeMixin):
    """A node of the execution graph. `id` is the globally unique task id, `key` its name in the plan."""

    __tablename__ = "agent_tasks"
    __table_args__ = (UniqueConstraint("run_id", "key"),)
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True)
    project_id: Mapped[str | None] = mapped_column(String(36), index=True)
    key: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(10), default="work")  # work | review
    parent_id: Mapped[str | None] = mapped_column(String(36))
    agent_key: Mapped[str] = mapped_column(String(40), index=True)
    objective: Mapped[str] = mapped_column(Text)
    inputs: Mapped[dict] = mapped_column(JSONType, default=dict)
    output_schema: Mapped[str] = mapped_column(String(80), default="")
    depends_on: Mapped[list] = mapped_column(JSONType, default=list)
    condition: Mapped[dict | None] = mapped_column(JSONType)
    # pending|running|succeeded|failed|skipped|cancelled|needs_information
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    # not_required|pending|passed|passed_with_issues|unreviewed|failed
    validation_status: Mapped[str] = mapped_column(String(20), default="pending")
    attempt: Mapped[int] = mapped_column(Integer, default=0)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    output: Mapped[dict | None] = mapped_column(JSONType)
    committed: Mapped[dict | None] = mapped_column(JSONType)
    review: Mapped[dict | None] = mapped_column(JSONType)
    error: Mapped[dict | None] = mapped_column(JSONType)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AgentMessage(Base, IdMixin):
    """Structured envelopes exchanged through the engine. Agents never talk to each other directly."""

    __tablename__ = "agent_messages"
    run_id: Mapped[str] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True)
    task_id: Mapped[str | None] = mapped_column(String(36), index=True)
    sender: Mapped[str] = mapped_column(String(40))
    recipient: Mapped[str] = mapped_column(String(40))
    # delegate|result|review_request|review_result|revision_request|failure|plan|assessment
    type: Mapped[str] = mapped_column(String(24))
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class LlmProvider(Base, IdMixin, TimeMixin):
    __tablename__ = "llm_providers"
    name: Mapped[str] = mapped_column(String(120), unique=True)
    kind: Mapped[str] = mapped_column(String(30))  # anthropic | openai_compatible
    base_url: Mapped[str] = mapped_column(String(400), default="")
    api_key_encrypted: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    max_concurrency: Mapped[int] = mapped_column(Integer, default=4)
    health: Mapped[dict] = mapped_column(JSONType, default=dict)


class LlmModel(Base, IdMixin, TimeMixin):
    __tablename__ = "llm_models"
    __table_args__ = (UniqueConstraint("provider_id", "model_name"),)
    provider_id: Mapped[str] = mapped_column(ForeignKey("llm_providers.id", ondelete="CASCADE"), index=True)
    model_name: Mapped[str] = mapped_column(String(200))
    label: Mapped[str] = mapped_column(String(200), default="")
    purpose: Mapped[str] = mapped_column(String(12), default="chat")  # chat | embedding
    context_tokens: Mapped[int] = mapped_column(Integer, default=32000)
    max_output_tokens: Mapped[int] = mapped_column(Integer, default=8000)
    # structured: native | json | prompt; plus effort, temperature, refusal_fallbacks
    options: Mapped[dict] = mapped_column(JSONType, default=dict)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class LlmCall(Base, IdMixin):
    __tablename__ = "llm_calls"
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, index=True)
    run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    task_id: Mapped[str | None] = mapped_column(String(36), index=True)
    project_id: Mapped[str | None] = mapped_column(String(36), index=True)
    agent_key: Mapped[str] = mapped_column(String(40))
    provider: Mapped[str] = mapped_column(String(120))
    model: Mapped[str] = mapped_column(String(200))
    purpose: Mapped[str] = mapped_column(String(60), default="")
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20))  # ok | error code
    error: Mapped[str] = mapped_column(Text, default="")
    is_fallback: Mapped[bool] = mapped_column(Boolean, default=False)


class AgentConfigOverride(Base):
    """Edits made in Settings. Unset fields fall back to agent_configs/*.yaml."""

    __tablename__ = "agent_config_overrides"
    agent_key: Mapped[str] = mapped_column(String(40), primary_key=True)
    values: Mapped[dict] = mapped_column(JSONType, default=dict)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)
    updated_by: Mapped[str] = mapped_column(String(36), default="")


class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONType)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now, onupdate=now)
