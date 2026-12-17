"""Leader numbers each request; everyone applies them in that order.

Requirement covered: reliable ordered multicast
Owner: (assign a group member)

What goes here:
- Sequence numbers from the leader
- Followers detect missing numbers and ask for a resend
- Apply requests strictly in order
"""


"""Reliable totally ordered multicast with a sequencer (the leader).

Goal: every controller applies the same commands in the same order, so every copy of the
reservation table stays identical.

How it works
  1. Any controller can submit a command. A follower forwards it to the leader (SUBMIT).
  2. The leader gives it the next global sequence number and term, adds it to its log,
     applies it, and sends it to all followers (SEQ).
  3. Followers apply entries strictly in order: #N only after #N-1. An entry that arrives
     early waits in the hold-back queue.
  4. Lost messages: every SYNC_INTERVAL the leader sends SYNC ("my log ends at #N").
     A follower that is behind, or sees a gap, sends NACK and the leader resends the
     missing entries. This also catches up a node that restarted with an empty log.
  5. Followers send ACK (cumulative: "I have applied everything up to #N").
     An entry is committed once a majority of controllers has it.
  6. Duplicates: entries already applied are ignored (by sequence number); a command
     submitted twice with the same request ID gets only one sequence number.

Majority = more than half of max(MIN_CONTROLLERS, most controllers seen in this run).
It never shrinks when nodes crash, so two isolated halves can never both commit.

Other modules use:
    multicast.submit(command, req_id)     # order a command (a dict)
    multicast.on_deliver(callback)        # callback(entry): every node, in order
    multicast.on_commit(callback)         # callback(entry): leader only, after majority
    multicast.last_applied                # used as the election rank
"""

import random
import threading
import time

from common.log import log
from common import messages
from common.settings import HEARTBEAT_INTERVAL, MIN_CONTROLLERS, NACK_RETRY, SYNC_INTERVAL


