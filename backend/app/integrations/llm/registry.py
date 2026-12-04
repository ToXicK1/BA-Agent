"""Adapter kinds. A new provider type is one class and one line here; agents never change."""

from collections.abc import Callable

from app.integrations.llm.anthropic_adapter import AnthropicAdapter
from app.integrations.llm.base import LlmNotConfigured, ProviderAdapter
from app.integrations.llm.openai_adapter import OpenAICompatibleAdapter

ADAPTERS: dict[str, Callable[[str, str], ProviderAdapter]] = {
    "anthropic": AnthropicAdapter,
    "openai_compatible": OpenAICompatibleAdapter,
}


def build_adapter(kind: str, base_url: str, api_key: str) -> ProviderAdapter:
    if kind not in ADAPTERS:
        raise LlmNotConfigured(f"Unknown provider kind '{kind}'")
    return ADAPTERS[kind](base_url, api_key)
