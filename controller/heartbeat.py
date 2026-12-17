"""Send 'I am alive' messages and detect nodes that stopped.

Requirement covered: fault tolerance
Owner: (assign a group member)

What goes here:
- Send heartbeats on a timer
- Report a node as failed after a timeout
"""


"""Heartbeat failure detection.

Every HEARTBEAT_INTERVAL seconds a node:
  1. sends HEARTBEAT to every peer it knows, and
  2. removes any peer it hasn't heard from for HEARTBEAT_TIMEOUT seconds.

Other modules can react to a dead peer with:
    heartbeat.on_peer_dead(callback)      # callback(node_id, role)
Election uses this to notice a dead leader.

A node that shuts down cleanly (Ctrl+C) sends LEAVE first. It is handled exactly like a
heartbeat timeout, only at once. This matters with automatic IDs: a node restarted quickly
comes back with a new ID, and without LEAVE the old ID would still count as a member for up
to HEARTBEAT_TIMEOUT, so the group would look bigger than it is (and the majority would rise).
"""

import threading
import time

from common.log import log
from common import messages
from common.net import local_ip
from common.settings import HEARTBEAT_INTERVAL, HEARTBEAT_TIMEOUT


class Heartbeat:
    def __init__(self, node):
        self.node = node
        self._dead_callbacks = []
        node.on(messages.HEARTBEAT, self.handle_heartbeat)
        node.on(messages.LEAVE, self.handle_leave)

    def on_peer_dead(self, callback) -> None:
        self._dead_callbacks.append(callback)

    def start(self) -> None:
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self) -> None:
        while self.node.running.is_set():
            beat = self.node.make(messages.HEARTBEAT, role=self.node.role, ip=local_ip(), port=self.node.port)
            for node_id, peer in self.node.membership.peers().items():
                self.node.send(beat, peer["addr"])
            self._check_timeouts()
            time.sleep(HEARTBEAT_INTERVAL)

    def _check_timeouts(self) -> None:
        now = time.time()
        for node_id, peer in self.node.membership.peers().items():
            if now - peer["last_seen"] > HEARTBEAT_TIMEOUT:
                self.node.membership.remove(node_id)
                log(f"[{self.node.node_id}] {node_id} ({peer['role']}) missed heartbeats, removed")
                self._peer_gone(node_id, peer["role"])

    def handle_leave(self, msg: dict, addr) -> None:
        sender = msg["sender"]
        peer = self.node.membership.get(sender)
        self.node.membership.mark_left(sender)
        if peer is None:
            return                                    # already removed (second copy of LEAVE)
        log(f"[{self.node.node_id}] {sender} ({peer['role']}) left")
        self._peer_gone(sender, peer["role"])

    def _peer_gone(self, node_id: str, role: str) -> None:
        for callback in self._dead_callbacks:
            try:
                callback(node_id, role)
            except Exception as e:
                log(f"[{self.node.node_id}] error in peer-dead callback: {e}")

    def handle_heartbeat(self, msg: dict, addr) -> None:
        sender = msg["sender"]
        known = self.node.membership.get(sender)
        if (known is not None and known["role"] == "agv" and msg["role"] == "agv"
                and known["addr"] != (msg.get("ip") or addr[0], msg["port"])
                and time.time() - known["last_seen"] <= 1.5 * HEARTBEAT_INTERVAL):
            return                                    # a second AGV with a clashing ID: see discovery
        # A heartbeat from someone we don't know (e.g. we removed them during a network hiccup,
        # or missed their HELLO): add them back instead of ignoring them.
        if self.node.membership.add_or_update(sender, (msg.get("ip") or addr[0], msg["port"]), msg["role"]):
            log(f"[{self.node.node_id}] {sender} ({msg['role']}) is back (heard its heartbeat)")
        else:
            self.node.membership.touch(sender)