"""Resolve an explicit position without moving it to a different hit area."""

import math

from .models import Element, InteractionPoint


def tap_position(element: Element, at: InteractionPoint, width: float, height: float) -> tuple[int, int]:
    """Use driver units throughout. Check both the requested and dispatched points."""
    if element.disabled:
        raise ValueError("The tap target is disabled.")
    frame = element.frame
    if frame is None:
        raise ValueError("The tap target has no frame. Cannot apply 'at'.")
    if not all(math.isfinite(n) and n > 0 for n in (width, height)):
        raise ValueError("Screen dimensions are unavailable. Refresh the device.")

    def axis(origin: float, size: float, fraction: float, limit: float) -> int:
        end = origin + size
        if size <= 0 or not all(map(math.isfinite, (origin, size, end))):
            raise ValueError("The tap target has invalid bounds.")
        value = origin + fraction * size
        pixel = round(value)
        if not (origin <= value < end and origin <= pixel < end):
            raise ValueError("The tap would fall outside its target. Choose a position farther inside.")
        if not (0 <= value < limit and 0 <= pixel < limit):
            raise ValueError("The tap would fall outside the screen. Scroll the target into view.")
        return pixel

    return axis(frame.x, frame.width, at.x, width), axis(frame.y, frame.height, at.y, height)
