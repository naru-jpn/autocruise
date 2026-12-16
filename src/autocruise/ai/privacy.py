"""Apply endpoint and observation policy before handing data to a provider."""

from ipaddress import ip_address

import httpx
from pydantic import BaseModel, ConfigDict

from autocruise.core.models import Observation


def is_remote(url: str) -> bool:
    try:
        parsed = httpx.URL(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.host
            or parsed.userinfo
            or parsed.query
            or parsed.fragment
            or "\\" in url
            or "%" in parsed.host
        ):
            raise ValueError
    except (ValueError, httpx.InvalidURL) as exc:
        raise ValueError(
            "Invalid AI base URL. Use an HTTP(S) endpoint without credentials or query parameters."
        ) from exc
    if parsed.host == "localhost":
        return False
    try:
        return not ip_address(parsed.host).is_loopback
    except ValueError:
        return True


class Privacy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    allow_remote: bool = False
    allow_remote_screenshots: bool = False
    redact_inputs: bool = True

    def authorize(self, url: str, *, vision=False):
        if is_remote(url):
            if not self.allow_remote:
                raise ValueError("Remote AI is disabled. Review ai.privacy.allow_remote.")
            if vision and not self.allow_remote_screenshots:
                raise ValueError("Remote visual checks require ai.privacy.allow_remote_screenshots.")

    def observation(self, obs: Observation, *, remote: bool, inputs: set[str]) -> Observation:
        elements = obs.elements
        if self.redact_inputs:
            elements = [
                e.model_copy(update={"text": "[redacted]"})
                if e.role == "input" or any(v in e.text or v in e.id for v in inputs)
                else e
                for e in elements
            ]
        return obs.model_copy(
            update={
                "elements": elements,
                "audio": None,
                "audio_pcm_bytes": b"",
                "screenshot_bytes": b""
                if remote and not self.allow_remote_screenshots
                else obs.screenshot_bytes,
            }
        )
