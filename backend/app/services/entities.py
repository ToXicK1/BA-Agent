"""One registry describing every record type: table, code prefix, statuses, approval and link rules."""

from dataclasses import dataclass, field

from app.core.errors import NotFound
from app.models import records as m
from app.schemas import records as f

REVIEWABLE = ("draft", "in_review", "approved", "rejected", "retired")

REQ_PREFIX = {
    "business": "BR", "functional": "FR", "non_functional": "NFR", "security": "SEC",
    "compliance": "CMP", "data": "DAT", "interface": "INT",
}


@dataclass(frozen=True)
class EntityType:
    key: str
    label: str
    plural: str
    model: type
    fields: type[f.Fields]
    prefix: str
    statuses: tuple[str, ...]
    approvable: bool = False
    # Types this one may derive from (its upstream neighbours in the lifecycle chain).
    upstream: tuple[str, ...] = field(default=())

    @property
    def initial_status(self) -> str:
        return self.statuses[0]

    @property
    def field_names(self) -> list[str]:
        return list(self.fields.model_fields)

    def code_prefix(self, values: dict) -> str:
        return REQ_PREFIX[values.get("req_type", "functional")] if self.key == "requirement" else self.prefix


_T = [
    EntityType("objective", "Business objective", "Business objectives", m.Objective, f.ObjectiveFields, "OBJ", REVIEWABLE, True),
    EntityType("stakeholder", "Stakeholder", "Stakeholders", m.Stakeholder, f.StakeholderFields, "STK", ("active", "retired")),
    EntityType("requirement", "Requirement", "Requirements", m.Requirement, f.RequirementFields, "FR", REVIEWABLE, True, ("objective", "requirement")),
    EntityType("business_rule", "Business rule", "Business rules", m.BusinessRule, f.BusinessRuleFields, "RULE", REVIEWABLE, True, ("objective", "requirement")),
    EntityType("epic", "Epic", "Epics", m.Epic, f.EpicFields, "EPIC", REVIEWABLE, True, ("requirement", "objective")),
    EntityType("feature", "Feature", "Features", m.Feature, f.FeatureFields, "FEAT", REVIEWABLE, True, ("epic", "requirement")),
    EntityType("user_story", "User story", "User stories", m.UserStory, f.UserStoryFields, "US", REVIEWABLE, True, ("feature", "epic", "requirement")),
    EntityType("acceptance_criterion", "Acceptance criterion", "Acceptance criteria", m.AcceptanceCriterion, f.AcceptanceCriterionFields, "AC", REVIEWABLE, True, ("user_story", "requirement")),
    EntityType("business_process", "Process", "Processes", m.BusinessProcess, f.BusinessProcessFields, "PROC", REVIEWABLE, True, ("objective", "requirement", "business_process")),
    EntityType("assumption", "Assumption", "Assumptions", m.Assumption, f.AssumptionFields, "ASM", ("open", "confirmed", "invalid", "retired")),
    EntityType("constraint", "Constraint", "Constraints", m.Constraint, f.ConstraintFields, "CON", ("active", "retired")),
    EntityType("decision", "Decision", "Decisions", m.Decision, f.DecisionFields, "DEC", ("proposed", "confirmed", "superseded")),
    EntityType("open_question", "Open question", "Open questions", m.OpenQuestion, f.OpenQuestionFields, "Q", ("open", "answered", "deferred", "closed")),
    EntityType("change_request", "Change request", "Change requests", m.ChangeRequest, f.ChangeRequestFields, "CR", ("submitted", "in_review", "approved", "rejected", "implemented")),
    EntityType("meeting", "Meeting", "Meetings", m.Meeting, f.MeetingFields, "MTG", ("planned", "held", "retired")),
    EntityType("dev_task", "Development task", "Development tasks", m.DevTask, f.DevTaskFields, "DEV", ("todo", "in_progress", "done", "retired"), False, ("user_story", "acceptance_criterion")),
    EntityType("test_case", "QA test case", "QA test cases", m.TestCase, f.TestCaseFields, "TC", ("draft", "ready", "retired"), False, ("acceptance_criterion", "user_story", "requirement", "dev_task")),
    EntityType("defect", "Defect", "Defects", m.Defect, f.DefectFields, "BUG", ("open", "in_progress", "resolved", "closed"), False, ("test_case", "uat_scenario", "requirement", "user_story")),
    EntityType("uat_scenario", "UAT scenario", "UAT scenarios", m.UatScenario, f.UatScenarioFields, "UAT", ("draft", "ready", "retired"), False, ("requirement", "user_story", "acceptance_criterion", "objective")),
    EntityType("finding", "Finding", "Findings", m.Finding, f.FindingFields, "FND", ("open", "resolved", "dismissed")),
    EntityType("deliverable", "Document", "Documents", m.Deliverable, f.DeliverableFields, "DOC", REVIEWABLE, True),
    EntityType("research_note", "Research note", "Research notes", m.ResearchNote, f.ResearchNoteFields, "RES", ("active", "retired")),
]
ENTITIES: dict[str, EntityType] = {t.key: t for t in _T}


def entity(key: str) -> EntityType:
    try:
        return ENTITIES[key]
    except KeyError:
        raise NotFound(f"Unknown record type '{key}'") from None
