"""Chat Completions transport for custom endpoints, including keyless loopback servers."""

import base64

import httpx

from autocruise.ai.providers.prompts import PromptProvider


class CompatibleProvider(PromptProvider):
    def __init__(self, *, model, base_url, api_key=None, transport=None):
        self._model = model
        self._temperature = 0.0
        self._client = httpx.Client(
            base_url=base_url,
            trust_env=False,
            transport=transport,
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            timeout=30,
        )

    def close(self):
        self._client.close()

    def complete(self, system, text, obs, timeout, temperature):
        content = [{"type": "text", "text": text}]
        if obs and obs.screenshot_bytes:
            b64 = base64.b64encode(obs.screenshot_bytes).decode("ascii")
            content.append(
                {"type": "image_url", "image_url": {"url": f"data:{obs.image_media_type};base64,{b64}"}}
            )
        return self.send(
            {
                "model": self._model,
                "temperature": temperature,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            },
            timeout,
        )

    def send(self, payload, timeout):
        response = self._client.post("chat/completions", json=payload, timeout=timeout or 30)
        response.raise_for_status()
        data = response.json()
        self.last_usage = data.get("usage") or {}
        return data["choices"][0]["message"]["content"]
