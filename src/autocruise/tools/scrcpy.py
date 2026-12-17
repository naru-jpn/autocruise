"""Install Android capture support alongside managed rein, never during capture."""

import hashlib
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from autocruise.devices.capture._scrcpy import DIGEST

from . import installed, root

NAME = "scrcpy-server-v4.0"
URL = f"https://github.com/Genymobile/scrcpy/releases/download/v4.0/{NAME}"
MAX_BYTES = 1024 * 1024


def verified(path: Path) -> bool:
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_BYTES:
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == DIGEST
    except OSError:
        return False


def managed_server() -> Path | None:
    info = installed("rein")
    if info:
        path = root() / info["dir"] / NAME
        if verified(path):
            return path
    return None


def ensure_server(folder: Path) -> bool:
    """Called under the rein setup lock. Replace only after verifying the entire download."""
    target = folder / NAME
    if verified(target):
        return False
    with TemporaryDirectory(dir=folder) as tmp:
        pending = Path(tmp) / NAME
        try:
            with httpx.stream("GET", URL, follow_redirects=True, timeout=30) as response:
                response.raise_for_status()
                with pending.open("xb") as out:
                    for chunk in response.iter_bytes(chunk_size=65536):
                        if out.tell() + len(chunk) > MAX_BYTES:
                            raise ValueError(f"Unexpected size for {NAME}.")
                        out.write(chunk)
        except httpx.HTTPError as exc:
            raise ValueError(
                f"Could not download {NAME} from GitHub. Check your network and retry setup."
            ) from exc
        if not verified(pending):
            raise ValueError(f"SHA-256 mismatch for {NAME}. Download discarded.")
        os.replace(pending, target)
    return True
