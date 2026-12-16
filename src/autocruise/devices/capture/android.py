"""Android USB capture. Each subscribed channel owns one scrcpy server."""

import hashlib
import os
import secrets
import shutil
import socket
import subprocess
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from typing import BinaryIO

from autocruise.core.models import DeviceInfo

from ._scrcpy import DIGEST, audio_packets, video_packets
from .events import AudioEvent, StreamEnded, VideoEvent
from .provider import CapturePlan, PreparedCapture
from .streams import CaptureError


def _run(*args: str) -> str:
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, timeout=10, text=True).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError):
        raise CaptureError("Check Android SDK platform-tools and USB authorization") from None


def _target(device: DeviceInfo, plan: CapturePlan) -> list[str]:
    if device.platform != "android" or not device.serial or device.kind not in ("", "device"):
        raise CaptureError("Select a physical USB Android device")
    sdk = Path(os.getenv("ANDROID_HOME", Path.home() / "Library/Android/sdk"))
    adb = shutil.which("adb") or str(sdk / "platform-tools/adb")
    matches = [
        row.split() for row in _run(adb, "devices", "-l").splitlines() if row.split()[:1] == [device.serial]
    ]
    if (
        len(matches) != 1
        or matches[0][1:2] != ["device"]
        or not any(s.startswith("usb:") for s in matches[0])
    ):
        raise CaptureError("Expected one matching authorized USB Android device")
    ids = [s.removeprefix("transport_id:") for s in matches[0] if s.startswith("transport_id:")]
    if len(ids) != 1 or not ids[0].isdecimal():
        raise CaptureError("Missing Android USB transport ID")
    target = [adb, "-t", ids[0]]
    if plan.audio:
        api = _run(*target, "shell", "getprop", "ro.build.version.sdk")
        if not api.isdecimal() or int(api) < 33:
            raise CaptureError("Playback duplication requires Android 13 or later")
    return target


def _connect(proc: subprocess.Popen[bytes], port: int) -> socket.socket:
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and proc.poll() is None:
        time.sleep(0.05)
        try:
            conn = socket.create_connection(("127.0.0.1", port), timeout=1)
        except OSError:
            continue
        try:
            if conn.recv(1) == b"\0":
                conn.settimeout(5)
                return conn
        except OSError:
            pass
        conn.close()
    raise CaptureError("scrcpy_startup_failed")


@contextmanager
def _channel(adb: list[str], jar: Path, video: bool) -> Iterator[tuple[socket.socket, BinaryIO]]:
    sid = f"{secrets.randbits(31):08x}"
    remote = f"/data/local/tmp/autocruise-{sid}.jar"
    removed = False
    port = None
    proc = None
    options = (
        [
            "video=true",
            "audio=false",
            "video_codec=h264",
            "max_size=1520",
            "video_bit_rate=4000000",
            "max_fps=60",
        ]
        if video
        else ["video=false", "audio=true", "audio_source=playback", "audio_dup=true", "audio_codec=raw"]
    )
    try:
        _run(*adb, "push", str(jar), remote)
        value = _run(*adb, "forward", "tcp:0", f"localabstract:scrcpy_{sid}")
        if not value.isdecimal() or not 0 < int(value) < 65536:
            raise CaptureError("invalid_adb_forward")
        port = int(value)
        try:
            proc = subprocess.Popen(
                [
                    *adb,
                    "shell",
                    f"CLASSPATH={remote}",
                    "app_process",
                    "/",
                    "com.genymobile.scrcpy.Server",
                    "4.0",
                    f"scid={sid}",
                    "tunnel_forward=true",
                    "control=false",
                    "cleanup=false",
                    "send_device_meta=false",
                    *options,
                ],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            raise CaptureError("Cannot start Android capture") from None
        with _connect(proc, port) as conn, conn.makefile("rb") as stream:
            try:
                codec = stream.read(4)
            except OSError:
                raise CaptureError("scrcpy_handshake_failed") from None
            if codec != (b"h264" if video else b"\x00raw"):
                raise CaptureError("scrcpy_codec_unavailable")
            # The server has loaded its code. Unlink our copy while USB is
            # still available, even if the cable is pulled during playback.
            with suppress(CaptureError):
                _run(*adb, "shell", "rm", "-f", remote)
                removed = True
            # A stationary Android screen may produce no frames for minutes.
            conn.settimeout(None)
            yield conn, stream
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        if port is not None:
            with suppress(CaptureError):
                _run(*adb, "forward", "--remove", f"tcp:{port}")
        if not removed:
            with suppress(CaptureError):
                _run(*adb, "shell", "rm", "-f", remote)


@contextmanager
def _forward[T](
    adb: list[str],
    jar: Path,
    video: bool,
    packets: Callable[[BinaryIO], Iterator[T]],
    emit: Callable[[T | StreamEnded], None],
) -> Iterator[None]:
    with _channel(adb, jar, video) as (conn, stream):
        stopping = Event()

        def receive() -> None:
            reason = "scrcpy_stream_ended"
            try:
                for packet in packets(stream):
                    if stopping.is_set():
                        return
                    emit(packet)
            except CaptureError as exc:
                reason = str(exc)
            except OSError:
                reason = "scrcpy_connection_lost"
            finally:
                if not stopping.is_set():
                    emit(StreamEnded(reason))

        worker = Thread(target=receive, name="android-video" if video else "android-audio", daemon=True)
        worker.start()
        try:
            yield
        finally:
            stopping.set()
            with suppress(OSError):
                conn.shutdown(socket.SHUT_RDWR)
            worker.join()


class _Prepared:
    def __init__(self, adb: list[str], jar: Path):
        self.adb = adb
        self.jar = jar

    def video(self, emit: Callable[[VideoEvent], None]) -> AbstractContextManager[None]:
        return _forward(self.adb, self.jar, True, video_packets, emit)

    def audio(self, emit: Callable[[AudioEvent], None]) -> AbstractContextManager[None]:
        return _forward(self.adb, self.jar, False, audio_packets, emit)


class AndroidCaptureProvider:
    def __init__(self, server: Path):
        self.server = server

    @contextmanager
    def prepare(self, device: DeviceInfo, plan: CapturePlan) -> Iterator[PreparedCapture]:
        # Push only the exact bytes verified here, even if the caller replaces the file.
        try:
            data = self.server.read_bytes()
        except OSError:
            raise CaptureError("Cannot read scrcpy-server-v4.0") from None
        if hashlib.sha256(data).hexdigest() != DIGEST:
            raise CaptureError("Expected official scrcpy-server-v4.0")
        adb = _target(device, plan)
        with TemporaryDirectory() as tmp:
            jar = Path(tmp) / "server.jar"
            jar.write_bytes(data)
            yield _Prepared(adb, jar)
