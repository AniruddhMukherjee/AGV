"""Thread-safe printing.

Several threads print at the same time (listeners, heartbeat, election, multicast).
A plain print() can interleave two lines; log() writes each line in one piece.
"""

import sys
import threading

_lock = threading.Lock()


def log(message: str) -> None:
    with _lock:
        sys.stdout.write(message + "\n")
        sys.stdout.flush()