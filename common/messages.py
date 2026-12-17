"""Message formats shared by every program.

Requirement covered: all (foundation)
Owner: (assign a group member)

What goes here:
- One function per message type (request, grant, deny, heartbeat, election, ok, coordinator, announce...)
- encode(message) -> bytes and decode(bytes) -> message, using JSON
"""



"""Message formats shared by every node.

Every message is a JSON object with at least:
    type    - one of the constants below
    sender  - node ID of the sender, e.g. "C1" or "A1"
    msg_id  - unique ID, used to drop duplicates
Other fields depend on the type (see the README message table).

Changing this file affects everyone: announce it in the group chat first.
"""

import json
import uuid

# Discovery
HELLO = "HELLO"
PEER_LIST = "PEER_LIST"
ID_TAKEN = "ID_TAKEN"    # "this node ID is already used by me" (duplicate --id)
# Liveness
HEARTBEAT = "HEARTBEAT"
LEAVE = "LEAVE"          # "I am shutting down" (Ctrl+C): remove me now, don't wait for the timeout
# Bully election
ELECTION = "ELECTION"
ANSWER = "ANSWER"
COORDINATOR = "COORDINATOR"
# Reservations
RESERVE = "RESERVE"
RELEASE = "RELEASE"
GRANT = "GRANT"
DENY = "DENY"
# Ordered multicast
SUBMIT = "SUBMIT"      # follower -> leader: "please sequence this command"
SEQ = "SEQ"            # leader -> followers: one numbered log entry
ACK = "ACK"            # follower -> leader: "I have applied everything up to #N"
NACK = "NACK"          # follower -> leader: "I am missing #A..#B, send them again"
SYNC = "SYNC"          # leader -> followers, every second: "my log ends at #N"
CATCHUP = "CATCHUP"    # (reserved; catch-up is done with SYNC + NACK)

ALL_TYPES = {
    HELLO, PEER_LIST, ID_TAKEN, HEARTBEAT, LEAVE, ELECTION, ANSWER, COORDINATOR,
    RESERVE, RELEASE, GRANT, DENY, SUBMIT, SEQ, ACK, NACK, SYNC, CATCHUP,
}


def make(msg_type: str, sender: str, **fields) -> dict:
    """Build a message dict. Example: make(RESERVE, "A1", zone="Z3")"""
    if msg_type not in ALL_TYPES:
        raise ValueError(f"unknown message type: {msg_type}")
    return {"type": msg_type, "sender": sender, "msg_id": uuid.uuid4().hex, **fields}


def encode(msg: dict) -> bytes:
    return json.dumps(msg).encode("utf-8")


def decode(data: bytes) -> dict:
    msg = json.loads(data.decode("utf-8"))
    if msg.get("type") not in ALL_TYPES:
        raise ValueError(f"unknown message type: {msg.get('type')}")
    return msg