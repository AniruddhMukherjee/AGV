"""Membership table: who is in the cluster, where they are, when we last heard from them.

Discovery fills it, heartbeat updates last_seen, election sets leader_id.
All access goes through the lock because several threads use it.
"""

import threading
import time

from common.settings import HEARTBEAT_INTERVAL


class Membership:
    def __init__(self, own_id: str):
        self.own_id = own_id
        self.leader_id = None
        self.term = 0                    # increases with every new leader; stale leaders have a lower term
        self._peers = {}                 # node_id -> {"addr": (ip, port), "role": str, "last_seen": float}
        self._left = set()               # IDs that said LEAVE: stale heartbeats / PEER_LIST entries are
                                         # ignored; a fresh HELLO (new process, same ID) clears this
        self._lock = threading.Lock()

    def add_or_update(self, node_id: str, addr, role: str, heard: bool = True) -> bool:
        """Add a peer or refresh it. Returns True if the peer is new.
        heard=False: we only heard ABOUT it from someone else (PEER_LIST). It is then stored as
        not recently heard, so it doesn't count towards the group size until its own heartbeat
        arrives; if it never does (it already crashed), the timeout removes it soon."""
        if node_id == self.own_id:
            return False
        with self._lock:
            if node_id in self._left:
                return False             # a late heartbeat or second-hand PEER_LIST of a node that left
            is_new = node_id not in self._peers
            seen = time.time() if heard else time.time() - 1.6 * HEARTBEAT_INTERVAL
            self._peers[node_id] = {"addr": tuple(addr), "role": role, "last_seen": seen}
            return is_new

    def touch(self, node_id: str) -> None:
        """Record that we just heard from this peer (used by heartbeat)."""
        with self._lock:
            if node_id in self._peers:
                self._peers[node_id]["last_seen"] = time.time()

    def mark_left(self, node_id: str) -> None:
        """The node said LEAVE: remove it and never add it again."""
        with self._lock:
            self._left.add(node_id)
        self.remove(node_id)

    def has_left(self, node_id: str) -> bool:
        with self._lock:
            return node_id in self._left

    def rejoined(self, node_id: str) -> None:
        """A HELLO from an ID that left: a new process with that ID (e.g. the same --id
        started again). Accept it again; only stale messages of the old process are blocked."""
        with self._lock:
            self._left.discard(node_id)

    def remove(self, node_id: str) -> None:
        with self._lock:
            self._peers.pop(node_id, None)
            if self.leader_id == node_id:
                self.leader_id = None

    def get(self, node_id: str):
        with self._lock:
            peer = self._peers.get(node_id)
            return dict(peer) if peer else None

    def peers(self, role: str = None) -> dict:
        """Copy of the table, optionally only one role ("controller" or "agv")."""
        with self._lock:
            return {nid: dict(p) for nid, p in self._peers.items() if role is None or p["role"] == role}

    def as_wire_list(self) -> list:
        """Peer list in a JSON-friendly form, for PEER_LIST messages."""
        with self._lock:
            return [{"id": nid, "addr": list(p["addr"]), "role": p["role"]} for nid, p in self._peers.items()]