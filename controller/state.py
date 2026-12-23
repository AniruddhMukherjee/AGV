"""The reservation table: which zone is held by which AGV.

Requirement covered: fault tolerance
Owner: (assign a group member)

What goes here:
- Reserve, release and look up zones
- Copy the whole table to a controller that restarts and catches up
"""

"""Replicated reservation table: which AGV holds which warehouse zone.

Every controller keeps a full copy. The table is changed ONLY by COMMITTED commands from the
ordered log (multicast.on_deliver), so every copy applies the same commands in the same order
and reaches the same result. An entry that is later thrown away (an old leader numbered it while
cut off) never reaches any table. A restarted node rebuilds its table by catching up the log.

Flow of a reservation
  1. An AGV sends RESERVE {zones, req_id} to a controller (normally the leader).
     A follower forwards the request to the leader unchanged.
  2. The leader submits the command to the ordered log.
  3. Once a majority holds the entry (committed), every controller applies it in log order:
       granted if every zone is free or already held by this AGV, otherwise denied.
     All-or-nothing: an AGV reserves its whole path at once, or nothing. This is our
     deadlock rule (no AGV ever holds some zones while waiting for others).
  4. Right after applying it, the leader replies GRANT or DENY.
  5. RELEASE {zones} frees zones the same way (through the log).

Retries and duplicates
  An AGV that gets no reply resends with the SAME req_id. If that request is already in the
  log, the leader does not order it again; it re-sends the stored answer once committed.
  A new leader re-confirms old entries and may send the same answer twice: harmless,
  the AGV matches replies by req_id.

Crashed AGVs
  The leader checks every second which AGVs hold zones. An AGV that is not in the
  membership table for AGV_RELEASE_GRACE seconds (heartbeat removed it) gets a sequenced
  RELEASE_ALL, so every copy frees its zones in the same place in the order.
"""

import threading
import time
import uuid

from common.log import log
from common import messages
from common.settings import AGV_RELEASE_GRACE


class State:
    def __init__(self, node, multicast):
        self.node = node
        self.multicast = multicast

        self._lock = threading.RLock()
        self.zones = {}            # zone -> AGV id holding it
        self.results = {}          # seq -> {"granted", "zones", "agv", "conflicts", "reply_to", "req_id"}
        self.req_seq = {}          # req_id -> seq (every node, for retries)
        self._missing_since = {}   # AGV id -> when the leader first noticed it was gone
        self._release_pending = set()

        node.on(messages.RESERVE, self.handle_request)
        node.on(messages.RELEASE, self.handle_request)
        multicast.on_deliver(self.apply)
        multicast.on_commit(self.reply)

    def start(self) -> None:
        threading.Thread(target=self._sweep_loop, daemon=True).start()

    # --- helpers -------------------------------------------------------------
    def _is_leader(self) -> bool:
        return self.node.membership.leader_id == self.node.node_id

    def held_by(self, agv: str) -> list:
        with self._lock:
            return sorted(z for z, holder in self.zones.items() if holder == agv)

    def summary(self) -> str:
        with self._lock:
            if not self.zones:
                return "none"
            by_agv = {}
            for zone, agv in sorted(self.zones.items()):
                by_agv.setdefault(agv, []).append(zone)
            return ", ".join(f"{agv}:{'+'.join(z)}" for agv, z in sorted(by_agv.items()))

    # --- requests from AGVs ----------------------------------------------------
    def handle_request(self, msg: dict, addr) -> None:
        # The controller that first receives the request records where to answer.
        reply_to = msg.get("reply_to") or [addr[0], addr[1]]
        req_id = msg["req_id"]
        m = self.node.membership

        if not self._is_leader():
            if m.leader_id:
                fwd = dict(msg, reply_to=reply_to)
                self.node.send_to(m.leader_id, fwd)        # forward unchanged to the leader
            return                                        # no leader yet: the AGV retries

        with self._lock:
            seq = self.req_seq.get(req_id)
        if seq is not None:
            # A retry of a request that is already in the log: answer again if committed.
            if seq <= self.multicast.commit_index:
                self._send_reply(seq)
            return

        op = "RESERVE" if msg["type"] == messages.RESERVE else "RELEASE"
        cmd = {"op": op, "agv": msg["sender"], "zones": list(msg["zones"]), "reply_to": reply_to}
        self.multicast.submit(cmd, req_id)

    # --- applying the ordered log (every node, same order) ---------------------
    def apply(self, entry: dict) -> None:
        cmd = entry["cmd"]
        op = cmd.get("op")
        if op not in ("RESERVE", "RELEASE", "RELEASE_ALL"):
            return                                        # e.g. TEST commands
        seq, agv = entry["seq"], cmd["agv"]
        with self._lock:
            if op == "RESERVE":
                conflicts = {z: self.zones[z] for z in cmd["zones"]
                             if z in self.zones and self.zones[z] != agv}
                granted = not conflicts
                if granted:
                    for z in cmd["zones"]:
                        self.zones[z] = agv
                outcome = "granted" if granted else f"denied (held: {conflicts})"
            else:
                zones = cmd["zones"] if op == "RELEASE" else [z for z, h in self.zones.items() if h == agv]
                freed = [z for z in zones if self.zones.get(z) == agv]
                for z in freed:
                    del self.zones[z]
                granted, conflicts = True, {}
                outcome = f"freed {freed}"
                if op == "RELEASE_ALL":
                    self._release_pending.discard(agv)
                    self._missing_since.pop(agv, None)
            self.results[seq] = {"granted": granted, "zones": cmd["zones"], "agv": agv,
                                 "conflicts": conflicts, "reply_to": cmd.get("reply_to"),
                                 "req_id": entry.get("req_id"), "op": op}
            if entry.get("req_id"):
                self.req_seq[entry["req_id"]] = seq
        log(f"[{self.node.node_id}] #{seq} {op} {agv} {cmd['zones']} -> {outcome}")

    # --- answering (leader only, after majority) -------------------------------
    def reply(self, entry: dict) -> None:
        self._send_reply(entry["seq"])

    def _send_reply(self, seq: int) -> None:
        with self._lock:
            r = self.results.get(seq)
        if not r or not r.get("reply_to") or r["op"] == "RELEASE_ALL":
            return
        msg_type = messages.GRANT if r["granted"] else messages.DENY
        msg = self.node.make(msg_type, req_id=r["req_id"], seq=seq, op=r["op"],
                             zones=r["zones"], conflicts=r["conflicts"])
        self.node.send(msg, r["reply_to"])

    # --- releasing zones of crashed AGVs (leader only) -------------------------
    def _sweep_loop(self) -> None:
        while self.node.running.is_set():
            time.sleep(1.0)
            if not self._is_leader():
                self._missing_since.clear()
                self._release_pending.clear()     # a future leader term starts fresh
                continue
            alive = set(self.node.membership.peers(role="agv"))
            with self._lock:
                holders = set(self.zones.values())
            now = time.time()
            for agv in holders:
                if agv in alive:
                    self._missing_since.pop(agv, None)
                    continue
                since = self._missing_since.setdefault(agv, now)
                if now - since >= AGV_RELEASE_GRACE and agv not in self._release_pending:
                    self._release_pending.add(agv)
                    log(f"[{self.node.node_id}] {agv} is gone, releasing its zones {self.held_by(agv)}")
                    cmd = {"op": "RELEASE_ALL", "agv": agv, "zones": self.held_by(agv)}
                    self.multicast.submit(cmd, req_id=f"release-{agv}-{uuid.uuid4().hex[:8]}")