"""Unit tests for `autocruise.ai.providers.weigh`."""

from __future__ import annotations

import json

import httpx

from autocruise.ai.context import build_context
from autocruise.ai.providers.weigh import WeighClient, build_questions, parse_s1_choice
from autocruise.core.models import Element, Observation


def test_build_context_and_unified_choice_questions() -> None:
    elements = [
        Element(index=0, role="tap", text="ネットワークとインターネット"),
        Element(index=1, role="toggle", text="Wi-Fi", checked=True),
    ]
    ctx = build_context(
        "Wi-Fiをオンにする",
        elements,
        history=["tap[0]"],
        current_app="com.android.settings",
    )
    assert "Goal: Wi-Fiをオンにする" in ctx
    assert "App: com.android.settings" in ctx
    assert "History: tap[0]" in ctx
    assert "[0] tap ネットワークとインターネット" in ctx
    assert "[1] toggle Wi-Fi (checked)" in ctx

    questions = build_questions(elements)
    assert [q["name"] for q in questions] == ["done", "action"]
    choice_values = [c["value"] for c in questions[1]["choices"]]
    assert choice_values == [
        "scroll_down",
        "scroll_up",
        "back",
        "escalate",
        "tap:0",
        "tap:1",
    ]
    assert "ネットワークとインターネット" in questions[1]["choices"][4]["description"]

    questions_empty = build_questions([])
    assert [c["value"] for c in questions_empty[1]["choices"]] == [
        "scroll_down",
        "scroll_up",
        "back",
        "escalate",
    ]


def test_parse_s1_choice() -> None:
    assert parse_s1_choice("tap:3") is not None
    assert parse_s1_choice("tap:3").kind == "tap"  # type: ignore[union-attr]
    assert parse_s1_choice("tap:3").target == 3  # type: ignore[union-attr]
    assert parse_s1_choice("scroll_down").kind == "scroll_down"  # type: ignore[union-attr]
    assert parse_s1_choice("invalid") is None


def test_weigh_client_predict_parses_2_question_response() -> None:
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/decisions"
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "weigh-2b-base",
                "answers": [
                    {"type": "predicate", "name": "done", "probability": 0.04},
                    {
                        "type": "choice",
                        "name": "action",
                        "choice": "tap:0",
                        "confidence": 0.93,
                        "probabilities": [
                            {"value": "tap:0", "probability": 0.93},
                            {"value": "scroll_down", "probability": 0.04},
                            {"value": "escalate", "probability": 0.03},
                        ],
                    },
                ],
            },
        )

    obs = Observation(
        step=1,
        current_app="com.android.settings",
        elements=[
            Element(index=0, role="tap", text="Wi-Fi"),
            Element(index=1, role="tap", text="Bluetooth"),
        ],
        screenshot_bytes=b"FAKEJPEG",
    )

    with WeighClient(
        base_url="http://weigh.test",
        model="weigh-ui-2b",
        transport=httpx.MockTransport(handler),
    ) as client:
        pred = client.predict("Wi-Fiをオンにする", obs)

    assert captured["model"] == "weigh-ui-2b"
    content = captured["input"][0]["content"]
    assert content[0]["type"] == "input_text"
    assert content[1]["type"] == "input_image"
    assert content[1]["image_url"].startswith("data:image/jpeg;base64,")
    assert len(captured["questions"]) == 2

    assert pred.done_prob == 0.04
    assert pred.action == "tap:0"
    assert pred.action_confidence == 0.93
    assert pred.action_probabilities["tap:0"] == 0.93
    assert pred.latency_ms >= 0.0


def test_text_truncation_and_dense_screen_choice_prioritization() -> None:
    long_bio = "あ" * 120 + "\n改行あり\n" + "い" * 80
    elements = [
        Element(index=0, role="scroll", text=""),
        Element(index=1, role="text", text=long_bio),
        # 260 non-interactive text labels followed by an interactive button at the end
        *[Element(index=i, role="text", text=f"label-{i}") for i in range(2, 262)],
        Element(index=262, role="tap", text="Submit"),
    ]

    ctx = build_context("Submit form", elements)
    assert "…" in ctx
    assert "\n改行あり\n" not in ctx
    assert "[262] tap Submit" in ctx
    assert "more elements omitted" in ctx

    questions = build_questions(elements)
    choices = questions[1]["choices"]
    values = [c["value"] for c in choices]
    assert len(choices) <= 255
    assert "tap:0" not in values  # pure scroll container excluded
    assert "tap:262" in values  # interactive button prioritized ahead of excess text labels
    desc_map = {c["value"]: c.get("description", "") for c in choices}
    assert len(desc_map["tap:1"]) <= 60
    assert desc_map["tap:1"].endswith("…")
