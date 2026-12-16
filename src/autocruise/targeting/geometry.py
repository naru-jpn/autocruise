"""Half-open rectangles in logical device units."""

from math import isfinite

from .models import Context, Point


def valid(point: Point, context: Context) -> bool:
    w, h = context.width, context.height
    return isfinite(w) and isfinite(h) and 0 <= point.x < w and 0 <= point.y < h


def contains(bounds: tuple[float, float, float, float] | None, point: Point) -> bool:
    if bounds is None:
        return False
    x, y, w, h = bounds
    return x <= point.x < x + w and y <= point.y < y + h and isfinite(x + w) and isfinite(y + h)
