"""Shared behaviour of specialists. Each one adds its own facts, gates, checks and commit rules around the model."""

import json
from dataclasses import dataclass, field
from typing import Any, ClassVar

from sqlalchemy.orm import Session

from app.agents.committer import Committer
from app.agents.config import AgentConfig
from app.agents.contracts import OUTPUTS, AgentOutput
from app.core.text import clip
from app.database.session import session_scope
from app.integrations.llm import gateway
from app.memory import context as memory
from app.memory.context import Sources
from app.models import Message, Project
from app.security.untrusted import POLICY

PLATFORM_RULES = f"""You work in a Business Analysis department inside the BA Intelligence Platform. Your reader is a Business Analyst.

Rules that always apply:
- Use only the supplied material. Never invent client statements, decisions, names, figures, dates or approvals. If something is missing, raise an open question.
- Separate what a source says from what you infer. Cite sources by their ref and copy the exact words.
- You draft, analyse and recommend. You never approve requirements, commit scope or contracts, or accept UAT.
- To change an existing record set update_code to its code. Do not create a second copy.
- Reference existing records only by codes you were shown. Use your own refs (R1, US1, AC1) for new items.
- Write plain, precise English. One idea per requirement.
- {POLICY}"""


@dataclass
class TaskContext:
    run_id: str
    task_id: str
    task_key: str
    project_id: str | None
    conversation_id: str
    message_id: str
    objective: str
    inputs: dict[str, Any]
    config: AgentConfig
    scope: gateway.CallScope
    limits: dict[str, Any]
    upstream: list[dict[str, Any]] = field(default_factory=list)
    feedback: list[str] = field(default_factory=list)
    sources: Sources = field(default_factory=Sources)
    facts: dict[str, Any] = field(default_factory=dict)  # computed once per task, reused by checks

    @property
    def focus(self) -> list[str]:
        return self.inputs.get("focus_codes") or []


@dataclass
class Problem:
    """`hard` problems must be fixed. Others get one repair attempt, then are reported to the BA."""

    message: str
    hard: bool = True


class Specialist:
    key: ClassVar[str]
    purpose: ClassVar[str] = "work"

    @property
    def output(self) -> type[AgentOutput]:
        return OUTPUTS[self.key]

    # ---- hooks -------------------------------------------------------

    def preflight(self, db: Session, ctx: TaskContext) -> list[str]:
        """Missing information that makes this task pointless. Non-empty stops it before any model call."""
        return []

    def gather(self, db: Session, ctx: TaskContext) -> str:
        """Computed facts for the prompt. Store what `check` needs in ctx.facts."""
        return ""

    def check(self, ctx: TaskContext, output: Any) -> list[Problem]:
        return []

    def commit(self, committer: Committer, ctx: TaskContext, output: Any) -> None:
        """Extra persistence beyond the generic drafts."""

    # ---- execution ---------------------------------------------------

    def build_prompt(self, ctx: TaskContext) -> str:
        parts: list[str] = []
        with session_scope() as db:
            if ctx.project_id:
                project = db.get(Project, ctx.project_id)
                parts.append("# Project\n" + memory.project_profile(project))
                parts.append("# Project records\n" + memory.relevant_records(
                    db, ctx.project_id, ctx.config.read, ctx.objective, ctx.focus, ctx.limits["context_characters"]))
            facts = self.gather(db, ctx)
            if facts:
                parts.append("# Computed facts (exact; do not contradict)\n" + facts)
            if "conversation" in ctx.config.tools:
                message = db.get(Message, ctx.message_id)
                if message:
                    tail = memory.conversation_tail(db, ctx.conversation_id, ctx.message_id)
                    if tail:
                        parts.append("# Earlier in this conversation\n" + tail)
                    src = ctx.sources.add("M", "conversation", message.id, "BA message", message.created_at.strftime("%d %b %Y %H:%M"), message.content)
                    parts.append("# The BA's message\n" + ctx.sources.render(src))
            batch = ctx.inputs.get("document_batch")
            if batch and ctx.project_id and "documents" in ctx.config.tools:
                memory.add_chunk_range(db, ctx.project_id, ctx.sources, batch)
        if not ctx.inputs.get("document_batch") and ctx.inputs.get("use_documents") and ctx.project_id and "documents" in ctx.config.tools:
            for p in memory.search_passages(ctx.project_id, ctx.objective, limit=10, document_ids=ctx.inputs.get("document_ids") or None):
                ctx.sources.add("S", "document", p["document_id"], p["filename"], p["locator"], p["text"])
        documents = [s for s in ctx.sources.items.values() if s.source_type == "document"]
        if documents:
            parts.append("# Source passages\n" + "\n".join(ctx.sources.render(s) for s in documents))
        if ctx.upstream:
            parts.append("# Results of earlier tasks (drafts already stored under the codes shown)\n" + "\n\n".join(
                f"## {u['agent']}: {u['task']}\n{u['summary']}\nRecords: {', '.join(u['codes']) or 'none'}\n{clip(json.dumps(u['output'], ensure_ascii=False), 6000)}"
                for u in ctx.upstream))
        parts.append("# Your task\n" + ctx.objective)
        if ctx.focus:
            parts.append("Focus on: " + ", ".join(ctx.focus))
        if ctx.feedback:
            parts.append("# Your previous answer was not accepted. Fix all of this and return the complete result again:\n"
                         + "\n".join(f"- {f}" for f in ctx.feedback))
        return "\n\n".join(parts)

    def system_prompt(self, ctx: TaskContext) -> str:
        duties = "\n".join(f"- {d}" for d in ctx.config.responsibilities)
        return f"{PLATFORM_RULES}\n\nYou are the {ctx.config.name}.\n{ctx.config.description}\n\nResponsibilities:\n{duties}\n\n{ctx.config.instructions}"

    def run(self, ctx: TaskContext) -> AgentOutput:
        ctx.sources = Sources()
        prompt = self.build_prompt(ctx)
        return gateway.complete(ctx.scope, ctx.config, self.system_prompt(ctx), [{"role": "user", "content": prompt}],
                                self.output, purpose=self.purpose)


def citation_problems(ctx: TaskContext, drafts: list[Any]) -> list[Problem]:
    """When working from documents, every extracted item needs a real quote."""
    if not any(s.source_type == "document" for s in ctx.sources.items.values()):
        return []
    out = []
    for d in drafts:
        label = d.ref or d.title[:60]
        good = any((s := ctx.sources.items.get(c.ref.strip())) and s.contains(c.quote) for c in d.sources)
        if not good:
            out.append(Problem(f"{label}: cite the ref of a supplied passage and copy its exact words", hard=False))
    return out


def unknown_refs(ctx: TaskContext, output: Any, known_codes: set[str]) -> list[Problem]:
    """Every pointer must hit a record that exists or an item in this answer."""
    from app.agents.contracts import DRAFT_FIELDS

    drafts = [d for name in DRAFT_FIELDS for d in getattr(output, name, [])]
    valid = known_codes | {d.ref.strip() for d in drafts if d.ref.strip()}
    out = []
    for d in drafts:
        label = d.ref or d.title[:60]
        if d.update_code.strip() and d.update_code.strip().upper() not in known_codes:
            out.append(Problem(f"{label}: update_code {d.update_code} does not exist. Leave it empty for a new record."))
        for pointer in (*d.derives_from, *d.depends_on):
            if pointer.strip() and pointer.strip() not in valid and pointer.strip().upper() not in valid:
                out.append(Problem(f"{label}: '{pointer}' is not an existing code or a ref in your answer", hard=False))
    return out
