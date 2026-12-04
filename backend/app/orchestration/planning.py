"""Execution graphs: plan validation, playbooks for the structured modes, and graph queries."""

import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.config import AgentConfig
from app.agents.contracts import OUTPUTS, PlannedTask
from app.memory.context import document_batches
from app.models import SourceDocument
from app.services import records, templates

MODES = {
    "auto": "Let the Lead BA decide", "guided_discovery": "Guided discovery", "document_analysis": "Document analysis",
    "meeting_analysis": "Meeting analysis", "quick": "Quick BA assistance", "full_analysis": "Full project analysis",
    "continue_project": "Continue existing project",
}
PLAYBOOK_MODES = ("guided_discovery", "document_analysis", "meeting_analysis", "full_analysis")


@dataclass
class Node:
    """A task ready to be stored in the graph."""

    key: str
    agent: str
    objective: str
    depends_on: list[str]
    inputs: dict[str, Any]
    condition: dict[str, Any] | None = None


def validate(tasks: list[PlannedTask], agents: dict[str, AgentConfig], doc_types: set[str], *, max_tasks: int,
             has_project: bool, existing: set[str] = frozenset(), prefix: str = "") -> tuple[list[Node], list[str]]:
    """Returns (nodes, problems). A plan with problems is never executed."""
    problems: list[str] = []
    if len(tasks) > max_tasks:
        problems.append(f"Too many tasks: {len(tasks)}, the limit is {max_tasks}")
    if tasks and not has_project:
        problems.append("Specialists need a project. Fill new_project if the BA describes new client work; otherwise answer directly")
    names: dict[str, str] = {}
    for t in tasks:
        key = prefix + (re.sub(r"[^a-z0-9_]+", "_", t.key.strip().lower()).strip("_")[:40] or "task")
        if t.key in names or key in existing or key in names.values():
            problems.append(f"Duplicate task key '{t.key}'")
        names[t.key] = key
    nodes = []
    for t in tasks:
        agent = agents.get(t.agent)
        if t.agent not in OUTPUTS or agent is None:
            problems.append(f"Task '{t.key}': unknown agent '{t.agent}'")
            continue
        if not agent.enabled:
            problems.append(f"Task '{t.key}': {agent.name} is disabled. Use another specialist or tell the BA")
        if len(t.objective.strip()) < 10:
            problems.append(f"Task '{t.key}': the objective is too short to act on")
        depends = []
        for d in dict.fromkeys([*t.depends_on, *([t.condition.task] if t.condition.task else [])]):
            if not d.strip():
                continue
            target = names.get(d) or (d if d in existing else None)
            if target is None:
                problems.append(f"Task '{t.key}' depends on unknown task '{d}'")
            else:
                depends.append(target)
        doc_type = t.document_type.strip()
        if doc_type and (doc_type not in doc_types or t.agent not in ("documentation", "requirements_engineering")):
            problems.append(f"Task '{t.key}': document_type '{doc_type}' is unknown or {t.agent} does not write documents")
        condition = None
        if t.condition.task:
            produced = t.condition.produced
            source = next((x for x in tasks if x.key == t.condition.task), None)
            if source and source.agent in OUTPUTS and produced not in OUTPUTS[source.agent].model_fields:
                problems.append(f"Task '{t.key}': {source.agent} does not produce '{produced}'")
            condition = {"task": names.get(t.condition.task, t.condition.task), "produced": produced, "at_least": max(1, t.condition.at_least)}
        nodes.append(Node(names[t.key], t.agent, t.objective.strip(), depends,
                          {"document_type": doc_type, "focus_codes": [c.strip().upper() for c in t.focus_codes if c.strip()],
                           "use_documents": t.use_documents}, condition))
    if cycle := find_cycle({n.key: n.depends_on for n in nodes}):
        problems.append("The tasks depend on each other in a loop: " + " -> ".join(cycle))
    return nodes, problems


def find_cycle(graph: dict[str, list[str]]) -> list[str]:
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(node: str) -> list[str]:
        state[node] = 1
        path.append(node)
        for n in graph.get(node, []):
            if state.get(n) == 1:
                return [*path[path.index(n):], n]
            if n in graph and n not in state and (found := visit(n)):
                return found
        state[node] = 2
        path.pop()
        return []

    for key in graph:
        if key not in state and (found := visit(key)):
            return found
    return []


