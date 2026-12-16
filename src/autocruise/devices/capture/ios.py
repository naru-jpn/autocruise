"""USB capture from a single trusted iOS device on macOS."""

import hashlib
import os
import platform
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Condition, Thread
from typing import BinaryIO

from autocruise.core.models import DeviceInfo

from .events import AudioChunk, AudioEvent, StreamEnded, VideoConfiguration, VideoEvent, VideoPacket
from .provider import CapturePlan, PreparedCapture
from .streams import CaptureError


def ensure_ios_helper(*, cache_dir: Path | None = None) -> Path:
    if sys.platform != "darwin":
        raise CaptureError("iOS USB capture requires macOS")
    source = Path(__file__).parent / "native" / "ios" / "Capture.swift"
    cache = cache_dir or Path.home() / ".cache" / "autocruise"
    try:
        digest = hashlib.sha256(source.read_bytes() + platform.machine().encode()).hexdigest()[:16]
        target = cache / f"ios-capture-{digest}"
        if target.is_file() and os.access(target, os.X_OK):
            return target
        cache.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=cache) as build:
            binary = Path(build) / "capture"
            subprocess.run(
                ["swiftc", "-O", str(source), "-o", str(binary)], check=True, timeout=120, capture_output=True
            )
            binary.replace(target)
        return target
    except (OSError, subprocess.SubprocessError) as exc:
        raise CaptureError(
            "Cannot build iOS capture helper. Check Xcode Command Line Tools and cache permissions."
        ) from exc


def _resolve(device: DeviceInfo) -> bytes:
    if (
        sys.platform != "darwin"
        or device.platform != "ios"
        or device.kind not in ("", "device")
        or not device.serial
    ):
        raise CaptureError("Select a physical USB iOS device on macOS")

    def query(*args: str) -> bytes:
        try:
            return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.SubprocessError):
            raise CaptureError("Check libimobiledevice, USB connection and device trust") from None

    if query("idevice_id", "-l").splitlines() != [device.serial.encode()]:
        raise CaptureError("Connect only the selected USB iOS device")
    name = query("ideviceinfo", "-u", device.serial, "-k", "DeviceName").removesuffix(b"\n")
    if not name.strip() or any(c < 32 for c in name):
        raise CaptureError("Invalid iOS device name")
    return name


def _read_record(pipe: BinaryIO) -> str | AudioChunk | VideoConfiguration | VideoPacket:
    header = pipe.readline(128)
    if not header:
        raise CaptureError("helper_exited")
    if not header.endswith(b"\n"):
        raise ValueError
    fields = header.decode("ascii").split()
    match fields:
        case ["ready"]:
            return "ready"
        case ["ok", command] if command in ("v+", "v-", "a+", "a-"):
            return command
        case ["error", code] if code.replace("_", "").isalpha() and code.islower():
            raise CaptureError(code)
        case ["config", w, h, length]:
            width, height = int(w), int(h)
        case ["key" | "delta" | "pcm", timestamp, length]:
            pts = int(timestamp)
        case _:
            raise ValueError
    size = int(length)
    if not 0 < size <= (65536 if fields[0] == "pcm" else 8_000_000):
        raise ValueError
    data = pipe.read(size)
    if len(data) != size:
        raise ValueError
    if fields[0] == "config":
        return VideoConfiguration(width, height, data)
    if fields[0] == "pcm":
        return AudioChunk(pts, data)
    return VideoPacket(pts, data, keyframe=fields[0] == "key")


