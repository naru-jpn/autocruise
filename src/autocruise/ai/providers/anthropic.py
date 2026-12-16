"""Anthropic Messages transport."""

import base64
import os

import httpx

from autocruise.ai.config import ENDPOINTS
from autocruise.ai.providers.prompts import PromptProvider


class AnthropicSystem2(PromptProvider):
    def __init__(
        self,
        *,
        model,
        api_key=None,
        base_url=ENDPOINTS["anthropic"],
        max_tokens=512,
        timeout=60.0,
        transport=None,
    ):
        self._model = model
        self._max_tokens = max_tokens
        self._temperature = 0.0
        self._client = httpx.Client(
            base_url=base_url,
            trust_env=False,
            transport=transport,
            timeout=timeout,
            headers={
                "x-api-key": api_key or os.environ.get("ANTHROPIC_API_KEY", ""),
                "anthropic-version": "2023-06-01",
            },
        )

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def close(self):
        self._client.close()

    def complete(self, system, text, obs, timeout, temperature):
        content = []
        if obs and obs.screenshot_bytes:
            content.append(
                {
                    "type": "image",
                    "source": {
                        "type": "base64",
                        "media_type": obs.image_media_type,
                        "data": base64.b64encode(obs.screenshot_bytes).decode("ascii"),
                    },
                }
            )
        content.append({"type": "text", "text": text})
        response = self._client.post(
            "/v1/messages",
            json={
                "model": self._model,
                "max_tokens": self._max_tokens,
                "system": system,
                "messages": [{"role": "user", "content": content}],
            },
            **({"timeout": timeout} if timeout is not None else {}),
        )
        response.raise_for_status()
        data = response.json()
        self.last_usage = data.get("usage") or {}
        return "\n".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")
