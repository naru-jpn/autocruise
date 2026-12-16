"""One preparation per capture scope and one producer per subscribed channel."""

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from threading import Lock, RLock

from autocruise.core.models import DeviceInfo

from .events import AudioEvent, StreamEnded, VideoConfiguration, VideoEvent
from .provider import CapturePlan, CaptureProvider, PreparedCapture
from .streams import AudioStream, CaptureError, VideoStream


class _Channel[Event, Reader]:
    """Serialize lifecycle operations separately from native delivery callbacks."""

    def __init__(
        self,
        control: RLock,
        start: Callable[[Callable[[Event | StreamEnded], None]], AbstractContextManager[None]],
        factory: Callable[[Callable[[Reader], None]], Reader],
        deliver: Callable[[Reader, Event | StreamEnded], None],
    ):
        self._control = control
        self._start = start
        self._factory = factory
        self._deliver = deliver
        self._delivery = Lock()
        self._readers: set[Reader] = set()
        self._active: ExitStack | None = None
        self._configuration: Event | None = None
        self._ended: StreamEnded | None = None

    def _emit(self, lifetime: ExitStack, event: Event | StreamEnded) -> None:
        with self._delivery:
            if lifetime is not self._active or self._ended:
                return
            if isinstance(event, VideoConfiguration):
                self._configuration = event
            if isinstance(event, StreamEnded):
                self._ended = event
            for reader in self._readers:
                self._deliver(reader, event)

    def subscribe(self) -> Reader:
        # Caller holds the session's control lock. Never hold delivery while
        # entering or exiting native code: it may publish or join a reader thread.
        reader = self._factory(self._release)
        with self._delivery:
            if self._ended:
                raise CaptureError(self._ended.reason)
            self._readers.add(reader)
            if self._active is not None:
                if self._configuration:
                    self._deliver(reader, self._configuration)
                return reader
            lifetime = self._active = ExitStack()
        try:
            lifetime.enter_context(self._start(lambda event: self._emit(lifetime, event)))
        except BaseException:
            self.stop()
            raise
        return reader

    def _release(self, reader: Reader) -> None:
        with self._control:
            with self._delivery:
                if reader not in self._readers:
                    return
                self._readers.remove(reader)
                self._deliver(reader, StreamEnded("closed"))
                if self._readers:
                    return
            self.stop()

    def stop(self) -> None:
        with self._control:
            with self._delivery:
                lifetime, self._active = self._active, None
                self._configuration = self._ended = None
                for reader in self._readers:
                    self._deliver(reader, StreamEnded("session_closed"))
                self._readers.clear()
            if lifetime:
                lifetime.close()


class CaptureSession:
    """Borrow a prepared device through open_capture. Each call acquires one subscription."""

    def __init__(self, prepared: PreparedCapture, plan: CapturePlan):
        self._control = RLock()
        self._closed = False
        self._video = (
            _Channel[VideoEvent, VideoStream](self._control, prepared.video, VideoStream, VideoStream._accept)
            if plan.video
            else None
        )
        self._audio = (
            _Channel[AudioEvent, AudioStream](self._control, prepared.audio, AudioStream, AudioStream._accept)
            if plan.audio
            else None
        )

    def video(self) -> VideoStream:
        with self._control:
            if self._closed or not self._video:
                raise CaptureError("Capture closed" if self._closed else "Video was not prepared")
            return self._video.subscribe()

    def audio(self) -> AudioStream:
        with self._control:
            if self._closed or not self._audio:
                raise CaptureError("Capture closed" if self._closed else "Audio was not prepared")
            return self._audio.subscribe()

    def _close(self) -> None:
        with self._control, ExitStack() as cleanup:
            self._closed = True
            if self._audio:
                cleanup.callback(self._audio.stop)
            if self._video:
                cleanup.callback(self._video.stop)


@contextmanager
def open_capture(
    device: DeviceInfo, provider: CaptureProvider, plan: CapturePlan
) -> Iterator[CaptureSession]:
    """Prepare at a safe boundary. Stop all delivery before releasing native resources."""
    with provider.prepare(device, plan) as prepared:
        session = CaptureSession(prepared, plan)
        try:
            yield session
        finally:
            session._close()
