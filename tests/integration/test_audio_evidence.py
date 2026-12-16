"""Unit tests for Layer 1 audio telemetry, L1 audio assertions, and Evidence v2 logs."""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path

from autocruise.core.models import (
    Action,
    AudioMetrics,
    DeviceInfo,
    Element,
    Observation,
)
from autocruise.evidence.store import load_trace_steps
from autocruise.evidence.trace import TraceWriter
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.replay import Replayer
from autocruise.scenarios.models import Scenario, ScenarioStep
from autocruise.verification.assertions import ScreenExpect
from autocruise.verification.audio import (
    AudioCheckConfig,
    check_audio,
    compute_audio_metrics_pcm16,
)


def _make_sine_pcm16(
    *,
    amplitude: float = 0.25,
    freq_hz: float = 440.0,
    duration_sec: float = 0.2,
    sample_rate: int = 16000,
    channels: int = 1,
) -> bytes:
    n_frames = int(sample_rate * duration_sec)
    values: list[int] = []
    for i in range(n_frames):
        val = amplitude * math.sin(2.0 * math.pi * freq_hz * (i / sample_rate))
        sample = max(-32768, min(32767, round(val * 32767.0)))
        for _ in range(channels):
            values.append(sample)
    return struct.pack(f"<{len(values)}h", *values)


def test_compute_audio_metrics_silent_active_and_clipping() -> None:
    # Silence
    silent_pcm = b"\x00\x00" * 3200
    m_silent = compute_audio_metrics_pcm16(silent_pcm, sample_rate=16000, channels=1)
    assert m_silent.duration_ms == 200
    assert m_silent.active is False
    assert m_silent.rms_db == -120.0
    assert m_silent.silent_ratio == 1.0
    assert m_silent.clipping_ratio == 0.0

    # Clean sine wave (amplitude 0.25 -> ~ -15 dBFS)
    sine_pcm = _make_sine_pcm16(amplitude=0.25, duration_sec=0.2, sample_rate=16000, channels=1)
    m_active = compute_audio_metrics_pcm16(sine_pcm, sample_rate=16000, channels=1)
    assert m_active.active is True
    assert -20.0 < m_active.rms_db < -10.0
    assert m_active.silent_ratio == 0.0
    assert m_active.clipping_ratio == 0.0

    # Clipped square-like wave
    clipped_pcm = struct.pack("<3200h", *([32767] * 3200))
    m_clip = compute_audio_metrics_pcm16(clipped_pcm, sample_rate=16000, channels=1)
    assert m_clip.active is True
    assert m_clip.clipping_ratio > 0.9


def test_check_audio_rules() -> None:
    ok_none, issues_none = check_audio(None, AudioCheckConfig(expect_active=True))
    assert not ok_none and issues_none == ["audio_metrics_unavailable"]

    active = AudioMetrics(
        duration_ms=2000,
        sample_rate=48000,
        channels=2,
        rms_db=-22.0,
        peak_db=-6.0,
        silent_ratio=0.05,
        clipping_ratio=0.0,
        active=True,
    )
    ok, issues = check_audio(
        active,
        AudioCheckConfig(
            expect_active=True,
            min_rms_db=-45.0,
            max_silent_ratio=0.5,
            max_clipping_ratio=0.05,
        ),
    )
    assert ok and issues == []

    ok_mute, issues_mute = check_audio(active, AudioCheckConfig(expect_active=False, max_rms_db=-50.0))
    assert not ok_mute
    assert any("audio_expected_silent" in i for i in issues_mute)
    assert any("audio_too_loud" in i for i in issues_mute)


