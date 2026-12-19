"""USB capture from a selected trusted iOS device on macOS."""

import hashlib
import logging
import os
import platform
import plistlib
import subprocess
import sys
import time
import unicodedata
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Condition, Lock, Thread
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


logger = logging.getLogger(__name__)


def _configuration(serial: str) -> int | None:
    """Optional transition signal only. Never use the registry to authorize a device."""
    if sys.platform != "darwin":
        return None
    try:
        data = subprocess.check_output(
            ["/usr/sbin/ioreg", "-a", "-p", "IOUSB", "-l"], stderr=subprocess.DEVNULL, timeout=1
        )
        root = plistlib.loads(data)
        nodes = root if isinstance(root, list) else [root]
        while nodes:
            node = nodes.pop()
            if not isinstance(node, dict):
                continue
            nodes.extend(node.get("IORegistryEntryChildren", ()))
            if node.get("USB Serial Number") == serial:
                return node.get("kUSBCurrentConfiguration")
    except (OSError, subprocess.SubprocessError, ValueError, plistlib.InvalidFileException):
        pass
    return None


class _USBUnavailable(CaptureError):
    """The selected phone may be re-enumerating as CMIO opens the source."""


def _resolve(device: DeviceInfo, deadline: float | None = None) -> bytes:
    if (
        sys.platform != "darwin"
        or device.platform != "ios"
        or device.kind not in ("", "device")
        or not device.serial
    ):
        raise CaptureError("Select a physical USB iOS device on macOS")

    def query(*args: str) -> bytes:
        try:
            remaining = 5 if deadline is None else min(5, deadline - time.monotonic())
            if remaining <= 0:
                raise _USBUnavailable("USB verification timed out")
            return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=remaining)
        except subprocess.SubprocessError:
            raise _USBUnavailable("Check libimobiledevice, USB connection and device trust") from None
        except OSError:
            raise CaptureError("Check libimobiledevice installation") from None

    serial = device.serial.encode()
    attached = query("idevice_id", "-l").splitlines()
    if serial not in attached:
        raise _USBUnavailable("Selected USB iOS device missing")
    if attached.count(serial) != 1:
        raise CaptureError("Selected USB iOS device duplicated")

    def name_for(identifier: bytes) -> str:
        # Simple mode avoids initiating a pairing handshake on other devices.
        flags = () if identifier == serial else ("-s",)
        try:
            raw = query("ideviceinfo", *flags, "-u", identifier.decode("ascii"), "-k", "DeviceName")
            name = raw.removesuffix(b"\n").decode()
        except UnicodeError:
            raise CaptureError("Invalid iOS device identity") from None
        if not name.strip() or name == "(null)":
            raise _USBUnavailable("iOS device name unavailable")
        if any(ord(c) < 32 for c in name):
            raise CaptureError("Invalid iOS device name")
        # Swift compares strings by Unicode canonical equivalence.
        return unicodedata.normalize("NFC", name)

    name = name_for(serial)
    if any(name_for(other) == name for other in attached if other != serial):
        raise CaptureError("Give the selected iOS device a unique name")
    return name.encode()


def _verified_name(device: DeviceInfo, deadline: float, expected: bytes | None = None) -> bytes:
    """A successful read just before re-enumeration is insufficient after start."""
    previous = None
    delay = 0.05
    while True:
        try:
            name = _resolve(device, deadline)
            if expected is not None and name != expected:
                raise CaptureError("identity_mismatch")
            if expected is None or previous == name:
                return name
            previous = name
        except _USBUnavailable:
            previous = None
            logger.info("iOS capture: USB identity temporarily unavailable")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _USBUnavailable("USB verification timed out")
        time.sleep(min(delay, remaining))
        delay = min(0.25, delay * 2)


def _wait_for_restore(serial: str, baseline: int) -> None:
    # stopRunning may return before macOS switches the phone back. Observe
    # the actual configuration rather than assuming specific USB mode numbers.
    deadline = time.monotonic() + 2
    while _configuration(serial) != baseline:
        if time.monotonic() >= deadline:
            logger.warning("iOS capture: USB restoration unconfirmed")
            return
        time.sleep(0.08)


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
    def __init__(self, *, device_filter: str | None = None, keep_discovery: bool = False):
        self.device_filter = device_filter
        self._keep_discovery = keep_discovery
        self._lock = Lock()
        self._discovery: subprocess.Popen | None = None

    def _discover(self, helper: Path) -> None:
        # A new CMIO assistant may be throttled on rapid re-open. Discovery
        # has no input, stream or permission to control any phone.
        with self._lock:
            if not self._keep_discovery:
                return
            if self._discovery is not None:
                if self._discovery.poll() is None:
                    return
                self._discovery.stdin.close()
            self._discovery = subprocess.Popen(
                [str(helper), "--discovery", "ios"],
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

    def close(self) -> None:
        with self._lock:
            self._keep_discovery = False
            proc, self._discovery = self._discovery, None
        if proc:
            proc.stdin.close()
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    @contextmanager
    def prepare(self, device: DeviceInfo, plan: CapturePlan) -> Iterator[PreparedCapture]:
        selector = (self.device_filter or "").encode()
        if any(c < 32 for c in selector) or len(selector) > 512:
            raise CaptureError("Invalid iOS capture filter")
        outputs = ("v" if plan.video else "") + ("a" if plan.audio else "")
        helper = ensure_ios_helper()
        started = time.monotonic()
        deadline = started + 26
        name = _verified_name(device, started + 3)
        baseline = _configuration(device.serial)
        self._discover(helper)
        for attempt in range(2):
            if attempt:
                _verified_name(device, min(deadline, time.monotonic() + 3), name)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CaptureError("capture_timeout")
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
                    session.command(identity, "ready", timeout=min(17, remaining))
                    # Discovery can outlive a USB change. Verify again before
                    # any subscriber can receive audio or video.
                    _verified_name(device, min(deadline, time.monotonic() + 3), name)
                    logger.info(
                        "iOS capture ready: attempt=%d elapsed_ms=%d",
                        attempt + 1,
                        (time.monotonic() - started) * 1000,
                    )
                except CaptureError as exc:
                    retry = str(exc) in {"source_missing", "startup_failed", "capture_failed"}
                    logger.warning("iOS capture start failed: %s, attempt=%d", exc, attempt + 1)
                    if attempt == 0 and retry:
                        continue
                    raise
                yield session
                return
            finally:
                session.close()
                if baseline is not None:
                    _wait_for_restore(device.serial, baseline)
