"""Private, project-scoped recovery checkpoints. These are never execution inputs."""

import hashlib
import os
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from typing import Annotated, Literal

from pydantic import BaseModel, Field

from autocruise.scenarios.spec import Swipe

from ..errors import Problem
from .documents import Documents

Key = Annotated[str, Field(pattern="^[0-9a-f-]{36}$")]


class ReviewItem(BaseModel, extra="forbid"):
    key: Key
    at: int = Field(ge=0)
    reason: Literal["unknown", "missing", "ambiguous", "stale", "unmatched", "position"]
    x: int = Field(ge=0)
    y: int = Field(ge=0)
    swipe: Swipe | None = None


class Checkpoint(BaseModel, extra="forbid"):
    version: Literal[1]
    path: str
    revision: str
    source: str = Field(max_length=4_000_000)
    pending: list[ReviewItem] = Field(max_length=10000)
    key: Key


class RecordingWrite(BaseModel, extra="forbid"):
    path: str
    previous: Key | None
    draft: Checkpoint | None


class Recovery(BaseModel):
    draft: Checkpoint | None


def storage_error():
    return Problem(503, "storage_error", "Recording recovery storage unavailable. Check local storage.")


class Recordings:
    def __init__(self, settings):
        self.documents = Documents(settings)
        home = Path.home()
        if sys.platform == "darwin":
            base = home / "Library/Application Support"
        elif os.name == "nt":
            base = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        else:
            base = Path(os.environ.get("XDG_STATE_HOME", home / ".local/state"))
        self.directory = (
            base / "autocruise/studio/drafts" / hashlib.sha256(os.fsencode(self.documents.root)).hexdigest()
        )
        self.lock = Lock()

    def location(self, name):
        _, kind = self.documents.resolve(name, self.documents.config())
        if kind != "scenario":
            raise Problem(422, "invalid_request", "Record into a scenario.")
        return self.directory / (hashlib.sha256(name.encode()).hexdigest() + ".json")

    def read(self, name):
        path = self.location(name)
        try:
            draft = Checkpoint.model_validate_json(path.read_bytes())
            if draft.path != name:
                raise storage_error()
            return draft
        except FileNotFoundError:
            return None
        except (OSError, ValueError) as exc:
            raise storage_error() from exc

    def unsaved(self) -> list[str]:
        names = []
        for path in self.directory.glob("*.json"):
            try:
                draft = Checkpoint.model_validate_json(path.read_bytes())
                if not draft.revision and path == self.location(draft.path):
                    names.append(draft.path)
            except (ValueError, OSError, Problem):
                continue
        return sorted(names)

    def write(self, request: RecordingWrite):
        with self.lock:
            path = self.location(request.path)
            old = self.read(request.path)
            if (old.key if old else None) != request.previous:
                raise Problem(409, "document_conflict", "Recording changed in another tab. Reopen the draft.")
            draft = request.draft
            if draft and (draft.path != request.path or draft.key == request.previous):
                raise Problem(422, "invalid_request", "Invalid checkpoint.")
            temp = None
            try:
                if not draft:
                    path.unlink(missing_ok=True)
                    return
                path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
                with NamedTemporaryFile(dir=path.parent, delete=False) as f:
                    temp = Path(f.name)
                    f.write(draft.model_dump_json(by_alias=True).encode())
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(temp, path)
            except OSError as exc:
                raise storage_error() from exc
            finally:
                if temp:
                    temp.unlink(missing_ok=True)
