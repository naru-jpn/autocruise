"""Interleaved observations with no device, network, or wall-clock sleeps."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from autocruise.core.models import DeviceInfo, Element, Observation
from autocruise.devices.rein import ReinError
from autocruise.evidence.trace import TraceWriter
from autocruise.execution import interruptions
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.replay import Replayer
from autocruise.scenarios.loader import load_scenario


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("handlers").mkdir()
    Path("autocruise.toml").write_text('[defaults]\nhandlers=["offer","news"]\n')
    for name in ("offer", "news"):
        Path(f"handlers/{name}.yaml").write_text(f"""
name: {name}
when:
  visible: {{id: {name}}}
steps:
  - tap: {{id: close_{name}}}
  - expect:
      hidden: {{id: {name}}}
      timeout: 0s
""")
    clock = Mock()
    clock.now = 0
    clock.monotonic = lambda: clock.now
    clock.sleep = lambda n: setattr(clock, "now", clock.now + n)
    monkeypatch.setattr(interruptions, "time", clock)
    return clock


class Device:
    def __init__(self, *screens, error=False):
        self.screens = list(screens)
        self.actions = []
        self.error = error

    def observe(self, device, step):
        screen = self.screens.pop(0) if len(self.screens) > 1 else self.screens[0]
        return Observation(
            step=step,
            elements=[
                Element(index=i, id=key, text=key, role="button") for i, key in enumerate(screen.split())
            ],
            screenshot_bytes=b"image",
        )

    def act(self, device, action, elements):
        key = elements[action.target].id if action.target is not None else action.kind
        self.actions.append(key)
        if self.error and key == "submit":
            raise ReinError("lost response")


def execute(device, steps, *, prefix="", **options):
    path = Path("case.yaml")
    path.write_text(f"name: test\n{prefix}steps:\n{steps}\n")
    sc = load_scenario(path)
    cfg = ReplayConfig(step_wait_sec=1, step_poll_interval_sec=0.25, **options)
    return Replayer(cfg).replay_scenario(
        sc, DeviceInfo(serial="test", platform="ios"), device, trace_writer=TraceWriter(Path("run"))
    )


def test_priority_and_post_action_interruptions(setup):
    device = Device(
        "offer close_offer news close_news submit",
        "news close_news submit",
        "submit",
        "offer close_offer",
        "home",
    )
    result = execute(device, "- tap: {id: submit}\n- expect: {visible: {id: home}}")
    assert result.status == "passed" and result.recovery.actions == 0
    assert device.actions == ["close_offer", "close_news", "submit", "close_offer"]
    assert [item.name for item in result.interruptions] == ["offer", "news", "offer"]
    assert all(item.resolved for item in result.interruptions)
    assert '"handler":"offer"' in Path(result.trace_path).read_text()


def test_hold_resets_even_if_underlying_home_is_still_present(setup):
    device = Device("home", "home offer close_offer", "home")
    result = execute(device, "- expect: {visible: {id: home}, for: 500ms, timeout: 2s}")
    assert result.succeeded
    assert setup.now == 0.75
    assert device.actions == ["close_offer"]


def test_handler_while_waiting_for_target(setup):
    device = Device("loading", "offer close_offer", "submit", "ok")
    result = execute(device, "- tap: {id: submit}")
    assert result.succeeded
    assert device.actions == ["close_offer", "submit"]


def test_failure_only_handler(setup):
    Path("handlers/offer.yaml").write_text(
        "name: expired\nwhen: {visible: {id: expired}}\nfail: Sign in again\n"
    )
    device = Device("expired submit")
    result = execute(device, "- tap: {id: submit}")
    assert not result.succeeded and "Sign in again" in result.stop_reason
    assert not device.actions


def test_disable_inherited_handlers(setup):
    device = Device("offer close_offer")
    result = execute(device, "- expect: {visible: {id: offer}}", prefix="handlers: []\n")
    assert result.succeeded and not device.actions


def test_handler_cannot_bypass_read_only(setup):
    device = Device("offer close_offer")
    result = execute(device, "- back: {}", read_only=True, deny_words=["close_offer"])
    assert result.stop_reason.startswith("handler_blocked")
    assert not device.actions


def test_handler_must_clear_its_own_trigger(setup):
    device = Device("offer close_offer")
    result = execute(device, "- back: {}")
    assert result.stop_reason.startswith("handler_failed")
    assert device.actions == ["close_offer"]


def test_per_handler_limit(setup):
    device = Device(*(["offer close_offer", "loading"] * 4))
    result = execute(device, "- expect: {visible: {id: home}, timeout: 10s}")
    assert result.stop_reason == "handler_limit: offer"
    assert device.actions == ["close_offer"] * 3


@pytest.mark.parametrize("final", ["receipt", "submit"])
def test_uncertain_submit_never_repeats(setup, final):
    device = Device("submit", "offer close_offer", final, error=True)
    result = execute(device, "- tap: {id: submit}\n- expect: {visible: {id: receipt}}")
    assert not result.succeeded and result.failure.code == "action_outcome_unknown"
    assert device.actions == ["submit"]


def test_secret_not_in_trace_or_diagnostics(setup, monkeypatch):
    monkeypatch.setenv("PASS", "value-not-for-storage")
    device = Device("field", "value-not-for-storage")
    device.act = Mock()
    result = execute(
        device, "- type: {into: {id: field}, secret: PASS}\n- expect: {visible: {id: home}, timeout: 0s}"
    )
    assert device.act.call_args.args[1].text == "value-not-for-storage"
    assert not result.succeeded and "value-not-for-storage" not in result.model_dump_json()
    assert not list(Path("run").rglob("*.*"))
