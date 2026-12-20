"""Suite selection and execution policy."""

from pathlib import Path
from typing import Literal

from pydantic import Field

from autocruise.scenarios.documents import read, validate, write
from autocruise.scenarios.spec import Duration, Name, Ref, Strict


class Suite(Strict):
    name: Name
    profile: Name | None = None
    recovery: Literal["none", "local", "hybrid"] | None = None
    handlers: list[Ref] | None = None
    timeout: Duration | None = None
    ai_assert: Literal["off", "on", "diff"] | None = None
    strict_locators: bool = False
    retries: int | None = Field(None, ge=0)
    scenarios: list[Name] = Field(min_length=1)


def load_suite(path: Path) -> Suite:
    return validate(Suite, read(path), path)


def save_suite(suite: Suite, path: Path) -> None:
    write(path, suite.model_dump(exclude_none=True, exclude_defaults=True))


def resolve_suite_scenarios(
    suite: Suite, *, base_dir: Path, unmatched: list[str] | None = None
) -> list[Path]:
    """Expand relative paths and globs in `suite.scenarios` relative to `base_dir`."""
    root = Path(base_dir).resolve()
    resolved: list[Path] = []
    seen: set[Path] = set()
    for pattern in suite.scenarios:
        matches = sorted(root.glob(pattern)) if any(ch in pattern for ch in "*?[") else [root / pattern]
        if not any(m.is_file() for m in matches):
            if unmatched is None:
                raise ValueError(f"No scenarios matched {pattern!r}")
            unmatched.append(pattern)
            continue
        for m in matches:
            mp = m.resolve()
            if mp.is_file() and mp not in seen:
                seen.add(mp)
                resolved.append(mp)
    return resolved