def test_replay_audio_check_and_trace_evidence_persistence(tmp_path: Path) -> None:
    class _FakeRein:
        def __init__(self, obs: Observation) -> None:
            self._obs = obs

        def observe(self, device: DeviceInfo, step: int) -> Observation:
            return self._obs.model_copy(update={"step": step})

        def act(self, device: DeviceInfo, action: Action, elements: list[Element]):
            return None

    audio = AudioMetrics(
        duration_ms=1000,
        sample_rate=48000,
        channels=2,
        rms_db=-20.5,
        peak_db=-4.2,
        silent_ratio=0.0,
        clipping_ratio=0.0,
        active=True,
    )
    obs = Observation(
        step=1,
        current_app="com.example.myapp",
        elements=[Element(index=0, role="text", text="Now Playing")],
        screenshot_bytes=b"JPG",
        audio=audio,
    )
    sc = Scenario(
        name="media-audio-check",
        app="com.example.myapp",
        steps=[
            ScenarioStep(
                action="assert",
                intent="音声が出力されていること",
                expect=ScreenExpect(
                    app="com.example.myapp",
                    all_text=["Now Playing"],
                    audio_check=AudioCheckConfig(expect_active=True, min_rms_db=-40.0),
                ),
            )
        ],
    )
    writer = TraceWriter(tmp_path / "run_audio")
    dev = DeviceInfo(
        serial="ios-1",
        platform="ios",
        model="iPhone",
        screen_width=393.0,
        screen_height=852.0,
    )
    res = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc, dev, _FakeRein(obs), activate_app=False, trace_writer=writer
    )
    assert res.succeeded is True
    assert res.schema_version == 3
    assert res.device_info["platform"] == "ios"
    assert res.device_info["screen_width"] == 393.0

    steps = load_trace_steps(writer.trace_path)
    assert len(steps) == 1
    assert steps[0].audio is not None
    assert steps[0].audio.active is True
    assert steps[0].audio.rms_db == -20.5

    meta = json.loads(writer.meta_path.read_text(encoding="utf-8"))
    assert meta["schema_version"] == 3
    assert meta["device_info"]["model"] == "iPhone"


def test_ring_buffer_and_file_audio_source(tmp_path: Path) -> None:
    from autocruise.core.audio import encode_wav_pcm16
    from autocruise.devices.audio import PcmRingBuffer, open_audio_source

    buf = PcmRingBuffer(sample_rate=16000, channels=1, max_seconds=0.2)
    sine = _make_sine_pcm16(amplitude=0.3, duration_sec=0.3, sample_rate=16000, channels=1)
    buf.append(sine)
    tail_100ms = buf.tail(100)
    assert len(tail_100ms) == 16000 * 2 // 10  # 100ms at 16kHz mono 16-bit

    wav_path = tmp_path / "tone.wav"
    wav_path.write_bytes(encode_wav_pcm16(sine, sample_rate=16000, channels=1))

    assert open_audio_source(None) is None
    assert open_audio_source("") is None

    src = open_audio_source(f"file:{wav_path}")
    assert src is not None
    snap = src.snapshot(window_ms=200)
    assert snap.metrics.active is True
    assert snap.metrics.sample_rate == 16000
    assert len(snap.pcm_bytes) > 0
    src.close()


def test_rein_client_borrows_audio_without_closing_it() -> None:
    import base64

    import httpx

    from autocruise.devices.audio import StaticAudioSource
    from autocruise.devices.rein import ReinClient

    closed = False

    class _TrackingAudio(StaticAudioSource):
        def close(self) -> None:
            nonlocal closed
            closed = True

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "value": {
                    "elements": [{"role": "text", "text": "Playing"}],
                    "screenshot": base64.b64encode(b"JPG").decode("ascii"),
                    "mediaType": "image/jpeg",
                    "currentApp": "com.example.app",
                }
            },
        )

    pcm = _make_sine_pcm16(amplitude=0.25, duration_sec=0.2, sample_rate=16000, channels=1)
    dev = DeviceInfo(serial="dev-1", platform="ios", screen_width=393.0, screen_height=852.0)

    with _TrackingAudio(pcm, sample_rate=16000, channels=1) as audio_src:
        with ReinClient(
            transport=httpx.MockTransport(handler),
            audio=audio_src,
        ) as client:
            obs = client.observe(dev, step=1)
            assert obs.audio is not None
            assert obs.audio.active is True
            assert obs.audio_pcm_bytes == pcm
            assert obs.audio_wav_bytes().startswith(b"RIFF")
            # Raw PCM bytes must be excluded from JSON serialization (like screenshot_bytes)
            dumped = obs.model_dump(mode="json")
            assert "audio_pcm_bytes" not in dumped
            assert dumped["audio"]["active"] is True

        # ReinClient borrows AudioSource and must not close it on exit
        assert closed is False

    # Caller's `with audio_src:` owns and closes it
    assert closed is True


