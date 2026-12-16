"""Names used by the internal exploration and replay engines."""

from autocruise.ai.capabilities import ActionProvider as System2
from autocruise.ai.capabilities import DecisionProvider as System1
from autocruise.ai.capabilities import VisionProvider as VisualOracle

__all__ = ["System1", "System2", "VisualOracle"]
