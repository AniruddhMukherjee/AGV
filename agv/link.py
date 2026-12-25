"""Link: how an AGV talks to the controller group. No driving logic here.

What it does:
  1. Discovery: broadcasts HELLO (role "agv"); a controller answers with PEER_LIST
     (all controllers + current leader).
  2. Liveness, both ways: sends HEARTBEAT to every known controller every second, so they
     know this AGV is alive (if it stops, they free its zones). Controllers heartbeat us too:
     a controller not heard for HEARTBEAT_TIMEOUT is treated as unreachable, and a
     controller we hear for the first time (e.g. started later) is added.
  3. Requests: request(op, zones, req_id) sends RESERVE / RELEASE and waits for GRANT / DENY.
     - First to the leader, then to the other live controllers in turn (a follower forwards
       to the current leader, so this still works right after a leader change).
     - Every resend carries the SAME req_id, so the controllers order it at most once.
     - Whoever answers GRANT / DENY is the leader: we remember it for the next request.
     - After AGV_RETRIES unanswered sends it returns None. The caller decides what to do,
       and should retry with the same req_id (see new_request_id()).

No answer at all usually means no controller can decide right now (no majority reachable,
or all controllers down). The safe reaction for a vehicle is to wait, not to move.
"""

import os
import socket
import threading
import time
import uuid

from common import messages, net
from common.lamport import LamportClock
from common.log import log
from common.settings import (AGV_REPLY_TIMEOUT, AGV_RETRIES, BUFFER_SIZE,
                             HEARTBEAT_INTERVAL, HEARTBEAT_TIMEOUT)


