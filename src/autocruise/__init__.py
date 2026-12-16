"""Record, review and replay mobile tests for iOS and Android."""

from autocruise.ai.capabilities import ActionProvider, DecisionProvider, TriageProvider, VisionProvider
from autocruise.ai.context import build_context
from autocruise.ai.protocols import System1, System2
from autocruise.ai.providers.vision import (
    AnthropicSystem2,
    OpenAICompatibleSystem2,
    create_system2,
)
from autocruise.ai.providers.weigh import (
    WeighClient,
    build_action_choices,
    build_questions,
    parse_s1_choice,
)
from autocruise.ai.router import Router, RouterConfig
from autocruise.core.models import (
    Action,
    ActionKind,
    ActionOutcome,
    DeviceInfo,
    Element,
    Frame,
    Observation,
    RunResult,
    S1Prediction,
    StepDecision,
    TraceStep,
)
from autocruise.devices.rein import ReinClient, ReinError
from autocruise.evidence.trace import TraceWriter
from autocruise.execution.policy import ReplayConfig
from autocruise.execution.replay import Replayer, replay_trace_file
from autocruise.learning.export import export_weigh_jsonl
from autocruise.scenarios.compiler import (
    compile_trace_steps,
    compile_traces_to_scenario,
)
from autocruise.scenarios.loader import load_scenario, save_scenario
from autocruise.scenarios.models import Locator, Scenario, ScenarioStep
from autocruise.scenarios.resolver import (
    match_recorded_element,
    resolve_s0_action,
    screen_anchor_overlap,
)
from autocruise.verification.assertions import ScreenExpect

__all__ = [
    "Action",
    "ActionKind",
    "ActionOutcome",
    "ActionProvider",
    "AnthropicSystem2",
    "DecisionProvider",
    "DeviceInfo",
    "Element",
    "Frame",
    "Locator",
    "Observation",
    "OpenAICompatibleSystem2",
    "ReinClient",
    "ReinError",
    "ReplayConfig",
    "Replayer",
    "Router",
    "RouterConfig",
    "RunResult",
    "S1Prediction",
    "Scenario",
    "ScenarioStep",
    "ScreenExpect",
    "StepDecision",
    "System1",
    "System2",
    "TraceStep",
    "TraceWriter",
    "TriageProvider",
    "VisionProvider",
    "WeighClient",
    "build_action_choices",
    "build_context",
    "build_questions",
    "compile_trace_steps",
    "compile_traces_to_scenario",
    "create_system2",
    "export_weigh_jsonl",
    "load_scenario",
    "match_recorded_element",
    "parse_s1_choice",
    "replay_trace_file",
    "resolve_s0_action",
    "save_scenario",
    "screen_anchor_overlap",
]
