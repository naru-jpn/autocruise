"""Per-consumer buffers. Device callbacks never wait for a consumer to read."""

from collections import deque
from collections.abc import Callable
from threading import Condition
from typing import Self
from uuid import uuid4

from autocruise.devices.audio import DEFAULT_WINDOW_MS, AudioSnapshot, PcmRingBuffer
from autocruise.verification.audio import compute_audio_metrics_pcm16

from .events import AudioChunk, StreamEnded, VideoConfiguration, VideoEvent, VideoPacket


class CaptureError(RuntimeError):
    """The requested capture operation cannot continue."""


class CaptureNotReady(CaptureError):
    """Delivery started but usable samples have not arrived yet."""


class _Subscription:
    def __init__(self, release: Callable[[Self], None]):
        self.generation = uuid4()
        self._release = release
        self._changed = Condition()
        self._end: StreamEnded | None = None

    def close(self) -> None:
        self._release(self)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class VideoStream(_Subscription):
    """One ordered reader. A lagging reader resumes at a fresh random access point."""

    _MAX_PACKETS = 60
    _MAX_BYTES = 8 * 1024 * 1024

    def __init__(self, release: Callable[[Self], None]):
        super().__init__(release)
        self._pending: deque[VideoEvent] = deque()
        self._bytes = 0
        self._config: VideoConfiguration | None = None
        self._waiting = True

    def _reset(self) -> None:
        self._pending.clear()
        self._bytes = 0
        self._waiting = True

    def _accept(self, event: VideoEvent) -> None:
        with self._changed:
            if self._end:
                return
            if isinstance(event, StreamEnded):
                self._reset()
                self._config = None
                self._end = event
            elif isinstance(event, VideoConfiguration):
                self._reset()
                self._config = event
                return
            else:
                size = len(event.payload)
                if len(self._pending) >= self._MAX_PACKETS or self._bytes + size > self._MAX_BYTES:
                    self._reset()
                if self._waiting:
                    if not self._config or not event.keyframe or size > self._MAX_BYTES:
                        return
                    self._pending.append(self._config)
                    self._waiting = False
                self._pending.append(event)
                self._bytes += size
            self._changed.notify_all()

    def read(self, timeout: float | None = None) -> VideoEvent:
        """Wait up to timeout seconds. End is sticky, including after local close."""
        with self._changed:
            if not self._changed.wait_for(lambda: self._pending or self._end, timeout):
                raise TimeoutError("No video event available")
            if self._end:
                return self._end
            event = self._pending.popleft()
            if isinstance(event, VideoPacket):
                self._bytes -= len(event.payload)
            return event


class AudioStream(_Subscription):
    """A bounded, private AudioSource window starting at subscription time."""

    def __init__(self, release: Callable[[Self], None]):
        super().__init__(release)
        self._buffer = PcmRingBuffer()
        self._last_pts: int | None = None

    def _accept(self, event: AudioChunk | StreamEnded) -> None:
        with self._changed:
            if self._end:
                return
            if isinstance(event, StreamEnded):
                self._end = event
                self._buffer = PcmRingBuffer()
                self._last_pts = None
            else:
                if event.discontinuity:
                    self._buffer = PcmRingBuffer()
                self._buffer.append(event.pcm)
                self._last_pts = event.pts_us
            self._changed.notify_all()

    @property
    def last_pts_us(self) -> int | None:
        """Source timestamp of the latest chunk, independent of the host clock."""
        with self._changed:
            return self._last_pts

    def wait_ready(self, timeout: float) -> None:
        """Wait for PCM delivery. Silence is valid PCM and does not prove audibility."""
        with self._changed:
            if not self._changed.wait_for(lambda: self._last_pts is not None or self._end, timeout):
                raise CaptureNotReady("No audio samples received")
            if self._end:
                raise CaptureError(self._end.reason)

    def snapshot(self, *, window_ms: int = DEFAULT_WINDOW_MS) -> AudioSnapshot:
        if window_ms <= 0:
            raise ValueError("Expected a positive audio window")
        with self._changed:
            self.wait_ready(0)
            pcm = self._buffer.tail(window_ms)
        return AudioSnapshot(compute_audio_metrics_pcm16(pcm), pcm)
