"""Android USB lifecycle with an in-memory ADB transport and real socket pairs."""

import hashlib
import math
import socket
import struct
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from autocruise.core.models import DeviceInfo
from autocruise.devices.capture import (
    AndroidCaptureProvider,
    CaptureError,
    CapturePlan,
    StreamEnded,
    VideoConfiguration,
    VideoPacket,
    android,
    open_capture,
)
from autocruise.devices.capture._scrcpy import audio_packets, video_packets

DEVICE = DeviceInfo(serial="phone", platform="android", kind="device")
BOTH = CapturePlan(video=True, audio=True)
ROW = "phone device usb:1-2 transport_id:7"
CONFIG = b"\0\0\0\1\x67abc\0\0\0\1\x68def"
IDR = b"\0\0\0\1\x65abc"


def frame(pts, data):
    return struct.pack(">QI", pts, len(data)) + data


def size(w, h):
    return struct.pack(">III", 1 << 31, w, h)


def test_rotation_and_timestamps():
    payload = size(720, 1520) + frame(1 << 62, CONFIG) + frame((1 << 61) + 123, IDR) + frame(456, b"next")
    events = video_packets(BytesIO(payload + size(1520, 720) + frame(1 << 62, CONFIG)))
    assert next(events) == VideoConfiguration(720, 1520, CONFIG)
    assert next(events) == VideoPacket(123, IDR, True)
    assert next(events) == VideoPacket(456, b"next")
    assert next(events) == VideoConfiguration(1520, 720, CONFIG)


@pytest.mark.parametrize(
    "payload",
    [
        b"short",
        size(0, 1),
        size(1, 4097),
        frame(0, IDR),
        size(1, 1) + frame(0, IDR),
        size(1, 1) + struct.pack(">QI", 1 << 62, 8000001),
        size(1, 1) + frame(1 << 62, CONFIG)[:-2],
    ],
)
def test_invalid_video(payload):
    with pytest.raises(CaptureError):
        next(video_packets(BytesIO(payload)))


@pytest.mark.parametrize(
    "payload",
    [frame(0, b"abc"), frame(1 << 62, b"abcd"), struct.pack(">QI", 0, 65540), frame(0, b"abcd")[:-1]],
)
def test_invalid_audio(payload):
    with pytest.raises(CaptureError):
        next(audio_packets(BytesIO(payload)))


def tone(hz):
    return b"".join(
        struct.pack("<hh", round(12000 * math.sin(2 * math.pi * hz * i / 48000)), 0) for i in range(4800)
    )


def test_conversion_preserves_phase_across_uneven_blocks_and_resets_on_gap():
    pcm = tone(440)
    expected = next(audio_packets(BytesIO(frame(0, pcm))))
    assert len(expected.pcm) == 3200
    assert 5900 < max(struct.unpack("<1600h", expected.pcm)) < 6100
    packets = audio_packets(BytesIO(frame(0, pcm[:4000]) + frame(20833, pcm[4000:]) + frame(500000, pcm)))
    first, second, third = next(packets), next(packets), next(packets)
    assert first.pcm + second.pcm == expected.pcm
    assert second.pts_us == 20875 and not second.discontinuity
    assert third.discontinuity and third.pcm == expected.pcm


def test_out_of_band_signal_is_filtered_before_decimation():
    audio = next(audio_packets(BytesIO(frame(0, tone(12000)))))
    assert max(map(abs, struct.unpack("<1600h", audio.pcm)[32:])) < 40


@pytest.fixture
def usb(tmp_path, monkeypatch):
    calls = []
    peers = []
    processes = []
    jar = tmp_path / "server"
    jar.write_bytes(b"verified")
    monkeypatch.setattr(android, "DIGEST", hashlib.sha256(jar.read_bytes()).hexdigest())
    state = SimpleNamespace(
        provider=AndroidCaptureProvider(jar),
        row=ROW,
        api="33",
        bad=False,
        jar=jar,
        calls=calls,
        peers=peers,
        processes=processes,
    )

    def run(*args):
        calls.append(args)
        if args[1] == "devices":
            return state.row
        assert args[1:3] == ("-t", "7")
        if args[-1] == "ro.build.version.sdk":
            return state.api
        if "tcp:0" in args:
            return str(9000 + len(peers))
        return ""

    def popen(args, **kwargs):
        proc = Mock()
        proc.poll.return_value = None
        processes.append((args, proc))
        return proc

    def connect(proc, port):
        conn, peer = socket.socketpair()
        peers.append(peer)
        video = "video=true" in processes[-1][0]
        peer.sendall(b"oops" if state.bad else b"h264" if video else b"\x00raw")
        return conn

    monkeypatch.setattr(android, "_run", run)
    monkeypatch.setattr(android.subprocess, "Popen", popen)
    monkeypatch.setattr(android, "_connect", connect)
    try:
        yield state
    finally:
        for peer in peers:
            peer.close()


