"""One Studio execution owns one replay thread, device lease and ordered journal."""

import json
import logging
from collections import deque
from concurrent.futures import Future
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread, Timer
from time import time
from uuid import uuid4

from fastapi import HTTPException

from autocruise.devices.rein import ReinError
from autocruise.execution.control import ExecutionCancelled, ExecutionControl
from autocruise.execution.interruptions import ReadinessError, preflight
from autocruise.execution.runner import Connection, Runner, RunRequest
from autocruise.scenarios import documents
from autocruise.scenarios.loader import load_scenario

from ..errors import Problem
from ..schemas import Command, SessionEvent, SessionSnapshot, StartSession
from .capture import CaptureCoordinator, PlatformMismatch
from .documents import INVALID, Documents, check_root, revision
from .inspector import Snapshot
from .review import Review, tap_marker

TERMINAL = {"error", "completed", "stopped"}
HISTORY = 512
logger = logging.getLogger(__name__)


def conflict():
    return Problem(409, "session_conflict", "The session changed. Refresh its state.")


class Execution(ExecutionControl):
    def __init__(self, request, scenario, profile, source_hash, sensitive):
        super().__init__(pause_first=request.mode == "debug")
        self.single = request.mode == "step"
        self.parents = [s.parent_position for s in scenario.steps]
        self.identity = {
            "path": request.path,
            "revision": request.revision,
            "source_hash": source_hash,
            "profile": profile,
            "step_count": len(set(self.parents)),
            "evidence_suppressed": sensitive,
        }
        self.events = deque(maxlen=HISTORY)
        self.review = Review()
        self.demo = False
        self.expiry: Timer | None = None
        self.capture = None
        self.refresh = None
        self.log = None
        self.thread: Thread
        self.requested: str | None = None
        self.latest = SessionEvent(
            session_id=uuid4().hex,
            seq=0,
            timestamp=time(),
            kind="session.created",
            state="created",
            debug=request.mode != "run",
            intervened=False,
            run_id=None,
            attempt=0,
            serial=None,
            index=None,
            parent_index=None,
            observation=0,
            result=None,
            error=None,
        )
        self.record("session.created")

    def event(self, kind, **changes):
        """Called under the control lock. No client I/O and no trace payloads."""
        return SessionEvent(
            **{
                **self.latest.model_dump(),
                **changes,
                "kind": kind,
                "seq": self.latest.seq + 1,
                "timestamp": time(),
            }
        )

    def record(self, kind, **changes):
        event = self.event(kind, **changes)
        if self.log:
            self.log.write(event.model_dump_json() + "\n")
        self.latest = event
        self.events.append(event)

    def emit(self, kind, *, index=None, run_id=None):
        with self.condition:
            self.check()
            changes = {}
            if kind == "run.started":
                self.review = Review()
                changes.update(
                    run_id=run_id,
                    attempt=self.latest.attempt + 1,
                    index=None,
                    parent_index=None,
                    completed_steps=0,
                    recovered_steps=(),
                    failed_step=None,
                )
            if index is not None:
                parent = self.parents[index]
                changes.update(index=index, parent_index=parent)
                if kind == "action.started":
                    self.review.changed = True
                if kind == "step.recovered" and parent not in self.latest.recovered_steps:
                    changes["recovered_steps"] = (*self.latest.recovered_steps, parent)
                if kind == "step.failed":
                    changes["failed_step"] = parent
                    self.review.finish(parent, True)
                elif kind in {"step.passed", "step.recovered"} and (
                    index + 1 == len(self.parents) or self.parents[index + 1] != parent
                ):
                    changes["completed_steps"] = parent + 1
                    self.review.finish(parent, False)
            if kind == "session.paused":
                changes.update(state="paused")
            if kind == "observation.available":
                changes.update(observation=self.latest.observation + 1)
            self.record(kind, **changes)

    def observed(self, observation, index):
        with self.condition:
            self.check()
            if observation is not None and not self.identity["evidence_suppressed"]:
                self.capture = Snapshot(self.device, observation, time())
                self.review.observe(
                    self.parents[index] if index is not None else None, observation, self.paused
                )
            self.emit("observation.available", index=index)

    def traced(self, index, trace, observation):
        with self.condition:
            if index is None or trace.handler or trace.action_error or self.identity["evidence_suppressed"]:
                return
            parent = self.parents[index]
            frame = self.review.frames.get((parent, "before"))
            if frame and frame[0] is observation.screenshot_bytes:
                self.review.steps[parent].marker = tap_marker(trace.decision.action, observation)

    def final_preview(self, observe):
        if self.single and self.review.pending is not None and not self.cancelled.is_set():
            try:
                obs = observe()
            except ReinError:
                return
            with self.condition:
                self.review.observe(None, obs, True)

    def forget(self):
        with self.condition:
            if self.expiry:
                self.expiry.cancel()
                self.expiry = None
            self.review = Review()

    def step_frame(self, index, side="before", attempt=None):
        with self.condition:
            frame = self.review.frames.get((index, side))
            if (
                self.latest.state in {"stopped", "error"}
                or not frame
                or (attempt is not None and attempt != self.latest.attempt)
            ):
                raise Problem(404, "not_found", "Step image unavailable.")
            return frame

    def observation(self, number):
        with self.condition:
            if not self.capture or number != self.latest.observation or self.latest.state in TERMINAL:
                raise Problem(404, "not_found", "Observation unavailable.")
            return self.capture

    def frame(self, number):
        obs = self.observation(number).observation
        return obs.screenshot_bytes, obs.image_media_type

    def inspect(self):
        with self.condition:
            if self.identity["evidence_suppressed"]:
                raise Problem(403, "forbidden", "Evidence is disabled for this scenario.")
            if self.latest.state != "paused" or self.refresh:
                raise conflict()
            self.refresh = request = Future()
            self.condition.notify_all()
        return request.result()

    def wait_for_resume(self, observe):
        # Only the replay thread touches the driver. A preview bypasses interception,
        # evidence capture and timing. Resume always takes its own fresh observation.
        while True:
            with self.condition:
                self.condition.wait_for(lambda: self.refresh or not self.paused or self.cancelled.is_set())
                if not self.refresh:
                    self.check()
                    return
                request = self.refresh
            try:
                self.check()
                self.observed(observe(), self.latest.index)
                request.set_result(self.snapshot())
            except ReinError:
                request.set_exception(Problem(500, "internal_error", "Could not observe the device."))
            finally:
                with self.condition:
                    if not request.done():
                        request.set_exception(conflict())
                    self.refresh = None

    def snapshot(self):
        with self.condition:
            return SessionSnapshot(**self.identity, latest=self.latest)

    def since(self, seq):
        with self.condition:
            if seq == self.latest.seq:
                return [], self.latest
            if seq < self.events[0].seq - 1 or seq > self.latest.seq:
                return None, self.latest
            return [event for event in self.events if event.seq > seq], self.latest

    def intervene(self):
        """Future manual device commands must call this before dispatch, even if they fail."""
        with self.condition:
            if self.latest.state != "paused" or self.refresh:
                raise conflict()
            self.capture = None
            self.review = Review()
            self.record("manual.intervention", intervened=True, debug=True)
            if self.log:
                self.log.flush()

    def command(self, command: Command):
        with self.condition:
            state = self.latest.state
            if command == "stop" and state not in TERMINAL | {"stopping"}:
                self.stop()
                self.record("session.stopping", state="stopping")
            elif command == "pause" and state in {"running", "preparing"}:
                self.pause()
                self.record("session.pausing", state="pausing")
            elif state == "paused" and not self.refresh and command in {"step", "resume"}:
                single = command == "step"
                self.resume(single=single)
                if single:
                    self.record("session.stepping", state="stepping", debug=True)
                else:
                    self.record("session.resumed", state="running")
            else:
                raise conflict()
            return self.snapshot()

    def execute(self, runner, scenario, binding, folder):
        sensitive = self.identity["evidence_suppressed"]
        temp = None
        failure = "execution_error"
        try:
            self.check()
            temp = TemporaryDirectory(dir=folder.parent, prefix=".studio-")
            stage = Path(temp.name)
            with self.condition:
                if not sensitive:
                    self.log = (stage / "events.jsonl").open("w", encoding="utf-8")
                    for event in self.events:
                        self.log.write(event.model_dump_json() + "\n")
            failure = "device_unavailable"
            with runner.replay_session(app=scenario.app, binding=binding) as session:
                failure = "execution_error"
                serial = session.device.serial
                self.device = session.device
                with self.condition:
                    self.check()
                    state = "stepping" if self.single else "pausing" if self.pause_pending else "running"
                    self.record("session.started", state=state, serial=serial)
                request = RunRequest(
                    scenario,
                    scenario.name,
                    output_dir=None if sensitive or self.latest.debug else stage,
                    retries=runner.project.retries,
                    run_id="studio-" + self.latest.session_id,
                )
                result = runner.run(request, session, control=self)
            with self.condition:
                self.check()
                final = self.event(
                    "session.completed",
                    state="completed",
                    result=result.status,
                    failure_code=result.failure.code if result.failure and not sensitive else None,
                )
                if not sensitive:
                    self.publish(stage, folder, final)
                self.latest = final
                self.events.append(final)
        except Exception as exc:  # noqa: BLE001 - a worker must always signal termination
            with self.condition:
                if isinstance(exc, PlatformMismatch):
                    failure = "platform_mismatch"
                cancelled = self.cancelled.is_set() or isinstance(exc, ExecutionCancelled)
                busy = isinstance(exc, HTTPException) and exc.status_code == 409
                if not cancelled and not busy:
                    logger.error("Studio execution failed (%s)", type(exc).__name__)
                if cancelled:
                    final = self.event("session.stopped", state="stopped")
                else:
                    final = self.event(
                        "session.error", state="error", error="device_busy" if busy else failure
                    )
                self.latest = final
                self.events.append(final)
                if self.log:
                    try:
                        self.archive(folder, final)
                    except OSError:
                        logger.error("Could not archive session events")
        finally:
            with self.condition:
                self.capture = None
                if self.latest.state != "completed":
                    self.review = Review()
                elif not self.demo and self.review.frames:
                    self.expiry = Timer(300, self.forget)
                    self.expiry.daemon = True
                    self.expiry.start()
            self.baselines.clear()
            try:
                self.close_log()
            finally:
                if temp:
                    temp.cleanup()

    def close_log(self):
        log, self.log = self.log, None
        if log:
            log.close()

    def archive(self, folder, final):
        # Incomplete and debug sessions keep metadata only, outside quality discovery.
        path = Path(self.log.name)
        self.log.write(final.model_dump_json() + "\n")
        self.close_log()
        archive = folder.parent / ".studio-debug"
        if archive.is_symlink() or archive == folder:
            raise OSError("Invalid debug directory")
        archive.mkdir(mode=0o700, exist_ok=True)
        path.rename(archive / (self.latest.session_id + ".jsonl"))

    def publish(self, stage, folder, final):
        if final.debug:
            self.archive(folder, final)
            return
        # Publish the entire retry group at once, including metadata-only attempts.
        target = folder / final.session_id
        for meta in stage.glob("*/meta.json"):
            data = json.loads(meta.read_text(encoding="utf-8"))
            for attempt in [data, *data.get("previous_attempts", [])]:
                if attempt.get("trace_path"):
                    attempt["trace_path"] = str(target / Path(attempt["trace_path"]).relative_to(stage))
            meta.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        snapshot = SessionSnapshot(**self.identity, latest=final)
        (stage / "session.json").write_text(snapshot.model_dump_json(), encoding="utf-8")
        self.publish_baselines()
        self.log.write(final.model_dump_json() + "\n")
        self.close_log()
        stage.rename(target)


