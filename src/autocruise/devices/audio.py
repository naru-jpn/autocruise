"""Lightweight, zero-dependency host audio capture for Layer 1/2 evidence.

Design goals:
- Zero additional Python dependencies (stdlib `subprocess`, `threading`, `wave`).
- Zero per-step blocking latency: a background capture process streams PCM16 into a
  bounded `PcmRingBuffer`; `snapshot()` slices the latest window immediately.
- Minimal interface (`AudioSource` Protocol: `snapshot()`, `close()`, context manager)
  borrowed by `ReinClient` (caller owns lifecycle).
- Native iOS USB app-playback audio (`audioApp`) on macOS via CoreMediaIO (`"ios"`),
  without microphone bleed or manual Audio MIDI Setup.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import threading
import wave
from collections import deque
from pathlib import Path
from typing import NamedTuple, Protocol, Self, runtime_checkable

from autocruise.core.models import AudioMetrics
from autocruise.verification.audio import (
    DEFAULT_AUDIO_CHANNELS,
    DEFAULT_AUDIO_SAMPLE_RATE,
    compute_audio_metrics_pcm16,
)

DEFAULT_SAMPLE_RATE = DEFAULT_AUDIO_SAMPLE_RATE
DEFAULT_CHANNELS = DEFAULT_AUDIO_CHANNELS
DEFAULT_WINDOW_MS = 2000
DEFAULT_BUFFER_SEC = 10.0

_KNOWN_FFMPEG_FORMATS = frozenset({"avfoundation", "pulse", "alsa", "dshow", "coreaudio"})


class AudioSnapshot(NamedTuple):
    """Point-in-time Layer 1 telemetry and raw PCM16 samples for optional Layer 2 clipping."""

    metrics: AudioMetrics
    pcm_bytes: bytes = b""


@runtime_checkable
class AudioSource(Protocol):
    """Minimal audio provider interface borrowed by `ReinClient` (caller owns lifecycle)."""

    def snapshot(self, *, window_ms: int = DEFAULT_WINDOW_MS) -> AudioSnapshot: ...

    def close(self) -> None: ...

    def __enter__(self) -> Self: ...

    def __exit__(self, *_: object) -> None: ...


class PcmRingBuffer:
    """Thread-safe bounded ring buffer for signed 16-bit little-endian PCM bytes."""

    def __init__(
        self,
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        channels: int = DEFAULT_CHANNELS,
        max_seconds: float = DEFAULT_BUFFER_SEC,
    ) -> None:
        self.sample_rate = max(1, sample_rate)
        self.channels = max(1, channels)
        self._frame_bytes = 2 * self.channels
        raw_cap = int(self.sample_rate * self._frame_bytes * max(0.1, max_seconds))
        self._max_bytes = max(self._frame_bytes, raw_cap - (raw_cap % self._frame_bytes))
        self._buf = bytearray()
        self._lock = threading.Lock()

    def append(self, data: bytes) -> None:
        if not data:
            return
        with self._lock:
            self._buf.extend(data)
            excess = len(self._buf) - self._max_bytes
            if excess > 0:
                del self._buf[:excess]

    def tail(self, window_ms: int = DEFAULT_WINDOW_MS) -> bytes:
        want = int(self.sample_rate * self._frame_bytes * max(0, window_ms) / 1000)
        want -= want % self._frame_bytes
        if want <= 0:
            return b""
        with self._lock:
            if not self._buf:
                return b""
            chunk = bytes(self._buf[-want:])
        # Align to whole PCM16 frames so downstream unpacking never sees a split sample.
        rem = len(chunk) % self._frame_bytes
        return chunk[rem:] if rem else chunk


class StaticAudioSource:
    """Deterministic `AudioSource` backed by in-memory PCM16 bytes (tests / `file:` replay)."""

    def __init__(
        self,
        pcm_bytes: bytes,
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        channels: int = DEFAULT_CHANNELS,
    ) -> None:
        self._buf = PcmRingBuffer(
            sample_rate=sample_rate,
            channels=channels,
            max_seconds=max(
                DEFAULT_BUFFER_SEC,
                len(pcm_bytes) / max(1, sample_rate * channels * 2) + 1.0,
            ),
        )
        self._buf.append(pcm_bytes)

    def snapshot(self, *, window_ms: int = DEFAULT_WINDOW_MS) -> AudioSnapshot:
        pcm = self._buf.tail(window_ms)
        metrics = compute_audio_metrics_pcm16(
            pcm,
            sample_rate=self._buf.sample_rate,
            channels=self._buf.channels,
        )
        return AudioSnapshot(metrics=metrics, pcm_bytes=pcm)

    def close(self) -> None:
        return None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class _SubprocessPcmRecorder:
    """Shared background subprocess -> `PcmRingBuffer` audio recorder."""

    def __init__(
        self,
        cmd: list[str],
        *,
        label: str,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        channels: int = DEFAULT_CHANNELS,
        buffer_sec: float = DEFAULT_BUFFER_SEC,
        startup_timeout_sec: float = 3.0,
    ) -> None:
        self._label = label
        self._buf = PcmRingBuffer(
            sample_rate=sample_rate,
            channels=channels,
            max_seconds=buffer_sec,
        )
        self._closed = threading.Event()
        self._ready = threading.Event()
        self._stderr_tail: deque[str] = deque(maxlen=20)
        self._stderr_lock = threading.Lock()
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        self._thread = threading.Thread(
            target=self._reader_loop,
            name=f"autocruise-audio-reader-{label}",
            daemon=True,
        )
        self._stderr_thread = threading.Thread(
            target=self._stderr_loop,
            name=f"autocruise-audio-stderr-{label}",
            daemon=True,
        )
        self._thread.start()
        self._stderr_thread.start()
        # Wait briefly for the first PCM chunk (or premature exit) so step 1 is never empty.
        self._ready.wait(timeout=startup_timeout_sec)
        self._check_alive()

    def _reader_loop(self) -> None:
        stdout = self._proc.stdout
        if stdout is None:
            self._ready.set()
            return
        chunk_size = max(1024, self._buf.sample_rate * self._buf.channels * 2 // 10)
        try:
            while not self._closed.is_set():
                chunk = stdout.read(chunk_size)
                if not chunk:
                    break
                self._buf.append(chunk)
                self._ready.set()
        except OSError:
            pass
        finally:
            self._ready.set()

    def _stderr_loop(self) -> None:
        stderr = self._proc.stderr
        if stderr is None:
            return
        try:
            for raw_line in stderr:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line:
                    with self._stderr_lock:
                        self._stderr_tail.append(line)
        except OSError:
            pass

    def _check_alive(self) -> None:
        rc = self._proc.poll()
        if rc is not None and not self._closed.is_set():
            self._stderr_thread.join(timeout=0.2)
            with self._stderr_lock:
                detail = " | ".join(self._stderr_tail)
            msg = f"{self._label} audio capture exited unexpectedly (code={rc})"
            if detail:
                msg += f": {detail}"
            raise RuntimeError(msg)

    def snapshot(self, *, window_ms: int = DEFAULT_WINDOW_MS) -> AudioSnapshot:
        self._check_alive()
        pcm = self._buf.tail(window_ms)
        metrics = compute_audio_metrics_pcm16(
            pcm,
            sample_rate=self._buf.sample_rate,
            channels=self._buf.channels,
        )
        return AudioSnapshot(metrics=metrics, pcm_bytes=pcm)

    def close(self) -> None:
        if self._closed.is_set():
            return
        self._closed.set()
        try:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
        finally:
            for stream in (self._proc.stdout, self._proc.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            self._thread.join(timeout=1.0)
            self._stderr_thread.join(timeout=1.0)

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


class FfmpegAudioRecorder(_SubprocessPcmRecorder):
    """Background `ffmpeg` PCM16 stream recorder into a bounded `PcmRingBuffer`."""

    def __init__(
        self,
        input_device: str,
        *,
        input_format: str | None = None,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        channels: int = DEFAULT_CHANNELS,
        buffer_sec: float = DEFAULT_BUFFER_SEC,
        ffmpeg_bin: str | None = None,
    ) -> None:
        resolved_bin = ffmpeg_bin or shutil.which("ffmpeg")
        if not resolved_bin:
            raise RuntimeError("ffmpeg not found in PATH; install ffmpeg to enable audio capture")
        fmt = input_format or _default_input_format()
        cmd = [
            resolved_bin,
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            fmt,
            "-i",
            input_device,
            "-ac",
            str(max(1, channels)),
            "-ar",
            str(max(1, sample_rate)),
            "-f",
            "s16le",
            "pipe:1",
        ]
        super().__init__(
            cmd,
            label="ffmpeg",
            sample_rate=sample_rate,
            channels=channels,
            buffer_sec=buffer_sec,
            startup_timeout_sec=2.0,
        )


def _ensure_ios_audio_helper_binary(*, cache_dir: Path | None = None) -> Path:
    from .capture.ios import ensure_ios_helper

    return ensure_ios_helper(cache_dir=cache_dir)


class IosUsbAudioRecorder(_SubprocessPcmRecorder):
    """Native macOS CoreMediaIO recorder for USB-connected iOS app playback audio (`audioApp`)."""

    def __init__(
        self,
        device_filter: str = "",
        *,
        sample_rate: int = DEFAULT_SAMPLE_RATE,
        channels: int = DEFAULT_CHANNELS,
        buffer_sec: float = DEFAULT_BUFFER_SEC,
        helper_bin: Path | None = None,
    ) -> None:
        resolved = helper_bin or _ensure_ios_audio_helper_binary()
        cmd = [str(resolved), str(max(1, sample_rate)), str(max(1, channels))]
        if device_filter:
            cmd.append(device_filter)
        super().__init__(
            cmd,
            label="ios-audioApp",
            sample_rate=sample_rate,
            channels=channels,
            buffer_sec=buffer_sec,
            startup_timeout_sec=12.0,
        )


def _default_input_format() -> str:
    if sys.platform == "darwin":
        return "avfoundation"
    if sys.platform.startswith("win"):
        return "dshow"
    return "pulse"


def _load_wav_source(path: Path) -> StaticAudioSource:
    with wave.open(str(path), "rb") as wf:
        if wf.getsampwidth() != 2:
            raise ValueError(f"Only 16-bit PCM WAV is supported (got {wf.getsampwidth() * 8}-bit)")
        return StaticAudioSource(
            wf.readframes(wf.getnframes()),
            sample_rate=wf.getframerate(),
            channels=wf.getnchannels(),
        )


def open_audio_source(
    spec: str | None,
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    channels: int = DEFAULT_CHANNELS,
    buffer_sec: float = DEFAULT_BUFFER_SEC,
) -> AudioSource | None:
    """Open an `AudioSource` from a compact spec string, or return `None` when disabled.

    Supported specs:
    - `None` / `""`: disabled (`None`)
    - `"ios"` / `"ios:<name-or-id>"`: macOS USB iOS app playback audio (`audioApp` via CoreMediaIO)
    - `"file:/path/to/audio.wav"`: static 16-bit PCM WAV file (offline replay / tests)
    - `"<fmt>:<device>"`: explicit `ffmpeg` input format (e.g. `"avfoundation::0"`, `"pulse:default"`)
    - `"<device>"`: uses host platform default `ffmpeg` format
    """
    if not spec or not spec.strip():
        return None
    raw = spec.strip()
    if raw == "ios" or raw.startswith("ios:"):
        device_filter = raw[4:].strip() if raw.startswith("ios:") else ""
        return IosUsbAudioRecorder(
            device_filter,
            sample_rate=sample_rate,
            channels=channels,
            buffer_sec=buffer_sec,
        )
    if raw.startswith("file:"):
        return _load_wav_source(Path(raw[5:]).expanduser())

    if ":" in raw:
        prefix, rest = raw.split(":", 1)
        if prefix in _KNOWN_FFMPEG_FORMATS:
            return FfmpegAudioRecorder(
                rest,
                input_format=prefix,
                sample_rate=sample_rate,
                channels=channels,
                buffer_sec=buffer_sec,
            )

    return FfmpegAudioRecorder(
        raw,
        input_format=_default_input_format(),
        sample_rate=sample_rate,
        channels=channels,
        buffer_sec=buffer_sec,
    )
