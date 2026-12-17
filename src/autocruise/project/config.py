"""Project-level `autocruise.toml` configuration loader (stdlib `tomllib`)."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from autocruise.ai.config import AIConfig, merge
from autocruise.execution.budget import RecoveryLimits
from autocruise.reporting.quality import QualityPolicy
from autocruise.scenarios.spec import Duration, Ref

DEFAULT_DENY_WORDS: tuple[str, ...] = (
    "配信開始",
    "購入",
    "課金",
    "送信",
    "削除",
    "ログアウト",
)


class AutocruiseConfig(BaseModel):
    """Project manifest and shared defaults loaded from `autocruise.toml`."""

    model_config = ConfigDict(hide_input_in_errors=True)
    ai: AIConfig = Field(default_factory=AIConfig)
    demo: bool = False
    project_name: str = ""
    profile: str = "default"
    app: str | None = None
    serial: str | None = None
    rein_url: str = "http://127.0.0.1:7200"
    weigh_url: str = "http://127.0.0.1:8000"
    weigh_model: str = "weigh-2b-base"
    weigh_dir: str | None = None
    handlers_dir: str = "handlers"
    handlers: list[Ref] = Field(default_factory=list)
    timeout: Duration = "5s"
    recovery: Literal["none", "local", "hybrid"] = "none"
    limits: RecoveryLimits = Field(default_factory=RecoveryLimits)
    quality: QualityPolicy = Field(default_factory=QualityPolicy)
    retries: int = Field(0, ge=0)
    flows_dir: str = "flows"
    scenarios_dir: str = "scenarios"
    suites_dir: str = "suites"
    baselines_dir: str = "baselines"
    runs_dir: str = "runs"
    models_dir: str = ".autocruise/models"
    storage_uri: str | None = None
    read_only: bool = False
    ai_assert: str = "off"
    audio_source: str | None = None
    audio_save_clips: Literal["on_fail", "always", "never"] = "on_fail"
    deny_words: list[str] = Field(default_factory=lambda: list(DEFAULT_DENY_WORDS))


def load_config(
    path: Path | None = None,
    *,
    profile: str | None = None,
) -> AutocruiseConfig:
    """Load `autocruise.toml` with `[project]`, `[storage]`, and `[profiles.<name>]` support."""
    cfg_path = path if path is not None else Path.cwd() / "autocruise.toml"
    source = cfg_path.read_text(encoding="utf-8") if cfg_path.is_file() else ""
    config = parse_config(source, cfg_path, profile=profile)
    if not config.demo and "weigh_model" not in config.model_fields_set:
        from autocruise.tools import default_model

        config.weigh_model = default_model()
    return config


def parse_config(source: str, cfg_path: Path, *, profile: str | None = None) -> AutocruiseConfig:
    """Validate a manifest draft without touching the project on disk."""
    selected_profile = profile or os.environ.get("AUTOCRUISE_PROFILE") or "default"
    raw: dict = {}
    if source:
        data = tomllib.loads(source)
        section = data.get("autocruise")
        raw = (
            dict(section)
            if isinstance(section, dict)
            else {k: v for k, v in data.items() if k not in ("profiles", "project", "storage")}
        )
        if isinstance(data.get("recovery"), dict):
            raw.pop("recovery", None)
            raw["limits"] = data["recovery"]
        if "quality" in data:
            raw["quality"] = data["quality"]
        raw.update(data.get("defaults", {}))
        raw["ai"] = data.get("ai", {})
        proj = data.get("project")
        if isinstance(proj, dict):
            if "name" in proj and "project_name" not in raw:
                raw["project_name"] = proj["name"]
            for key in (
                "app",
                "handlers_dir",
                "flows_dir",
                "scenarios_dir",
                "suites_dir",
                "baselines_dir",
                "runs_dir",
                "models_dir",
                "weigh_model",
                "weigh_dir",
                "audio_source",
                "audio_save_clips",
            ):
                if key in proj:
                    raw[key] = proj[key]
        storage = data.get("storage")
        if isinstance(storage, dict) and storage.get("uri"):
            raw["storage_uri"] = str(storage["uri"])

        profiles = data.get("profiles")
        if isinstance(profiles, dict) and selected_profile in profiles:
            prof = profiles[selected_profile]
            if isinstance(prof, dict):
                raw["ai"] = merge(raw["ai"], prof.get("ai", {}))
                base_deny = list(raw.get("deny_words", DEFAULT_DENY_WORDS))
                extra_deny = prof.get("extra_deny_words")
                if "quality" in prof:
                    if not isinstance(prof["quality"], dict) or not isinstance(raw.get("quality", {}), dict):
                        raise ValueError("Expected a quality table")
                    raw["quality"] = {**raw.get("quality", {}), **prof["quality"]}
                raw.update({k: v for k, v in prof.items() if k not in ("extra_deny_words", "quality", "ai")})
                if isinstance(extra_deny, list):
                    merged = list(raw.get("deny_words", base_deny))
                    for w in extra_deny:
                        if w not in merged:
                            merged.append(str(w))
                    raw["deny_words"] = merged

        # Profiles cannot turn a local demo into a physical device session.
        raw["demo"] = isinstance(proj, dict) and proj.get("demo", False)
    raw["profile"] = selected_profile
    if not raw.get("project_name"):
        raw["project_name"] = cfg_path.parent.name
    if "rein_url" not in raw and os.environ.get("REIN_URL"):
        raw["rein_url"] = os.environ["REIN_URL"]
    if "weigh_url" not in raw and os.environ.get("WEIGH_URL"):
        raw["weigh_url"] = os.environ["WEIGH_URL"]

    return AutocruiseConfig.model_validate(raw)
