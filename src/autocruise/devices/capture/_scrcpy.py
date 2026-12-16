"""scrcpy 4.0 framed media. No device metadata or control socket."""

import math
import struct
from collections.abc import Iterator
from typing import BinaryIO

from .events import AudioChunk, VideoConfiguration, VideoPacket
from .streams import CaptureError

DIGEST = "84924bd564a1eb6089c872c7521f968058977f91f5ff02514a8c74aff3210f3a"
_SIZE = 1 << 63
_CONFIG = 1 << 62
_KEY = 1 << 61
_TIME = _KEY - 1


def _read(stream: BinaryIO, size: int) -> bytes:
    data = stream.read(size)
    if len(data) != size:
        raise CaptureError("scrcpy_stream_ended")
    return data


def _header(stream: BinaryIO) -> tuple[int, int]:
    return struct.unpack(">QI", _read(stream, 12))


def video_packets(stream: BinaryIO) -> Iterator[VideoConfiguration | VideoPacket]:
    width = height = 0
    configured = False
    while True:
        flags, size = _header(stream)
        if flags & _SIZE:
            width, height = flags & 0xFFFFFFFF, size
            if not (0 < width <= 4096 and 0 < height <= 4096):
                raise CaptureError("invalid_video_dimensions")
            configured = False
            continue
        if not width or not 0 < size <= 8_000_000:
            raise CaptureError("invalid_video_packet")
        data = _read(stream, size)
        if flags & _CONFIG:
            yield VideoConfiguration(width, height, data)
            configured = True
        elif configured:
            yield VideoPacket(flags & _TIME, data, keyframe=bool(flags & _KEY))
        else:
            raise CaptureError("missing_video_configuration")


def _lowpass() -> tuple[float, ...]:
    # Windowed sinc, 7 kHz cutoff at 48 kHz. Normalize DC gain and
    # average the two channels in the same pass.
    cutoff = 7000 / 48000
    weights = []
    for n in range(-24, 25):
        sinc = math.sin(2 * math.pi * cutoff * n) / (math.pi * n) if n else 2 * cutoff
        weights.append(sinc * (0.54 + 0.46 * math.cos(math.pi * n / 24)))
    scale = 0.5 / sum(weights)
    return tuple(w * scale for w in weights)


_FILTER = _lowpass()


def audio_packets(stream: BinaryIO) -> Iterator[AudioChunk]:
    """Convert stereo PCM16 to mono at 16 kHz, retaining filter history and phase."""
    expected = None
    history = [0] * (len(_FILTER) - 1)
    phase = 0
    gap = False
    while True:
        pts, size = _header(stream)
        if pts & (_CONFIG | _SIZE) or not 0 < size <= 65536 or size % 4:
            raise CaptureError("invalid_pcm_packet")
        pts &= _TIME
        if expected is not None and abs(pts - expected) > 2000:
            history = [0] * (len(_FILTER) - 1)
            phase = 0
            gap = True
        frames = size // 4
        expected = pts + round(frames * 1_000_000 / 48000)
        history.extend(l + r for l, r in struct.iter_unpack("<hh", _read(stream, size)))
        output = []
        for i in range(phase, frames, 3):
            sample = round(math.sumprod(_FILTER, history[i : i + len(_FILTER)]))
            output.append(max(-32768, min(32767, sample)))
        del history[:frames]
        if output:
            yield AudioChunk(
                pts + round(phase * 1_000_000 / 48000), struct.pack(f"<{len(output)}h", *output), gap
            )
            gap = False
        phase = (phase - frames) % 3
