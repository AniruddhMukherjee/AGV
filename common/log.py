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


def stop_on_sigterm() -> None:
    """Treat SIGTERM (Linux 'kill', service stop) like Ctrl+C, so the node shuts down cleanly
    and sends LEAVE. Harmless on Windows, where Ctrl+C is the normal way to stop."""
    import signal

    def _handler(signum, frame):
        raise KeyboardInterrupt
    try:
        signal.signal(signal.SIGTERM, _handler)
    except (ValueError, AttributeError, OSError):
        pass