"""Named providers, capability checks and project/profile overrides."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from autocruise.ai.limits import Limits
from autocruise.ai.privacy import Privacy, is_remote

ENDPOINTS = {
    "weigh": "http://127.0.0.1:8000",
    "openai": "https://api.openai.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/",
    "anthropic": "https://api.anthropic.com",
}
KEYS = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}
Name = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]*$")]
Route = Name | list[Name] | Literal[False]
ROLES = ("exploration", "recovery", "verification", "triage")


class Provider(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, extra="forbid", strict=True, frozen=True)
    type: Literal["weigh", "openai", "gemini", "anthropic", "openai-compatible"]
    model: str = Field(pattern=r"\S")
    base_url: str | None = None
    api_key_env: str | None = Field(None, pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")

    @property
    def url(self):
        return self.base_url or ENDPOINTS[self.type]

    @property
    def key_name(self):
        return self.api_key_env or KEYS.get(self.type)

    @model_validator(mode="after")
    def validate_endpoint(self):
        if self.type == "openai-compatible" and not self.base_url:
            raise ValueError("Set base_url for openai-compatible.")
        if self.type in KEYS and self.base_url and self.url.rstrip("/") != ENDPOINTS[self.type].rstrip("/"):
            raise ValueError("Use openai-compatible with its own api_key_env for custom endpoints.")
        is_remote(self.url)
        return self


class AIConfig(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True, extra="forbid", strict=True)
    enabled: bool = True
    providers: dict[Name, Provider] = Field(default_factory=dict)
    exploration: Route = False
    recovery: Route = False
    verification: Name | Literal[False] = False
    triage: Name | Literal[False] = False
    privacy: Privacy = Field(default_factory=Privacy)
    limits: Limits = Field(default_factory=Limits)

    def names(self, role):
        value = getattr(self, role)
        return value if isinstance(value, list) else [value] if value else []

    @model_validator(mode="after")
    def routes(self):
        for role in ROLES:
            names = self.names(role)
            if getattr(self, role) == [] or len(names) > 2:
                raise ValueError(f"Invalid AI route for {role}.")
            for name in names:
                if name not in self.providers:
                    raise ValueError(f"Unknown AI provider {name!r} for {role}.")
            kinds = [self.providers[n].type for n in names]
            if len(kinds) == 2 and (kinds[0] != "weigh" or kinds[1] == "weigh"):
                raise ValueError("A two-provider route requires weigh followed by an action provider.")
            if role in ("verification", "triage") and "weigh" in kinds:
                raise ValueError(f"weigh does not support {role}.")
        return self

    def mode(self, role):
        names = self.names(role)
        if not names or not self.enabled:
            return "none"
        if len(names) == 2:
            return "hybrid"
        return "s1" if self.providers[names[0]].type == "weigh" else "s2"


def merge(base, override):
    if not isinstance(base, dict) or not isinstance(override, dict):
        raise ValueError("Expected an AI configuration table.")  # noqa: TRY004 - manifest input
    result = dict(base)
    for key, value in override.items():
        result[key] = merge(base[key], value) if key in base and isinstance(value, dict) else value
    return result
