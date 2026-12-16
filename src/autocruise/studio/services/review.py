"""Bounded, in-memory observations for a single Studio attempt."""

from autocruise.core.interaction import tap_position

from ..schemas import ReviewStep


def tap_marker(action, obs):
    """Return the normalized target, never a guessed position on a different image."""
    w, h = obs.screen_width, obs.screen_height
    if not w or not h:
        return None
    if action.kind == "tap_xy":
        x, y = action.x, action.y
    elif action.kind == "tap":
        el = next((el for el in obs.elements if el.index == action.target), None)
        if not el or not el.frame:
            return None
        try:
            x, y = tap_position(el, action.at, w, h) if action.at else el.frame.center
        except ValueError:
            return None
    else:
        return None
    if x is not None and y is not None and 0 <= x < w and 0 <= y < h:
        return [x / w, y / h]
    return None


class Review:
    def __init__(self):
        self.frames: dict[tuple[int, str], tuple[bytes, str]] = {}
        self.steps: dict[int, ReviewStep] = {}
        self.pending = None
        self.changed = False
        self.last = None

    def put(self, index, side, frame):
        key = (index, side)
        self.frames.pop(key, None)
        if frame and frame[0]:
            self.frames[key] = frame
        while len(self.frames) > 48 or sum(len(f[0]) for f in self.frames.values()) > 8_388_608:
            del self.frames[next(iter(self.frames))]

    def observe(self, index, obs, paused):
        frame = (obs.screenshot_bytes, obs.image_media_type)
        if self.pending is not None:
            self.put(self.pending, "after", frame)
            self.pending = None
        if paused or index is None:
            return
        self.last = frame
        self.changed = False
        if index not in self.steps:
            self.steps[index] = ReviewStep()
            self.put(index, "before", frame)

    def finish(self, index, failed):
        if failed:
            self.put(index, "last", self.last)
        elif self.changed:
            self.pending = index
        else:
            self.put(index, "after", self.last)
        self.last = None
        self.changed = False

    def describe(self, index):
        step = self.steps.get(index, ReviewStep())
        return step.model_copy(
            update={side: (index, side) in self.frames for side in ("before", "after", "last")}
        )
