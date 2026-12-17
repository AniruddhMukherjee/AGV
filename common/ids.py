"""Automatic node IDs.

Nodes are started without typing an ID (python server.py / python -m controller /
python -m agv). Each process makes a short random ID from a UUID, e.g. C-3f9a for a
controller and A-b71c for an AGV. Lecture 06 recommends UUIDs over hand-given numbers.

4 hex digits give 65,536 possible IDs per role, so a clash between a handful of nodes is
very unlikely; if it happens anyway, the duplicate-ID check (ID_TAKEN) makes the younger
process exit, and starting it again gives it a new ID.
"""

import uuid


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:4]}"


def from_arg(prefix: str, given: str | None) -> str:
    """--id given by hand (testing): '1' -> 'C1', 'C7' stays 'C7'. Not given: random ID."""
    if not given:
        return new_id(prefix)
    return given if given.upper().startswith(prefix) else f"{prefix}{given}"