"""Platform-neutral capture contracts. Importing this package starts no capture."""

from .android import AndroidCaptureProvider
from .events import AudioChunk, AudioEvent, StreamEnded, VideoConfiguration, VideoEvent, VideoPacket
from .ios import IosCaptureProvider
from .provider import CapturePlan, CaptureProvider, PreparedCapture
from .session import CaptureSession, open_capture
from .streams import AudioStream, CaptureError, CaptureNotReady, VideoStream

__all__ = [
    "AndroidCaptureProvider",
    "AudioChunk",
    "AudioEvent",
    "AudioStream",
    "CaptureError",
    "CaptureNotReady",
    "CapturePlan",
    "CaptureProvider",
    "CaptureSession",
    "IosCaptureProvider",
    "PreparedCapture",
    "StreamEnded",
    "VideoConfiguration",
    "VideoEvent",
    "VideoPacket",
    "VideoStream",
    "open_capture",
]
