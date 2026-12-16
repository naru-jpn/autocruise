"""Persist trace records, frames and run metadata."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from autocruise.core.models import Frame, RunResult, TraceStep

AudioClipPolicy = Literal["on_fail", "always", "never"]


def _round_frames(step: TraceStep) -> TraceStep:
    """Round element frame coordinates to 1 decimal place for compact trace storage."""
    if not step.elements:
        return step
    rounded = []
    changed = False
    for el in step.elements:
        if el.frame is not None:
            f = el.frame
            nf = Frame(
                x=round(f.x, 1),
                y=round(f.y, 1),
                width=round(f.width, 1),
                height=round(f.height, 1),
            )
            if nf != f:
                rounded.append(el.model_copy(update={"frame": nf}))
                changed = True
                continue
        rounded.append(el)
    return step.model_copy(update={"elements": rounded}) if changed else step


class TraceWriter:
    """Writes per-step screenshots (`frames/NNNN.jpg`), optional audio clips, and `trace.jsonl`."""

    def __init__(
        self,
        run_dir: Path,
        *,
        audio_save_clips: AudioClipPolicy = "on_fail",
    ) -> None:
        self.run_dir = Path(run_dir)
        self.frames_dir = self.run_dir / "frames"
        self.audio_dir = self.run_dir / "audio"
        self.trace_path = self.run_dir / "trace.jsonl"
        self.meta_path = self.run_dir / "meta.json"
        self.audio_save_clips: AudioClipPolicy = audio_save_clips
        self.frames_dir.mkdir(parents=True, exist_ok=True)

    def write_step(
        self,
        step: TraceStep,
        screenshot_bytes: bytes,
        *,
        audio_wav_bytes: bytes = b"",
        save_audio_clip: bool = False,
    ) -> TraceStep:
        frame_path = self.run_dir / step.image
        frame_path.parent.mkdir(parents=True, exist_ok=True)
        frame_path.write_bytes(screenshot_bytes)

        should_save_clip = (
            bool(audio_wav_bytes)
            and step.audio is not None
            and (
                self.audio_save_clips == "always"
                or (self.audio_save_clips == "on_fail" and (save_audio_clip or step.action_error is not None))
            )
        )
        if should_save_clip and step.audio is not None:
            clip_rel = f"audio/{step.step:04d}.wav"
            clip_path = self.run_dir / clip_rel
            clip_path.parent.mkdir(parents=True, exist_ok=True)
            clip_path.write_bytes(audio_wav_bytes)
            step = step.model_copy(update={"audio": step.audio.model_copy(update={"clip_path": clip_rel})})

        persisted = _round_frames(step)
        with self.trace_path.open("a", encoding="utf-8") as f:
            f.write(persisted.model_dump_json(exclude_defaults=True, exclude_none=True) + "\n")
        return persisted

    def write_meta(self, result: RunResult) -> None:
        self.meta_path.write_text(
            result.model_dump_json(indent=2) + "\n",
            encoding="utf-8",
        )
