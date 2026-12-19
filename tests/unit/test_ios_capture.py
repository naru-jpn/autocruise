"""Exercise the production iOS pipe on a host without AVFoundation."""

import sys
from io import BytesIO

import pytest

from autocruise.core.models import DeviceInfo
from autocruise.devices.capture import (
    CaptureError,
    CapturePlan,
    IosCaptureProvider,
    StreamEnded,
    VideoConfiguration,
    VideoPacket,
    ios,
    open_capture,
)

DEVICE = DeviceInfo(serial="target", platform="ios", kind="device")


@pytest.fixture
def helper(tmp_path, monkeypatch):
    monkeypatch.setattr(ios, "_configuration", lambda serial: None)
    program = tmp_path / "helper"
    program.write_text(
        f"#!{sys.executable}\n"
        + r"""
from pathlib import Path
import sys
assert sys.argv[1] == '--session'
log = Path(__file__).with_suffix('.log')
def send(record):
    sys.stdout.buffer.write(record)
    sys.stdout.buffer.flush()
def note(value):
    with log.open('a') as file:
        print(value, file=file)
if log.with_suffix('.retry').exists() and not log.exists():
    note('missing')
    input()
    send(b'error source_missing\n')
    sys.exit()
note(sys.argv[2])
assert input() == 'phone'
send(b'ready\n')
for line in sys.stdin:
    cmd = line.strip()
    note(cmd)
    if cmd == 'v-':
        send(b'key 1 3\nold')
    send(b'ok ' + line.encode())
    if cmd == 'a+':
        send(b'pcm 0 2\nABpcm 10000 2\nCD')
    if cmd == 'v+':
        send(b'config 10 20 3\nabckey 2 3\nnew')
        if log.with_suffix('.loss').exists():
            import time
            for _ in range(200):
                if log.with_suffix('.stop').exists():
                    send(b'error device_disconnected\n')
                    sys.exit()
                time.sleep(.01)
note('closed')
"""
    )
    program.chmod(0o700)
    monkeypatch.setattr(ios, "ensure_ios_helper", lambda: program)
    monkeypatch.setattr(ios, "_resolve", lambda device, deadline: b"phone")
    return program


def test_toggle_video_without_restarting_audio(helper):
    plan = CapturePlan(video=True, audio=True)
    with open_capture(DEVICE, IosCaptureProvider(), plan) as cap, cap.audio() as audio:
        for _ in range(2):
            with cap.video() as video:
                assert video.read(timeout=2) == VideoConfiguration(10, 20, b"abc")
                assert video.read(timeout=2) == VideoPacket(2, b"new", True)
        # An audio gap invalidates the earlier samples.
        assert audio.snapshot(window_ms=1000).pcm_bytes == b"CD"
    assert helper.with_suffix(".log").read_text().splitlines() == [
        "va",
        "a+",
        "v+",
        "v-",
        "v+",
        "v-",
        "a-",
        "closed",
    ]


def test_audio_only_and_exceptional_exit(helper):
    with (
        pytest.raises(RuntimeError, match="caller"),
        open_capture(DEVICE, IosCaptureProvider(), CapturePlan(audio=True)) as cap,
    ):
        cap.audio().wait_ready(timeout=2)
        raise RuntimeError("caller")
    assert helper.with_suffix(".log").read_text().splitlines() == ["a", "a+", "a-", "closed"]


def test_loss_ends_both_streams(helper):
    helper.with_suffix(".loss").touch()
    with open_capture(DEVICE, IosCaptureProvider(), CapturePlan(audio=True, video=True)) as cap:
        audio = cap.audio()
        video = cap.video()
        video.read(timeout=2)
        video.read(timeout=2)
        helper.with_suffix(".stop").touch()
        assert video.read(timeout=3) == StreamEnded("device_disconnected")
        with pytest.raises(CaptureError):
            audio.snapshot(window_ms=500)
        video.close()
        with pytest.raises(CaptureError):
            cap.video()


def test_startup_refusal(helper):
    helper.write_text(f"#!{sys.executable}\ninput()\nprint('error identity_mismatch')\n")
    with (
        pytest.raises(CaptureError, match="identity_mismatch"),
        open_capture(DEVICE, IosCaptureProvider(), CapturePlan(video=True)),
    ):
        pytest.fail("unexpected startup")


@pytest.mark.parametrize(
    "record",
    [b"x" * 128, b"key 1 8000001\n", b"pcm 0 1\nx", b"pcm 0 65538\n", b"delta 1 4\nabc", b"config 0 1 1\nx"],
)
def test_invalid_records(record):
    with pytest.raises(ValueError):
        ios._read_record(BytesIO(record))


@pytest.mark.parametrize("ids", [b"other\n", b"target\ntarget\n", b""])
def test_identity_must_be_unique(monkeypatch, ids):
    monkeypatch.setattr(ios.sys, "platform", "darwin")
    monkeypatch.setattr(ios.subprocess, "check_output", lambda *args, **kwargs: ids)
    with pytest.raises(CaptureError, match="missing|duplicated"):
        ios._resolve(DEVICE)


def test_retry_only_missing_source_during_discovery(helper):
    helper.with_suffix(".retry").touch()
    with open_capture(DEVICE, IosCaptureProvider(), CapturePlan(video=True)) as cap:
        assert isinstance(cap.video().read(timeout=2), VideoConfiguration)
    assert helper.with_suffix(".log").read_text().splitlines() == ["missing", "v", "v+", "v-", "closed"]


