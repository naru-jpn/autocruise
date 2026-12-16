"""Per-scenario inference limits shared by every role and retry."""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from autocruise.scenarios.spec import Duration, seconds


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    max_calls: int = Field(20, ge=0)
    max_remote_calls: int = Field(5, ge=0)
    request_timeout: Duration = "30s"

    @field_validator("request_timeout")
    @classmethod
    def positive(cls, v):
        if seconds(v) <= 0:
            raise ValueError("AI timeout must be positive.")
        return v
