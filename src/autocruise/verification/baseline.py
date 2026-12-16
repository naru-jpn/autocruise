"""Lightweight structural & visual baseline store for `--ai-assert diff` gating."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from autocruise.core.models import Observation

_DIGITS_RE = re.compile(r"\d+")


def compute_observation_fingerprint(obs: Observation) -> str:
    """Compute a stable SHA-256 fingerprint combining digit-normalized UI structure and app."""
    parts: list[str] = [f"app:{obs.current_app}"]
    for el in obs.elements:
        if el.role == "scroll":
            continue
        norm_text = _DIGITS_RE.sub("#", " ".join(el.text.split())) if el.text else ""
        # Coarse 16px grid bucket so 1-2px subpixel jitter doesn't trigger false diffs
        fx = round(el.frame.x / 16.0) if el.frame else -1
        fy = round(el.frame.y / 16.0) if el.frame else -1
        parts.append(f"{el.role}|{el.id}|{norm_text}|{fx},{fy}")
    payload = "\n".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()[:24]


class BaselineStore:
    """JSON-backed per-scenario baseline fingerprints for diff-gated VLM assertions."""

    def __init__(self, root_dir: Path) -> None:
        self.root_dir = Path(root_dir)

    def _path(self, scenario_name: str) -> Path:
        safe = "".join(c if (c.isalnum() or c in "-_") else "_" for c in scenario_name) or "scenario"
        return self.root_dir / f"{safe}.json"

    def get(self, scenario_name: str, step_key: str) -> str | None:
        p = self._path(scenario_name)
        if not p.is_file():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            val = data.get(step_key)
            return str(val) if isinstance(val, str) else None
        except (OSError, ValueError, TypeError, AttributeError):
            return None

    def set(self, scenario_name: str, step_key: str, fingerprint: str) -> None:
        self.root_dir.mkdir(parents=True, exist_ok=True)
        p = self._path(scenario_name)
        data: dict[str, str] = {}
        if p.is_file():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError, TypeError, AttributeError):
                data = {}
        data[step_key] = fingerprint
        p.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
