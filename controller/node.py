"""The main controller program. Starts and connects all the other parts.

Requirement covered: architectural model
Owner: (assign a group member)

What goes here:
- Start the discovery, heartbeat, election and multicast parts
- Accept connections from AGVs and forward their requests to the leader
- Run with: python3 -m controller.node
"""



"""The main controller program. Starts and connects all the other parts.

Requirement covered: architectural model
Owner: (assign a group member)

What goes here:
- Start the discovery, heartbeat, election and multicast parts
- Accept connections from AGVs and forward their requests to the leader
- Run with: python3 -m controller.node
"""



"""One controller process: owns the sockets, the membership table and the message router.

Modules (discovery, heartbeat, election, ...) register a handler per message type:
    node.on(messages.HELLO, self.handle_hello)
Handlers are called as handler(msg, addr).
"""

import threading
import time

from common.log import log
from common import messages, net
from common.lamport import LamportClock
from common.settings import MULTICAST_GROUP, MULTICAST_PORT, USE_IP_MULTICAST


class Node:
    def __init__(self, node_id: str, role: str = "controller"):
        from controller.membership import Membership

        self.node_id = node_id
        self.role = role
        self.membership = Membership(node_id)
        self.clock = LamportClock()                   # Lamport clock, see common/lamport.py

        self.unicast = net.udp_socket()               # direct node-to-node messages
        self.port = self.unicast.getsockname()[1]
        self.discovery_sock = net.udp_broadcast_socket()
        self.mcast_sock = None                        # IP multicast group for SEQ, see multicast()
        if USE_IP_MULTICAST:
            try:
                self.mcast_sock = net.multicast_receive_socket()
                net.enable_multicast_send(self.unicast)   # SEQ leaves from our unicast port, so
                                                          # followers ACK to the right address
            except OSError as e:
                self.mcast_sock = None
                log(f"[{node_id}] IP multicast not available ({e}); sending SEQ by unicast")

        self._handlers = {}
        self.running = threading.Event()
        self.started = time.monotonic()               # for uptime(), see the duplicate-ID check

    # --- routing ---------------------------------------------------------
    def on(self, msg_type: str, handler) -> None:
        self._handlers.setdefault(msg_type, []).append(handler)

    def _dispatch(self, msg: dict, addr) -> None:
        if msg.get("sender") == self.node_id and msg["type"] not in (messages.HELLO, messages.ID_TAKEN):
            return                                    # our own broadcast echoed back
        self.clock.receive(msg.get("lc"))             # receive event (Lamport rule)
        # HELLO and ID_TAKEN with our own ID still go to discovery: it checks whether they
        # are our own echo or a second process started with the same --id.
        for handler in self._handlers.get(msg["type"], []):
            try:
                handler(msg, addr)
            except Exception as e:                    # one bad message must not kill the node
                log(f"[{self.node_id}] error handling {msg['type']}: {e}")

    def _listen(self, sock) -> None:
        while self.running.is_set():
            try:
                msg, addr = net.receive(sock)
            except ConnectionResetError:
                # Windows quirk: after we send UDP to a port nobody listens on any more
                # (a crashed peer), the next recv raises WinError 10054. Not a real error.
                continue
            except OSError:
                if not self.running.is_set():
                    break                             # socket closed on shutdown
                continue
            self._dispatch(msg, addr)

    def uptime(self) -> float:
        return time.monotonic() - self.started

    # --- sending ---------------------------------------------------------
    def make(self, msg_type: str, **fields) -> dict:
        return messages.make(msg_type, self.node_id, **fields)

    def send(self, msg: dict, addr) -> None:
        try:
            net.send(self.unicast, self.clock.stamp(msg), tuple(addr))
        except OSError:
            pass        # peer is gone or unreachable; heartbeat timeout will deal with it

    def send_to(self, node_id: str, msg: dict) -> bool:
        peer = self.membership.get(node_id)
        if peer is None:
            return False
        self.send(msg, peer["addr"])
        return True

    def multicast(self, msg: dict) -> bool:
        """Send once to the IP multicast group (every controller that joined it).
        Returns False if IP multicast is off or unavailable: then the caller uses unicast."""
        if self.mcast_sock is None:
            return False
        try:
            net.send(self.unicast, self.clock.stamp(msg), (MULTICAST_GROUP, MULTICAST_PORT))
            return True
        except OSError:
            return False

    def broadcast(self, msg: dict) -> None:
        net.broadcast(self.unicast, self.clock.stamp(msg))

    # --- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self.running.set()
        for sock in (self.unicast, self.discovery_sock, self.mcast_sock):
            if sock is not None:
                threading.Thread(target=self._listen, args=(sock,), daemon=True).start()

    def stop(self) -> None:
        """Say LEAVE to every peer (twice: UDP may drop one), then close the sockets."""
        leave = self.make(messages.LEAVE, role=self.role)
        peers = [p["addr"] for p in self.membership.peers().values()]
        for _ in range(2):
            for addr in peers:
                self.send(leave, addr)
        self.running.clear()
        for sock in (self.unicast, self.discovery_sock, self.mcast_sock):
            if sock is not None:
                sock.close()