class Multicast:
    def __init__(self, node, drop_rate: float = 0.0):
        """drop_rate: for testing only. Fraction of outgoing SEQ messages the leader
        "loses" on purpose, to show that NACK repair works."""
        self.node = node
        self.drop_rate = drop_rate

        self._lock = threading.RLock()
        self.log = {}                  # seq -> entry {"seq", "term", "cmd", "req_id"}
        self.last_applied = 0          # highest seq applied in order
        self._holdback = {}            # seq -> entry that arrived before its predecessors
        self._req_to_seq = {}          # req_id -> seq (leader-side duplicate filter)
        self._acked = {}               # follower id -> highest seq it applied (leader only)
        self.commit_index = 0          # highest committed seq (leader only)
        self._peak_controllers = 1     # most controllers seen at once, including me
        self._last_nack = (0, 0.0)     # (highest seq asked for, when) - avoids repeating NACKs

        self._deliver_callbacks = []
        self._commit_callbacks = []

        node.on(messages.SUBMIT, self.handle_submit)
        node.on(messages.SEQ, self.handle_seq)
        node.on(messages.ACK, self.handle_ack)
        node.on(messages.NACK, self.handle_nack)
        node.on(messages.SYNC, self.handle_sync)

    # --- public API ----------------------------------------------------------
    def on_deliver(self, callback) -> None:
        self._deliver_callbacks.append(callback)

    def on_commit(self, callback) -> None:
        self._commit_callbacks.append(callback)

    def submit(self, cmd: dict, req_id: str) -> bool:
        """Order a command. Returns False if there is no leader yet (caller retries)."""
        m = self.node.membership
        if m.leader_id == self.node.node_id:
            self._sequence(cmd, req_id)
            return True
        if m.leader_id is None:
            return False
        return self.node.send_to(m.leader_id, self.node.make(messages.SUBMIT, cmd=cmd, req_id=req_id))

    def start(self) -> None:
        threading.Thread(target=self._sync_loop, daemon=True).start()

    # --- helpers -------------------------------------------------------------
    def _is_leader(self) -> bool:
        return self.node.membership.leader_id == self.node.node_id

    def _controllers(self) -> dict:
        return self.node.membership.peers(role="controller")

    def _fresh_controllers(self) -> int:
        """Controllers heard from in the last 1.5 heartbeat intervals, including me.
        The peak only counts these: a node that has just died (or was restarted under a new ID)
        stops counting after ~1.5 s instead of staying in the member list until the timeout."""
        now = time.time()
        fresh = [p for p in self._controllers().values() if now - p["last_seen"] <= 1.5 * HEARTBEAT_INTERVAL]
        return len(fresh) + 1

    def majority(self) -> int:
        with self._lock:
            self._peak_controllers = max(self._peak_controllers, self._fresh_controllers())
            size = max(MIN_CONTROLLERS, self._peak_controllers)
        return size // 2 + 1

    def _deliver(self, entry: dict) -> None:
        """Apply one entry (called in sequence order only)."""
        self.log[entry["seq"]] = entry
        self.last_applied = entry["seq"]
        if entry.get("req_id"):
            self._req_to_seq[entry["req_id"]] = entry["seq"]
        log(f"[{self.node.node_id}] deliver #{entry['seq']} (term {entry['term']}): {entry['cmd']}")
        for callback in self._deliver_callbacks:
            try:
                callback(entry)
            except Exception as e:
                log(f"[{self.node.node_id}] error in deliver callback: {e}")

    def _send_seq(self, entry: dict, addr) -> None:
        if self.drop_rate and random.random() < self.drop_rate:
            log(f"[{self.node.node_id}] (test) dropped SEQ #{entry['seq']}")
            return
        self.node.send(self.node.make(messages.SEQ, entry=entry, term=self.node.membership.term), addr)

    # --- leader side ---------------------------------------------------------
    def _sequence(self, cmd: dict, req_id: str) -> None:
        with self._lock:
            if req_id in self._req_to_seq:
                log(f"[{self.node.node_id}] duplicate request {req_id[:8]}, already #{self._req_to_seq[req_id]}")
                return
            if len(self._controllers()) + 1 < self.majority():
                # Second guard next to the election rule: a leader cut off from the majority
                # must not number new commands (they could never commit). The submitter retries.
                log(f"[{self.node.node_id}] no majority reachable, not ordering request {req_id[:8]}")
                return
            entry = {"seq": self.last_applied + 1, "term": self.node.membership.term,
                     "cmd": cmd, "req_id": req_id}
            self._deliver(entry)
            peers = self._controllers()
        for peer in peers.values():
            self._send_seq(entry, peer["addr"])
        self._update_commit()

    def handle_submit(self, msg: dict, addr) -> None:
        if self._is_leader():
            self._sequence(msg["cmd"], msg["req_id"])
        # Not leader (leadership just moved): drop it; the submitter retries.

    def handle_ack(self, msg: dict, addr) -> None:
        if not self._is_leader():
            return
        with self._lock:
            sender = msg["sender"]
            self._acked[sender] = max(self._acked.get(sender, 0), msg["upto"])
        self._update_commit()

    def _update_commit(self) -> None:
        with self._lock:
            alive = set(self._controllers())
            newly = []
            for seq in range(self.commit_index + 1, self.last_applied + 1):
                have = 1 + sum(1 for n, upto in self._acked.items() if n in alive and upto >= seq)
                if have < self.majority():
                    break
                self.commit_index = seq
                newly.append(self.log[seq])
        if len(newly) == 1:
            log(f"[{self.node.node_id}] committed #{newly[0]['seq']} (majority {self.majority()})")
        elif newly:
            # e.g. a new leader re-confirming the entries it received as a follower
            log(f"[{self.node.node_id}] committed #{newly[0]['seq']}..#{newly[-1]['seq']} "
                f"({len(newly)} entries, majority {self.majority()})")
        for entry in newly:
            for callback in self._commit_callbacks:
                try:
                    callback(entry)
                except Exception as e:
                    log(f"[{self.node.node_id}] error in commit callback: {e}")

    def handle_nack(self, msg: dict, addr) -> None:
        if not self._is_leader():
            return
        with self._lock:
            missing = [self.log[s] for s in range(msg["from_seq"], msg["to_seq"] + 1) if s in self.log]
        if missing:
            log(f"[{self.node.node_id}] {msg['sender']} missing #{msg['from_seq']}..#{msg['to_seq']}, resending {len(missing)}")
        for entry in missing:
            # resends are never dropped on purpose
            self.node.send(self.node.make(messages.SEQ, entry=entry, term=self.node.membership.term), addr)

    def _sync_loop(self) -> None:
        was_leader = False
        while self.node.running.is_set():
            time.sleep(SYNC_INTERVAL)
            with self._lock:
                self._peak_controllers = max(self._peak_controllers, self._fresh_controllers())
            leader = self._is_leader()
            if leader and not was_leader:
                with self._lock:
                    # New leader: forget old follower progress, continue numbering from own log.
                    # Entries it got as a follower are re-confirmed (committed) once a majority
                    # ACKs them, so commit callbacks must be safe to run twice for the same entry.
                    self._acked = {}
                log(f"[{self.node.node_id}] leading multicast, log ends at #{self.last_applied}")
            was_leader = leader
            if leader:
                msg = self.node.make(messages.SYNC, last_seq=self.last_applied, term=self.node.membership.term)
                for peer in self._controllers().values():
                    self.node.send(msg, peer["addr"])
                self._update_commit()

    # --- follower side -------------------------------------------------------
    def _accept_from(self, msg: dict, term: int) -> bool:
        """Accept ordering messages only from the current leader's term (or a newer one)."""
        m = self.node.membership
        if term < m.term:
            return False
        if term > m.term:
            # A newer term exists. If we were leader, we are an old leader that missed the
            # election (frozen, cut off): step down and follow the new one.
            if m.leader_id == self.node.node_id:
                log(f"[{self.node.node_id}] {msg['sender']} leads a newer term ({term} > {m.term}), stepping down")
            m.term = term
            m.leader_id = msg["sender"]
        return msg["sender"] == m.leader_id      # same term: only the leader's messages count

    def handle_seq(self, msg: dict, addr) -> None:
        # msg["term"] is the sender's current term; entry["term"] is when the entry was created
        # (a new leader resends older entries with their original term).
        if not self._accept_from(msg, msg["term"]):
            return
        entry = msg["entry"]
        with self._lock:
            seq = entry["seq"]
            if seq <= self.last_applied or seq in self._holdback:
                return                                 # duplicate
            self._holdback[seq] = entry
            while self.last_applied + 1 in self._holdback:
                self._deliver(self._holdback.pop(self.last_applied + 1))
            gap_end = min(self._holdback) - 1 if self._holdback else None
            upto = self.last_applied
        if gap_end is not None and gap_end > upto:
            self._nack(upto + 1, gap_end)              # hold-back queue has a gap
        self.node.send(self.node.make(messages.ACK, upto=upto), addr)

    def handle_sync(self, msg: dict, addr) -> None:
        if not self._accept_from(msg, msg["term"]):
            return
        with self._lock:
            upto = self.last_applied
        if msg["last_seq"] > upto:
            self._nack(upto + 1, msg["last_seq"])
        self.node.send(self.node.make(messages.ACK, upto=upto), addr)

    def _nack(self, from_seq: int, to_seq: int) -> None:
        # While catching up, every applied entry would reveal the same remaining gap again
        # (new entries keep arriving in the hold-back queue). Ask for a range only once;
        # ask again only if it grew, or if nothing has filled it after NACK_RETRY seconds
        # (the resend itself may have been lost).
        now = time.time()
        last_to, last_time = self._last_nack
        if to_seq <= last_to and now - last_time < NACK_RETRY:
            return
        self._last_nack = (to_seq, now)
        leader = self.node.membership.leader_id
        if leader:
            log(f"[{self.node.node_id}] missing #{from_seq}..#{to_seq}, sending NACK")
            self.node.send_to(leader, self.node.make(messages.NACK, from_seq=from_seq, to_seq=to_seq))