"""Shared execution entry points for the CLI and Studio."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from autocruise.ai.capabilities import ActionProvider, DecisionProvider, TriageProvider, VisionProvider
from autocruise.ai.providers.vision import create_system2
from autocruise.ai.providers.weigh import WeighClient
from autocruise.ai.registry import Registry, route
from autocruise.ai.router import Router, RouterConfig
from autocruise.ai.usage import Meter
from autocruise.core.ids import generate_run_id
from autocruise.core.models import Attempt, DeviceInfo, RunResult, TraceStep
from autocruise.devices.audio import AudioSource, open_audio_source
from autocruise.devices.driver import DeviceDriver
from autocruise.devices.rein import ReinClient
from autocruise.evidence.store import safe_resolve
from autocruise.evidence.trace import TraceWriter
from autocruise.execution.budget import Budget
from autocruise.execution.control import ExecutionControl
from autocruise.execution.events import EventSink
from autocruise.execution.failures import StopExecution
from autocruise.execution.interruptions import preflight
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.replay import Replayer
from autocruise.execution.retry import can_retry
from autocruise.project.config import AutocruiseConfig, load_config
from autocruise.project.workspace import resolve_project_paths
from autocruise.scenarios.models import Scenario
from autocruise.scenarios.spec import seconds


@dataclass(frozen=True, kw_only=True)
class Connection:
    serial: str | None = None
    app: str | None = None
    rein_url: str | None = None
    rein_token: str | None = field(default=None, repr=False)
    weigh_url: str | None = None
    weigh_model: str | None = None
    s2_provider: str | None = None
    s2_model: str | None = None
    s2_base_url: str | None = None
    audio_source: str | None = None
    audio_save_clips: str | None = None


@dataclass(frozen=True)
class RunRequest:
    source: Scenario | list[TraceStep]
    name: str
    variables: dict[str, str] | None = None
    output_dir: Path | None = None
    retries: int = 0
    run_id: str | None = None


@dataclass
class Session:
    rein: DeviceDriver
    device: DeviceInfo
    local: DecisionProvider | None
    action: ActionProvider | None
    vision: VisionProvider | None
    triage: TriageProvider | None
    meter: Meter


# Studio supplies the lifetime of the resolved device and its optional audio source.
MediaBinding = Callable[[ReinClient, DeviceInfo], AbstractContextManager[AudioSource | None]]


class Runner:
    def __init__(self, project: AutocruiseConfig, connection: Connection, policy: ReplayConfig):
        self.project = project
        self.connection = connection
        self.policy = policy

    @classmethod
    def from_project(
        cls,
        root: Path,
        connection: Connection,
        *,
        profile: str | None = None,
        policy: ReplayConfig | None = None,
    ) -> Runner:
        project = load_config(root / "autocruise.toml", profile=profile)
        paths = resolve_project_paths(root, project)
        overrides = policy.model_dump(exclude_unset=True) if policy else {}
        for name in ("limits", "quality"):
            overrides[name] = {**getattr(project, name).model_dump(), **overrides.get(name, {})}
        fallback = (
            project.ai.mode("recovery")
            if "recovery" in project.ai.model_fields_set
            else ("s1" if project.recovery == "local" else project.recovery)
        )
        verification = project.ai.verification
        checks = project.ai_assert
        if "verification" in project.ai.model_fields_set:
            checks = ("diff" if checks == "diff" else "on") if verification else "off"
        if not project.ai.enabled:
            fallback, checks = "none", "off"
        config = ReplayConfig.model_validate(
            {
                "read_only": project.read_only,
                "deny_words": project.deny_words,
                "ai_assert": checks,
                "step_wait_sec": seconds(project.timeout),
                "fallback": fallback,
                "baseline_dir": paths.baselines_dir,
                **overrides,
            }
        )
        config.read_only = project.read_only or config.read_only
        if config.read_only or not config.limits.allow:
            config.fallback = "none"
        return cls(project, connection, config)

    def routes(self, *, exploration=None, triage=False):
        if self.project.demo:
            if (
                exploration is not None
                or triage
                or self.policy.ai_assert != "off"
                or self.policy.fallback != "none"
            ):
                raise ValueError("Library supports deterministic replay only.")
            return {}
        if exploration is not None:
            roles = {"exploration": exploration}
        else:
            roles = {"recovery": self.policy.fallback}
            if self.policy.ai_assert != "off":
                roles["verification"] = "s2"
            if triage:
                roles["triage"] = "s2"
        return {role: route(self.project, self.connection, role, mode) for role, mode in roles.items()}

    @contextmanager
    def connect(
        self, routes, *, app=None, grid=False, binding: MediaBinding | None = None
    ) -> Iterator[Session]:
        c = self.connection
        with ExitStack() as stack:
            registry = Registry(self.project.ai, stack, WeighClient, create_system2)
            if self.project.demo:
                from autocruise.demo.library import Library

                demo = Library()
                device = demo.resolve_device(c.serial or self.project.serial)
                if binding is not None:
                    stack.enter_context(binding(demo, device))
                yield Session(demo, device, None, None, None, None, registry.meter)
                return
            clients = {}
            for role, items in routes.items():
                for name, provider in items:
                    slot = "decision" if provider.type == "weigh" else role
                    clients[slot] = registry.bind(role, name, provider)
            audio = (
                None
                if binding is not None
                else open_audio_source(c.audio_source or self.project.audio_source)
            )
            if audio is not None:
                stack.enter_context(audio)
            rein = stack.enter_context(
                ReinClient(
                    base_url=c.rein_url or self.project.rein_url,
                    token=c.rein_token,
                    app=c.app or app or self.project.app,
                    grid=grid,
                    audio=audio,
                )
            )
            device = rein.resolve_device(c.serial or self.project.serial)
            if binding is not None:
                borrowed = stack.enter_context(binding(rein, device))
                if borrowed is not None:
                    rein.bind_audio(borrowed)
                    stack.callback(rein.bind_audio, None)
            yield Session(
                rein,
                device,
                clients.get("decision"),
                clients.get("exploration") or clients.get("recovery"),
                clients.get("verification"),
                clients.get("triage"),
                registry.meter,
            )

    def writer(self, path: Path) -> TraceWriter:
        return TraceWriter(
            path, audio_save_clips=self.connection.audio_save_clips or self.project.audio_save_clips
        )

    def explore(
        self,
        goal: str,
        config: RouterConfig,
        *,
        runs_dir: Path,
        run_id: str | None,
        grid: bool | int,
        on_step: Callable[[TraceStep], None],
    ) -> RunResult:
        run_id = run_id or generate_run_id()
        mode = {"s1-only": "s1", "s2-only": "s2", "hybrid": "hybrid"}[config.mode]
        with self.connect(self.routes(exploration=mode), grid=grid) as session:
            writer = self.writer(safe_resolve(runs_dir, run_id))
            result = Router(config).run(
                goal,
                session.device,
                session.rein,
                system1=session.local,
                system2=session.action,
                trace_writer=writer,
                run_id=run_id,
                on_step=on_step,
            )
            result.ai = session.meter.usage
            result.metrics.remote_calls = result.ai.remote_calls
            result.metrics.weigh_calls = session.meter.weigh_calls
            writer.write_meta(result)
            return result

    @contextmanager
    def replay_session(
        self, *, app: str | None = None, triage: bool = False, binding: MediaBinding | None = None
    ) -> Iterator[Session]:
        with self.connect(self.routes(triage=triage), app=app, binding=binding) as session:
            yield session

    def run(
        self,
        request: RunRequest,
        session: Session,
        *,
        on_event: EventSink | None = None,
        control: ExecutionControl | None = None,
        on_retry: Callable[[int, RunResult], None] | None = None,
    ) -> RunResult:
        session.meter.reset()
        if isinstance(request.source, Scenario):
            preflight(request.source, self.policy, session.triage is not None)
            session.meter.inputs.update(
                step.text
                for step in request.source.steps
                if step.action == "type" and step.text and not step.secret
            )
        else:
            session.meter.inputs.update(
                st.decision.action.text
                for st in request.source
                if st.decision.action.kind == "type" and st.decision.action.text
            )
        engine = Replayer(self.policy)
        budget = Budget(self.policy.limits)
        previous = []
        attempt = 0
        while True:
            if control:
                control.check()
            run_id = request.run_id or generate_run_id()
            if attempt and request.run_id:
                run_id = f"{run_id}-retry-{attempt}"
            writer = None
            if request.output_dir is not None:
                writer = self.writer(safe_resolve(request.output_dir, run_id))
            options = {
                "budget": budget,
                "system1": session.local,
                "system2": session.action,
                "verifier": session.vision,
                "trace_writer": writer,
                "run_id": run_id,
                "on_event": on_event,
            }
            if control:
                options["control"] = control
            if self.project.demo:
                session.rein.reset()
            remote_before = session.meter.usage.remote_calls
            weigh_before = session.meter.weigh_calls
            recovery_before = session.meter.recovery_calls
            if isinstance(request.source, Scenario):
                source = request.source
                if source.authored:
                    source = source.model_copy(
                        update={"app": self.connection.app or source.app or self.project.app or ""}
                    )
                result = engine.replay_scenario(
                    source, session.device, session.rein, vars_override=request.variables, **options
                )
            else:
                result = engine.replay_steps(request.source, session.device, session.rein, **options)
            if control:
                control.check()
            result.metrics.remote_calls = session.meter.usage.remote_calls - remote_before
            result.metrics.weigh_calls = session.meter.weigh_calls - weigh_before
            result.recovery.model_calls = session.meter.recovery_calls - recovery_before
            result.attempts = attempt + 1
            result.previous_attempts = list(previous)
            result.quality = self.policy.quality.evaluate(result)
            setup = isinstance(request.source, Scenario) and request.source.setup
            restartable = not setup or not (setup.relaunch or setup.open_url)
            final = attempt >= request.retries or not restartable or not can_retry(result)
            if final:
                result.metrics = result.metrics.model_copy()
                for prior in previous:
                    for key in type(result.metrics).model_fields:
                        setattr(
                            result.metrics, key, getattr(result.metrics, key) + getattr(prior.metrics, key)
                        )
                result.metrics.retries = attempt
                result.duration_sec = round(result.metrics.total_ms / 1000, 3)
            if final and session.triage and result.failure and not result.evidence_suppressed:
                try:
                    result.triage = session.triage.triage_failure(request.name, result.failure.code)
                except StopExecution as exc:
                    result.triage = {"error": exc.code}
            result.ai = session.meter.usage.model_copy(deep=True)
            if writer and not result.evidence_suppressed:
                writer.write_meta(result)
            if final:
                return result
            previous.append(
                Attempt(
                    run_id=run_id,
                    trace_path=result.trace_path,
                    failure=result.failure,
                    metrics=result.metrics,
                    verification=result.verification,
                    recovery=result.recovery,
                )
            )
            attempt += 1
            if control:
                control.emit("retry.scheduled")
            if on_retry:
                on_retry(attempt, result)
