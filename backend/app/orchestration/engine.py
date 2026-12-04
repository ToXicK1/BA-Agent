"""Executes a run: plan -> graph -> parallel tasks -> checks -> review -> commit -> consolidate.

State lives in the database, so a crashed run resumes from its completed tasks. No database session is
held while a model is called."""

import logging
import threading
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from datetime import timedelta
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.agents import config as agent_config
from app.agents import supervisor
from app.agents.base import TaskContext
from app.agents.committer import CommitResult, Committer
from app.agents.config import AgentConfig
from app.agents.contracts import DRAFT_FIELDS, AgentOutput, Consolidation, ReviewOutput
from app.agents.registry import REVIEWER, SPECIALISTS
from app.core.errors import DomainError
from app.database.base import now
from app.database.session import session_scope
from app.integrations.llm.base import LlmError, LlmInvalidOutput, LlmTimeout
from app.integrations.llm.gateway import CallScope
from app.models import AgentMessage, AgentRun, AgentTask, Conversation, Message, Project, User
from app.orchestration import planning
from app.orchestration.planning import Node
from app.security.principal import Principal, agent_principal
from app.services import projects, records
from app.services.audit import audit
from app.services.settings import get_setting

log = logging.getLogger(__name__)

ACTIVE = ("queued", "planning", "running", "consolidating")
LEASE = timedelta(seconds=90)
DONE = ("succeeded", "failed", "skipped", "cancelled", "needs_information")


class RunStopped(Exception):
    """Cancelled by the user, or another worker took over the run."""


