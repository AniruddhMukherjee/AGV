"""Lamport logical clock (slides 05), one per process: every controller and every AGV.

Rules (Lamport 1978):
  - local event:   clock += 1
  - send event:    clock += 1, and the new value travels in the message ("lc" field)
  - receive event: clock = max(clock, received) + 1
So if event a happened before event b (same process, or linked by messages), then
L(a) < L(b). The converse does not hold: a smaller L does not prove a happened first.

What we count as events:
  - every message sent (each unicast or broadcast separately) and every message received,
  - applying a committed log entry to the zone table ("deliver"),
  - winning an election.
The clock changes no decision: ordering of reservations comes from the sequencer.
It makes causality visible in the logs and lets tests/merge_logs.py merge the logs of
several machines into one order consistent with happened-before.
"""

import threading


class LamportClock:
    def __init__(self):
        self._time = 0
        self._lock = threading.Lock()        # listener, heartbeat and election threads share it

    def tick(self) -> int:
        """Local or send event."""
        with self._lock:
            self._time += 1
            return self._time

    def receive(self, received) -> int:
        """Receive event: jump past the sender's clock."""
        with self._lock:
            if isinstance(received, int) and received > self._time:
                self._time = received
            self._time += 1
            return self._time

    @property
    def time(self) -> int:
        with self._lock:
            return self._time

    def stamp(self, msg: dict) -> dict:
        """Send event: a copy of msg carrying the new clock value."""
        return {**msg, "lc": self.tick()}
