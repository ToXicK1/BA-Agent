"""Structured BA records: the source of truth for every project.

Each type is its own table. `RecordMixin` carries what every record shares, so versioning,
sources, links, approvals and permissions are written once (services/records.py).
"""

from datetime import datetime

from sqlalchemy import ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, declared_attr, mapped_column

from app.database.base import Base, IdMixin, JSONType, TimeMixin, UTCDateTime


class RecordMixin(IdMixin, TimeMixin):
    @declared_attr.directive
    def __table_args__(cls):
        return (UniqueConstraint("project_id", "code"),)

    @declared_attr
    def project_id(cls) -> Mapped[str]:
        return mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)

    code: Mapped[str] = mapped_column(String(24))
    title: Mapped[str] = mapped_column(String(500))
    description: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    origin: Mapped[str] = mapped_column(String(10), default="user")  # user | agent
    created_by: Mapped[str] = mapped_column(String(64), default="")
    updated_by: Mapped[str] = mapped_column(String(64), default="")
    run_id: Mapped[str | None] = mapped_column(String(36), index=True)
    archived_at: Mapped[datetime | None] = mapped_column(UTCDateTime, index=True)


class Objective(Base, RecordMixin):
    __tablename__ = "objectives"
    success_metric: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(10), default="should")


class Stakeholder(Base, RecordMixin):
    __tablename__ = "stakeholders"
    role: Mapped[str] = mapped_column(String(200), default="")
    organisation: Mapped[str] = mapped_column(String(200), default="")
    influence: Mapped[str] = mapped_column(String(10), default="medium")
    interest: Mapped[str] = mapped_column(String(10), default="medium")
    contact: Mapped[str] = mapped_column(String(300), default="")


class Requirement(Base, RecordMixin):
    __tablename__ = "requirements"
    req_type: Mapped[str] = mapped_column(String(20), index=True)
    priority: Mapped[str] = mapped_column(String(10), default="should", index=True)
    rationale: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(120), default="")


class BusinessRule(Base, RecordMixin):
    __tablename__ = "business_rules"
    rule_type: Mapped[str] = mapped_column(String(30), default="constraint")


class Epic(Base, RecordMixin):
    __tablename__ = "epics"
    priority: Mapped[str] = mapped_column(String(10), default="should")


class Feature(Base, RecordMixin):
    __tablename__ = "features"
    priority: Mapped[str] = mapped_column(String(10), default="should")


class UserStory(Base, RecordMixin):
    __tablename__ = "user_stories"
    as_a: Mapped[str] = mapped_column(Text, default="")
    i_want: Mapped[str] = mapped_column(Text, default="")
    so_that: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(10), default="should")
    estimate: Mapped[str] = mapped_column(String(20), default="")
    edge_cases: Mapped[list] = mapped_column(JSONType, default=list)
    negative_scenarios: Mapped[list] = mapped_column(JSONType, default=list)


class AcceptanceCriterion(Base, RecordMixin):
    __tablename__ = "acceptance_criteria"
    given: Mapped[str] = mapped_column(Text, default="")
    when: Mapped[str] = mapped_column(Text, default="")
    then: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(12), default="positive")


class BusinessProcess(Base, RecordMixin):
    __tablename__ = "business_processes"
    kind: Mapped[str] = mapped_column(String(16), default="as_is")
    model: Mapped[dict] = mapped_column(JSONType, default=dict)
    bpmn_xml: Mapped[str] = mapped_column(Text, default="")
    pain_points: Mapped[list] = mapped_column(JSONType, default=list)
    improvements: Mapped[list] = mapped_column(JSONType, default=list)


class Assumption(Base, RecordMixin):
    __tablename__ = "assumptions"
    impact_if_false: Mapped[str] = mapped_column(Text, default="")


class Constraint(Base, RecordMixin):
    __tablename__ = "constraints"
    kind: Mapped[str] = mapped_column(String(30), default="business")


class Decision(Base, RecordMixin):
    __tablename__ = "decisions"
    rationale: Mapped[str] = mapped_column(Text, default="")
    decided_by: Mapped[str] = mapped_column(String(200), default="")
    decided_on: Mapped[str] = mapped_column(String(40), default="")


class OpenQuestion(Base, RecordMixin):
    __tablename__ = "open_questions"
    priority: Mapped[str] = mapped_column(String(10), default="medium")
    category: Mapped[str] = mapped_column(String(60), default="")
    directed_to: Mapped[str] = mapped_column(String(200), default="")
    answer: Mapped[str] = mapped_column(Text, default="")


class ChangeRequest(Base, RecordMixin):
    __tablename__ = "change_requests"
    requested_by: Mapped[str] = mapped_column(String(200), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    affected_codes: Mapped[list] = mapped_column(JSONType, default=list)
    impact: Mapped[dict] = mapped_column(JSONType, default=dict)


class Meeting(Base, RecordMixin):
    __tablename__ = "meetings"
    held_on: Mapped[str] = mapped_column(String(40), default="")
    attendees: Mapped[list] = mapped_column(JSONType, default=list)
    agenda: Mapped[list] = mapped_column(JSONType, default=list)
    minutes: Mapped[str] = mapped_column(Text, default="")
    action_items: Mapped[list] = mapped_column(JSONType, default=list)


class DevTask(Base, RecordMixin):
    __tablename__ = "dev_tasks"
    external_ref: Mapped[str] = mapped_column(String(300), default="")


class TestCase(Base, RecordMixin):
    __tablename__ = "test_cases"
    kind: Mapped[str] = mapped_column(String(12), default="positive")
    preconditions: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[list] = mapped_column(JSONType, default=list)
    expected: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[str] = mapped_column(String(10), default="not_run", index=True)


class Defect(Base, RecordMixin):
    __tablename__ = "defects"
    severity: Mapped[str] = mapped_column(String(10), default="medium")
    classification: Mapped[str] = mapped_column(String(30), default="defect")
    found_in: Mapped[str] = mapped_column(String(10), default="qa")


class UatScenario(Base, RecordMixin):
    __tablename__ = "uat_scenarios"
    business_role: Mapped[str] = mapped_column(String(200), default="")
    preconditions: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[list] = mapped_column(JSONType, default=list)
    expected: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[str] = mapped_column(String(10), default="not_run", index=True)
    feedback: Mapped[str] = mapped_column(Text, default="")


class Finding(Base, RecordMixin):
    """A quality issue raised by a rule or by the validation agent."""

    __tablename__ = "findings"
    kind: Mapped[str] = mapped_column(String(20), index=True)
    severity: Mapped[str] = mapped_column(String(10), default="medium")
    suggestion: Mapped[str] = mapped_column(Text, default="")
    target_codes: Mapped[list] = mapped_column(JSONType, default=list)


class Deliverable(Base, RecordMixin):
    __tablename__ = "deliverables"
    doc_type: Mapped[str] = mapped_column(String(40), index=True)
    content_md: Mapped[str] = mapped_column(Text, default="")
    readiness: Mapped[dict] = mapped_column(JSONType, default=dict)


class ResearchNote(Base, RecordMixin):
    __tablename__ = "research_notes"
    category: Mapped[str] = mapped_column(String(40), default="industry")
    evidence: Mapped[str] = mapped_column(String(12), default="unverified")  # verified | unverified
    citations: Mapped[list] = mapped_column(JSONType, default=list)