class Sessions:
    def __init__(self, docs: Documents, capture: CaptureCoordinator):
        self.docs = docs
        self.capture = capture
        self.closed = False
        self.lock = Lock()
        self.items: dict[str, Execution] = {}

    def get(self, session_id):
        with self.lock:
            if session_id not in self.items:
                raise Problem(404, "not_found", "Session unavailable.")
            return self.items[session_id]

    def recent(self):
        with self.lock:
            items = list(reversed(self.items.values()))
        return [item.snapshot() for item in items]

    def close(self):
        with self.lock:
            self.closed = True
            items = list(self.items.values())
        for item in items:
            item.stop()
        try:
            self.capture.close()
        finally:
            for item in items:
                item.thread.join()
                item.forget()

    def start(self, request: StartSession):
        settings = self.docs.settings
        root = self.docs.root
        if request.mode == "run" and request.source is not None:
            raise Problem(422, "invalid_request", "Save the scenario or start a debug session.")
        folder = check_root(root, settings.runs_dir)
        if (root / "autocruise.toml").is_symlink():
            raise Problem(403, "forbidden", "Invalid project manifest.")
        connection = Connection(
            serial=request.serial,
            rein_token=settings.rein_token,
            rein_url=None
            if request.profile or settings.rein_url == "http://127.0.0.1:7200"
            else settings.rein_url,
            weigh_url=None
            if request.profile or settings.weigh_url == "http://127.0.0.1:8000"
            else settings.weigh_url,
        )
        try:
            runner = Runner.from_project(root, connection, profile=request.profile)
            cfg = runner.project
            if cfg.demo != settings.demo:
                raise Problem(
                    409, "document_invalid", "Restart Studio after changing the project device mode."
                )
            check_root(root, root / cfg.baselines_dir)
            path, kind = self.docs.resolve(request.path, cfg)
            if kind != "scenario":
                raise Problem(422, "invalid_request", "Select a scenario.")
            raw = self.docs.contents(path, request.path)
            if revision(raw) != request.revision:
                raise Problem(412, "document_conflict", "The scenario changed on disk.")
            source = request.source if request.source is not None else raw.decode()
            scenario = load_scenario(path, data=documents.parse(source, path), root=root, config=cfg)
            sensitive = preflight(scenario, runner.policy)
            item = Execution(request, scenario, cfg.profile, revision(source.encode()), sensitive)
            binding = self.capture.binding(
                runner, scenario, sensitive=sensitive, execution=item.latest.session_id, check=item.check
            )
        except ReadinessError as exc:
            raise Problem(422, "document_invalid", str(exc).replace(str(root) + "/", "")) from exc
        except INVALID as exc:
            raise Problem(
                422, "document_invalid", "Check the scenario, project settings and required secrets."
            ) from exc
        with self.lock:
            if self.closed:
                raise conflict()
            active = [x for x in self.items.values() if x.latest.state not in TERMINAL]
            serial = request.serial or cfg.serial
            if any(serial == x.requested or (serial and serial == x.latest.serial) for x in active):
                raise Problem(409, "device_busy", "Device is already in use.")
            if len(active) >= 8:
                raise conflict()
            item.demo = cfg.demo
            for previous in self.items.values():
                with previous.condition:
                    if previous.latest.state in TERMINAL:
                        previous.forget()
            item.requested = serial
            while len(self.items) >= 32:
                del self.items[next(k for k, v in self.items.items() if v.latest.state in TERMINAL)]
            item.record("session.preparing", state="preparing")
            self.items[item.latest.session_id] = item
            # The browser releases its selection as soon as it sees "preparing".
            # Retain the live iOS source before publishing that transition.
            finish = self.capture.retain_preview(serial if not sensitive else None, item.latest.session_id)

            def execute():
                try:
                    item.execute(runner, scenario, binding, folder)
                finally:
                    finish()

            item.thread = Thread(target=execute, daemon=True)
            try:
                item.thread.start()
            except BaseException:
                finish()
                del self.items[item.latest.session_id]
                raise
        return item.snapshot()
