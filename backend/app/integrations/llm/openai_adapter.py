from typing import Any

import httpx

from app.integrations.llm.base import (
    ChatRequest,
    ChatResult,
    LlmAuthError,
    LlmBadRequest,
    LlmRateLimited,
    LlmRefused,
    LlmTimeout,
    LlmTruncated,
    LlmUnavailable,
    WebSource,
)


class OpenAICompatibleAdapter:
    """The /chat/completions dialect: OpenAI, OpenRouter, Groq, Gemini's compatible endpoint, vLLM, LM Studio,
    Ollama. Model options: structured (native|json|prompt), temperature, max_tokens_field, reasoning_effort,
    extra_body."""

    def __init__(self, base_url: str, api_key: str):
        if not base_url:
            raise LlmBadRequest("This provider needs a base URL ending in /v1.")
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}

    def _call(self, method: str, path: str, timeout: float, body: dict | None = None) -> dict[str, Any]:
        try:
            response = httpx.request(method, self._base + path, json=body, headers=self._headers,
                                     timeout=httpx.Timeout(timeout, connect=10), follow_redirects=False)
        except httpx.TimeoutException:
            raise LlmTimeout("The provider did not answer in time.") from None
        except (httpx.HTTPError, httpx.InvalidURL):
            raise LlmUnavailable("Cannot reach the provider. Check the base URL and that the server is running.") from None
        if response.status_code in (401, 403):
            raise LlmAuthError("The provider rejected the API key or its permissions.")
        if response.status_code == 429:
            try:
                wait = float(response.headers.get("retry-after", ""))
            except ValueError:
                wait = None
            raise LlmRateLimited("The provider's rate limit was reached.", retry_after=wait)
        if response.status_code >= 500:
            raise LlmUnavailable(f"The provider returned an error ({response.status_code}).")
        if response.status_code >= 300:
            raise LlmBadRequest(f"The provider rejected the request ({response.status_code}): {response.text[:500]}")
        try:
            return response.json()
        except ValueError:
            raise LlmUnavailable("The provider returned an unreadable response.") from None

    def chat(self, request: ChatRequest) -> ChatResult:
        options = request.options
        body: dict[str, Any] = {
            "model": request.model, "messages": [{"role": "system", "content": request.system}, *request.messages],
            options.get("max_tokens_field", "max_tokens"): request.max_tokens, "stream": False,
        }
        for key in ("temperature", "reasoning_effort"):
            if options.get(key) is not None:
                body[key] = options[key]
        if request.schema:
            body["response_format"] = (
                {"type": "json_object"} if options.get("structured") == "json"
                else {"type": "json_schema", "json_schema": {"name": request.schema_name, "schema": request.schema, "strict": True}})
        body.update(options.get("extra_body") or {})
        data = self._call("POST", "/chat/completions", request.timeout, body)
        try:
            choice = data["choices"][0]
            message = choice["message"]
        except (KeyError, IndexError, TypeError):
            raise LlmUnavailable("The provider returned no answer.") from None
        usage = data.get("usage") or {}
        if message.get("refusal") or choice.get("finish_reason") == "content_filter":
            raise LlmRefused("The model declined this request.")
        if choice.get("finish_reason") == "length":
            raise LlmTruncated("The answer was cut off at the output limit. Raise max output tokens or narrow the task.")
        return ChatResult(message.get("content") or "", usage.get("prompt_tokens") or 0, usage.get("completion_tokens") or 0)

    def list_models(self) -> list[dict[str, Any]]:
        data = self._call("GET", "/models", 20)
        return [{"model_name": m["id"], "label": m["id"], "context_tokens": None, "max_output_tokens": None}
                for m in data.get("data") or [] if isinstance(m, dict) and m.get("id")]

    def embed(self, model: str, texts: list[str], timeout: float) -> list[list[float]]:
        data = self._call("POST", "/embeddings", timeout, {"model": model, "input": texts})
        rows = sorted(data.get("data") or [], key=lambda d: d.get("index", 0))
        if len(rows) != len(texts):
            raise LlmUnavailable("The embedding response was incomplete.")
        return [r["embedding"] for r in rows]

    def web_search(self, model: str, query: str, timeout: float) -> tuple[list[WebSource], ChatResult]:
        raise LlmBadRequest("Model-hosted web search is not available for this provider. Configure a search provider in Settings.")
