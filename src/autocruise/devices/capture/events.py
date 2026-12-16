"""Capture events independent of AVFoundation, scrcpy and Studio transports."""

from dataclasses import dataclass, field
from time import monotonic
from typing import Literal


def _payload(data: bytes) -> None:
    if not isinstance(data, bytes) or not data:
        raise ValueError("Expected nonempty immutable bytes")


@dataclass(frozen=True, slots=True)
class VideoConfiguration:
    """Start a new decoder sequence. Initialization data contains Annex B SPS/PPS."""

    width: int
    height: int
    initialization: bytes = field(repr=False)
    codec: Literal["h264"] = field(default="h264", init=False)

    def __post_init__(self) -> None:
        if self.width <= 0 or self.height <= 0:
            raise ValueError("Expected positive video dimensions")
        _payload(self.initialization)


@dataclass(frozen=True, slots=True)
class VideoPacket:
    """One complete Annex B access unit in decode order, with presentation time in microseconds."""

    pts_us: int
    payload: bytes = field(repr=False)
    keyframe: bool = False
    received_at: float = field(default_factory=monotonic, init=False, compare=False, repr=False)

    def __post_init__(self) -> None:
        _payload(self.payload)


@dataclass(frozen=True, slots=True)
class AudioChunk:
    """Contiguous verification samples, signed little-endian PCM16 at 16 kHz mono."""

    pts_us: int
    pcm: bytes = field(repr=False)
    discontinuity: bool = False

    def __post_init__(self) -> None:
        _payload(self.pcm)
        if len(self.pcm) % 2:
            raise ValueError("Expected whole PCM16 samples")


@dataclass(frozen=True, slots=True)
class StreamEnded:
    """Terminal for one forwarding lifetime. Use a diagnostic code free of media and device data."""

    reason: str


type VideoEvent = VideoConfiguration | VideoPacket | StreamEnded
type AudioEvent = AudioChunk | StreamEnded
