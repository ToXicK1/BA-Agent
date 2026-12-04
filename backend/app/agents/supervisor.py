"""The Lead BA: plans and consolidates. It never executes specialist work and never writes records."""

import json
from typing import Any

from app.agents.base import PLATFORM_RULES, TaskContext
from app.agents.config import AgentConfig
from app.agents.contracts import Consolidation, ExecutionPlan
from app.core.text import clip
from app.database.session import session_scope
from app.integrations.llm import gateway
from app.memory import context as memory
from app.models import Message, Project, SourceDocument
from app.services import guidance, templates
from app.services.entities import ENTITIES

COACH = ("\nCoaching is on: after the result add a short section 'Why this matters' that explains the BA technique used, "
         "in two or three sentences, for someone new to it.")


def _state(ctx: TaskContext) -> str:
    """Everything the supervisor knows, from records rather than from chat history."""
    with session_scope() as db:
        parts = []
        if ctx.project_id:
            project = db.get(Project, ctx.project_id)
            parts.append("# Selected project\n" + memory.project_profile(project))
            overview = guidance.overview(db, ctx.project_id)
            parts.append("# Counts\n" + "; ".join(f"{ENTITIES[k].plural}: {v['total']} {v['by_status'] or ''}".strip()
                                                  for k, v in overview["counts"].items() if v["total"]) + f"\nPending approvals: {overview['pending_approvals']}")
            parts.append("# Next actions computed by the platform\n" + "\n".join(
                f"{i}. {a['title']}: {a['why']} {', '.join(a['codes'])}" for i, a in enumerate(overview["next_actions"], 1)))
            docs = db.query(SourceDocument).filter_by(project_id=ctx.project_id).all()
            if docs:
                parts.append("# Uploaded documents\n" + "\n".join(f"- {d.filename} ({d.kind}, {d.status})" for d in docs))
            parts.append("# Project records\n" + memory.relevant_records(
                db, ctx.project_id, ctx.config.read, ctx.objective, ctx.focus, ctx.limits["context_characters"] // 2))
        else:
            parts.append("# No project is selected\nOnly general BA help or a new project is possible. Specialists need a project.")
        tail = memory.conversation_tail(db, ctx.conversation_id, ctx.message_id)
        if tail:
            parts.append("# Conversation so far\n" + tail)
        message = db.get(Message, ctx.message_id)
        parts.append("# The BA's request\n" + (message.content if message else ctx.objective))
        return "\n\n".join(parts)


def _system(ctx: TaskContext, coach: bool) -> str:
    duties = "\n".join(f"- {d}" for d in ctx.config.responsibilities)
    return (f"{PLATFORM_RULES}\n\nYou are the {ctx.config.name}. {ctx.config.description}\n\nResponsibilities:\n{duties}\n\n"
            f"{ctx.config.instructions}{COACH if coach else ''}")


def plan(ctx: TaskContext, agents: dict[str, AgentConfig], feedback: list[str], *, coach: bool) -> ExecutionPlan:
    roster = "\n".join(f"- {a.key}: {a.description} Use for: {a.when_to_use}" for a in agents.values() if a.key != "supervisor" and a.enabled)
    with session_scope() as db:
        docs = "\n".join(f"- {t.doc_type}: {t.name}" for t in templates.all_templates(db).values())
    prompt = (f"{_state(ctx)}\n\n# Available specialists\n{roster}\n\n# Document types\n{docs}\n\n"
              f"# Your task\nPlan how to meet the BA's request with at most {ctx.limits['max_tasks_per_run']} tasks, or answer directly.")
    if feedback:
        prompt += "\n\nYour previous plan was rejected:\n" + "\n".join(f"- {f}" for f in feedback)
    return gateway.complete(ctx.scope, ctx.config, _system(ctx, coach), [{"role": "user", "content": prompt}], ExecutionPlan, purpose="plan")


def consolidate(ctx: TaskContext, tasks: list[dict[str, Any]], *, coach: bool, may_follow_up: bool,
                agents: dict[str, AgentConfig]) -> Consolidation:
    report = "\n\n".join(
        f"## {t['key']} ({t['agent']}) status={t['status']} validation={t['validation']}\nObjective: {t['objective']}\n"
        + (f"Error: {t['error']}\n" if t["error"] else "")
        + (f"Summary: {t['summary']}\nStored: {t['stored']}\nOutput: {clip(json.dumps(t['output'], ensure_ascii=False), 7000)}" if t["output"] else "")
        for t in tasks)
    roster = ", ".join(a.key for a in agents.values() if a.key != "supervisor" and a.enabled)
    prompt = (f"{_state(ctx)}\n\n# Work done in this run\n{report}\n\n# Your task\nCheck each result against its objective and the BA's request. "
              "Resolve contradictions from the evidence. Then write the reply. Do not paste whole records the BA can open; name codes and what matters. "
              "The platform separately shows failures and the list of stored records.\n"
              + (f"You may add up to 3 follow_up_tasks (agents: {roster}) only if the request is not met and they would fix it now."
                 if may_follow_up else "Leave follow_up_tasks empty."))
    return gateway.complete(ctx.scope, ctx.config, _system(ctx, coach), [{"role": "user", "content": prompt}], Consolidation, purpose="consolidate")