class _Session:
    """The capture scope serializes commands. A single reader orders media and acknowledgements."""

    def __init__(self, process: subprocess.Popen[bytes]):
        self.process = process
        self.changed = Condition()
        self.pending: str | None = "ready"
        self.failure: str | None = None
        self.on_video: Callable[[VideoEvent], None] | None = None
        self.on_audio: Callable[[AudioEvent], None] | None = None
        self.reader = Thread(target=self._read, name="ios-capture", daemon=True)

    def _end(self, reason: str) -> None:
        with self.changed:
            if self.failure:
                return
            self.failure = reason
            self.changed.notify_all()
            for emit in (self.on_video, self.on_audio):
                if emit:
                    emit(StreamEnded(reason))

    def _read(self) -> None:
        assert self.process.stdout
        expected = None
        try:
            while True:
                event = _read_record(self.process.stdout)
                with self.changed:
                    if isinstance(event, str):
                        if event != self.pending:
                            raise ValueError
                        if event == "a+":
                            expected = None
                        self.pending = None
                        self.changed.notify_all()
                    elif isinstance(event, AudioChunk):
                        if self.on_audio:
                            # Allow sub-millisecond rounding and clock jitter.
                            gap = expected is not None and abs(event.pts_us - expected) > 2000
                            expected = event.pts_us + len(event.pcm) * 1_000_000 // 32000
                            self.on_audio(AudioChunk(event.pts_us, event.pcm, gap))
                    elif self.on_video:
                        self.on_video(event)
        except CaptureError as exc:
            self._end(str(exc))
        except (ValueError, OSError):
            self._end("invalid_capture_record")
        finally:
            self._end("capture_stopped")
            if self.process.poll() is None:
                self.process.terminate()

    def command(self, line: bytes, ack: str, timeout: float = 3) -> None:
        assert self.process.stdin
        with self.changed:
            if self.failure:
                raise CaptureError(self.failure)
            self.pending = ack
            try:
                self.process.stdin.write(line + b"\n")
                self.process.stdin.flush()
            except OSError:
                self._end("helper_exited")
            if not self.changed.wait_for(lambda: self.failure or self.pending is None, timeout):
                self._end("capture_timeout")
                self.process.kill()
            if self.failure:
                raise CaptureError(self.failure)

    @contextmanager
    def video(self, emit: Callable[[VideoEvent], None]) -> Iterator[None]:
        with self.changed:
            self.on_video = emit
        try:
            self.command(b"v+", "v+")
            yield
        finally:
            with self.changed:
                self.on_video = None
            with suppress(CaptureError):
                self.command(b"v-", "v-")

    @contextmanager
    def audio(self, emit: Callable[[AudioEvent], None]) -> Iterator[None]:
        with self.changed:
            self.on_audio = emit
        try:
            self.command(b"a+", "a+")
            yield
        finally:
            with self.changed:
                self.on_audio = None
            with suppress(CaptureError):
                self.command(b"a-", "a-")

    def close(self) -> None:
        assert self.process.stdin and self.process.stdout
        with suppress(OSError):
            self.process.stdin.close()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        self.reader.join()
        self.process.stdout.close()


class IosCaptureProvider:
    def __init__(self, *, device_filter: str | None = None):
        self.device_filter = device_filter

    @contextmanager
    def prepare(self, device: DeviceInfo, plan: CapturePlan) -> Iterator[PreparedCapture]:
        name = _resolve(device)
        selector = (self.device_filter or "").encode()
        if any(c < 32 for c in selector) or len(selector) > 512:
            raise CaptureError("Invalid iOS capture filter")
        outputs = ("v" if plan.video else "") + ("a" if plan.audio else "")
        helper = ensure_ios_helper()
        for attempt in range(2):
            if attempt:
                # A just-closed CMIO source can stay invisible to a discovery
                # session. Recheck identity before starting a fresh process.
                name = _resolve(device)
            try:
                proc = subprocess.Popen(
                    [str(helper), "--session", outputs, *(["filtered"] if selector else [])],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                raise CaptureError("Cannot launch iOS capture helper") from None
            session = _Session(proc)
            session.reader.start()
            try:
                try:
                    identity = name + b"\n" + selector if selector else name
                    session.command(identity, "ready", timeout=12)
                except CaptureError as exc:
                    if attempt == 0 and str(exc) == "source_missing":
                        continue
                    raise
                yield session
                return
            finally:
                session.close()
