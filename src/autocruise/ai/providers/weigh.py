"""System 1 (`weigh` / OpenAI Decisions API) client and shared 2-question builder."""

from __future__ import annotations

import base64
import time
from typing import Any, Self

import httpx

from autocruise.ai.context import (
    build_context,
)
from autocruise.ai.context import element_description as _element_description
from autocruise.ai.context import prioritize_elements as _prioritize_elements
from autocruise.core.models import Action, Element, Observation, S1Prediction

S1_BASE_ACTIONS: tuple[str, ...] = (
    "scroll_down",
    "scroll_up",
    "back",
    "escalate",
)

# `weigh` supports 2..255 choices per `choice` question (single-token softmax + calibration).
MAX_S1_CHOICES = 255
MAX_S1_TAP_CHOICES = MAX_S1_CHOICES - len(S1_BASE_ACTIONS)

DONE_INSTRUCTIONS = "Has the goal been achieved?"
ACTION_INSTRUCTIONS = "Which action should be taken next?"


def build_action_choices(elements: list[Element]) -> list[dict[str, str]]:
    """Build unified action choices (`scroll_down`/`scroll_up`/`back`/`escalate` + `tap:<index>`).

    Excludes pure `scroll` containers (which are not tap targets) and prioritizes
    interactive roles (`tap`, `toggle`, `input`) ahead of `text` labels (which can
    still be clickable in custom UIs) when capping at `MAX_S1_TAP_CHOICES`.
    """
    choices: list[dict[str, str]] = [{"value": v} for v in S1_BASE_ACTIONS]
    candidates = [el for el in elements if el.role != "scroll"]
    selected = _prioritize_elements(candidates, MAX_S1_TAP_CHOICES)
    for el in selected:
        choices.append(
            {
                "value": f"tap:{el.index}",
                "description": _element_description(el),
            }
        )
    return choices


def build_questions(elements: list[Element]) -> list[dict[str, Any]]:
    """Build the 2-question batch for `POST /v1/decisions`:

    1. `predicate "done"`: whether the goal is already satisfied.
    2. `choice "action"`: unified action + tap target (`tap:<0-based index>`),
       giving single-token inference and calibrated probabilities over all options.
    """
    return [
        {
            "type": "predicate",
            "name": "done",
            "instructions": DONE_INSTRUCTIONS,
        },
        {
            "type": "choice",
            "name": "action",
            "instructions": ACTION_INSTRUCTIONS,
            "choices": build_action_choices(elements),
        },
    ]


def parse_s1_choice(choice: str) -> Action | None:
    """Parse a System 1 `choice` value into a normalized `Action`."""
    if choice in ("scroll_down", "scroll_up", "back", "escalate"):
        return Action(kind=choice)
    if choice.startswith("tap:"):
        raw_idx = choice[4:]
        if raw_idx.isdigit():
            return Action(kind="tap", target=int(raw_idx))
    return None


class WeighClient:
    """HTTP client for `weigh serve` (`POST /v1/decisions`)."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8000",
        *,
        model: str = "weigh-2b-base",
        detail: str = "auto",
        timeout: float = 30.0,
        api_key: str | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if transport is None:
            from autocruise.tools.runtime import ensure

            ensure("weigh", base_url, api_key, model)
        headers: dict[str, str] = {}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        self._model = model
        self._detail = detail
        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=timeout,
            trust_env=False,
            transport=transport,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def predict(
        self,
        goal: str,
        obs: Observation,
        history: list[str] | None = None,
        *,
        timeout: float | None = None,
        choices: list[dict[str, str]] | None = None,
    ) -> S1Prediction:
        context = build_context(goal, obs.elements, history, current_app=obs.current_app)
        content: list[dict[str, Any]] = [{"type": "input_text", "text": context}]
        if obs.screenshot_bytes:
            b64 = base64.b64encode(obs.screenshot_bytes).decode("ascii")
            content.append(
                {
                    "type": "input_image",
                    "image_url": f"data:{obs.image_media_type};base64,{b64}",
                    "detail": self._detail,
                }
            )

        payload = {
            "model": self._model,
            "input": [{"role": "user", "content": content}],
            "questions": build_questions(obs.elements)
            if choices is None
            else [
                {
                    "type": "choice",
                    "name": "action",
                    "instructions": "Choose a permitted recovery action or escalate.",
                    "choices": choices,
                }
            ],
        }

        t0 = time.perf_counter()
        resp = self._client.post(
            "/v1/decisions", json=payload, **({"timeout": timeout} if timeout is not None else {})
        )
        resp.raise_for_status()
        latency_ms = (time.perf_counter() - t0) * 1000.0
        data = resp.json()

        self.last_usage = data.get("usage") or {}
        answers_by_name = {ans.get("name"): ans for ans in (data.get("answers") or [])}
        done_ans = answers_by_name.get("done") or {}
        action_ans = answers_by_name.get("action") or {}

        valid = {item["value"] for item in payload["questions"][-1]["choices"]}
        if action_ans.get("choice") not in valid or "confidence" not in action_ans:
            raise ValueError("Invalid choice from weigh.")
        if choices is None and "probability" not in done_ans:
            raise ValueError("Missing completion estimate from weigh.")
        probs_map: dict[str, float] = {}
        for item in action_ans.get("probabilities") or []:
            if "value" in item and "probability" in item:
                probs_map[str(item["value"])] = float(item["probability"])

        return S1Prediction(
            done_prob=0.0 if choices is not None else float(done_ans["probability"]),
            action=str(action_ans.get("choice", "escalate")),
            action_confidence=float(action_ans.get("confidence", 0.0)),
            action_probabilities=probs_map,
            latency_ms=latency_ms,
        )
