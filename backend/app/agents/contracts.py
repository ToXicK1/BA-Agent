"""Typed messages between the supervisor, specialists and the engine (docs: AGENT_COMMUNICATION.md)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, create_model

from app.schemas import records as r

Level = Literal["high", "medium", "low"]


class Contract(BaseModel):
    # Models sometimes add a stray key; dropping it is safer than failing the task.
    model_config = ConfigDict(extra="ignore")


class SourceCitation(Contract):
    ref: str = Field(description="The ref of the source block this came from, for example S3")
    quote: str = Field("", description="Exact words copied from that source")


class DraftMeta(Contract):
    ref: str = Field("", description="Your temporary id for this item, for example R1, so other items can point to it")
    update_code: str = Field("", description="Existing code such as FR-003 if this changes that record. Empty for a new record.")
    derives_from: list[str] = Field([], description="Codes or refs of the upstream items this one comes from")
    depends_on: list[str] = Field([], description="Codes or refs this one depends on")
    sources: list[SourceCitation] = []


def _draft(fields: type[r.Fields]) -> type[DraftMeta]:
    values = {n: (f.annotation, f) for n, f in fields.model_fields.items()}
    return create_model(fields.__name__.replace("Fields", "Draft"), __base__=DraftMeta, **values)


ObjectiveDraft = _draft(r.ObjectiveFields)
StakeholderDraft = _draft(r.StakeholderFields)
RequirementDraft = _draft(r.RequirementFields)
BusinessRuleDraft = _draft(r.BusinessRuleFields)
EpicDraft = _draft(r.EpicFields)
FeatureDraft = _draft(r.FeatureFields)
UserStoryDraft = _draft(r.UserStoryFields)
CriterionDraft = _draft(r.AcceptanceCriterionFields)
ProcessDraft = _draft(r.BusinessProcessFields)
AssumptionDraft = _draft(r.AssumptionFields)
ConstraintDraft = _draft(r.ConstraintFields)
DecisionDraft = _draft(r.DecisionFields)
QuestionDraft = _draft(r.OpenQuestionFields)
MeetingDraft = _draft(r.MeetingFields)
TestCaseDraft = _draft(r.TestCaseFields)
DefectDraft = _draft(r.DefectFields)
UatScenarioDraft = _draft(r.UatScenarioFields)
FindingDraft = _draft(r.FindingFields)
ChangeRequestDraft = _draft(r.ChangeRequestFields)

# Output field -> record type. The committer handles exactly these, in this order, so parents exist first.
DRAFT_FIELDS: dict[str, str] = {
    "objectives": "objective", "stakeholders": "stakeholder", "requirements": "requirement", "business_rules": "business_rule",
    "assumptions": "assumption", "constraints": "constraint", "decisions": "decision", "epics": "epic", "features": "feature",
    "user_stories": "user_story", "acceptance_criteria": "acceptance_criterion", "processes": "business_process",
    "meetings": "meeting", "open_questions": "open_question", "change_requests": "change_request", "test_cases": "test_case",
    "uat_scenarios": "uat_scenario", "defects": "defect", "findings": "finding",
}


class AgentOutput(Contract):
    summary: str = Field(description="Two to five plain sentences for the BA: what you did and what matters")
    confidence: Level = "medium"
    warnings: list[str] = Field([], description="Anything the BA must know before relying on this")


class ProfileUpdate(Contract):
    """Empty string means no change."""

    business_problem: str = ""
    scope_summary: str = ""
    client: str = ""
    industry: str = ""


class AnsweredQuestion(Contract):
    code: str = Field(description="Code of the open question, for example Q-004")
    answer: str
    quote: str = Field(description="Exact words from the BA's message or a source that answer it")


class DiscoveryOutput(AgentOutput):
    profile: ProfileUpdate = ProfileUpdate()
    objectives: list[ObjectiveDraft] = []
    stakeholders: list[StakeholderDraft] = []
    requirements: list[RequirementDraft] = []
    business_rules: list[BusinessRuleDraft] = []
    assumptions: list[AssumptionDraft] = []
    constraints: list[ConstraintDraft] = []
    decisions: list[DecisionDraft] = []
    meetings: list[MeetingDraft] = []
    open_questions: list[QuestionDraft] = []
    answered_questions: list[AnsweredQuestion] = []
    findings: list[FindingDraft] = Field([], description="Contradictions or gaps found in the material")


class ProcessOutput(AgentOutput):
    processes: list[ProcessDraft] = []
    open_questions: list[QuestionDraft] = []
    findings: list[FindingDraft] = []


class DocumentSection(Contract):
    key: str = Field(description="Section key from the template")
    markdown: str


class DocumentDraft(Contract):
    doc_type: str = Field("", description="Template type. Empty when no document was requested.")
    title: str = ""
    update_code: str = Field("", description="Existing DOC code to replace, or empty")
    sections: list[DocumentSection] = []


class RequirementsOutput(AgentOutput):
    requirements: list[RequirementDraft] = []
    business_rules: list[BusinessRuleDraft] = []
    constraints: list[ConstraintDraft] = []
    open_questions: list[QuestionDraft] = []
    document: DocumentDraft = DocumentDraft()


class UserStoryOutput(AgentOutput):
    epics: list[EpicDraft] = []
    features: list[FeatureDraft] = []
    user_stories: list[UserStoryDraft] = []
    acceptance_criteria: list[CriterionDraft] = []
    open_questions: list[QuestionDraft] = []


class QualityScore(Contract):
    code: str
    score: int = Field(ge=0, le=100)
    reason: str


class ValidationOutput(AgentOutput):
    findings: list[FindingDraft] = []
    scores: list[QualityScore] = []


class ReviewIssue(Contract):
    severity: Literal["blocking", "minor"]
    target: str = Field(description="Ref or code of the item with the problem")
    problem: str
    fix: str = Field(description="What the author must change")


class ReviewOutput(Contract):
    """An independent review of another agent's output."""

    verdict: Literal["approve", "revise"]
    summary: str
    issues: list[ReviewIssue] = []


