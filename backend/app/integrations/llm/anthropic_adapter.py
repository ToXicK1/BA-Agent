from typing import Any

import anthropic

from app.integrations.llm.base import (
    ChatRequest,
    ChatResult,
    LlmAuthError,
    LlmBadRequest,
    LlmError,
    LlmRateLimited,
    LlmRefused,
    LlmTimeout,
    LlmTruncated,
    LlmUnavailable,
    WebSource,
)


class AnthropicAdapter:
    """Official SDK. Model options: effort (low..max), refusal_fallbacks (bool, server-side fallback beta)."""

    def __init__(self, base_url: str, api_key: str):
        if not api_key:
            raise LlmAuthError("No API key is saved for this provider.")
        # The gateway owns retries, so every attempt is logged and counted.
        self._client = anthropic.Anthropic(api_key=api_key, base_url=base_url or None, max_retries=0)

    def chat(self, request: ChatRequest) -> ChatResult:
        kwargs: dict[str, Any] = {
            "model": request.model, "max_tokens": request.max_tokens, "messages": request.messages,
            "system": [{"type": "text", "text": request.system, "cache_control": {"type": "ephemeral"}}],
        }
        output: dict[str, Any] = {}
        if request.options.get("effort"):
            output["effort"] = request.options["effort"]
        if request.schema:
            output["format"] = {"type": "json_schema", "schema": request.schema}
        if output:
            kwargs["output_config"] = output
        api = self._client.with_options(timeout=request.timeout)
        try:
            if request.options.get("refusal_fallbacks"):
                stream = api.beta.messages.stream(betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            else:
                stream = api.messages.stream(**kwargs)
            with stream as s:
                message = s.get_final_message()
        except anthropic.AnthropicError as exc:
            raise _translate(exc) from exc
        usage = message.usage
        if message.stop_reason == "refusal":
            raise LlmRefused("The model declined this request.")
        if message.stop_reason == "max_tokens":
            raise LlmTruncated("The answer was cut off at the output limit. Raise max output tokens or narrow the task.")
        return ChatResult(
            text="".join(b.text for b in message.content if b.type == "text"),
            input_tokens=usage.input_tokens + (usage.cache_read_input_tokens or 0) + (usage.cache_creation_input_tokens or 0),
            output_tokens=usage.output_tokens,
        )

    def list_models(self) -> list[dict[str, Any]]:
        try:
            return [{"model_name": m.id, "label": m.display_name, "context_tokens": getattr(m, "max_input_tokens", None),
                     "max_output_tokens": getattr(m, "max_tokens", None)}
                    for m in self._client.with_options(timeout=20).models.list()]
        except anthropic.AnthropicError as exc:
            raise _translate(exc) from exc

    def embed(self, model: str, texts: list[str], timeout: float) -> list[list[float]]:
        raise LlmBadRequest("This provider has no embeddings API. Choose an embedding model from another provider.")

    def web_search(self, model: str, query: str, timeout: float) -> tuple[list[WebSource], ChatResult]:
        """Server-side search. Only pages the search tool returned become sources."""
        messages: list[dict[str, Any]] = [
            {"role": "user", "content": f"Search the web and report what authoritative sources say, with citations: {query}"}]
        sources: dict[str, WebSource] = {}
        total = ChatResult("")
        api = self._client.with_options(timeout=timeout)
        for _ in range(3):  # pause_turn continuation is bounded
            try:
                response = api.messages.create(
                    model=model, max_tokens=8000, messages=messages,
                    tools=[{"type": "web_search_20260209", "name": "web_search", "max_uses": 4}],
                )
            except anthropic.AnthropicError as exc:
                raise _translate(exc) from exc
            total.input_tokens += response.usage.input_tokens
            total.output_tokens += response.usage.output_tokens
            for block in response.content:
                if block.type == "web_search_tool_result" and isinstance(block.content, list):
                    for item in block.content:
                        sources.setdefault(item.url, WebSource(item.url, item.title))
                elif block.type == "text":
                    for citation in block.citations or []:
                        url = getattr(citation, "url", None)
                        if url in sources:
                            sources[url].text += f"{citation.cited_text}\n"
            if response.stop_reason != "pause_turn":
                break
            messages = [messages[0], {"role": "assistant", "content": response.content}]
        return [s for s in sources.values() if s.text.strip()], total


def _translate(exc: anthropic.AnthropicError) -> LlmError:
    if isinstance(exc, anthropic.APITimeoutError):
        return LlmTimeout("The provider did not answer in time.")
    if isinstance(exc, anthropic.APIConnectionError):
        return LlmUnavailable("Cannot reach the provider.")
    if isinstance(exc, anthropic.AuthenticationError | anthropic.PermissionDeniedError):
        return LlmAuthError("The provider rejected the API key or its permissions.")
    if isinstance(exc, anthropic.RateLimitError):
        try:
            wait = float(exc.response.headers.get("retry-after", ""))
        except ValueError:
            wait = None
        return LlmRateLimited("The provider's rate limit was reached.", retry_after=wait)
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code >= 500:
            return LlmUnavailable(f"The provider returned an error ({exc.status_code}).")
        return LlmBadRequest(f"The provider rejected the request: {exc.message}"[:600])
    return LlmUnavailable("The provider connection failed.")
