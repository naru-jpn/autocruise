"""Short-lived, isolated child. Own exactly one server, never adopt another PID."""

import fcntl
import subprocess
import sys
import time
from pathlib import Path


def supervise(tool, grace, command):
    # The launching client holds gate and a shared users lock until startup completes.
    with (
        open(tool + ".running", "a") as running,
        open(tool + ".users", "a") as users,
        open(tool + ".gate", "a") as gate,
    ):
        fcntl.flock(running, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stop = Path(tool + ".stop")
        stop.unlink(missing_ok=True)
        process = subprocess.Popen(command)
        last_use = time.monotonic()
        try:
            while process.poll() is None:
                time.sleep(0.25)
                try:
                    fcntl.flock(users, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    last_use = time.monotonic()
                    continue
                fcntl.flock(users, fcntl.LOCK_UN)
                if not stop.exists() and time.monotonic() - last_use < grace:
                    continue
                # Serialize shutdown with new arrivals; never wait on a client holding gate.
                try:
                    fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                try:
                    fcntl.flock(users, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    fcntl.flock(gate, fcntl.LOCK_UN)
                    last_use = time.monotonic()
                    continue
                break
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
            stop.unlink(missing_ok=True)


if __name__ == "__main__":
    supervise(sys.argv[1], float(sys.argv[2]), sys.argv[3:])
