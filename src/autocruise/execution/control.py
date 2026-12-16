"""Cooperative control for synchronous replay. Owned by one execution."""

from threading import Condition, Event
from time import perf_counter


class ExecutionCancelled(Exception):
    """Cancellation is neither a scenario failure nor a retryable outcome."""


class ExecutionControl:
    def __init__(self, *, pause_first=False):
        self.condition = Condition()
        self.cancelled = Event()
        self.pause_pending = pause_first
        self.paused = False
        self.single = False
        self.started = False
        self.baselines = []

    def publish_baselines(self):
        for store, name, key, fingerprint in self.baselines:
            store.set(name, key, fingerprint)

    def emit(self, kind: str, *, index: int | None = None, run_id: str | None = None):
        """Optional metadata-only listener, called on the replay thread."""

    def traced(self, index, trace, observation):
        """Optional observer for a trace already produced by the runner."""

    def final_preview(self, observe):
        """Optional post-action inspection after the last debug step."""

    def check(self):
        if self.cancelled.is_set():
            raise ExecutionCancelled

    def wait(self, seconds: float):
        if self.cancelled.wait(seconds):
            raise ExecutionCancelled

    def stop(self):
        with self.condition:
            self.cancelled.set()
            self.condition.notify_all()

    def pause(self):
        with self.condition:
            self.pause_pending = True

    def resume(self, *, single=False):
        with self.condition:
            self.single = single
            self.paused = False
            self.condition.notify_all()

    def observed(self, observation, index):
        self.emit("observation.available", index=index)

    def wait_for_resume(self, observe):
        with self.condition:
            self.condition.wait_for(lambda: not self.paused or self.cancelled.is_set())
            self.check()

    def boundary(self, index: int, observe) -> float:
        """Return time spent suspended before the next authored step."""
        with self.condition:
            self.check()
            pause = self.pause_pending or (self.started and self.single)
            self.started = True
            if not pause:
                return 0
            start = perf_counter()
            self.pause_pending = self.single = False
            self.paused = True
            self.emit("session.paused", index=index)
        self.wait_for_resume(observe)
        return perf_counter() - start
