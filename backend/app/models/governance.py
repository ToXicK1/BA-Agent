from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, IdMixin, JSONType, UTCDateTime, now


class RecordVersion(Base, IdMixin):
    __tablename__ = "record_versions"
    __table_args__ = (UniqueConstraint("entity_id", "version"),)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(36), index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSONType)
    reason: Mapped[str] = mapped_column(Text, default="")
    actor_kind: Mapped[str] = mapped_column(String(20))
    actor_name: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class SourceRef(Base, IdMixin):
    """Where a record came from. `quote_verified` is computed by the platform, never by a model."""

    __tablename__ = "source_refs"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[str] = mapped_column(String(36), index=True)
    source_type: Mapped[str] = mapped_column(String(20))  # document | conversation | research | user | agent
    source_id: Mapped[str] = mapped_column(String(36), default="")
    label: Mapped[str] = mapped_column(String(400), default="")
    locator: Mapped[str] = mapped_column(String(300), default="")
    quote: Mapped[str] = mapped_column(Text, default="")
    quote_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class TraceLink(Base, IdMixin):
    """Directed: `from` is upstream (why), `to` is downstream (how)."""

    __tablename__ = "trace_links"
    __table_args__ = (
        UniqueConstraint("from_id", "to_id", "link_type"),
        Index("ix_trace_links_project_from", "project_id", "from_id"),
        Index("ix_trace_links_project_to", "project_id", "to_id"),
    )
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    from_type: Mapped[str] = mapped_column(String(40))
    from_id: Mapped[str] = mapped_column(String(36))
    to_type: Mapped[str] = mapped_column(String(40))
    to_id: Mapped[str] = mapped_column(String(36))
    link_type: Mapped[str] = mapped_column(String(20), default="derives")  # derives | depends_on | conflicts_with
    origin: Mapped[str] = mapped_column(String(10), default="user")
    confirmed: Mapped[bool] = mapped_column(Boolean, default=True)
    rationale: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)


class Approval(Base, IdMixin):
    __tablename__ = "approvals"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    # record | modification | baseline | scope_change | uat_acceptance
    checkpoint: Mapped[str] = mapped_column(String(24), index=True)
    entity_type: Mapped[str] = mapped_column(String(40), default="")
    entity_id: Mapped[str] = mapped_column(String(36), default="", index=True)
    title: Mapped[str] = mapped_column(String(500))
    payload: Mapped[dict] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(12), default="pending", index=True)
    requested_by_kind: Mapped[str] = mapped_column(String(20))
    requested_by: Mapped[str] = mapped_column(String(200))
    requested_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
    decided_by: Mapped[str] = mapped_column(String(200), default="")
    decided_by_id: Mapped[str] = mapped_column(String(36), default="")
    on_behalf_of: Mapped[str] = mapped_column(String(200), default="")
    evidence: Mapped[str] = mapped_column(Text, default="")
    comment: Mapped[str] = mapped_column(Text, default="")
    decided_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Baseline(Base, IdMixin):
    __tablename__ = "baselines"
    __table_args__ = (UniqueConstraint("project_id", "number"),)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    name: Mapped[str] = mapped_column(String(200))
    items: Mapped[list] = mapped_column(JSONType)
    approval_id: Mapped[str] = mapped_column(ForeignKey("approvals.id"))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=now)
