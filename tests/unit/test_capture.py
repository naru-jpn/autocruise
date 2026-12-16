"""Capture lifetimes without native binaries, network access or device permissions."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import FrozenInstanceError

import pytest

from autocruise.core.models import DeviceInfo
from autocruise.devices.audio import AudioSource
from autocruise.devices.capture import (
    AudioChunk,
    CaptureError,
    CaptureNotReady,
    CapturePlan,
    StreamEnded,
    VideoConfiguration,
    VideoPacket,
    open_capture,
)

PHONE = DeviceInfo(serial="test", platform="ios")
BOTH = CapturePlan(video=True, audio=True)
CONFIG = VideoConfiguration(1180, 2556, b"sps-pps")
KEY = VideoPacket(0, b"idr", keyframe=True)
DELTA = VideoPacket(17000, b"delta")
TONE = AudioChunk(0, b"\x00\x20" * 320)
SILENCE = AudioChunk(20000, bytes(640))


class Provider:
    def __init__(self):
        self.log = []
        self.emit = {}
        self.fail_start = None
        self.fail_stop = None

    @contextmanager
    def prepare(self, device, plan):
        self.log.append((device.serial, plan))
        try:
            yield self
        finally:
            self.log.append("released")

    @contextmanager
    def _forward(self, kind, emit):
        self.log.append("start " + kind)
        self.emit[kind] = emit
        try:
            if kind == "video":
                emit(CONFIG)
            if self.fail_start == kind:
                raise OSError("cannot start")
            yield
        finally:
            self.log.append("stop " + kind)
            if self.fail_stop == kind:
                raise OSError("cannot stop")

    def video(self, emit):
        return self._forward("video", emit)

    def audio(self, emit):
        return self._forward("audio", emit)


@pytest.fixture
def provider():
    return Provider()


def test_plan_does_not_grow_during_playback(provider):
    with pytest.raises(ValueError):
        CapturePlan()
    plan = CapturePlan(video=True)
    with open_capture(PHONE, provider, plan) as session:
        with pytest.raises(FrozenInstanceError):
            plan.audio = True
        with pytest.raises(CaptureError, match="not prepared"):
            session.audio()
        assert provider.log == [("test", plan)]
    assert provider.log == [("test", plan), "released"]
    with pytest.raises(CaptureError, match="closed"):
        session.video()


@pytest.mark.parametrize("primary,secondary", [("video", "audio"), ("audio", "video")])
def test_toggle_does_not_restart_primary(provider, primary, secondary):
    with open_capture(PHONE, provider, BOTH) as session, getattr(session, primary)():
        for _ in range(2):
            with getattr(session, secondary)():
                pass
    assert provider.log == [
        ("test", BOTH),
        "start " + primary,
        "start " + secondary,
        "stop " + secondary,
        "start " + secondary,
        "stop " + secondary,
        "stop " + primary,
        "released",
    ]


def test_late_subscriber_gets_config_at_next_keyframe(provider):
    with open_capture(PHONE, provider, BOTH) as session, session.video() as first:
        send = provider.emit["video"]
        send(KEY)
        with session.video() as second:
            send(DELTA)
            with pytest.raises(TimeoutError):
                second.read(0)
            assert [first.read(0) for _ in range(3)] == [CONFIG, KEY, DELTA]
            first.close()
            first.close()
            assert "stop video" not in provider.log
            send(KEY)
            assert [second.read(0), second.read(0)] == [CONFIG, KEY]
        assert provider.log.count("start video") == provider.log.count("stop video") == 1


def test_geometry_change_discards_old_packets_and_requires_keyframe(provider):
    with open_capture(PHONE, provider, BOTH) as session, session.video() as stream:
        send = provider.emit["video"]
        send(KEY)
        rotated = VideoConfiguration(2556, 1180, b"landscape")
        send(rotated)
        send(DELTA)
        with pytest.raises(TimeoutError):
            stream.read(0)
        send(KEY)
        assert (stream.read(0), stream.read(0)) == (rotated, KEY)


def test_slow_reader_resynchronizes_without_affecting_fast_reader(provider):
    with open_capture(PHONE, provider, BOTH) as session, session.video() as slow, session.video() as fast:
        send = provider.emit["video"]
        send(KEY)
        assert fast.read(0) == CONFIG and fast.read(0) == KEY
        for _ in range(100):
            send(DELTA)
            assert fast.read(0) == DELTA
        with pytest.raises(TimeoutError):
            slow.read(0)
        send(KEY)
        assert (slow.read(0), slow.read(0)) == (CONFIG, KEY)
        assert fast.read(0) == KEY


def test_failed_producer_does_not_poison_next_generation(provider):
    with open_capture(PHONE, provider, BOTH) as session, session.audio() as audio:
        with session.video() as old:
            stale = provider.emit["video"]
            stale(KEY)
            stale(StreamEnded("lost"))
            assert old.read(0) == StreamEnded("lost")
            with pytest.raises(CaptureError, match="lost"):
                session.video()
        with session.video() as new:
            assert old.generation != new.generation
            stale(KEY)
            stale(StreamEnded("late"))
            with pytest.raises(TimeoutError):
                new.read(0)
            provider.emit["video"](KEY)
            assert new.read(0) == CONFIG
        provider.emit["audio"](TONE)
        assert audio.snapshot().metrics.active


def test_no_samples_and_observed_silence_are_different(provider):
    with open_capture(PHONE, provider, CapturePlan(audio=True)) as session, session.audio() as stream:
        assert isinstance(stream, AudioSource)
        with pytest.raises(CaptureNotReady):
            stream.snapshot()
        provider.emit["audio"](SILENCE)
        stream.wait_ready(0)
        snap = stream.snapshot()
        assert not snap.metrics.active and snap.metrics.duration_ms == 20
        assert snap.pcm_bytes == SILENCE.pcm
        provider.emit["audio"](StreamEnded("disconnected"))
        assert stream.last_pts_us is None
        with pytest.raises(CaptureError, match="disconnected"):
            stream.snapshot()


def test_audio_history_is_scoped_and_resets_on_gap(provider):
    with open_capture(PHONE, provider, BOTH) as session, session.audio() as first:
        send = provider.emit["audio"]
        send(TONE)
        with session.audio() as second:
            with pytest.raises(CaptureNotReady):
                second.wait_ready(0)
            send(SILENCE)
            assert first.snapshot().pcm_bytes == TONE.pcm + SILENCE.pcm
            assert second.snapshot().pcm_bytes == SILENCE.pcm
            assert first.snapshot(window_ms=10).pcm_bytes == bytes(320)
            send(AudioChunk(500000, TONE.pcm, discontinuity=True))
            assert first.snapshot().pcm_bytes == TONE.pcm
            assert second.last_pts_us == 500000
        assert provider.log.count("start audio") == 1
        assert "stop audio" not in provider.log


def test_session_close_releases_unclaimed_handles_and_wakes_readers(provider):
    with ThreadPoolExecutor(max_workers=2) as pool:
        with open_capture(PHONE, provider, BOTH) as session:
            video = session.video()
            audio = session.audio()
            waiting_video = pool.submit(video.read, 2)
            waiting_audio = pool.submit(audio.wait_ready, 2)
        assert waiting_video.result() == StreamEnded("session_closed")
        with pytest.raises(CaptureError, match="session_closed"):
            waiting_audio.result()
        video.close()
        audio.close()
    assert provider.log[-3:] == ["stop video", "stop audio", "released"]


def test_start_failure_rolls_back_only_that_channel(provider):
    with open_capture(PHONE, provider, BOTH) as session, session.audio() as audio:
        provider.fail_start = "video"
        with pytest.raises(OSError, match="cannot start"):
            session.video()
        stale = provider.emit["video"]
        provider.fail_start = None
        with session.video() as stream:
            stale(KEY)
            with pytest.raises(TimeoutError):
                stream.read(0)
        provider.emit["audio"](TONE)
        assert audio.snapshot().pcm_bytes == TONE.pcm


def test_stop_failure_still_releases_other_resources(provider):
    provider.fail_stop = "video"
    with pytest.raises(OSError, match="cannot stop"), open_capture(PHONE, provider, BOTH) as session:
        session.video()
        session.audio()
    assert provider.log[-3:] == ["stop video", "stop audio", "released"]


def test_invalid_payloads_and_private_repr():
    with pytest.raises(ValueError):
        VideoConfiguration(0, 42, b"sps")
    with pytest.raises(ValueError):
        AudioChunk(0, b"x")
    with pytest.raises(ValueError):
        VideoPacket(0, b"")
    assert "private" not in repr(VideoPacket(0, b"private"))
    assert "private" not in repr(AudioChunk(0, b"private!"))


def test_rein_borrows_audio_from_capture(provider):
    import httpx

    from autocruise.devices.rein import ReinClient

    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"value": {"elements": []}}))
    with open_capture(PHONE, provider, BOTH) as session, session.audio() as audio:
        provider.emit["audio"](TONE)
        with ReinClient(audio=audio, transport=transport) as client:
            observation = client.observe(PHONE, 1)
        assert observation.audio_pcm_bytes == TONE.pcm
        assert observation.audio == audio.snapshot().metrics
        assert "stop audio" not in provider.log


def test_concurrent_acquisitions_share_one_producer(provider):
    with open_capture(PHONE, provider, BOTH) as session, ThreadPoolExecutor(max_workers=8) as pool:
        readers = list(pool.map(lambda _: session.video(), range(16)))
        provider.emit["video"](KEY)
        for reader in readers:
            assert (reader.read(0), reader.read(0)) == (CONFIG, KEY)
        list(pool.map(lambda reader: reader.close(), readers * 2))
        assert provider.log.count("start video") == provider.log.count("stop video") == 1


def test_provider_can_join_a_final_callback_during_close():
    class JoiningProvider(Provider):
        @contextmanager
        def video(self, emit):
            yield
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(emit, StreamEnded("late")).result(timeout=1)

    with open_capture(PHONE, JoiningProvider(), BOTH) as session, session.video() as video:
        video.close()
        assert video.read(0) == StreamEnded("closed")


def test_audio_reopening_discards_late_pcm(provider):
    with open_capture(PHONE, provider, BOTH) as session:
        with session.audio():
            late = provider.emit["audio"]
        with session.audio() as current:
            late(TONE)
            with pytest.raises(CaptureNotReady):
                current.snapshot()


def test_two_devices_keep_independent_generations_across_loss_and_recovery():
    ios, android = Provider(), Provider()
    pixel = DeviceInfo(serial="pixel", platform="android")
    with open_capture(pixel, android, BOTH) as other:
        sound = other.audio()
        android.emit["audio"](TONE)
        with open_capture(PHONE, ios, BOTH) as first:
            old = first.video()
            old_sound = first.audio()
            late = ios.emit.copy()
            late["audio"](SILENCE)
            late["video"](KEY)
            old.close()
            current = other.video()
            assert old.generation != current.generation
            assert isinstance(old.read(timeout=0), StreamEnded)
            late["video"](KEY)
            with pytest.raises(TimeoutError):
                current.read(timeout=0)
            late["audio"](StreamEnded("disconnected"))
            with pytest.raises(CaptureError):
                old_sound.snapshot()
            assert sound.snapshot().pcm_bytes == TONE.pcm
        with open_capture(PHONE, ios, BOTH) as second:
            fresh = second.audio()
            late["audio"](TONE)
            with pytest.raises(CaptureNotReady):
                fresh.snapshot()
            ios.emit["audio"](SILENCE)
            android.emit["video"](KEY)
            assert current.read(timeout=0) == CONFIG
            assert current.read(timeout=0) == KEY
            assert fresh.snapshot().pcm_bytes == SILENCE.pcm
            assert sound.snapshot().pcm_bytes == TONE.pcm
