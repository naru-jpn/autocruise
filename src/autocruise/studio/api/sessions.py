"""Session commands and authenticated, resumable server-sent events."""

import asyncio
from time import monotonic
from typing import Literal

from fastapi import APIRouter, Query, Response
from fastapi.responses import StreamingResponse

from ..schemas import Command, ReviewStep, SessionSnapshot, StartSession
from ..services.inspector import Screen
from ..services.sessions import TERMINAL, Sessions


async def stream(item, cursor):
    heartbeat = monotonic()
    while True:
        batch, latest = item.since(cursor)
        if batch is None:
            yield f"id: {latest.seq}\nevent: reset\ndata: {latest.model_dump_json()}\n\n"
        else:
            for event in batch:
                yield f"id: {event.seq}\ndata: {event.model_dump_json()}\n\n"
        cursor = latest.seq
        if latest.state in TERMINAL:
            break
        if monotonic() - heartbeat > 15:
            yield ": keepalive\n\n"
            heartbeat = monotonic()
        await asyncio.sleep(0.04)


def register(router: APIRouter, sessions: Sessions):
    @router.post("/sessions", status_code=202)
    def start(body: StartSession) -> SessionSnapshot:
        return sessions.start(body)

    @router.get("/sessions")
    def recent() -> list[SessionSnapshot]:
        return sessions.recent()

    @router.get("/sessions/{session_id}")
    def session(session_id: str) -> SessionSnapshot:
        return sessions.get(session_id).snapshot()

    @router.post("/sessions/{session_id}/observations")
    def inspect(session_id: str) -> SessionSnapshot:
        return sessions.get(session_id).inspect()

    @router.get("/sessions/{session_id}/observations/{number}", response_class=Response)
    def frame(session_id: str, number: int):
        return image_response(*sessions.get(session_id).frame(number))

    @router.get(
        "/sessions/{session_id}/steps/{index}/frame",
        response_class=Response,
        responses={
            200: {"content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}}}
        },
    )
    def step_frame(
        session_id: str,
        index: int,
        side: Literal["before", "after", "last"] = "before",
        attempt: int | None = None,
    ):
        return image_response(*sessions.get(session_id).step_frame(index, side, attempt))

    @router.get("/sessions/{session_id}/steps/{index}")
    def review_step(session_id: str, index: int) -> ReviewStep:
        item = sessions.get(session_id)
        with item.condition:
            return item.review.describe(index)

    def image_response(image, media):
        return Response(
            image,
            media_type=media
            if media in {"image/jpeg", "image/png", "image/webp"}
            else "application/octet-stream",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    @router.get("/sessions/{session_id}/observations/{number}/screen")
    def screen(session_id: str, number: int) -> Screen:
        capture = sessions.get(session_id).observation(number)
        return capture.screen("session", f"{session_id}-{number}")

    @router.post("/sessions/{session_id}/{command}")
    def control(session_id: str, command: Command) -> SessionSnapshot:
        return sessions.get(session_id).command(command)

    @router.get(
        "/sessions/{session_id}/events",
        response_class=StreamingResponse,
        responses={200: {"content": {"text/event-stream": {}}}},
    )
    async def events(session_id: str, after: int = Query(0, ge=0)):
        return StreamingResponse(
            stream(sessions.get(session_id), after),
            media_type="text/event-stream",
            headers={"X-Accel-Buffering": "no"},
        )