def test_unresponsive_helper_is_reaped(helper, monkeypatch):
    helper.write_text(f"#!{sys.executable}\nimport time\ninput()\ntime.sleep(30)\n")
    command = ios._Session.command
    sessions = []

    def impatient(session, line, ack, timeout):
        sessions.append(session)
        command(session, line, ack, timeout=0.1)

    monkeypatch.setattr(ios._Session, "command", impatient)
    with (
        pytest.raises(CaptureError, match="capture_timeout"),
        open_capture(DEVICE, IosCaptureProvider(), CapturePlan(video=True)),
    ):
        pytest.fail("unexpected startup")
    (session,) = sessions
    assert session.process.poll() is not None
    assert not session.reader.is_alive()


def test_exact_usb_identity(monkeypatch):
    monkeypatch.setattr(ios.sys, "platform", "darwin")
    calls = []

    def query(args, **kwargs):
        calls.append(args)
        return b"target\n" if len(calls) == 1 else "Phone ①\n".encode()

    monkeypatch.setattr(ios.subprocess, "check_output", query)
    assert ios._resolve(DEVICE) == "Phone ①".encode()
    assert calls == [("idevice_id", "-l"), ("ideviceinfo", "-u", "target", "-k", "DeviceName")]


def test_optional_filter_stays_on_stdin(helper):
    helper.write_text(
        helper.read_text().replace(
            "assert input() == 'phone'",
            """assert input() == 'phone'
assert sys.argv[3:] == ['filtered']
assert input() == 'custom phone'""",
        )
    )
    provider = IosCaptureProvider(device_filter="custom phone")
    with open_capture(DEVICE, provider, CapturePlan(video=True)) as cap:
        assert isinstance(cap.video().read(timeout=2), VideoConfiguration)
    with (
        pytest.raises(CaptureError),
        open_capture(DEVICE, IosCaptureProvider(device_filter="bad\nv+"), CapturePlan(video=True)),
    ):
        pytest.fail()


@pytest.mark.parametrize("ids", [b"other\ntarget\n", b"target\nother\n"])
@pytest.mark.parametrize("other", ["Phone Air", "Café", "Cafe\u0301", ""])
def test_multiple_usb_devices_require_unique_target_name(monkeypatch, ids, other):
    monkeypatch.setattr(ios.sys, "platform", "darwin")

    def query(args, **kwargs):
        if args == ("idevice_id", "-l"):
            return ids
        if args == ("ideviceinfo", "-u", "target", "-k", "DeviceName"):
            return "Café\n".encode()
        assert args == ("ideviceinfo", "-s", "-u", "other", "-k", "DeviceName")
        return (other + "\n").encode()

    monkeypatch.setattr(ios.subprocess, "check_output", query)
    if other == "Phone Air":
        assert ios._resolve(DEVICE) == "Café".encode()
    else:
        with pytest.raises(CaptureError):
            ios._resolve(DEVICE)


def test_changed_identity_before_subscription(helper, monkeypatch):
    names = iter([b"phone", b"other"])
    monkeypatch.setattr(ios, "_resolve", lambda device, deadline: next(names))
    with (
        pytest.raises(CaptureError, match="identity_mismatch"),
        open_capture(DEVICE, IosCaptureProvider(), CapturePlan(video=True)),
    ):
        pytest.fail("unexpected startup")
    assert helper.with_suffix(".log").read_text().splitlines() == ["v", "closed"]


def test_usb_reenumeration_before_subscription(helper, monkeypatch):
    from unittest.mock import Mock

    resolve = Mock(side_effect=[b"phone", ios._USBUnavailable("missing"), b"phone", b"phone"])
    monkeypatch.setattr(ios, "_resolve", resolve)
    with open_capture(DEVICE, IosCaptureProvider(), CapturePlan(video=True)) as cap:
        assert isinstance(cap.video().read(timeout=2), VideoConfiguration)
    assert resolve.call_count == 4


def test_usb_confirmation_times_out_without_delivering_media(helper, monkeypatch):
    from unittest.mock import Mock

    monkeypatch.setattr(ios, "time", Mock(monotonic=Mock(side_effect=[0, 0, 0, 4])))
    monkeypatch.setattr(ios, "_resolve", Mock(side_effect=[b"phone", ios._USBUnavailable("missing")]))
    with (
        pytest.raises(CaptureError, match="USB verification timed out"),
        open_capture(DEVICE, IosCaptureProvider(), CapturePlan(video=True)),
    ):
        pytest.fail("unexpected startup")
    assert helper.with_suffix(".log").read_text().splitlines() == ["v", "closed"]


@pytest.mark.parametrize("array", [False, True])
def test_configuration_matches_only_selected_serial(monkeypatch, array):
    import plistlib

    root = {
        "IORegistryEntryChildren": [
            {"USB Serial Number": "other", "kUSBCurrentConfiguration": 6},
            {"USB Serial Number": "target", "kUSBCurrentConfiguration": 5},
        ]
    }
    data = plistlib.dumps([root] if array else root)
    monkeypatch.setattr(ios.subprocess, "check_output", lambda *args, **kw: data)
    monkeypatch.setattr(ios.sys, "platform", "darwin")
    assert ios._configuration("target") == 5
    assert ios._configuration("absent") is None