class ResearchPlan(Contract):
    queries: list[str] = Field(description="Generic web queries. Never include client names or confidential details.")


class ResearchCitation(Contract):
    ref: str = Field(description="Ref of the retrieved web source, for example W2")
    quote: str = Field(description="Exact words copied from that source that support the claim")


class ResearchNoteDraft(Contract):
    title: str = Field(min_length=3)
    description: str
    category: Literal["industry", "terminology", "workflow", "regulation", "standard", "competitor", "feasibility"]
    citations: list[ResearchCitation] = Field([], description="Empty when the statement is general knowledge, not from a source")


class ResearchOutput(AgentOutput):
    research_notes: list[ResearchNoteDraft] = []
    open_questions: list[QuestionDraft] = []


class LinkDraft(Contract):
    upstream: str = Field(description="Code of the item that explains why")
    downstream: str = Field(description="Code of the item that comes from it")
    link_type: Literal["derives", "depends_on", "conflicts_with"] = "derives"
    rationale: str = ""


class TraceabilityOutput(AgentOutput):
    links: list[LinkDraft] = []
    findings: list[FindingDraft] = []


class AffectedItem(Contract):
    code: str
    effect: str
    action: str


class ChangeImpactOutput(AgentOutput):
    change_requests: list[ChangeRequestDraft] = Field([], max_length=1)
    affected: list[AffectedItem] = []
    additional_affected: list[str] = Field([], description="Codes you believe are affected although no link shows it")
    testing_implications: list[str] = []
    risks: list[str] = []
    rework_note: str = ""
    recommendation: str = Field("", description="Advice only. The decision belongs to the client.")
    open_questions: list[QuestionDraft] = []


class ResultUpdate(Contract):
    code: str
    result: Literal["pass", "fail", "blocked"]
    feedback: str = ""
    source: SourceCitation


class QaOutput(AgentOutput):
    test_cases: list[TestCaseDraft] = []
    defects: list[DefectDraft] = []
    result_updates: list[ResultUpdate] = Field([], description="Only results stated in a supplied QA report")
    findings: list[FindingDraft] = []


class UatOutput(AgentOutput):
    uat_scenarios: list[UatScenarioDraft] = []
    defects: list[DefectDraft] = []
    result_updates: list[ResultUpdate] = Field([], description="Only results stated in supplied client feedback")
    open_questions: list[QuestionDraft] = []


class DocumentationOutput(AgentOutput):
    meetings: list[MeetingDraft] = []
    document: DocumentDraft = DocumentDraft()


# ---------------------------------------------------------------- supervisor


class Condition(Contract):
    """Run the task only if an earlier task produced something. An empty task means always."""

    task: str = ""
    produced: str = Field("", description="Output field name, for example findings or open_questions")
    at_least: int = 1


class PlannedTask(Contract):
    key: str = Field(description="Short unique name such as discover")
    agent: str
    objective: str = Field(description="Complete, self-contained instruction for the specialist")
    depends_on: list[str] = []
    document_type: str = Field("", description="Template type when the task must produce a document")
    focus_codes: list[str] = Field([], description="Existing record codes this task is about")
    use_documents: bool = Field(False, description="True when uploaded documents or transcripts are needed")
    condition: Condition = Condition()


class NewProject(Contract):
    name: str = ""
    client: str = ""
    industry: str = ""


class ExecutionPlan(Contract):
    understanding: str = Field(description="One or two sentences: what the BA wants and why")
    direct_answer: str = Field("", description="Markdown answer when no specialist is needed (a question, coaching, what to do next)")
    new_project: NewProject = Field(NewProject(), description="Fill the name only when the BA describes new client work and no project is selected")
    tasks: list[PlannedTask] = []


class TaskAssessment(Contract):
    task: str
    satisfied: bool
    issue: str = ""


class Consolidation(Contract):
    answer: str = Field(description="Markdown reply to the BA: the result first, then what needs attention")
    assessments: list[TaskAssessment] = []
    contradictions: list[str] = Field([], description="Where specialists disagree, and which reading the evidence supports")
    questions: list[str] = Field([], description="At most three questions the BA should answer next")
    next_actions: list[str] = []
    follow_up_tasks: list[PlannedTask] = Field([], description="Only when the objective is not met and a specialist can fix it now")


OUTPUTS: dict[str, type[AgentOutput]] = {
    "requirement_discovery": DiscoveryOutput, "business_process": ProcessOutput, "requirements_engineering": RequirementsOutput,
    "user_story": UserStoryOutput, "requirement_validation": ValidationOutput, "domain_research": ResearchOutput,
    "traceability": TraceabilityOutput, "change_impact": ChangeImpactOutput, "qa_coordination": QaOutput, "uat": UatOutput,
    "documentation": DocumentationOutput,
}