class Link:
    def __init__(self, agv_id: str):
        self.id = agv_id
        self.sock = net.udp_socket()
        self.sock.settimeout(0.5)                    # lets the listener notice stop()
        self.ip = net.local_ip()
        self.port = self.sock.getsockname()[1]
        self.running = threading.Event()
        self.clock = LamportClock()                  # Lamport clock, see common/lamport.py
        self._lock = threading.Lock()
        self._controllers = {}                       # id -> {"addr": (ip, port), "last_seen": t}
        self.leader = None
        self._replies = {}                           # req_id -> GRANT / DENY message
        self._pending = set()                        # req_ids we are waiting for right now
        self._reply_arrived = threading.Condition(self._lock)

    # --- lifecycle ---------------------------------------------------------------
    def start(self, wait: float = 1.5) -> bool:
        """Start listening, announce ourselves, start heartbeats.
        Returns True once at least one controller is known."""
        self.running.set()
        threading.Thread(target=self._listen, daemon=True).start()
        hello = self._make(messages.HELLO, role="agv", ip=self.ip, port=self.port)
        for _ in range(3):                           # UDP can drop packets: say it a few times
            try:
                net.broadcast(self.sock, self.clock.stamp(hello))
            except OSError:
                pass
            time.sleep(wait / 3)
        threading.Thread(target=self._heartbeat_loop, daemon=True).start()
        log(f"[{self.id}] controllers: {self.controllers()}  leader: {self.leader}")
        return bool(self.controllers())

    def stop(self) -> None:
        """Say LEAVE to every known controller (twice: UDP may drop one), then close."""
        leave = self._make(messages.LEAVE, role="agv")
        with self._lock:
            addrs = [info["addr"] for info in self._controllers.values()]
        for _ in range(2):
            for addr in addrs:
                self._send(leave, addr)
        self.running.clear()
        try:
            self.sock.close()
        except OSError:
            pass

    # --- what we know ------------------------------------------------------------
    def controllers(self) -> list[str]:
        """Controllers heard from recently (or just learned from PEER_LIST)."""
        now = time.time()
        with self._lock:
            return sorted(c for c, info in self._controllers.items()
                          if now - info["last_seen"] <= HEARTBEAT_TIMEOUT)

    def _add_controller(self, cid: str, addr) -> None:
        with self._lock:
            new = cid not in self._controllers
            self._controllers[cid] = {"addr": tuple(addr), "last_seen": time.time()}
        if new:
            log(f"[{self.id}] knows controller {cid} at {tuple(addr)}")

    # --- requests ----------------------------------------------------------------
    @staticmethod
    def new_request_id() -> str:
        return uuid.uuid4().hex

    def request(self, msg_type: str, zones: list[str], req_id: str) -> dict | None:
        """Send RESERVE / RELEASE and wait for GRANT / DENY. Returns the reply or None."""
        for attempt in range(1, AGV_RETRIES + 1):
            target = self._pick_target(attempt)
            if target is None:
                log(f"[{self.id}] no live controller known, waiting (attempt {attempt})")
                time.sleep(AGV_REPLY_TIMEOUT)
                continue
            cid, addr = target
            with self._lock:
                self._pending.add(req_id)
            self._send(self._make(msg_type, zones=zones, req_id=req_id), addr)
            reply = self._wait_reply(req_id, AGV_REPLY_TIMEOUT)
            if reply is not None:
                return reply
            log(f"[{self.id}] no answer from {cid} to {msg_type} {zones} "
                f"(attempt {attempt}/{AGV_RETRIES}), trying the next controller")
        return None

    def _pick_target(self, attempt: int):
        """Attempt 1: the leader (if alive). Later attempts: rotate through live controllers."""
        live = self.controllers()
        if not live:
            return None
        order = ([self.leader] if self.leader in live else []) + [c for c in live if c != self.leader]
        cid = order[(attempt - 1) % len(order)]
        with self._lock:
            return cid, self._controllers[cid]["addr"]

    def _wait_reply(self, req_id: str, timeout: float) -> dict | None:
        deadline = time.time() + timeout
        with self._reply_arrived:
            while req_id not in self._replies:
                remaining = deadline - time.time()
                if remaining <= 0:
                    self._pending.discard(req_id)
                    return None
                self._reply_arrived.wait(remaining)
            self._pending.discard(req_id)
            return self._replies.pop(req_id)

    # --- background threads --------------------------------------------------------
    def _listen(self) -> None:
        while self.running.is_set():
            try:
                data, addr = self.sock.recvfrom(BUFFER_SIZE)
                msg = messages.decode(data)
            except (socket.timeout, ConnectionResetError, ValueError):
                continue                             # timeout tick, Windows UDP quirk, junk
            except OSError:
                break                                # socket closed by stop()
            msg["L"] = self.clock.receive(msg.get("lc"))   # receive event; L shown in the AGV's log
            kind = msg["type"]
            if kind == messages.PEER_LIST:
                me = msg["me"]
                self._add_controller(me["id"], (me.get("ip") or addr[0], me["port"]))
                for p in msg["peers"]:
                    if p["role"] == "controller":
                        self._add_controller(p["id"], p["addr"])
                if msg.get("leader"):
                    self.leader = msg["leader"]
            elif kind == messages.HEARTBEAT and msg.get("role") == "controller":
                self._add_controller(msg["sender"], (msg.get("ip") or addr[0], msg["port"]))
            elif kind == messages.ID_TAKEN:
                log(f"[{self.id}] another AGV already uses the ID {self.id} (told by {msg['sender']}). "
                    f"Start this AGV again: it gets a new ID. Exiting.")
                os._exit(1)
            elif kind in (messages.GRANT, messages.DENY):
                self.leader = msg["sender"]          # only the leader answers
                with self._reply_arrived:
                    if msg["req_id"] in self._pending:   # ignore late duplicates
                        self._replies[msg["req_id"]] = msg
                        self._reply_arrived.notify_all()

    def _heartbeat_loop(self) -> None:
        while self.running.is_set():
            beat = self._make(messages.HEARTBEAT, role="agv", ip=self.ip, port=self.port)
            with self._lock:
                addrs = [info["addr"] for info in self._controllers.values()]
            for addr in addrs:                       # also to silent ones: they may come back
                self._send(beat, addr)
            time.sleep(HEARTBEAT_INTERVAL)

    def _send(self, msg: dict, addr) -> None:
        try:
            net.send(self.sock, self.clock.stamp(msg), addr)
        except OSError:
            pass                                     # network down (e.g. cable out): just retry later

    def _make(self, msg_type: str, **fields) -> dict:
        return messages.make(msg_type, self.id, **fields)
