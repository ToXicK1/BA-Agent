"""The only way agents reach a model: resolution, budgets, retries, fallback, structured output, usage log."""

import json
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass

from pydantic import BaseModel
from sqlalchemy import func, select

from app.agents.config import AgentConfig
from app.database.session import session_scope
from app.integrations.llm.base import (
    ChatRequest,
    ChatResult,
    LlmBadRequest,
    LlmBudgetExceeded,
    LlmError,
    LlmNotConfigured,
    LlmTimeout,
    WebSource,
)
from app.integrations.llm.registry import build_adapter
from app.integrations.llm.schema import parse_output, strict_schema
from app.models import LlmCall, LlmModel, LlmProvider, Project
from app.security.crypto import decrypt
from app.services.settings import get_setting

_slots: dict[str, threading.BoundedSemaphore] = {}
_slots_lock = threading.Lock()


@dataclass(frozen=True)
class CallScope:
    agent_key: str
    run_id: str | None = None
    task_id: str | None = None
    project_id: str | None = None
    deadline: float | None = None  # time.monotonic()
    run_token_budget: int = 0


@dataclass(frozen=True)
class Target:
    provider_name: str
    kind: str
    base_url: str
    key: str
    provider_id: str
    concurrency: int
    model: str
    max_output: int
    options: dict


def _target(m: LlmModel, p: LlmProvider) -> Target:
    return Target(p.name, p.kind, p.base_url, decrypt(p.api_key_encrypted), p.id, p.max_concurrency,
                  m.model_name, m.max_output_tokens, m.options or {})


def resolve(config: AgentConfig) -> list[Target]:
    """Agent model, else the model mapped to its profile, else the default; then the fallbacks."""
    with session_scope() as db:
        models = get_setting(db, "models")
        wanted = [config.model_id or models["profiles"].get(config.model_profile) or models["default"],
                  config.fallback_model_id, models["fallback"]]
        out: list[Target] = []
        for model_id in dict.fromkeys(m for m in wanted if m):
            row = db.execute(
                select(LlmModel, LlmProvider).join(LlmProvider, LlmProvider.id == LlmModel.provider_id).where(
                    LlmModel.id == model_id, LlmModel.enabled, LlmProvider.enabled, LlmModel.purpose == "chat")).first()
            if row:
                out.append(_target(*row))
    if not out:
        raise LlmNotConfigured("No AI model is configured for this agent. Add a provider and choose a default model in Settings.")
    return out


def tokens_used(*, run_id: str | None = None, project_id: str | None = None) -> int:
    with session_scope() as db:
        where = LlmCall.run_id == run_id if run_id else LlmCall.project_id == project_id
        return int(db.scalar(select(func.coalesce(func.sum(LlmCall.input_tokens + LlmCall.output_tokens), 0)).where(where)) or 0)


def _check_budget(scope: CallScope) -> None:
    if scope.run_token_budget and scope.run_id and tokens_used(run_id=scope.run_id) >= scope.run_token_budget:
        raise LlmBudgetExceeded(f"This run reached its limit of {scope.run_token_budget:,} tokens.")
    if scope.project_id:
        with session_scope() as db:
            budget = db.scalar(select(Project.token_budget).where(Project.id == scope.project_id)) or 0
        if budget and tokens_used(project_id=scope.project_id) >= budget:
            raise LlmBudgetExceeded(f"This project reached its limit of {budget:,} tokens.")


def _log(scope: CallScope, target: Target, purpose: str, started: float, result: ChatResult | None,
         error: LlmError | None, fallback: bool) -> None:
    with session_scope() as db:
        db.add(LlmCall(
            run_id=scope.run_id, task_id=scope.task_id, project_id=scope.project_id, agent_key=scope.agent_key,
            provider=target.provider_name, model=target.model, purpose=purpose[:60],
            input_tokens=result.input_tokens if result else 0, output_tokens=result.output_tokens if result else 0,
            latency_ms=int((time.monotonic() - started) * 1000), status=error.code if error else "ok",
            error=error.message[:2000] if error else "", is_fallback=fallback))


@contextmanager
def _slot(target: Target, timeout: float):
    key = f"{target.provider_id}:{target.concurrency}"
    with _slots_lock:
        semaphore = _slots.setdefault(key, threading.BoundedSemaphore(max(1, target.concurrency)))
    if not semaphore.acquire(timeout=max(1, timeout)):
        raise LlmTimeout("Waited too long for a free slot at this provider.")
    try:
        yield
    finally:
        semaphore.release()


