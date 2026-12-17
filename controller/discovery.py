"""Announce myself on the network and listen for other nodes.

Requirement covered: dynamic discovery
Owner: (assign a group member)

What goes here:
- Periodic UDP announcement
- Keep a list of known nodes, remove ones that stop announcing
"""

"""Dynamic discovery over UDP broadcast. No fixed IPs, no registry.

1. A new node broadcasts HELLO with its role and unicast port: a few times quickly at startup
   (UDP can drop packets), then every HELLO_INTERVAL seconds for as long as it runs.
   The HELLO carries the sender's own IP; receivers use it instead of the packet's source IP.
2. A controller that hears a HELLO from a node it does not know yet (or a known node on a new port,
   i.e. restarted) adds it and replies directly with PEER_LIST: itself, all peers it knows,
   the current leader and term. Re-announcements from known nodes get no reply.
3. The new node merges that list into its membership table.

Duplicate IDs: node IDs are given by hand (--id), so two processes could get the same one,
which would break the election. A node that hears a HELLO with its own ID from a different
IP:port replies ID_TAKEN with its uptime. Both sides do this; the younger process exits.

Why re-announce: a node cannot tell "I am the first" from "my broadcast was lost".
If two groups form, the periodic HELLO lets them find each other within HELLO_INTERVAL;
election then merges them under one leader (see on_new_peer in election.py).
"""

import os
import threading
import time

from common.log import log
from common import messages
from common.net import local_ip
from common.settings import (HEARTBEAT_INTERVAL, HELLO_INTERVAL, HELLO_STARTUP_GAP,
                             HELLO_STARTUP_REPEATS)


