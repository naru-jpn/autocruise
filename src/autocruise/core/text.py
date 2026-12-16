import re

_DIGITS_RE = re.compile(r"\d+")


def normalize_match_text(text: str) -> str:
    """Normalize whitespace and replace digits with `#` so timers/counters don't break matching."""
    return _DIGITS_RE.sub("#", " ".join(text.split()))
