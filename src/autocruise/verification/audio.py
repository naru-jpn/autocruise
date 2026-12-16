"""L1 deterministic audio telemetry extraction and assertion checks (zero-cost)."""

from __future__ import annotations

import math
import struct

from pydantic import BaseModel, Field

from autocruise.core.audio import DEFAULT_AUDIO_CHANNELS, DEFAULT_AUDIO_SAMPLE_RATE
from autocruise.core.models import AudioMetrics

_MIN_DB = -120.0
_CLIP_THRESHOLD = 0.98


class AudioCheckConfig(BaseModel):
    """Deterministic L1 audio state checks attached to `ScreenExpect`."""

    expect_active: bool | None = None
    min_rms_db: float | None = None
    max_rms_db: float | None = None
    max_silent_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    max_clipping_ratio: float | None = Field(default=None, ge=0.0, le=1.0)
    save_clip: bool = False


def _linear_to_db(val: float) -> float:
    if val <= 0.0:
        return _MIN_DB
    return max(_MIN_DB, round(20.0 * math.log10(val), 2))


def compute_audio_metrics_pcm16(
    pcm_bytes: bytes,
    *,
    sample_rate: int = DEFAULT_AUDIO_SAMPLE_RATE,
    channels: int = DEFAULT_AUDIO_CHANNELS,
    frame_ms: int = 20,
    active_threshold_db: float = -54.0,
) -> AudioMetrics:
    """Compute Layer 1 `AudioMetrics` from signed 16-bit little-endian PCM bytes."""
    total_samples = len(pcm_bytes) // 2
    if total_samples == 0 or sample_rate <= 0 or channels <= 0:
        return AudioMetrics(sample_rate=sample_rate, channels=channels)

    samples = struct.unpack(f"<{total_samples}h", pcm_bytes[: total_samples * 2])
    duration_ms = round((total_samples / (sample_rate * channels)) * 1000)

    sum_sq = 0.0
    peak = 0.0
    clipped = 0
    for s in samples:
        v = s / 32768.0
        a = abs(v)
        peak = max(peak, a)
        if a >= _CLIP_THRESHOLD:
            clipped += 1
        sum_sq += v * v

    rms = math.sqrt(sum_sq / total_samples)
    rms_db = _linear_to_db(rms)
    peak_db = _linear_to_db(peak)
    clipping_ratio = round(clipped / total_samples, 4)

    # Frame-level silence ratio (default 20ms windows)
    samples_per_frame = max(1, int(sample_rate * channels * frame_ms / 1000))
    silent_frames = 0
    num_frames = 0
    for offset in range(0, total_samples, samples_per_frame):
        chunk = samples[offset : offset + samples_per_frame]
        if not chunk:
            continue
        num_frames += 1
        frame_rms = math.sqrt(sum((x / 32768.0) ** 2 for x in chunk) / len(chunk))
        if _linear_to_db(frame_rms) <= active_threshold_db:
            silent_frames += 1

    silent_ratio = round(silent_frames / num_frames, 4) if num_frames > 0 else 1.0
    active = rms_db > active_threshold_db and silent_ratio < 0.95

    return AudioMetrics(
        duration_ms=duration_ms,
        sample_rate=sample_rate,
        channels=channels,
        rms_db=rms_db,
        peak_db=peak_db,
        silent_ratio=silent_ratio,
        clipping_ratio=clipping_ratio,
        active=active,
    )


def check_audio(
    audio: AudioMetrics | None,
    config: AudioCheckConfig,
) -> tuple[bool, list[str]]:
    """Run all enabled L1 audio assertions against `audio`."""
    if audio is None:
        return False, ["audio_metrics_unavailable"]

    issues: list[str] = []
    if config.expect_active is True and not audio.active:
        issues.append(f"audio_expected_active(rms_db={audio.rms_db}, silent_ratio={audio.silent_ratio})")
    elif config.expect_active is False and audio.active:
        issues.append(f"audio_expected_silent(rms_db={audio.rms_db}, peak_db={audio.peak_db})")

    if config.min_rms_db is not None and audio.rms_db < config.min_rms_db:
        issues.append(f"audio_too_quiet(rms_db={audio.rms_db}<{config.min_rms_db})")

    if config.max_rms_db is not None and audio.rms_db > config.max_rms_db:
        issues.append(f"audio_too_loud(rms_db={audio.rms_db}>{config.max_rms_db})")

    if config.max_silent_ratio is not None and audio.silent_ratio > config.max_silent_ratio:
        issues.append(f"audio_silent_ratio_exceeded({audio.silent_ratio}>{config.max_silent_ratio})")

    if config.max_clipping_ratio is not None and audio.clipping_ratio > config.max_clipping_ratio:
        issues.append(f"audio_clipping_exceeded({audio.clipping_ratio}>{config.max_clipping_ratio})")

    return (len(issues) == 0), issues