def test_ffmpeg_recorder_surfaces_premature_exit_instead_of_silence(tmp_path: Path) -> None:
    import sys

    import pytest

    from autocruise.devices.audio import FfmpegAudioRecorder

    # Create a tiny executable script that mimics ffmpeg failing to open a bad device
    fake_ffmpeg = tmp_path / "fake_ffmpeg"
    fake_ffmpeg.write_text(
        f"#!{sys.executable}\nimport sys\nsys.stderr.write('Unknown audio device :99\\n')\nsys.exit(1)\n",
        encoding="utf-8",
    )
    fake_ffmpeg.chmod(0o755)

    with pytest.raises(RuntimeError, match="Unknown audio device :99"):
        FfmpegAudioRecorder(":99", input_format="avfoundation", ffmpeg_bin=str(fake_ffmpeg))


def test_ios_usb_audio_recorder_streams_pcm_from_helper(tmp_path: Path) -> None:
    import sys

    from autocruise.devices.audio import IosUsbAudioRecorder

    sine = _make_sine_pcm16(amplitude=0.25, duration_sec=0.25, sample_rate=16000, channels=1)
    pcm_file = tmp_path / "sample.pcm"
    pcm_file.write_bytes(sine)

    fake_helper = tmp_path / "fake_ios_audio"
    fake_helper.write_text(
        f"#!{sys.executable}\n"
        "import sys, time\n"
        f"data = open({str(pcm_file)!r}, 'rb').read()\n"
        "sys.stdout.buffer.write(data)\n"
        "sys.stdout.buffer.flush()\n"
        "time.sleep(5)\n",
        encoding="utf-8",
    )
    fake_helper.chmod(0o755)

    with IosUsbAudioRecorder("iPhone", helper_bin=fake_helper) as rec:
        snap = rec.snapshot(window_ms=250)
        assert snap.metrics.active is True
        assert snap.metrics.sample_rate == 16000
        assert len(snap.pcm_bytes) >= 3200


