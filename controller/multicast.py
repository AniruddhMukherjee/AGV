"""Leader numbers each request; everyone applies them in that order.

Requirement covered: reliable ordered multicast
Owner: (assign a group member)

What goes here:
- Sequence numbers from the leader
- Followers detect missing numbers and ask for a resend
- Apply requests strictly in order
"""


"""Leader numbers each request; everyone applies them in that order.

Requirement covered: reliable ordered multicast
Owner: (assign a group member)

What goes here:
- Sequence numbers from the leader
- Followers detect missing numbers and ask for a resend
- Apply requests strictly in order
"""


"""Reliable totally ordered multicast with a sequencer (the leader), with Raft's safety rules.

Goal: every controller applies the same COMMITTED commands in the same order, so every copy
of the reservation table stays identical, also after leader crashes and network splits.

Words
  received   the entry is in this node's log (it may still be thrown away)
  committed  a majority of controllers has the entry: it can never be lost or changed
  applied    the entry has been executed on this node's reservation table

How it works
  1. Any controller can submit a command. A follower forwards it to the leader (SUBMIT).
  2. The leader gives it the next sequence number and its term, adds it to its log and
     sends it to all followers (SEQ).
  3. Followers add entries to their log strictly in order: #N only after #N-1. An entry
     that arrives early waits in the hold-back queue.
  4. Followers send ACK (cumulative: "my log holds everything up to #N"). An entry is
     committed once a majority holds it. The leader sends its commit point with every
     SEQ and SYNC.
  5. Every node applies an entry to its table only once it is committed. So a decision
     that is later thrown away never reaches any table. The leader answers the AGV
     (GRANT / DENY) at that moment.
  6. Lost messages: every SYNC_INTERVAL the leader sends SYNC ("my log ends at #N,
     committed up to #C"). A follower that is behind, or sees a gap, sends NACK and the
     leader resends the missing entries. This also catches up a restarted node.
  7. Duplicates: entries already in the log are ignored (by sequence number); a command
     submitted twice with the same request ID gets only one sequence number.

Safety rules (from Raft), for leader changes and network splits
  - Truncation: a node that starts following a leader of a NEW term drops every entry above
    its commit point and fetches them again from that leader. Those entries were never
    known to be committed, so the new leader's version wins. This is what repairs an old
    leader that numbered requests while it was cut off.
  - Up-to-date rank: nodes are compared by (term of last entry, last sequence number), so a
    node holding stale entries from an old term never wins against one holding newer ones.
    The election uses rank_key(); a node also refuses to follow a "new leader" whose log
    is less up to date than its own, and starts an election instead.
  - A new leader first adds a NOOP entry in its own term, and only counts entries as
    committed through an entry of its OWN term (earlier ones commit together with it).
    Without this, an entry from an old term could look committed and later be replaced
    (Raft paper, figure 8).

Majority = more than half of max(MIN_CONTROLLERS, most controllers seen in this run).

Other modules use:
    multicast.submit(command, req_id)     # order a command (a dict)
    multicast.on_deliver(callback)        # callback(entry): every node, in order, once COMMITTED
    multicast.on_commit(callback)         # callback(entry): leader only, right after on_deliver
    multicast.on_stale_leader(callback)   # callback(): a less up-to-date node claims leadership
    multicast.rank_key()                  # (last term, last seq): the election rank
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
        self.last_received = 0         # end of the log (all entries up to here are present)
        self.commit_index = 0          # highest seq known to be committed
        self.last_applied = 0          # highest seq applied to the table (<= commit_index)
        self._holdback = {}            # seq -> entry that arrived before its predecessors
        self._req_to_seq = {}          # req_id -> seq of entries in the log (duplicate filter)
        self._acked = {}               # follower id -> highest seq in its log (leader only)
        self._following_term = None    # term of the leader our uncommitted entries came from
        self._noop_term = None         # term in which this node (as leader) added its NOOP
        self._peak_controllers = 1     # most controllers seen at once, including me
        self._last_nack = (0, 0.0)     # (highest seq asked for, when) - avoids repeating NACKs

        self._deliver_callbacks = []
        self._commit_callbacks = []
        self._stale_leader_callbacks = []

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

    def on_stale_leader(self, callback) -> None:
        self._stale_leader_callbacks.append(callback)

    def submit(self, cmd: dict, req_id: str) -> bool:
        """Order a command. Returns False if there is no leader yet (caller retries)."""
        m = self.node.membership
        if m.leader_id == self.node.node_id:
            self._sequence(cmd, req_id)
            return True
        if m.leader_id is None:
            return False
        return self.node.send_to(m.leader_id, self.node.make(messages.SUBMIT, cmd=cmd, req_id=req_id))

    def rank_key(self) -> tuple:
        """(term of the last entry, last seq): how up to date this node's log is."""
        with self._lock:
            return (self._last_term(), self.last_received)

    def start(self) -> None:
        threading.Thread(target=self._sync_loop, daemon=True).start()

    # --- helpers -------------------------------------------------------------
    def _is_leader(self) -> bool:
        return self.node.membership.leader_id == self.node.node_id

    def _controllers(self) -> dict:
        return self.node.membership.peers(role="controller")

    def _last_term(self) -> int:
        return self.log[self.last_received]["term"] if self.last_received else 0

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

    def _append(self, entry: dict) -> None:
        """Add the next entry to the log (lock held). Nothing is applied here."""
        self.log[entry["seq"]] = entry
        self.last_received = entry["seq"]
        if entry.get("req_id"):
            self._req_to_seq[entry["req_id"]] = entry["seq"]

    def _apply_upto(self, commit: int) -> list:
        """Apply committed entries in order, up to `commit` (lock held). Returns them."""
        applied = []
        target = min(commit, self.last_received)
        if target > self.commit_index:
            self.commit_index = target
        while self.last_applied < self.commit_index:
            entry = self.log[self.last_applied + 1]
            self.last_applied = entry["seq"]
            lc = self.node.clock.tick()               # applying an entry is a local event
            log(f"[{self.node.node_id}] deliver #{entry['seq']} (term {entry['term']}, L={lc}): {entry['cmd']}")
            for callback in self._deliver_callbacks:
                try:
                    callback(entry)
                except Exception as e:
                    log(f"[{self.node.node_id}] error in deliver callback: {e}")
            applied.append(entry)
        return applied

    def _truncate_uncommitted(self, new_term: int, leader: str) -> None:
        """Following a leader of a new term: drop every entry above the commit point (lock held).
        They were never known to be committed; the new leader's version is fetched with NACK."""
        self._following_term = new_term
        self._holdback.clear()
        self._last_nack = (0, 0.0)
        if self.last_received <= self.commit_index:
            return
        dropped = list(range(self.commit_index + 1, self.last_received + 1))
        for seq in dropped:
            entry = self.log.pop(seq)
            if entry.get("req_id") and self._req_to_seq.get(entry["req_id"]) == seq:
                del self._req_to_seq[entry["req_id"]]
        self.last_received = self.commit_index
        log(f"[{self.node.node_id}] following {leader} (term {new_term}): dropped uncommitted "
            f"#{dropped[0]}..#{dropped[-1]}, fetching the leader's version")

    def _leader_fields(self) -> dict:
        return {"term": self.node.membership.term, "commit": self.commit_index,
                "leader_rank": list(self.rank_key())}

    def _send_seq(self, entry: dict, addr, may_drop: bool = True) -> None:
        if may_drop and self.drop_rate and random.random() < self.drop_rate:
            log(f"[{self.node.node_id}] (test) dropped SEQ #{entry['seq']}")
            return
        self.node.send(self.node.make(messages.SEQ, entry=entry, **self._leader_fields()), addr)

    def _send_seq_to_all(self, entry: dict, peers: dict) -> None:
        """New entry -> every follower: one IP multicast send if available (slides 07),
        else one unicast per follower. Resends after NACK always go by unicast."""
        if self.drop_rate and random.random() < self.drop_rate:
            log(f"[{self.node.node_id}] (test) dropped SEQ #{entry['seq']}")
            return
        if self.node.multicast(self.node.make(messages.SEQ, entry=entry, **self._leader_fields())):
            return
        for peer in peers.values():
            self._send_seq(entry, peer["addr"], may_drop=False)

    # --- leader side ---------------------------------------------------------
    def _sequence(self, cmd: dict, req_id: str) -> bool:
        """Number a command and send it to the followers. Returns True if it was added."""
        with self._lock:
            if req_id in self._req_to_seq:
                log(f"[{self.node.node_id}] duplicate request {req_id[:8]}, already #{self._req_to_seq[req_id]}")
                return False
            if len(self._controllers()) + 1 < self.majority():
                # Second guard next to the election rule: a leader cut off from the majority
                # must not number new commands (they could never commit). The submitter retries.
                log(f"[{self.node.node_id}] no majority reachable, not ordering request {req_id[:8]}")
                return False
            entry = {"seq": self.last_received + 1, "term": self.node.membership.term,
                     "cmd": cmd, "req_id": req_id}
            self._append(entry)
            peers = self._controllers()
        self._send_seq_to_all(entry, peers)
        self._update_commit()
        return True

    def handle_submit(self, msg: dict, addr) -> None:
        if self._is_leader():
            self._sequence(msg["cmd"], msg["req_id"])
        # Not leader (leadership just moved): drop it; the submitter retries.

    def handle_ack(self, msg: dict, addr) -> None:
        if not self._is_leader() or msg.get("term") != self.node.membership.term:
            return                                     # an ACK from an older term counts for nothing
        with self._lock:
            sender = msg["sender"]
            self._acked[sender] = max(self._acked.get(sender, 0), msg["upto"])
        self._update_commit()

    def _update_commit(self) -> None:
        """Commit up to the highest entry of the CURRENT term that a majority holds."""
        term = self.node.membership.term
        with self._lock:
            alive = set(self._controllers())
            need = self.majority()
            target = self.commit_index
            for seq in range(self.last_received, self.commit_index, -1):
                have = 1 + sum(1 for n, upto in self._acked.items() if n in alive and upto >= seq)
                if have >= need and self.log[seq]["term"] == term:
                    target = seq
                    break
            newly = self._apply_upto(target) if target > self.commit_index else []
        if len(newly) == 1:
            log(f"[{self.node.node_id}] committed #{newly[0]['seq']} (majority {need})")
        elif newly:
            # e.g. a new leader re-confirming the entries it received as a follower
            log(f"[{self.node.node_id}] committed #{newly[0]['seq']}..#{newly[-1]['seq']} "
                f"({len(newly)} entries, majority {need})")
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
            self._send_seq(entry, addr, may_drop=False)  # resends are never dropped on purpose

    def _sync_loop(self) -> None:
        was_leader = False
        while self.node.running.is_set():
            time.sleep(SYNC_INTERVAL)
            with self._lock:
                self._peak_controllers = max(self._peak_controllers, self._fresh_controllers())
            leader = self._is_leader()
            term = self.node.membership.term
            if leader and not was_leader:
                with self._lock:
                    # New leader: forget old follower progress, keep its own log (it is the most
                    # up to date, that's why it won), continue numbering after it.
                    self._acked = {}
                    self._following_term = term
                log(f"[{self.node.node_id}] leading multicast, log ends at #{self.last_received}, "
                    f"committed up to #{self.commit_index}")
            was_leader = leader
            if leader:
                if self._noop_term != term and self._sequence({"op": "NOOP"}, f"noop-{self.node.node_id}-{term}"):
                    self._noop_term = term             # entries from older terms commit with it
                with self._lock:
                    msg = self.node.make(messages.SYNC, last_seq=self.last_received, **self._leader_fields())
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
            theirs, mine = tuple(msg.get("leader_rank") or (0, 0)), self.rank_key()
            if theirs < mine:
                # Its log is less up to date than ours: following it could lose committed
                # entries. Refuse, and hold an election instead (we outrank it).
                log(f"[{self.node.node_id}] {msg['sender']} claims term {term} but its log {theirs} "
                    f"is behind mine {mine}; not following, starting an election")
                for callback in self._stale_leader_callbacks:
                    try:
                        callback()
                    except Exception as e:
                        log(f"[{self.node.node_id}] error in stale-leader callback: {e}")
                return False
            # A newer term exists. If we were leader, we are an old leader that missed the
            # election (frozen, cut off): step down and follow the new one.
            if m.leader_id == self.node.node_id:
                log(f"[{self.node.node_id}] {msg['sender']} leads a newer term ({term} > {m.term}), stepping down")
            m.term = term
            m.leader_id = msg["sender"]
        if msg["sender"] != m.leader_id:                 # same term: only the leader's messages count
            return False
        with self._lock:
            if self._following_term != term:
                self._truncate_uncommitted(term, msg["sender"])
        return True

    def handle_seq(self, msg: dict, addr) -> None:
        # msg["term"] is the sender's current term; entry["term"] is when the entry was created
        # (a new leader resends older entries with their original term).
        if not self._accept_from(msg, msg["term"]):
            return
        entry = msg["entry"]
        with self._lock:
            seq = entry["seq"]
            if seq > self.last_received and seq not in self._holdback:
                self._holdback[seq] = entry
                while self.last_received + 1 in self._holdback:
                    self._append(self._holdback.pop(self.last_received + 1))
            self._apply_upto(msg.get("commit", 0))
            gap_end = min(self._holdback) - 1 if self._holdback else None
            upto = self.last_received
        if gap_end is not None and gap_end > upto:
            self._nack(upto + 1, gap_end)              # hold-back queue has a gap
        self.node.send(self.node.make(messages.ACK, upto=upto, term=self.node.membership.term), addr)

    def handle_sync(self, msg: dict, addr) -> None:
        if not self._accept_from(msg, msg["term"]):
            return
        with self._lock:
            self._apply_upto(msg.get("commit", 0))
            upto = self.last_received
        if msg["last_seq"] > upto:
            self._nack(upto + 1, msg["last_seq"])
        self.node.send(self.node.make(messages.ACK, upto=upto, term=self.node.membership.term), addr)

    def _nack(self, from_seq: int, to_seq: int) -> None:
        # While catching up, every received entry would reveal the same remaining gap again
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
