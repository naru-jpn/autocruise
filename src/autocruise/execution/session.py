"""Collect actions, evidence and progress within a single replay."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from autocruise.core.models import (
    Category,
    DeviceInfo,
    Interruption,
    Observation,
    Recovery,
    StepDecision,
    TraceStep,
    Verification,
)
from autocruise.devices.driver import DeviceDriver, ReviewDriver
from autocruise.evidence.trace import TraceWriter
from autocruise.execution.control import ExecutionControl
from autocruise.execution.events import EventKind, EventSink, RunEvent
from autocruise.execution.failures import StopExecution
from autocruise.execution.metrics import Recorder
from autocruise.scenarios.models import Scenario
from autocruise.verification.baseline import (
    BaselineStore,
)


@dataclass
class _ReplayCtx:
    """Mutable per-run state shared across `Replayer` step handlers."""

    run_id: str
    scenario: Scenario
    device: DeviceInfo
    rein: DeviceDriver
    baseline_store: BaselineStore
    trace_writer: TraceWriter | None
    on_step: Callable[[TraceStep], None] | None
    on_event: EventSink | None = None
    control: ExecutionControl | None = None
    index: int | None = None
    actions_before: int = 0
    step_no: int = 0
    s0_steps: int = 0
    s1_steps: int = 0
    s2_steps: int = 0
    recorder: Recorder = field(default_factory=Recorder)
    recovery: Recovery = field(default_factory=Recovery)
    verification: Verification = field(default_factory=Verification)
    history: list[str] = field(default_factory=list)
    cached_obs: Observation | None = None
    last_emitted_step: int = 0
    interruptions: list[Interruption] = field(default_factory=list)
    handler: str | None = None
    sensitive: bool = False
    intercept: Callable[[Observation], Observation] | None = None

    last_obs: Observation | None = None

    def check(self):
        if self.control:
            self.control.check()

    def progress(self, kind: str):
        if self.control:
            self.control.check()
            self.control.emit(kind, index=self.index)
            self.control.check()

    def wait(self, delay, sleep=time.sleep):
        if self.control:
            self.progress("wait.started")
            self.control.wait(delay)
        else:
            sleep(delay)

    @property
    def can_review(self) -> bool:
        return not self.sensitive and isinstance(self.rein, ReviewDriver)

    def _capture(self, step: int, review: bool):
        if review and self.can_review:
            return self.rein.observe_for_review(self.device, step)
        return self.rein.observe(self.device, step)

    def raw_observe(self, *, review: bool = False):
        self.check()
        self.last_obs = None
        self.recorder.data.observations += 1
        with self.recorder.measure("observation_ms"):
            self.last_obs = self._capture(self.step_no, review)
            if self.control:
                self.control.check()
                self.control.observed(None if self.sensitive else self.last_obs, self.index)
            return self.last_obs

    def act(self, action, elements):
        self.progress("action.started")
        self.check()
        if action.at is not None:
            obs = self.last_obs
            if (
                obs is None
                or obs.elements is not elements
                or (obs.screen_width, obs.screen_height)
                != (self.device.screen_width, self.device.screen_height)
            ):
                raise StopExecution(
                    Category.INTERACTION, "stale_target", "The observation or screen dimensions changed."
                )
        self.recorder.data.actions += 1
        with self.recorder.measure("action_ms"):
            result = self.rein.act(self.device, action, elements)
            self.progress("action.finished")
            return result

    def observe(self, *, review: bool = False):
        obs = self.raw_observe(review=review)
        return self.intercept(obs) if self.intercept else obs

    def notify(self, kind: EventKind, trace: TraceStep | None = None) -> None:
        if self.control and kind != "trace":
            self.control.check()
            self.control.emit(kind.replace("_", "."), index=self.index, run_id=self.run_id)
        if self.on_event:
            self.on_event(RunEvent(kind, self.run_id, self.index, trace))

    def boundary(self, index: int):
        if self.control:
            elapsed = self.control.boundary(index, lambda: self._capture(self.step_no + 1, review=True))
            if elapsed:
                self.recorder.started += elapsed
                self.cached_obs = self.last_obs = None

    def begin_step(self, index: int) -> None:
        if self.index == index:
            return
        self.finish_step(True)
        steps = self.scenario.steps
        if index and (
            not self.scenario.authored or steps[index].parent_position != steps[index - 1].parent_position
        ):
            self.boundary(index)
        self.index = index
        self.actions_before = self.recovery.actions
        self.notify("step_started")

    def finish_step(self, passed: bool) -> None:
        if self.index is not None:
            recovered = self.recovery.actions > self.actions_before
            self.notify("step_failed" if not passed else "step_recovered" if recovered else "step_passed")
            self.index = None

    def next_obs(self) -> Observation:
        self.step_no += 1
        if self.cached_obs is not None:
            obs = self.cached_obs
            self.cached_obs = None
            return obs
        return self.observe()

    def emit(
        self,
        *,
        intent: str,
        obs: Observation,
        decision: StepDecision,
        action_error: str | None = None,
        save_audio_clip: bool = False,
    ) -> None:
        if self.sensitive:
            return
        current = self.scenario.steps[self.index] if self.index is not None else None
        tstep = TraceStep(
            handler=self.handler,
            source_file=Path(current.origin).name if current and current.origin else None,
            source_step=current.position + 1 if current and current.origin else None,
            run_id=self.run_id,
            step=self.step_no,
            goal=intent,
            platform=self.device.platform,
            current_app=obs.current_app,
            image=f"frames/{self.step_no:04d}.jpg",
            elements=obs.elements,
            decision=decision,
            audio=obs.audio,
            action_error=action_error,
        )
        if self.trace_writer is not None:
            tstep = self.trace_writer.write_step(
                tstep,
                obs.screenshot_bytes,
                audio_wav_bytes=obs.audio_wav_bytes(),
                save_audio_clip=save_audio_clip,
            )
        self.last_emitted_step = self.step_no
        if self.control:
            self.control.traced(self.index, tstep, obs)
        self.notify("trace", tstep)
        if self.on_step is not None:
            self.on_step(tstep)
