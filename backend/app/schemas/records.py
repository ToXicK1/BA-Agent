"""Editable fields of each record type. Shared by the HTTP API and the agent output contracts, so a
record is validated the same way whoever writes it. Every field has a plain default (no nulls)."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=20_000)]
Moscow = Literal["must", "should", "could", "wont"]
Level = Literal["high", "medium", "low"]
Severity = Literal["critical", "high", "medium", "low"]
Result = Literal["not_run", "pass", "fail", "blocked"]
ReqType = Literal[
    "business", "functional", "non_functional", "security", "compliance", "data", "interface"
]


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    description: Text = ""


class ObjectiveFields(Fields):
    success_metric: Text = Field("", description="How the client will measure success. Empty if not stated.")
    priority: Moscow = "should"


class StakeholderFields(Fields):
    title: Title = Field(description="Person or group name")
    role: Short = ""
    organisation: Short = ""
    influence: Level = "medium"
    interest: Level = "medium"
    contact: Short = ""


class RequirementFields(Fields):
    description: Text = Field("", description="One testable statement, for example 'The system shall ...'")
    req_type: ReqType = "functional"
    priority: Moscow = "should"
    rationale: Text = ""
    category: Short = ""


class BusinessRuleFields(Fields):
    rule_type: Literal["constraint", "calculation", "inference", "policy", "validation"] = "constraint"


class EpicFields(Fields):
    priority: Moscow = "should"


class FeatureFields(Fields):
    priority: Moscow = "should"


class UserStoryFields(Fields):
    as_a: Text = Field("", description="The role only, without 'As a'")
    i_want: Text = Field("", description="The capability only, without 'I want'")
    so_that: Text = Field("", description="The business value only, without 'so that'")
    priority: Moscow = "should"
    estimate: Annotated[str, StringConstraints(max_length=20)] = ""
    edge_cases: list[Text] = []
    negative_scenarios: list[Text] = []


class AcceptanceCriterionFields(Fields):
    given: Text = ""
    when: Text = ""
    then: Text = ""
    kind: Literal["positive", "negative", "boundary", "edge"] = "positive"


class ProcessNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, StringConstraints(pattern=r"^[A-Za-z_][A-Za-z0-9_\-]{0,40}$")]
    type: Literal[
        "start", "end", "user_task", "service_task", "manual_task", "task",
        "exclusive_gateway", "parallel_gateway", "timer_event", "message_event", "subprocess",
    ]
    name: Short = ""
    lane: Short = Field("", description="Name of the lane (role or system) that performs it")


class ProcessFlow(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)
    source: str
    target: str
    condition: Short = ""


class ProcessModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    lanes: list[Short] = []
    nodes: list[ProcessNode] = []
    flows: list[ProcessFlow] = []


class BusinessProcessFields(Fields):
    kind: Literal["as_is", "to_be", "decision_tree"] = "as_is"
    model: ProcessModel = ProcessModel()
    pain_points: list[Text] = []
    improvements: list[Text] = []


class AssumptionFields(Fields):
    impact_if_false: Text = ""


class ConstraintFields(Fields):
    kind: Literal["business", "technical", "budget", "schedule", "regulatory", "resource"] = "business"


class DecisionFields(Fields):
    rationale: Text = ""
    decided_by: Short = Field("", description="Named person or group from the source. Empty if not stated.")
    decided_on: Annotated[str, StringConstraints(max_length=40)] = ""


class OpenQuestionFields(Fields):
    title: Title = Field(description="The question itself")
    description: Text = Field("", description="Why it matters")
    priority: Level = "medium"
    category: Annotated[str, StringConstraints(max_length=60)] = ""
    directed_to: Short = ""
    answer: Text = ""


class ChangeRequestFields(Fields):
    requested_by: Short = ""
    reason: Text = ""
    affected_codes: list[str] = []


class ActionItem(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Text
    owner: Short = ""
    due: Short = ""


class MeetingFields(Fields):
    held_on: Annotated[str, StringConstraints(max_length=40)] = ""
    attendees: list[Short] = []
    agenda: list[Text] = []
    minutes: Text = ""
    action_items: list[ActionItem] = []


class DevTaskFields(Fields):
    external_ref: Short = ""


class TestCaseFields(Fields):
    kind: Literal["positive", "negative", "boundary", "edge"] = "positive"
    preconditions: Text = ""
    steps: list[Text] = []
    expected: Text = ""
    result: Result = "not_run"


class DefectFields(Fields):
    severity: Severity = "medium"
    classification: Literal[
        "defect", "change_request", "requirement_gap", "training", "data", "environment", "duplicate"
    ] = "defect"
    found_in: Literal["qa", "uat", "production"] = "qa"


class UatScenarioFields(Fields):
    business_role: Short = ""
    preconditions: Text = ""
    steps: list[Text] = []
    expected: Text = ""
    result: Result = "not_run"
    feedback: Text = ""


class FindingFields(Fields):
    kind: Literal[
        "ambiguity", "contradiction", "duplicate", "incomplete", "untestable", "missing", "coverage", "other"
    ] = "other"
    severity: Severity = "medium"
    suggestion: Text = ""
    target_codes: list[str] = []


class DeliverableFields(Fields):
    doc_type: Annotated[str, StringConstraints(pattern=r"^[a-z_]{2,40}$")]
    content_md: Annotated[str, StringConstraints(max_length=1_000_000)] = ""


class Citation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = ""
    title: str = ""
    quote: str = ""


class ResearchNoteFields(Fields):
    category: Literal[
        "industry", "terminology", "workflow", "regulation", "standard", "competitor", "feasibility"
    ] = "industry"
    evidence: Literal["verified", "unverified"] = "unverified"
    citations: list[Citation] = []