class Discovery:
    def __init__(self, node):
        self.node = node
        self._new_peer_callbacks = []
        node.on(messages.HELLO, self.handle_hello)
        node.on(messages.PEER_LIST, self.handle_peer_list)
        node.on(messages.ID_TAKEN, self.handle_id_taken)

    def on_new_peer(self, callback) -> None:
        """callback(node_id, role) runs whenever a node we did not know is added."""
        self._new_peer_callbacks.append(callback)

    def _notify_new(self, node_id: str, role: str) -> None:
        for callback in self._new_peer_callbacks:
            try:
                callback(node_id, role)
            except Exception as e:
                log(f"[{self.node.node_id}] error in new-peer callback: {e}")

    def start(self) -> None:
        threading.Thread(target=self._announce, daemon=True).start()

    def _send_hello(self) -> None:
        self.node.broadcast(self.node.make(messages.HELLO, role=self.node.role,
                                           ip=local_ip(), port=self.node.port))

    def _announce(self) -> None:
        for _ in range(HELLO_STARTUP_REPEATS):
            self._send_hello()
            time.sleep(HELLO_STARTUP_GAP)
        while self.node.running.is_set():
            time.sleep(HELLO_INTERVAL)
            self._send_hello()

    def handle_hello(self, msg: dict, addr) -> None:
        sender = msg["sender"]
        if sender == self.node.node_id:
            self._check_id_clash(msg, addr)
            return
        if self.node.membership.has_left(sender):
            self.node.membership.rejoined(sender)     # HELLO = a new process: accept it again
        # Use the IP the sender advertises, not the packet's source IP: a laptop with several
        # adapters (e.g. Windows Mobile Hotspot, 192.168.137.1) sends the same HELLO out of each,
        # with different source IPs, which made the address flip back and forth.
        peer_addr = (msg.get("ip") or addr[0], msg["port"])
        known = self.node.membership.get(sender)
        if known is not None and known["addr"] == peer_addr:
            self.node.membership.touch(sender)        # just a re-announcement: no reply needed
            return
        if known is not None and self._agv_id_clash(sender, known, msg["role"], peer_addr):
            return

        if known is None:
            self._drop_replaced(sender, msg["role"], peer_addr[0])
        self.node.membership.add_or_update(sender, peer_addr, msg["role"])
        if known is None:
            log(f"[{self.node.node_id}] discovered {sender} ({msg['role']}) at {peer_addr}")
            self._notify_new(sender, msg["role"])
        else:
            log(f"[{self.node.node_id}] {sender} restarted, now at {peer_addr}")

        if self.node.role != "controller":
            return                                    # only controllers answer
        reply = self.node.make(
            messages.PEER_LIST,
            me={"id": self.node.node_id, "ip": local_ip(), "port": self.node.port, "role": self.node.role},
            peers=self.node.membership.as_wire_list(),
            leader=self.node.membership.leader_id,
            term=self.node.membership.term,
        )
        self.node.send(reply, peer_addr)

    # --- restarts ---------------------------------------------------------------
    def _drop_replaced(self, new_id: str, role: str, ip: str) -> None:
        """A restarted node comes back with a NEW automatic ID. Until the heartbeat timeout
        removes the old ID, both would count as members (e.g. 4 controllers instead of 3),
        which would raise the majority for good. So: if a new node appears from the same IP
        as a node of the same role that has already gone silent, treat it as a restart and
        drop the old entry now. Nodes that are still sending heartbeats are never dropped,
        so several controllers on one machine (testing) are not affected."""
        silent_for = 1.5 * HEARTBEAT_INTERVAL
        now = time.time()
        for old_id, p in self.node.membership.peers(role).items():
            if p["addr"][0] == ip and now - p["last_seen"] > silent_for:
                self.node.membership.remove(old_id)
                log(f"[{self.node.node_id}] {new_id} at {ip} looks like a restart of silent {old_id}, "
                    f"dropping {old_id}")

    # --- duplicate IDs ---------------------------------------------------------
    def _agv_id_clash(self, sender: str, known: dict, role: str, peer_addr) -> bool:
        """Two AGVs with the same ID would share one set of reservations (an AGV never
        conflicts with itself), so one could be granted a zone the other holds.
        AGVs announce HELLO only at startup, so a HELLO with a known AGV ID from another
        address, while the first one is still alive, comes from a newer process: tell it
        ID_TAKEN and keep the original's address. (A restarted AGV has a new random ID, so
        this is never a restart.)"""
        if role != "agv" or known["role"] != "agv":
            return False
        if time.time() - known["last_seen"] > 1.5 * HEARTBEAT_INTERVAL:
            return False                              # the old one is gone: treat as a move
        log(f"[{self.node.node_id}] AGV ID {sender} is already used by the AGV at {known['addr']}; "
            f"telling the new one at {peer_addr} (ID_TAKEN)")
        self.node.send(self.node.make(messages.ID_TAKEN, uptime=float("inf"), clash=sender), peer_addr)
        return True

    def _check_id_clash(self, msg: dict, addr) -> None:
        their_addr = (msg.get("ip") or addr[0], msg["port"])
        if their_addr == (local_ip(), self.node.port):
            return                                    # our own broadcast echoed back
        log(f"[{self.node.node_id}] another process uses my ID {self.node.node_id} at {their_addr}")
        self.node.send(self.node.make(messages.ID_TAKEN, uptime=self.node.uptime()), their_addr)

    def handle_id_taken(self, msg: dict, addr) -> None:
        if self.node.uptime() < msg["uptime"]:
            log(f"[{self.node.node_id}] ID {self.node.node_id} is already taken by a node at {addr[0]} "
                f"that started earlier. Start this one again (it gets a new ID). Exiting.")
            os._exit(1)
        # we are the older one: the other process gets our ID_TAKEN and exits

    def handle_peer_list(self, msg: dict, addr) -> None:
        me = msg["me"]
        m = self.node.membership
        if m.add_or_update(me["id"], (me.get("ip") or addr[0], me["port"]), me["role"]):
            log(f"[{self.node.node_id}] discovered {me['id']} ({me['role']}) via PEER_LIST")
            self._notify_new(me["id"], me["role"])
        for p in msg["peers"]:
            # Second-hand entries are only added, never refreshed: the sender may still list
            # a node that already crashed, and refreshing would keep it alive here.
            if m.get(p["id"]) is None and p["id"] != self.node.node_id:
                if m.add_or_update(p["id"], p["addr"], p["role"], heard=False):
                    log(f"[{self.node.node_id}] learned about {p['id']} ({p['role']}) from {me['id']}")
                    self._notify_new(p["id"], p["role"])
        if msg.get("term", 0) > m.term:
            m.term = msg["term"]          # so a restarted node never starts with an old term
        if msg.get("leader") and m.leader_id is None:
            m.leader_id = msg["leader"]