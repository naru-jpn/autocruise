"""OpenAI SDK transport shared by OpenAI and Gemini."""

import os

import httpx

from autocruise.ai.config import ENDPOINTS
from autocruise.ai.providers.compatible import CompatibleProvider


class OpenAICompatibleSystem2(CompatibleProvider):
    def __init__(self, *, model, api_key=None, base_url=None, temperature=0.0, client=None):
        self._model = model
        self._temperature = temperature
        self._owns_client = client is None
        if client is not None:
            self._client = client
            return
        try:
            from openai import OpenAI
        except ImportError as exc:
            raise ImportError("Install autocruise[openai] for OpenAI or Gemini.", name="openai") from exc
        key = api_key or os.environ.get("OPENAI_API_KEY")
        if not key:
            raise ValueError("Set OPENAI_API_KEY to use the OpenAI provider.")
        self._client = OpenAI(
            api_key=key,
            base_url=base_url or ENDPOINTS["openai"],
            max_retries=0,
            http_client=httpx.Client(trust_env=False, follow_redirects=False),
        )

    def close(self):
        if self._owns_client:
            self._client.close()

    def send(self, payload, timeout):
        response = self._client.chat.completions.create(**payload, timeout=timeout or 30)
        usage = getattr(response, "usage", None)
        self.last_usage = usage.model_dump() if usage is not None else {}
        return response.choices[0].message.content or "{}"