def _ready_documents(db: Session, project_id: str, ids: list[str], kind: str | None = None) -> list[str]:
    where = [SourceDocument.project_id == project_id, SourceDocument.status == "ready"]
    if ids:
        where.append(SourceDocument.id.in_(ids))
    elif kind:
        where.append(SourceDocument.kind == kind)
    return list(db.scalars(select(SourceDocument.id).where(*where).order_by(SourceDocument.created_at)))


def playbook(db: Session, mode: str, project_id: str, objective: str, options: dict[str, Any], agents: dict[str, AgentConfig],
             limits: dict[str, Any]) -> list[Node]:
    """Fixed graphs for the structured modes. Disabled agents are left out."""

    def on(key: str) -> bool:
        return agents[key].enabled

    nodes: list[Node] = []
    focus = options.get("focus_codes") or []
    if mode == "guided_discovery":
        nodes.append(Node("discover", "requirement_discovery",
                          "Process the BA's message. Record answers and facts with their sources, then raise the next most valuable discovery questions.",
                          [], {"focus_codes": focus}))
        if on("domain_research") and not records.live(db, project_id, "research_note"):
            nodes.append(Node("research", "domain_research",
                              f"Give the BA the domain background needed for discovery: typical stakeholders, workflows, terms and regulation. Request: {objective[:1500]}",
                              [], {}))
        return nodes if on("requirement_discovery") else nodes[1:]

    if mode in ("document_analysis", "meeting_analysis"):
        meeting = mode == "meeting_analysis"
        ids = _ready_documents(db, project_id, options.get("document_ids") or [], "transcript" if meeting else None)
        goal = ("Extract the meeting record, decisions, action items, requirements, stakeholders, constraints and open questions from this transcript."
                if meeting else "Extract objectives, stakeholders, requirements, rules, constraints, assumptions, decisions, contradictions and missing information.")
        goal += f" The BA's request: {objective[:1500]}"
        keys = []
        if ids and on("requirement_discovery"):
            # Every passage is read: long documents are split into parallel parts, never truncated.
            room = max(1, limits["max_tasks_per_run"] - 2)
            size = limits["document_batch_characters"]
            batches = document_batches(db, project_id, ids, size)
            while len(batches) > room and size < 5_000_000:
                size = int(size * 1.5)
                batches = document_batches(db, project_id, ids, size)
            for i, batch in enumerate(batches, 1):
                key = f"extract_{i}"
                keys.append(key)
                nodes.append(Node(key, "requirement_discovery", f"{goal} This part: {batch['filename']}, part {i} of {len(batches)}.",
                                  [], {"document_batch": batch, "use_documents": True}))
        elif on("requirement_discovery"):
            keys.append("extract")  # the material is in the message itself
            nodes.append(Node("extract", "requirement_discovery", goal, [], {}))
        if meeting and on("documentation") and keys:
            nodes.append(Node("summary", "documentation", "Write the meeting summary from the extracted records.", keys,
                              {"document_type": "meeting_summary", "use_documents": bool(ids), "document_ids": ids, "tolerate_failures": True}))
        if on("requirement_validation") and keys:
            nodes.append(Node("validate", "requirement_validation",
                              "Check the newly extracted records for contradictions with each other and with existing records, duplicates, ambiguity and missing requirements.",
                              keys, {"tolerate_failures": True}))
        return nodes

    if mode == "full_analysis":
        for key, agent, goal in (
            ("validate", "requirement_validation", "Review all requirements and stories. Find contradictions, missing requirements and untestable statements."),
            ("trace", "traceability", "Find missing links across the lifecycle and propose the ones the records clearly support."),
            ("test_gaps", "qa_coordination", "Find missing test scenarios, especially negative and boundary cases, and draft the most important ones."),
        ):
            if on(agent):
                nodes.append(Node(key, agent, f"{goal} The BA's request: {objective[:800]}", [], {"focus_codes": focus}))
        if on("documentation") and nodes:
            nodes.append(Node("report", "documentation", "Write a project status report that uses the results of the analysis.", [n.key for n in nodes],
                              {"document_type": "project_status_report", "tolerate_failures": True}))
    return nodes


def doc_types(db: Session) -> set[str]:
    return set(templates.all_templates(db))
