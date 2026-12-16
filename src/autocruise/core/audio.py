"""PCM defaults and WAV serialization shared by observations and evidence."""

import io
import wave

DEFAULT_AUDIO_SAMPLE_RATE = 16000
DEFAULT_AUDIO_CHANNELS = 1


def encode_wav_pcm16(
    pcm_bytes: bytes,
    *,
    sample_rate: int = DEFAULT_AUDIO_SAMPLE_RATE,
    channels: int = DEFAULT_AUDIO_CHANNELS,
) -> bytes:
    """Wrap raw signed 16-bit little-endian PCM bytes in a standard WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(max(1, channels))
        wf.setsampwidth(2)
        wf.setframerate(max(1, sample_rate))
        wf.writeframes(pcm_bytes)
    return buf.getvalue()
