"""L1 deterministic visual & layout anomaly checks (zero-cost, ~1-10ms)."""

from __future__ import annotations

import io

from pydantic import BaseModel, Field

from autocruise.core.models import Element, Frame, Observation


class LayoutCheckConfig(BaseModel):
    """Deterministic L1 layout & rendering checks attached to `ScreenExpect`."""

    detect_blank_screen: bool = True
    detect_overlap: bool = True
    max_overlap_ratio: float = Field(default=0.45, ge=0.05, le=1.0)
    detect_offscreen: bool = False


def _intersection_area(a: Frame, b: Frame) -> float:
    x1 = max(a.x, b.x)
    y1 = max(a.y, b.y)
    x2 = min(a.x + a.width, b.x + b.width)
    y2 = min(a.y + a.height, b.y + b.height)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    return (x2 - x1) * (y2 - y1)


def _is_contained(inner: Frame, outer: Frame, tolerance: float = 2.0) -> bool:
    return (
        inner.x >= outer.x - tolerance
        and inner.y >= outer.y - tolerance
        and inner.x + inner.width <= outer.x + outer.width + tolerance
        and inner.y + inner.height <= outer.y + outer.height + tolerance
    )


def find_overlapping_elements(
    elements: list[Element],
    *,
    max_overlap_ratio: float = 0.45,
    screen_width: float = 0.0,
    screen_height: float = 0.0,
) -> list[str]:
    """Detect visible sibling text/interactive elements whose bounding boxes overlap excessively."""
    raw_checkable = [
        el
        for el in elements
        if el.frame is not None
        and el.frame.width > 4
        and el.frame.height > 4
        and el.role != "scroll"
        and bool(el.text.strip())
        and (el.frame.y + el.frame.height) > 0
        and (el.frame.x + el.frame.width) > 0
        and (screen_height <= 0 or el.frame.y < screen_height)
        and (screen_width <= 0 or el.frame.x < screen_width)
    ]
    # Filter out offscreen recycled list cells that iOS/Android UI trees often stack
    # at the exact same anchor coordinate (e.g. 3+ items sharing identical (x, y)).
    origin_counts: dict[tuple[int, int], int] = {}
    for el in raw_checkable:
        assert el.frame is not None
        key = (round(el.frame.x), round(el.frame.y))
        origin_counts[key] = origin_counts.get(key, 0) + 1
    checkable = [
        el
        for el in raw_checkable
        if el.frame is not None and origin_counts.get((round(el.frame.x), round(el.frame.y)), 0) < 3
    ]
    issues: list[str] = []
    n = len(checkable)
    for i in range(n):
        a = checkable[i]
        assert a.frame is not None
        area_a = a.frame.width * a.frame.height
        for j in range(i + 1, n):
            b = checkable[j]
            assert b.frame is not None
            area_b = b.frame.width * b.frame.height
            # Ignore parent/child containment (e.g. a text label inside a button container)
            if _is_contained(a.frame, b.frame) or _is_contained(b.frame, a.frame):
                continue
            inter = _intersection_area(a.frame, b.frame)
            if inter <= 0:
                continue
            ratio = inter / min(area_a, area_b)
            if ratio >= max_overlap_ratio:
                la = " ".join(a.text.split())[:18]
                lb = " ".join(b.text.split())[:18]
                issues.append(f"layout_overlap({la!r} & {lb!r}, {ratio:.0%})")
                if len(issues) >= 3:
                    return issues
    return issues


def find_offscreen_elements(
    elements: list[Element],
    *,
    screen_width: float,
    tolerance: float = 4.0,
) -> list[str]:
    """Detect interactive elements clipped horizontally outside the logical screen."""
    if screen_width <= 0:
        return []
    issues: list[str] = []
    for el in elements:
        if el.role not in ("tap", "toggle", "input") or el.frame is None:
            continue
        if el.frame.width <= 0:
            continue
        if el.frame.x < -tolerance or (el.frame.x + el.frame.width) > (screen_width + tolerance):
            label = " ".join(el.text.split())[:18] or el.id or f"#{el.index}"
            issues.append(f"offscreen_clip({label!r})")
            if len(issues) >= 3:
                return issues
    return issues


def is_blank_screenshot(screenshot_bytes: bytes) -> bool:
    """Return True if a real image is nearly solid single-color (blank white/black render failure).

    Uses Pillow if installed; otherwise returns False for tiny/synthetic test bytes.
    """
    if not screenshot_bytes or len(screenshot_bytes) < 64:
        return False
    try:
        from PIL import Image, ImageStat  # type: ignore[import-not-found]
    except ImportError:
        return False

    try:
        with Image.open(io.BytesIO(screenshot_bytes)) as img:
            gray = img.convert("L").resize((64, 64))
            stat = ImageStat.Stat(gray)
            # Standard deviation < 2.0 across the entire screen => virtually uniform solid color
            return float(stat.stddev[0]) < 2.0
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        return False


def check_layout(
    obs: Observation,
    config: LayoutCheckConfig,
) -> tuple[bool, list[str]]:
    """Run all enabled L1 layout/rendering checks against `obs`."""
    issues: list[str] = []
    if config.detect_blank_screen and is_blank_screenshot(obs.screenshot_bytes):
        issues.append("blank_screen_detected")
    if config.detect_overlap:
        issues.extend(
            find_overlapping_elements(
                obs.elements,
                max_overlap_ratio=config.max_overlap_ratio,
                screen_width=obs.screen_width,
                screen_height=obs.screen_height,
            )
        )
    if config.detect_offscreen and obs.screen_width > 0:
        issues.extend(
            find_offscreen_elements(
                obs.elements,
                screen_width=obs.screen_width,
            )
        )
    return (len(issues) == 0), issues
