"""Binds agent keys to behaviour. Adding an agent: a class here and a YAML file in agent_configs/specialists."""

from app.agents.base import Specialist
from app.agents.specialists.business_process import BusinessProcess
from app.agents.specialists.change_impact import ChangeImpact
from app.agents.specialists.documentation import Documentation
from app.agents.specialists.domain_research import DomainResearch
from app.agents.specialists.qa_coordination import QaCoordination
from app.agents.specialists.requirement_discovery import RequirementDiscovery
from app.agents.specialists.requirement_validation import RequirementValidation
from app.agents.specialists.requirements_engineering import RequirementsEngineering
from app.agents.specialists.traceability import Traceability
from app.agents.specialists.uat import Uat
from app.agents.specialists.user_story import UserStory

SPECIALISTS: dict[str, Specialist] = {
    cls.key: cls() for cls in (
        RequirementDiscovery, BusinessProcess, RequirementsEngineering, UserStory, RequirementValidation, DomainResearch,
        Traceability, ChangeImpact, QaCoordination, Uat, Documentation,
    )
}
REVIEWER = "requirement_validation"
