"""Versioned internal API, mounted independently of the legacy routes."""

import secrets
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI, Header, Query, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from autocruise.scenarios.locators import Candidate, suggest
from autocruise.tools.runtime import is_managed

from ..errors import Problem, install_errors
from ..schemas import (
    Analysis,
    ApiError,
    Bootstrap,
    Create,
    Document,
    Draft,
    Entry,
    ProjectInfo,
    RecordedRun,
    RunPage,
    Write,
)
from ..services.capture import CaptureCoordinator
from ..services.discovery import DeviceChoice, choices
from ..services.documents import Documents
from ..services.inspector import Inspector, LocatorRequest
from ..services.runs import list_runs, recorded_image, recorded_run
from ..services.sessions import Sessions
from ..state import StudioContext, StudioSettings
from . import ios_setup, previews
from .sessions import register


def create_api(settings: StudioSettings, coordinator: CaptureCoordinator | None = None) -> FastAPI:
    app = FastAPI(title="autocruise Studio", version="1", docs_url=None, redoc_url=None)
    install_errors(app)
    token = secrets.token_urlsafe(32)
    docs = Documents(settings)
    bearer = HTTPBearer(auto_error=False)

    def authorize(auth: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]):
        if not auth or not secrets.compare_digest(auth.credentials.encode(), token.encode()):
            raise Problem(401, "unauthorized", "Reconnect to Studio.")

    errors = {code: {"model": ApiError} for code in (401, 403, 404, 409, 412, 422, 500, 502)}
    # Python's HTTPStatus phrase differs between 3.12 and 3.14. Keep OpenAPI reproducible.
    errors[422] = {"model": ApiError, "description": "Unprocessable Content"}

    @app.get("/bootstrap", responses=errors)
    def bootstrap(x_studio: Annotated[str, Header()]) -> Bootstrap:
        # A same-origin browser must explicitly request the ephemeral credential.
        if x_studio != "workbench":
            raise Problem(403, "forbidden", "Invalid Studio client.")
        return Bootstrap(token=token)

    router = APIRouter(dependencies=[Depends(authorize)], responses=errors)

    @router.get("/project")
    def project() -> ProjectInfo:
        return docs.project()

    @router.get("/project/tree")
    def tree() -> list[Entry]:
        return docs.tree()

    @router.post("/documents/create", status_code=201)
    def create_document(draft: Create) -> Document:
        return docs.create(draft.path, draft.source, allow_invalid=draft.allow_invalid)

    @router.get("/analysis/{path:path}")
    def analyze_saved(path: str) -> Analysis:
        doc = docs.read(path)
        return Analysis(**doc.model_dump())

    @router.post("/documents/validate")
    def validate(draft: Draft) -> Analysis:
        return docs.validate(draft.path, draft.source)

    etag = {200: {"headers": {"ETag": {"schema": {"type": "string"}}}}}

    @router.get("/documents/{path:path}", responses=etag)
    def read_document(path: str, response: Response) -> Document:
        doc = docs.read(path)
        response.headers["ETag"] = f'"{doc.revision}"'
        return doc

    @router.put(
        "/documents/{path:path}", responses={**etag, 412: {"model": ApiError}, 428: {"model": ApiError}}
    )
    def save_document(
        path: str, body: Write, response: Response, if_match: Annotated[str, Header()]
    ) -> Document:
        doc = docs.save(path, body.source, if_match, allow_invalid=body.allow_invalid)
        response.headers["ETag"] = f'"{doc.revision}"'
        return doc

    @router.get("/runs")
    def runs(
        offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=100)] = 50
    ) -> RunPage:
        return list_runs(settings, offset, limit)

    @router.get("/runs/review")
    def review(run: str) -> RecordedRun:
        return recorded_run(settings, run)

    @router.get(
        "/runs/image",
        response_class=Response,
        responses={200: {"content": {"image/jpeg": {"schema": {"type": "string", "format": "binary"}}}}},
    )
    def image(run: str, image: str):
        return Response(
            recorded_image(settings, run, image),
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
        )

    coordinator = coordinator or StudioContext(settings).capture
    app.state.capture = coordinator
    inspector = Inspector(settings, coordinator.leases)

    @router.get("/devices", response_model_exclude_none=True)
    def devices(response: Response) -> list[DeviceChoice]:
        response.headers["Cache-Control"] = "no-store"
        found = inspector.devices()
        local = not settings.demo and is_managed("rein", settings.rein_url)
        return choices(found, local)

    @router.post("/locators")
    def locators(request: LocatorRequest) -> list[Candidate]:
        return suggest(request.selection(), request.elements)

    app.state.sessions = Sessions(docs, coordinator)
    register(router, app.state.sessions)
    ios_setup.register(router, inspector)
    previews.register(router, inspector, app.state.sessions)
    app.include_router(router)
    return app
