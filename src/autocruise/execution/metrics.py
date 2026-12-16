"""Exclusive timings. A handler owns all time spent inside its scope."""

from contextlib import contextmanager
from time import perf_counter

from autocruise.core.models import Metrics


class Recorder:
    def __init__(self):
        self.data = Metrics()
        self.started = perf_counter()
        self.active = False

    @contextmanager
    def measure(self, field: str):
        if self.active:
            yield
            return
        self.active = True
        start = perf_counter()
        try:
            yield
        finally:
            elapsed = (perf_counter() - start) * 1000
            setattr(self.data, field, getattr(self.data, field) + elapsed)
            self.active = False

    def finish(self):
        self.data.total_ms = (perf_counter() - self.started) * 1000
        return self.data