def test_separate_servers_and_shared_readers(usb):
    with open_capture(DEVICE, usb.provider, BOTH) as cap:
        assert not usb.processes
        audio = cap.audio()
        usb.peers[0].sendall(frame(0, tone(440)))
        audio.wait_ready(timeout=2)
        with cap.video() as first, cap.video() as second:
            assert len(usb.processes) == 2
            usb.peers[1].sendall(size(720, 1520) + frame(1 << 62, CONFIG) + frame(1 << 61, IDR))
            assert first.read(timeout=2) == second.read(timeout=2) == VideoConfiguration(720, 1520, CONFIG)
            first.close()
            assert second.read(timeout=2) == VideoPacket(0, IDR, True)
            usb.processes[1][1].terminate.assert_not_called()
        usb.processes[1][1].terminate.assert_called_once()
        usb.processes[0][1].terminate.assert_not_called()
        assert len(audio.snapshot(window_ms=100).pcm_bytes) == 3200
        with cap.video() as reopened:
            usb.peers[2].close()
            assert isinstance(reopened.read(timeout=2), StreamEnded)
            assert audio.snapshot(window_ms=100).pcm_bytes
    assert len(usb.processes) == 3
    audio_args = usb.processes[0][0]
    assert {"video=false", "audio_source=playback", "audio_codec=raw", "audio_dup=true"} <= set(audio_args)
    for args, proc in usb.processes:
        assert "control=false" in args
        proc.terminate.assert_called_once()
    assert sum("--remove" in c for c in usb.calls) == 3
    assert sum("rm" in c for c in usb.calls) == 3


def test_failed_handshake_releases_resources_and_allows_new_subscription(usb):
    with open_capture(DEVICE, usb.provider, BOTH) as cap:
        usb.bad = True
        with pytest.raises(CaptureError, match="codec"):
            cap.audio()
        usb.processes[0][1].terminate.assert_called_once()
        assert any("--remove" in c for c in usb.calls)
        assert any("rm" in c for c in usb.calls)
        usb.bad = False
        with cap.video():
            assert len(usb.processes) == 2


@pytest.mark.parametrize(
    "row",
    [
        "phone unauthorized usb:1 transport_id:7",
        "other device usb:1 transport_id:7",
        ROW + "\n" + ROW,
        "phone device transport_id:7",
        "phone device usb:1",
    ],
)
def test_refuse_unresolved_usb_device(usb, row):
    usb.row = row
    with pytest.raises(CaptureError), open_capture(DEVICE, usb.provider, BOTH):
        pytest.fail()
    assert not usb.processes


def test_no_fallback_for_unsupported_playback(usb):
    usb.api = "32"
    with pytest.raises(CaptureError, match="Android 13"), open_capture(DEVICE, usb.provider, BOTH):
        pytest.fail()
    with open_capture(DEVICE, usb.provider, CapturePlan(video=True)) as cap, cap.video():
        assert "audio=false" in usb.processes[0][0]


def test_unverified_server_never_reaches_device(usb):
    usb.jar.write_bytes(b"unknown")
    with pytest.raises(CaptureError, match="official"), open_capture(DEVICE, usb.provider, BOTH):
        pytest.fail()
    assert not usb.calls


def test_jar_removed_before_unplug_and_retried_on_failure(usb, monkeypatch):
    with open_capture(DEVICE, usb.provider, BOTH) as cap:
        with cap.video():
            pushed = next(c[-1] for c in usb.calls if "push" in c)
            assert [c[-1] for c in usb.calls if "rm" in c] == [pushed]

        calls = []
        original = android._run

        def transient(*args):
            if "rm" in args:
                calls.append(args[-1])
                if len(calls) == 1:
                    raise CaptureError("busy")
            return original(*args)

        monkeypatch.setattr(android, "_run", transient)
        with cap.audio():
            assert len(calls) == 1
        assert len(calls) == 2 and calls[0] == calls[1]
