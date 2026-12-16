"""Admission authority shared by Studio's execution and inspection paths."""

from contextlib import contextmanager
from threading import Condition

from fastapi import HTTPException


class DeviceLeases:
    def __init__(self):
        self.condition = Condition()
        self.serials = set()
        self.previews = set()
        self.writes: dict[str, int] = {}
        self.epochs: dict[str, int] = {}
        self.inputs: set[str] = set()
        self.uncertain: set[str] = set()
        self.closed = False

    def epoch(self, serial, *, execution=False):
        with self.condition:
            if self.closed or (serial in self.serials) != execution:
                raise HTTPException(409, "Device ownership changed.")
            return self.epochs.get(serial, 0)

    def is_current(self, serial, epoch):
        with self.condition:
            return not self.closed and self.epochs.get(serial, 0) == epoch

    def invalidate(self, serial):
        with self.condition:
            self.epochs[serial] = self.epochs.get(serial, 0) + 1
            self.condition.notify_all()

    @contextmanager
    def preview(self, serial):
        with self.condition:
            generation = self.epoch(serial)
            if serial in self.previews:
                raise HTTPException(409, "Device is already in use.")
            self.previews.add(serial)

        def validate():
            if self.epoch(serial) != generation:
                raise HTTPException(409, "Observation expired.")

        try:
            yield validate
        finally:
            with self.condition:
                self.previews.remove(serial)
                self.condition.notify_all()

    @contextmanager
    def reserve(self, serial, *, execution=False):
        with self.condition:
            if self.closed or serial in self.serials or (serial in self.previews and not execution):
                raise HTTPException(409, "Device is already in use.")
            if serial in self.uncertain or (not execution and serial in self.inputs):
                raise HTTPException(409, "Check manual input before continuing.")
            self.serials.add(serial)
            self.invalidate(serial)
        try:
            yield
        finally:
            with self.condition:
                self.serials.remove(serial)
                self.invalidate(serial)

    @contextmanager
    def delivery(self, serial, epoch):
        """Count in-flight writes without holding a lock across network I/O."""
        with self.condition:
            if not self.is_current(serial, epoch):
                raise HTTPException(409, "Preview expired.")
            self.writes[serial] = self.writes.get(serial, 0) + 1
        try:
            yield
        finally:
            with self.condition:
                self.writes[serial] -= 1
                if not self.writes[serial]:
                    del self.writes[serial]
                    self.condition.notify_all()

    def drain(self, serial):
        with self.condition:
            if not self.condition.wait_for(
                lambda: (
                    (serial not in self.previews and serial not in self.writes and serial not in self.inputs)
                    or self.closed
                ),
                timeout=10,
            ):
                raise HTTPException(409, "Device is still capturing.")
            self.epoch(serial, execution=True)
            if serial in self.uncertain:
                raise HTTPException(409, "Check manual input before continuing.")

    @contextmanager
    def hold(self, serial, *, execution=False):
        with self.reserve(serial, execution=execution):
            self.drain(serial)
            yield

    def close(self):
        with self.condition:
            self.closed = True
            self.condition.notify_all()
