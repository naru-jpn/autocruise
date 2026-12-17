"""Deliver the demo's JPEG frames without a video encoder or USB provider."""

import json
import secrets
from time import monotonic, time

import anyio
from fastapi.responses import StreamingResponse

from ..errors import Problem
from ..services.inspector import Snapshot
from .controls import Frames


def library_preview(viewer, inputs, validate, release, grant):
    async def frames():
        stream = secrets.token_hex(16)
        previous = None
        try:
            with inputs.leases.condition:
                viewer.frames = Frames(stream=stream, config=1, size=(780, 1520))
            while not viewer.stopped:
                validate()
                obs = await anyio.to_thread.run_sync(viewer.library.observe, viewer.device, 1)
                image = obs.screenshot_bytes
                screen = None
                if previous is not image:
                    snapshot = Snapshot(viewer.device, obs, time())
                    key = secrets.token_hex(16)
                    screen = snapshot.screen("device", key).model_dump()
                    viewer.evidence.append(snapshot.evidence(key, grant))
                with inputs.leases.condition:
                    validate()
                    frames = viewer.frames
                    frames.packet += 1
                    frames.recent.append((frames.packet, monotonic()))
                    frame = {
                        "stream": stream,
                        "config": 1,
                        "packet": frames.packet,
                        "width": 780,
                        "height": 1520,
                    }
                yield json.dumps({"frame": frame, "screen": screen}) + "\n"
                previous = image
                await anyio.sleep(0.1)
        except Problem:
            return
        finally:
            with inputs.leases.condition:
                inputs.release(viewer)
                viewer.frames = Frames()
                release()

    return StreamingResponse(
        frames(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"}
    )
