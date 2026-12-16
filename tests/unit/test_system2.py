"""Unit tests for `autocruise.ai.providers.vision`."""

from __future__ import annotations

import json
from types import SimpleNamespace

import httpx
import pytest

from autocruise.ai.providers.vision import (
    AnthropicSystem2,
    OpenAICompatibleSystem2,
    create_system2,
    parse_action_json,
)
from autocruise.core.models import Element, Observation, S1Prediction


def test_parse_action_json_handles_fences_and_prose() -> None:
    raw = 'Here is the action:\n```json\n{"kind": "tap", "target": 2, "reason": "open settings"}\n```'
    action = parse_action_json(raw)
    assert action.kind == "tap"
    assert action.target == 2
    assert action.reason == "open settings"

    raw_xy = '{"kind": "tap_xy", "x": 195, "y": 420, "reason": "tap game button"}'
    action_xy = parse_action_json(raw_xy)
    assert action_xy.kind == "tap_xy"
    assert action_xy.x == 195
    assert action_xy.y == 420


def test_openai_compatible_system2_decide() -> None:
    captured: dict = {}

    class _FakeCompletions:
        def create(self, **kwargs):
            captured.update(kwargs)
            msg = SimpleNamespace(
                content=json.dumps({"kind": "type", "target": 0, "text": "tokyo", "reason": "enter query"})
            )
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)])

    fake_client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))
    s2 = OpenAICompatibleSystem2(model="gpt-4o-mini", client=fake_client)
    obs = Observation(
        step=1,
        platform="android",
        elements=[Element(index=0, role="input", text="Search")],
        screenshot_bytes=b"IMG",
    )
    hint = S1Prediction(done_prob=0.1, action="escalate", action_confidence=0.9)
    action = s2.decide("Search for tokyo", obs, history=[], s1_hint=hint)

    assert action.kind == "type"
    assert action.target == 0
    assert action.text == "tokyo"
    assert captured["model"] == "gpt-4o-mini"
    assert captured["response_format"] == {"type": "json_object"}
    user_parts = captured["messages"][1]["content"]
    assert "System 1 hint" in user_parts[0]["text"]
    assert user_parts[1]["type"] == "image_url"


def test_anthropic_system2_decide() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/messages"
        assert request.headers["x-api-key"] == "test-key"
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "content": [
                    {
                        "type": "text",
                        "text": '{"kind": "scroll_down", "reason": "reveal wifi"}',
                    }
                ]
            },
        )

    obs = Observation(step=2, platform="ios", elements=[], screenshot_bytes=b"IMG")
    with AnthropicSystem2(
        model="claude-sonnet-4-20250514",
        api_key="test-key",
        transport=httpx.MockTransport(handler),
    ) as s2:
        action = s2.decide("Find Wi-Fi", obs, history=["tap[0]"])

    assert action.kind == "scroll_down"
    assert captured["messages"][0]["content"][0]["type"] == "image"
    assert captured["messages"][0]["content"][1]["type"] == "text"


def test_create_system2_factory() -> None:
    s2_openai = create_system2("openai", api_key="k", model="test")
    assert isinstance(s2_openai, OpenAICompatibleSystem2)

    s2_gemini = create_system2("gemini", api_key="k", model="test")
    assert isinstance(s2_gemini, OpenAICompatibleSystem2)

    s2_anthropic = create_system2("anthropic", api_key="k", model="test")
    assert isinstance(s2_anthropic, AnthropicSystem2)
    s2_anthropic.close()

    with pytest.raises(ValueError):
        create_system2("unknown-provider", model="test")