class Engine:
    def __init__(self, run_id: str, worker_id: str):
        self.run_id, self.worker_id = run_id, worker_id
        self.abandoned: set[str] = set()
        self._stop = threading.Event()
        self._lost = threading.Event()

    # ---------------------------------------------------------------- lifecycle

    def execute(self) -> None:
        heart = threading.Thread(target=self._heartbeat, daemon=True, name=f"heartbeat-{self.run_id[:8]}")
        heart.start()
        try:
            self._load()
            self._plan()
            while True:
                self._run_graph()
                if not self._consolidate():
                    break
        except RunStopped:
            self._finish_cancelled()
        except LlmError as exc:
            self._fail(exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001 - the run must always end in a stored state
            log.exception("Run %s failed", self.run_id)
            self._fail("internal_error", f"Unexpected {type(exc).__name__}. Details are in the server log.")
        finally:
            self._stop.set()

    def _heartbeat(self) -> None:
        while not self._stop.wait(15):
            try:
                with session_scope() as db:
                    result = db.execute(update(AgentRun).where(
                        AgentRun.id == self.run_id, AgentRun.worker_id == self.worker_id, AgentRun.status.in_(ACTIVE)
                    ).values(lease_until=now() + LEASE))
                    if result.rowcount == 0:
                        self._lost.set()
                        return
            except Exception:  # noqa: BLE001 - keep beating; the lease outlives a short outage
                log.warning("Heartbeat failed for run %s", self.run_id, exc_info=True)

    def _load(self) -> None:
        with session_scope() as db:
            run = db.get(AgentRun, self.run_id)
            self.project_id, self.conversation_id, self.message_id = run.project_id, run.conversation_id, run.message_id
            self.user_id, self.objective, self.mode, self.options = run.user_id, run.objective, run.mode, run.options or {}
            self.limits = {**get_setting(db, "limits"), **(run.limits or {})}
            run.limits = self.limits
            run.started_at = run.started_at or now()
            run.error = None
            self.round = run.round
            self.agents = agent_config.load_all(db)
            self.coach = bool(self.options.get("coach"))
            # Work that was in flight when a previous worker died starts again; finished work is kept.
            db.execute(update(AgentTask).where(AgentTask.run_id == run.id, AgentTask.kind == "work", AgentTask.status == "running")
                       .values(status="pending"))
            db.execute(update(AgentTask).where(AgentTask.run_id == run.id, AgentTask.kind == "review", AgentTask.status == "running")
                       .values(status="cancelled"))
        self.deadline = time.monotonic() + self.limits["run_timeout_seconds"]

    def _check_alive(self) -> None:
        if self._lost.is_set():
            raise RunStopped
        with session_scope() as db:
            run = db.get(AgentRun, self.run_id)
            if run is None or run.cancel_requested or run.worker_id != self.worker_id:
                raise RunStopped

    def _status(self, status: str) -> None:
        self._check_alive()
        with session_scope() as db:
            db.get(AgentRun, self.run_id).status = status

    def _envelope(self, db: Session, sender: str, recipient: str, kind: str, payload: dict, task_id: str | None = None) -> None:
        db.add(AgentMessage(run_id=self.run_id, task_id=task_id, sender=sender, recipient=recipient, type=kind, payload=payload))

    def _context(self, key: str, objective: str, task: AgentTask | None = None, config: AgentConfig | None = None) -> TaskContext:
        cfg = config or self.agents[key]
        budget = self.deadline if task is None else min(self.deadline, time.monotonic() + cfg.timeout_seconds * 3)
        return TaskContext(
            run_id=self.run_id, task_id=task.id if task else "", task_key=task.key if task else key, project_id=self.project_id,
            conversation_id=self.conversation_id, message_id=self.message_id, objective=objective, inputs=task.inputs if task else {},
            config=cfg, limits=self.limits,
            scope=CallScope(key, self.run_id, task.id if task else None, self.project_id, budget, self.limits["run_token_budget"]))

    # ---------------------------------------------------------------- planning

    def _plan(self) -> None:
        with session_scope() as db:
            if db.scalar(select(AgentTask.id).where(AgentTask.run_id == self.run_id)):
                return  # resumed or retried run: the stored graph is the plan
        self._status("planning")
        if self.mode in planning.PLAYBOOK_MODES and self.project_id:
            with session_scope() as db:
                nodes = planning.playbook(db, self.mode, self.project_id, self.objective, self.options, self.agents, self.limits)
                allowed = min(len(nodes), self.limits["max_tasks_per_run"])
                self._store(db, nodes[:allowed], f"Playbook: {planning.MODES[self.mode]}")
            if nodes:
                return
        ctx = self._context("supervisor", self.objective)
        if self.mode == "quick":
            ctx.limits = {**self.limits, "max_tasks_per_run": 1}
        if self.mode == "guided_discovery":
            ctx.objective += "\n(The BA chose guided discovery. If this is new client work, fill new_project and start with requirement_discovery.)"
        feedback: list[str] = []
        for attempt in range(3):
            self._check_alive()
            try:
                plan = supervisor.plan(ctx, self.agents, feedback, coach=self.coach)
            except LlmInvalidOutput as exc:
                feedback = [exc.message]
                continue
            # Quick questions never open a workspace, whatever a weak model suggests.
            creates = not self.project_id and self.mode != "quick" and len(plan.new_project.name.strip()) >= 2
            with session_scope() as db:
                nodes, problems = planning.validate(
                    plan.tasks, self.agents, planning.doc_types(db), max_tasks=ctx.limits["max_tasks_per_run"],
                    has_project=bool(self.project_id) or creates)
            if not plan.tasks and not plan.direct_answer.strip() and not creates:
                problems.append("Either answer directly or plan tasks")
            if problems:
                feedback = problems
                with session_scope() as db:
                    self._envelope(db, "engine", "supervisor", "failure", {"plan_rejected": problems, "attempt": attempt + 1})
                continue
            if creates:
                self._create_project(plan.new_project)
                if not nodes and self.agents["requirement_discovery"].enabled:
                    nodes = [Node("discover", "requirement_discovery", "Process the BA's description of the new client and raise the first discovery questions.", [], {})]
            with session_scope() as db:
                self._store(db, nodes, plan.understanding, plan.direct_answer if not nodes else "")
            return
        raise LlmInvalidOutput("The Lead BA could not produce a valid plan: " + "; ".join(feedback[:4]))

    def _store(self, db: Session, nodes: list[Node], understanding: str, direct_answer: str = "") -> None:
        run = db.get(AgentRun, self.run_id)
        run.plan = {"understanding": understanding, "direct_answer": direct_answer}
        for n in nodes:
            task = AgentTask(run_id=self.run_id, project_id=self.project_id, key=n.key, agent_key=n.agent, objective=n.objective, inputs=n.inputs,
                             output_schema=SPECIALISTS[n.agent].output.__name__, depends_on=n.depends_on, condition=n.condition)
            db.add(task)
            db.flush()
            self._envelope(db, "supervisor", n.agent, "delegate",
                           {"key": n.key, "objective": n.objective, "depends_on": n.depends_on, "inputs": n.inputs, "expects": task.output_schema}, task.id)

    def _create_project(self, spec) -> None:
        with session_scope() as db:
            user = db.get(User, self.user_id)
            project = projects.create_project(db, Principal("user", user.id, user.name), name=spec.name, client=spec.client, industry=spec.industry)
            self.project_id = project.id
            db.get(AgentRun, self.run_id).project_id = project.id
            db.get(Conversation, self.conversation_id).project_id = project.id

    # ---------------------------------------------------------------- graph execution

    def _run_graph(self) -> None:
        self._status("running")
        futures: dict[Future, str] = {}
        pool = ThreadPoolExecutor(max_workers=self.limits["max_parallel_tasks"], thread_name_prefix="task")
        try:
            while True:
                self._check_alive()
                if time.monotonic() > self.deadline:
                    self._stop_open_tasks(futures, "failed", "run_timeout", "The run reached its time limit.")
                    return
                for task_id in self._claim_ready(self.limits["max_parallel_tasks"] - len(futures)):
                    futures[pool.submit(self._execute_task, task_id)] = task_id
                if not futures:
                    return
                finished, _ = wait(futures, timeout=1, return_when=FIRST_COMPLETED)
                for f in finished:
                    futures.pop(f)
                    f.result()
        except RunStopped:
            self._stop_open_tasks(futures, "cancelled", "cancelled", "Cancelled.")
            raise
        finally:
            # A model call cannot be interrupted. Its result is discarded by the `abandoned` check at commit.
            pool.shutdown(wait=False, cancel_futures=True)

    def _stop_open_tasks(self, futures: dict[Future, str], status: str, code: str, message: str) -> None:
        self.abandoned |= set(futures.values())
        with session_scope() as db:
            run = db.get(AgentRun, self.run_id)
            if run is not None and run.worker_id == self.worker_id:
                db.execute(update(AgentTask).where(AgentTask.run_id == self.run_id, AgentTask.status.in_(("pending", "running"))).values(
                    status=status, error={"code": code, "message": message}, finished_at=now()))

    def _claim_ready(self, room: int) -> list[str]:
        """Settles skips, then starts tasks whose dependencies are finished."""
        out: list[str] = []
        with session_scope() as db:
            tasks = {t.key: t for t in db.scalars(select(AgentTask).where(AgentTask.run_id == self.run_id, AgentTask.kind == "work"))}
            changed = True
            while changed:
                changed = False
                for t in tasks.values():
                    if t.status != "pending":
                        continue
                    deps = [tasks[d] for d in t.depends_on if d in tasks]
                    if any(d.status not in DONE for d in deps):
                        continue
                    optional = [d for d in deps if d.status == "skipped" and (d.error or {}).get("code") == "condition_not_met"]
                    bad = [d for d in deps if d.status != "succeeded" and d not in optional]
                    if bad and not (t.inputs.get("tolerate_failures") and any(d.status == "succeeded" for d in deps)):
                        self._skip(db, t, "dependency_failed", f"Not run because these did not finish: {', '.join(d.key for d in bad)}")
                        changed = True
                    elif t.condition and not _holds(t.condition, tasks):
                        self._skip(db, t, "condition_not_met", "Not needed: its condition was not met.")
                        changed = True
                    elif len(out) < room:
                        t.status, t.started_at, t.error = "running", now(), None
                        out.append(t.id)
        return out

    def _skip(self, db: Session, task: AgentTask, code: str, message: str) -> None:
        task.status, task.finished_at, task.error = "skipped", now(), {"code": code, "message": message}
        task.validation_status = "not_required"

    # ---------------------------------------------------------------- one task

    def _execute_task(self, task_id: str) -> None:
        try:
            with session_scope() as db:
                task = db.get(AgentTask, task_id)
                ctx = self._context(task.agent_key, task.objective, task)
                ctx.upstream = self._upstream(db, task)
                specialist = SPECIALISTS[task.agent_key]
                missing = specialist.preflight(db, ctx)
                if missing:
                    task.status, task.finished_at = "needs_information", now()
                    task.validation_status = "not_required"
                    task.error = {"code": "needs_information", "message": "More information is needed first.", "missing": missing}
                    self._envelope(db, task.agent_key, "supervisor", "failure", task.error, task.id)
                    return
            output, soft, review = self._produce(specialist, ctx)
            self._commit(task_id, ctx, output, soft, review)
        except LlmError as exc:
            self._task_failed(task_id, exc.code, exc.message)
        except DomainError as exc:
            self._task_failed(task_id, exc.code, exc.message)
        except Exception as exc:  # noqa: BLE001 - one agent's bug must not take down the run
            log.exception("Task %s failed", task_id)
            self._task_failed(task_id, "internal_error", f"Unexpected {type(exc).__name__}. Details are in the server log.")

    def _upstream(self, db: Session, task: AgentTask) -> list[dict[str, Any]]:
        rows = db.scalars(select(AgentTask).where(
            AgentTask.run_id == self.run_id, AgentTask.key.in_(task.depends_on or [""]), AgentTask.status == "succeeded"))
        return [{"task": t.key, "agent": self.agents[t.agent_key].name, "summary": (t.output or {}).get("summary", ""),
                 "codes": [x["code"] for k in ("created", "updated", "merged") for x in (t.committed or {}).get(k, [])],
                 "output": {k: v for k, v in (t.output or {}).items() if v and k not in ("summary", "confidence")}} for t in rows]

    def _note_progress(self, task_id: str, **values: Any) -> None:
        if task_id in self.abandoned:
            raise LlmTimeout("The run stopped before this task finished.")
        with session_scope() as db:
            db.execute(update(AgentTask).where(AgentTask.id == task_id, AgentTask.status == "running").values(**values))

    def _produce(self, specialist, ctx: TaskContext) -> tuple[AgentOutput, list[str], ReviewOutput | None | str]:
        """Bounded loop: at most max_attempts answers per revision, and max_revisions revisions."""
        cfg = ctx.config
        revision, previous_issues, total = 0, [], 0
        accepted: tuple | None = None  # last valid output, kept in case a repair or revision makes things worse
        review: ReviewOutput | None | str = None
        while True:
            output, soft = None, []
            for attempt in range(1, cfg.max_attempts + 1):
                total += 1
                self._note_progress(ctx.task_id, attempt=total, revision=revision)
                try:
                    candidate = specialist.run(ctx)
                    problems = specialist.check(ctx, candidate)
                except LlmInvalidOutput as exc:
                    if attempt == cfg.max_attempts:
                        if accepted:
                            break
                        raise
                    ctx.feedback = [exc.message, *previous_issues]
                    continue
                except LlmError:
                    if accepted:
                        break
                    raise
                hard = [p.message for p in problems if p.hard]
                soft_now = [p.message for p in problems if not p.hard]
                if not hard:
                    output, soft = candidate, soft_now
                    accepted = (output, soft, ctx.sources, review)
                    if not soft or attempt >= 2 or attempt == cfg.max_attempts:
                        break
                elif attempt == cfg.max_attempts:
                    if accepted:
                        break
                    raise LlmInvalidOutput("The result failed the platform's checks: " + "; ".join(hard[:5]))
                ctx.feedback = [*hard, *soft_now, *previous_issues]
            if output is None:
                output, soft, ctx.sources, review = accepted
                return output, soft, review
            if not cfg.peer_review or not self.agents[REVIEWER].enabled or not _has_content(output):
                return output, soft, None if not cfg.peer_review else "unreviewed" if _has_content(output) else None
            review = self._review(ctx, output, soft, previous_issues)
            accepted = (output, soft, ctx.sources, review)
            if review == "unreviewed" or review.verdict == "approve" or revision >= cfg.max_revisions:
                return output, soft, review
            blocking = [i for i in review.issues if i.severity == "blocking"]
            if not blocking:
                return output, soft, review
            revision += 1
            previous_issues = [f"{i.target}: {i.problem} Fix: {i.fix}" for i in blocking]
            ctx.feedback = previous_issues
            with session_scope() as db:
                self._envelope(db, REVIEWER, ctx.config.key, "revision_request", {"revision": revision, "issues": previous_issues}, ctx.task_id)

    def _review(self, ctx: TaskContext, output: AgentOutput, soft: list[str], previous: list[str]) -> ReviewOutput | str:
        """Independent review as its own tracked task. If the reviewer fails, the work is marked unreviewed, never passed."""
        reviewer = self.agents[REVIEWER]
        with session_scope() as db:
            count = len(db.scalars(select(AgentTask.id).where(AgentTask.parent_id == ctx.task_id)).all())
            row = AgentTask(run_id=self.run_id, project_id=self.project_id, key=f"{ctx.task_key}.review{count + 1}"[:60], kind="review",
                            parent_id=ctx.task_id, agent_key=REVIEWER, objective=f"Review {ctx.config.name}: {ctx.objective}"[:4000],
                            output_schema="ReviewOutput", status="running", validation_status="not_required", attempt=1, started_at=now())
            db.add(row)
            db.flush()
            review_id = row.id
            self._envelope(db, ctx.config.key, REVIEWER, "review_request", {"task": ctx.task_key, "checks": soft}, ctx.task_id)
        rctx = self._context(REVIEWER, ctx.objective, config=reviewer)
        rctx.scope = CallScope(REVIEWER, self.run_id, review_id, self.project_id, min(self.deadline, time.monotonic() + reviewer.timeout_seconds),
                               self.limits["run_token_budget"])
        try:
            evidence = SPECIALISTS[ctx.config.key].build_prompt(_fresh(ctx))
            result = SPECIALISTS[REVIEWER].review(rctx, ctx.config.name, ctx.objective, output, soft, evidence, previous)
            status, error, stored = "succeeded", None, result.model_dump(mode="json")
        except LlmError as exc:
            result, status, error, stored = "unreviewed", "failed", {"code": exc.code, "message": exc.message}, None
        with session_scope() as db:
            row = db.get(AgentTask, review_id)
            row.status, row.error, row.output, row.finished_at = status, error, stored, now()
            self._envelope(db, REVIEWER, ctx.config.key, "review_result", stored or error, ctx.task_id)
        return result

    def _commit(self, task_id: str, ctx: TaskContext, output: AgentOutput, soft: list[str], review: ReviewOutput | None | str) -> None:
        with session_scope() as db:
            task = db.scalar(select(AgentTask).where(AgentTask.id == task_id).with_for_update())
            run = db.get(AgentRun, self.run_id)
            if task_id in self.abandoned or task.status != "running" or run.cancel_requested or run.worker_id != self.worker_id:
                return  # late result of a stopped task
            committer = Committer(db, self.project_id, ctx.config, self.run_id, ctx.sources)
            committer.commit(output)
            SPECIALISTS[ctx.config.key].commit(committer, ctx, output)
            result = committer.result
            unresolved = []
            if isinstance(review, ReviewOutput):
                task.review = review.model_dump(mode="json")
                unresolved = [i for i in review.issues if i.severity == "blocking"] if review.verdict == "revise" else []
                self._store_review_findings(db, result, unresolved)
            task.validation_status = (
                "unreviewed" if review == "unreviewed"
                else "passed_with_issues" if unresolved or soft or result.skipped or result.unverified_quotes
                else "passed")
            task.output = output.model_dump(mode="json")
            task.committed = {**result.dict(), "check_warnings": soft}
            task.status, task.finished_at, task.error = "succeeded", now(), None
            self._envelope(db, ctx.config.key, "supervisor", "result",
                           {"summary": output.summary, "created": len(result.created), "updated": len(result.updated),
                            "validation": task.validation_status}, task.id)

    def _store_review_findings(self, db: Session, result: CommitResult, issues: list) -> None:
        """What the author could not fix stays visible as open findings."""
        for i in issues:
            codes = [c for c in [result.refs.get(i.target.strip(), i.target.strip().upper())] if "-" in c]
            records.create(db, self.project_id, "finding", {
                "title": f"Review: {i.problem}"[:200], "description": i.problem, "suggestion": i.fix, "kind": "other", "severity": "high",
                "target_codes": codes}, agent_principal(REVIEWER), run_id=self.run_id, reason="Unresolved review issue")

    def _task_failed(self, task_id: str, code: str, message: str) -> None:
        with session_scope() as db:
            task = db.get(AgentTask, task_id)
            if task.status != "running" or task_id in self.abandoned:
                return
            task.status, task.validation_status, task.finished_at = "failed", "failed", now()
            task.error = {"code": code, "message": message}
            self._envelope(db, task.agent_key, "supervisor", "failure", task.error, task.id)

    # ---------------------------------------------------------------- consolidation

    def _consolidate(self) -> bool:
        """Writes the reply. Returns True when a bounded follow-up round was added to the graph."""
        with session_scope() as db:
            run = db.get(AgentRun, self.run_id)
            direct = run.plan.get("direct_answer", "")
            tasks = list(db.scalars(select(AgentTask).where(AgentTask.run_id == self.run_id, AgentTask.kind == "work").order_by(AgentTask.created_at)))
        if not tasks:
            self._finish("completed", direct or "The project workspace is ready.", {})
            return False
        self._status("consolidating")
        report = [{"key": t.key, "agent": t.agent_key, "status": t.status, "validation": t.validation_status, "objective": t.objective,
                   "error": _error_text(t.error), "summary": (t.output or {}).get("summary", ""), "output": t.output, "stored": _stored_text(t.committed)}
                  for t in tasks]
        done = [t for t in tasks if t.status == "succeeded"]
        result: Consolidation | None = None
        problem = ""
        if done:
            ctx = self._context("supervisor", self.objective)
            ctx.limits = self.limits
            can_follow = self.round < self.limits["max_follow_up_rounds"] and len(tasks) < self.limits["max_tasks_per_run"] and self.mode != "quick"
            try:
                result = supervisor.consolidate(ctx, report, coach=self.coach, may_follow_up=can_follow, agents=self.agents)
            except LlmError as exc:
                problem = f"The Lead BA could not write a summary ({exc.message}) The results below are stored."
            if result and can_follow and result.follow_up_tasks and self._add_round(result, {t.key for t in tasks}, len(tasks)):
                return True
        clean = all(t.status == "succeeded" and t.validation_status in ("passed", "not_required")
                    or (t.status == "skipped" and (t.error or {}).get("code") == "condition_not_met") for t in tasks)
        unsatisfied = [a for a in result.assessments if not a.satisfied] if result else []
        status = "failed" if not done and all(t.status in ("failed", "skipped") for t in tasks) else (
            "completed" if clean and result and not unsatisfied else "completed_with_issues")
        self._finish(status, result.answer if result and result.answer.strip() else _fallback_answer(tasks, problem), self._payload(tasks, result, problem))
        return False

    def _add_round(self, result: Consolidation, existing: set[str], used: int) -> bool:
        with session_scope() as db:
            nodes, problems = planning.validate(
                result.follow_up_tasks[:3], self.agents, planning.doc_types(db), max_tasks=min(3, self.limits["max_tasks_per_run"] - used),
                has_project=True, existing=existing, prefix=f"r{self.round + 1}_")
            self._envelope(db, "supervisor", "engine", "assessment",
                           {"assessments": [a.model_dump() for a in result.assessments], "follow_up": [n.key for n in nodes], "rejected": problems})
            if problems or not nodes:
                return False
            run = db.get(AgentRun, self.run_id)
            keep = run.plan
            self._store(db, nodes, keep["understanding"])
            self.round += 1
            run.round = self.round
        return True

    def _payload(self, tasks: list[AgentTask], result: Consolidation | None, problem: str) -> dict[str, Any]:
        """Facts shown beside the reply. Built from stored state, so the model cannot omit a failure."""
        collect: dict[str, list] = {"created": [], "updated": [], "merged": [], "modification_requests": []}
        warnings: list[str] = [problem] if problem else []
        for t in tasks:
            committed = t.committed or {}
            for k, items in collect.items():
                items += [x for x in committed.get(k, []) if x not in items]
            warnings += [w for w in (t.output or {}).get("warnings", []) if w]
            if n := len(set(committed.get("unverified_quotes", []))):
                warnings.append(f"{t.key}: {n} record(s) cite a quote that was not found word for word in the source.")
            warnings += committed.get("skipped", [])[:10]
            if t.validation_status == "unreviewed":
                warnings.append(f"{t.key}: the independent review could not run. Review this work yourself.")
        next_questions = []
        if self.project_id:
            with session_scope() as db:
                order = {"high": 0, "medium": 1, "low": 2}
                open_q = sorted((q for q in records.live(db, self.project_id, "open_question") if q.status == "open"), key=lambda q: order[q.priority])
                next_questions = [{"id": q.id, "code": q.code, "title": q.title, "directed_to": q.directed_to, "why": q.description} for q in open_q[:3]]
        return {
            **collect, "warnings": list(dict.fromkeys(warnings))[:25], "next_questions": next_questions,
            "failures": [{"task": t.key, "agent": t.agent_key, "status": t.status, **(t.error or {})} for t in tasks
                         if t.status in ("failed", "needs_information", "cancelled") or (t.error or {}).get("code") == "dependency_failed"],
            "questions": result.questions[:3] if result else [], "next_actions": result.next_actions[:5] if result else [],
            "contradictions": result.contradictions if result else [],
            "assessments": [a.model_dump() for a in result.assessments if not a.satisfied] if result else [],
        }

    def _finish(self, status: str, answer: str, payload: dict[str, Any]) -> None:
        self._check_alive()
        with session_scope() as db:
            run = db.get(AgentRun, self.run_id)
            run.status, run.finished_at, run.lease_until = status, now(), None
            db.add(Message(conversation_id=self.conversation_id, role="assistant", content=answer, run_id=self.run_id, payload=payload))
            db.get(Conversation, self.conversation_id).updated_at = now()
            if self.project_id and (project := db.get(Project, self.project_id)):
                project.updated_at = now()
            audit(db, agent_principal("supervisor"), f"run.{status}", project_id=self.project_id, entity_type="run", entity_id=run.id,
                  summary=self.objective[:200])

    def _fail(self, code: str, message: str) -> None:
        with session_scope() as db:
            run = db.get(AgentRun, self.run_id)
            if run is None or run.worker_id != self.worker_id or run.status not in ACTIVE:
                return
            run.status, run.finished_at, run.lease_until = "failed", now(), None
            run.error = {"code": code, "message": message}
            db.execute(update(AgentTask).where(AgentTask.run_id == run.id, AgentTask.status.in_(("pending", "running"))).values(
                status="cancelled", error={"code": "run_failed", "message": message}, finished_at=now()))
            db.add(Message(conversation_id=self.conversation_id, role="assistant", run_id=run.id, payload={"error": run.error},
                           content=f"I could not complete this. {message}"))

    def _finish_cancelled(self) -> None:
        with session_scope() as db:
            run = db.get(AgentRun, self.run_id)
            if run is None or run.worker_id != self.worker_id or not run.cancel_requested:
                return  # another worker owns it now
            run.status, run.finished_at, run.lease_until = "cancelled", now(), None
            db.execute(update(AgentTask).where(AgentTask.run_id == run.id, AgentTask.status.in_(("pending", "running"))).values(
                status="cancelled", error={"code": "cancelled", "message": "Cancelled."}, finished_at=now()))
            db.add(Message(conversation_id=self.conversation_id, role="assistant", run_id=run.id, payload={"cancelled": True},
                           content="I stopped. Results that finished before you cancelled are kept as drafts."))


def _fresh(ctx: TaskContext) -> TaskContext:
    """Same evidence for the reviewer, without the author's feedback loop."""
    from dataclasses import replace

    from app.memory.context import Sources

    return replace(ctx, feedback=[], sources=Sources(), facts=dict(ctx.facts))


def _has_content(output: AgentOutput) -> bool:
    document = getattr(output, "document", None)
    return any(getattr(output, f, []) for f in DRAFT_FIELDS if f != "open_questions") or bool(document and document.sections)


def _holds(condition: dict[str, Any], tasks: dict[str, AgentTask]) -> bool:
    source = tasks.get(condition["task"])
    value = ((source.output or {}) if source else {}).get(condition["produced"])
    return (len(value) if isinstance(value, list) else int(bool(value))) >= condition["at_least"]


def _error_text(error: dict | None) -> str:
    if not error:
        return ""
    return error.get("message", "") + (" Missing: " + "; ".join(error["missing"]) if error.get("missing") else "")


def _stored_text(committed: dict | None) -> str:
    if not committed:
        return "nothing"
    parts = [f"{k}: {', '.join(x['code'] for x in committed[k])}" for k in ("created", "updated", "merged", "modification_requests") if committed.get(k)]
    return "; ".join(parts) or "nothing"


def _fallback_answer(tasks: list[AgentTask], problem: str) -> str:
    lines = [problem or "Here is what happened.", ""]
    for t in tasks:
        text = (t.output or {}).get("summary") or _error_text(t.error) or t.status.replace("_", " ")
        lines.append(f"- **{t.key.replace('_', ' ')}** ({t.status.replace('_', ' ')}): {text}")
    return "\n".join(lines)
