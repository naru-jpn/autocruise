"""Generate identifiers shared by exploration and replay."""

import uuid
from datetime import UTC, datetime


def generate_run_id() -> str:
    ts = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"run-{ts}-{uuid.uuid4().hex[:6]}"
