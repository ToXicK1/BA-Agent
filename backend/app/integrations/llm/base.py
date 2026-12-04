from dataclasses import dataclass, field
from typing import Any, Protocol


class LlmError(Exception):
    """`retryable` drives the gateway: retry the same model, then move to a fallback."""

    code = "llm_error"
    retryable = False
    try_fallback = True

    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.message = message
        self.retry_after = retry_after


class LlmNotConfigured(LlmError):
    code = "not_configured"
    try_fallback = False


class LlmAuthError(LlmError):
    code = "authentication"


class LlmRateLimited(LlmError):
    code = "rate_limited"
    retryable = True


class LlmUnavailable(LlmError):
    code = "unavailable"
    retryable = True


class LlmTimeout(LlmError):
    code = "timeout"


class LlmBadRequest(LlmError):
    code = "bad_request"


class LlmRefused(LlmError):
    code = "refused"


class LlmTruncated(LlmError):
    code = "truncated"


class LlmBudgetExceeded(LlmError):
    code = "budget_exceeded"
    try_fallback = False


class LlmInvalidOutput(LlmError):
    """The model answered, but not with data that fits the contract."""

    code = "invalid_output"


@dataclass
class ChatRequest:
    model: str
    system: str
    messages: list[dict[str, str]]
    max_tokens: int
    timeout: float
    schema: dict[str, Any] | None = None
    schema_name: str = "result"
    options: dict[str, Any] = field(default_factory=dict)


@dataclass
class ChatResult:
    text: str
    input_tokens: int = 0
    output_tokens: int = 0


@dataclass
class WebSource:
    url: str
    title: str
    text: str = ""


class ProviderAdapter(Protocol):
    def chat(self, request: ChatRequest) -> ChatResult: ...

    def list_models(self) -> list[dict[str, Any]]: ...

    def embed(self, model: str, texts: list[str], timeout: float) -> list[list[float]]: ...

    def web_search(self, model: str, query: str, timeout: float) -> tuple[list[WebSource], ChatResult]: ...
