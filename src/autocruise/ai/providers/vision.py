"""Construct a chat or vision adapter for a configured provider."""

import os

from autocruise.ai.config import ENDPOINTS, KEYS
from autocruise.ai.providers.anthropic import AnthropicSystem2
from autocruise.ai.providers.compatible import CompatibleProvider
from autocruise.ai.providers.openai import OpenAICompatibleSystem2
from autocruise.ai.providers.prompts import parse_action_json, parse_triage_json, parse_visual_assert_json

__all__ = [
    "AnthropicSystem2",
    "CompatibleProvider",
    "OpenAICompatibleSystem2",
    "create_system2",
    "parse_action_json",
    "parse_triage_json",
    "parse_visual_assert_json",
]


def create_system2(provider="openai", *, model=None, api_key=None, base_url=None):
    if not model:
        raise ValueError("Specify an AI model.")
    if provider == "openai-compatible":
        if not base_url:
            raise ValueError("Set a model and base URL for openai-compatible.")
        return CompatibleProvider(model=model, api_key=api_key, base_url=base_url)
    if provider not in KEYS:
        raise ValueError(f"Unknown provider: {provider!r}")
    key = api_key or os.environ.get(KEYS[provider])
    if not key:
        raise ValueError(f"Set {KEYS[provider]} to use {provider}.")
    adapter = AnthropicSystem2 if provider == "anthropic" else OpenAICompatibleSystem2
    return adapter(api_key=key, base_url=base_url or ENDPOINTS[provider], model=model)