def _remaining(scope: CallScope, limit: float) -> float:
    if scope.deadline is None:
        return limit
    left = scope.deadline - time.monotonic()
    if left <= 1:
        raise LlmTimeout("The task ran out of time.")
    return min(limit, left)


def complete[T: BaseModel](scope: CallScope, config: AgentConfig, system: str, messages: list[dict[str, str]],
                           output: type[T], *, purpose: str = "") -> T:
    """Structured completion. Raises LlmInvalidOutput when the answer does not fit; callers decide on repair."""
    last: LlmError | None = None
    for index, target in enumerate(resolve(config)):
        for attempt in range(config.transport_retries + 1):
            _check_budget(scope)
            try:
                result = _once(scope, config, target, system, messages, output, purpose, index > 0)
                return parse_output(result.text, output)
            except LlmError as exc:
                last = exc
                if exc.code == "invalid_output" or not exc.try_fallback:
                    raise
                if not exc.retryable or attempt == config.transport_retries:
                    break
                delay = min(exc.retry_after if exc.retry_after is not None else 2.0**attempt, 60)
                time.sleep(min(delay, _remaining(scope, 60)))
    assert last is not None
    raise last


def _once(scope: CallScope, config: AgentConfig, target: Target, system: str, messages: list[dict[str, str]],
          output: type[BaseModel], purpose: str, fallback: bool) -> ChatResult:
    schema = strict_schema(output)
    mode = target.options.get("structured", "native")
    prompted = (system + "\n\nAnswer with one JSON object only, no other text, matching this JSON Schema:\n"
                + json.dumps(schema, separators=(",", ":")))

    def send(native: bool) -> ChatResult:
        with _slot(target, _remaining(scope, config.timeout_seconds)):
            request = ChatRequest(
                model=target.model, system=system if native and mode == "native" else prompted, messages=messages,
                max_tokens=min(config.max_output_tokens or target.max_output, target.max_output),
                timeout=_remaining(scope, config.timeout_seconds), schema=schema if native else None,
                schema_name=output.__name__, options=target.options)
            started = time.monotonic()
            try:
                result = build_adapter(target.kind, target.base_url, target.key).chat(request)
            except LlmError as exc:
                _log(scope, target, purpose, started, None, exc, fallback)
                raise
            _log(scope, target, purpose, started, result, None, fallback)
            return result

    if mode == "prompt":
        return send(False)
    try:
        return send(True)
    except LlmBadRequest as exc:
        # Some models reject a schema (too complex, unsupported). Ask for the same JSON in the prompt instead.
        if any(word in exc.message.lower() for word in ("schema", "response_format", "output_config", "grammar")):
            return send(False)
        raise


def web_search(scope: CallScope, config: AgentConfig, query: str) -> list[WebSource]:
    _check_budget(scope)
    target = resolve(config)[0]
    started = time.monotonic()
    try:
        sources, usage = build_adapter(target.kind, target.base_url, target.key).web_search(
            target.model, query, _remaining(scope, config.timeout_seconds))
    except LlmError as exc:
        _log(scope, target, "web_search", started, None, exc, False)
        raise
    _log(scope, target, "web_search", started, usage, None, False)
    return sources


def embed(texts: list[str], *, project_id: str | None = None) -> tuple[str, list[list[float]]] | None:
    """Returns None when no embedding model is configured; retrieval then uses BM25 alone."""
    with session_scope() as db:
        model_id = get_setting(db, "models")["embedding"]
        row = db.execute(select(LlmModel, LlmProvider).join(LlmProvider, LlmProvider.id == LlmModel.provider_id).where(
            LlmModel.id == model_id, LlmModel.enabled, LlmProvider.enabled)).first() if model_id else None
        if not row:
            return None
        target = _target(*row)
    adapter = build_adapter(target.kind, target.base_url, target.key)
    scope = CallScope("retrieval", project_id=project_id)
    vectors: list[list[float]] = []
    for i in range(0, len(texts), 32):
        started = time.monotonic()
        try:
            vectors += adapter.embed(target.model, texts[i:i + 32], 60)
        except LlmError as exc:
            _log(scope, target, "embedding", started, None, exc, False)
            raise
    return target.model, vectors
