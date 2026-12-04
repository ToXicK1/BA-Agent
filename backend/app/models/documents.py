from datetime import datetime

from sqlalchemy import Boolean, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.database.base import Base, IdMixin, JSONType, TimeMixin, UTCDateTime


class SourceDocument(Base, IdMixin, TimeMixin):
    __tablename__ = "source_documents"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(300))
    kind: Mapped[str] = mapped_column(String(20), default="document")  # document | transcript
    extension: Mapped[str] = mapped_column(String(10))
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    storage_name: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(16), default="queued", index=True)  # queued|processing|ready|failed
    error: Mapped[str] = mapped_column(Text, default="")
    doc_metadata: Mapped[dict] = mapped_column(JSONType, default=dict)
    warnings: Mapped[list] = mapped_column(JSONType, default=list)
    uploaded_by: Mapped[str] = mapped_column(String(36))
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime)
    attempts: Mapped[int] = mapped_column(Integer, default=0)


class DocumentChunk(Base, IdMixin):
    __tablename__ = "document_chunks"
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[str] = mapped_column(ForeignKey("source_documents.id", ondelete="CASCADE"), index=True)
    ordinal: Mapped[int] = mapped_column(Integer)
    locator: Mapped[str] = mapped_column(String(300), default="")
    text: Mapped[str] = mapped_column(Text)
    suspicious: Mapped[bool] = mapped_column(Boolean, default=False)
    embedding: Mapped[list | None] = mapped_column(JSONType)
    embedding_model: Mapped[str] = mapped_column(String(200), default="")


class DocumentTemplate(Base, IdMixin, TimeMixin):
    """Only customised templates are stored. Defaults live in document_templates/*.yaml."""

    __tablename__ = "document_templates"
    doc_type: Mapped[str] = mapped_column(String(40), unique=True)
    body: Mapped[dict] = mapped_column(JSONType)
    updated_by: Mapped[str] = mapped_column(String(36), default="")
