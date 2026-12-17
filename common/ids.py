"""Automatic node IDs.

Nodes are started without typing an ID (python server.py / python -m controller /
python -m agv). Each process makes a short random ID from a UUID (uuid4: 122 random bits
from the operating system's secure random source), e.g. C-3f9a for a controller and
A-07c6a9 for an AGV. Lecture 06 recommends UUIDs over hand-given numbers.

Length: controllers 4 hex digits (65,536 IDs; there are only a few controllers), AGVs 6
(16.7 million; there can be more of them). If two nodes still get the same ID, the
duplicate-ID check (ID_TAKEN) makes the newer process exit; starting it again gives a new ID.
"""

DIGITS = {"C": 4, "A": 6}

import uuid


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:DIGITS.get(prefix, 6)]}"


def from_arg(prefix: str, given: str | None) -> str:
    """--id given by hand (testing): '1' -> 'C1', 'C7' stays 'C7'. Not given: random ID."""
    if not given:
        return new_id(prefix)
    return given if given.upper().startswith(prefix) else f"{prefix}{given}"