def test_layer2_audio_clip_persistence_policies_and_fail_capture(tmp_path: Path) -> None:
    import wave

    from autocruise.ai.router import Router, RouterConfig
    from autocruise.devices.audio import StaticAudioSource

    pcm_active = _make_sine_pcm16(amplitude=0.25, duration_sec=0.2, sample_rate=16000, channels=1)
    pcm_silent = b"\x00\x00" * 3200
    snap_active = StaticAudioSource(pcm_active, sample_rate=16000, channels=1).snapshot()
    snap_silent = StaticAudioSource(pcm_silent, sample_rate=16000, channels=1).snapshot()

    class _FakeRein:
        def __init__(self, obs: Observation) -> None:
            self._obs = obs

        def observe(self, device: DeviceInfo, step: int) -> Observation:
            return self._obs.model_copy(update={"step": step})

        def act(self, device: DeviceInfo, action: Action, elements: list[Element]):
            return None

    dev = DeviceInfo(serial="ios-1", platform="ios", screen_width=393.0, screen_height=852.0)

    # 1. Failing audio_check under on_fail (default) -> emits failing step & saves audio/0001.wav
    obs_silent = Observation(
        step=1,
        current_app="com.example.myapp",
        elements=[Element(index=0, role="text", text="Now Playing")],
        screenshot_bytes=b"JPG",
        audio=snap_silent.metrics,
        audio_pcm_bytes=snap_silent.pcm_bytes,
    )
    sc_fail = Scenario(
        name="audio-fail-clip",
        app="com.example.myapp",
        steps=[
            ScenarioStep(
                action="assert",
                intent="音声が出ていること",
                expect=ScreenExpect(
                    audio_check=AudioCheckConfig(expect_active=True),
                ),
            )
        ],
    )
    writer_fail = TraceWriter(tmp_path / "run_fail", audio_save_clips="on_fail")
    res_fail = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc_fail, dev, _FakeRein(obs_silent), activate_app=False, trace_writer=writer_fail
    )
    assert res_fail.succeeded is False
    fail_steps = load_trace_steps(writer_fail.trace_path)
    assert len(fail_steps) == 1
    assert fail_steps[0].audio is not None
    assert fail_steps[0].audio.clip_path == "audio/0001.wav"
    clip_file = writer_fail.run_dir / "audio/0001.wav"
    assert clip_file.is_file()
    with wave.open(str(clip_file), "rb") as wf:
        assert wf.getframerate() == 16000
        assert wf.getnchannels() == 1

    # 2. Passing audio_check with explicit save_clip=True -> saves clip even on PASS
    obs_active = Observation(
        step=1,
        current_app="com.example.myapp",
        elements=[Element(index=0, role="text", text="Now Playing")],
        screenshot_bytes=b"JPG",
        audio=snap_active.metrics,
        audio_pcm_bytes=snap_active.pcm_bytes,
    )
    sc_pass_clip = Scenario(
        name="audio-pass-explicit-clip",
        app="com.example.myapp",
        steps=[
            ScenarioStep(
                action="assert",
                intent="音声クリップを明示保存",
                expect=ScreenExpect(
                    audio_check=AudioCheckConfig(expect_active=True, save_clip=True),
                ),
            )
        ],
    )
    writer_explicit = TraceWriter(tmp_path / "run_explicit", audio_save_clips="on_fail")
    res_ok = Replayer(ReplayConfig(fallback="none")).replay_scenario(
        sc_pass_clip, dev, _FakeRein(obs_active), activate_app=False, trace_writer=writer_explicit
    )
    assert res_ok.succeeded is True
    ok_steps = load_trace_steps(writer_explicit.trace_path)
    assert ok_steps[0].audio is not None
    assert ok_steps[0].audio.clip_path == "audio/0001.wav"

    # 3. Router (`run` mode) also persists audio telemetry & respects audio_save_clips="always"
    class _FakeS2:
        def decide(self, goal, obs, history, s1_hint=None):
            return Action(kind="done", reason="ok")

    writer_router = TraceWriter(tmp_path / "run_router", audio_save_clips="always")
    r_res = Router(RouterConfig(mode="s2-only", max_steps=1)).run(
        "check audio", dev, _FakeRein(obs_active), system2=_FakeS2(), trace_writer=writer_router
    )
    assert r_res.succeeded is True
    r_steps = load_trace_steps(writer_router.trace_path)
    assert r_steps[0].audio is not None
    assert r_steps[0].audio.active is True
    assert r_steps[0].audio.clip_path == "audio/0001.wav"
    assert (writer_router.run_dir / "audio/0001.wav").is_file()


def test_studio_serves_audio_clip_endpoint(tmp_path: Path) -> None:
    from fastapi.testclient import TestClient

    from autocruise.studio import StudioSettings, create_app

    runs_dir = tmp_path / "runs"
    clip_path = runs_dir / "run_a" / "audio" / "0001.wav"
    clip_path.parent.mkdir(parents=True, exist_ok=True)
    clip_path.write_bytes(b"RIFFdemo")

    app = create_app(
        StudioSettings(
            workspace_dir=tmp_path,
            runs_dir=runs_dir,
            scenarios_dir=tmp_path / "scenarios",
        )
    )
    client = TestClient(app)

    r_ok = client.get("/api/runs/run_a/audio/0001.wav")
    assert r_ok.status_code == 200
    assert r_ok.headers["content-type"].startswith("audio/wav")
    assert r_ok.content == b"RIFFdemo"

    r_missing = client.get("/api/runs/run_a/audio/9999.wav")
    assert r_missing.status_code == 404
