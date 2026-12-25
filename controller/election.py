"""Bully algorithm: choose the live controller with the highest ID as leader.

Requirement covered: leader election
Owner: (assign a group member)

What goes here:
- ELECTION, OK and COORDINATOR messages
- Start an election when the leader's heartbeats stop
"""



"""Bully leader election.

Rank of a node = (term of its last log entry, last sequence number, node ID). Higher rank wins,
so the node with the most up-to-date log becomes leader; the node number breaks ties.
Until multicast exists, every sequence number is 0, so the highest node number wins.

An election starts when:
  - a node has started up and discovery has had STARTUP_WAIT seconds,
  - heartbeat reports that the leader died,
  - a lower-ranked node sends us ELECTION (we answer and take over), or
  - a lower-ranked node claims to be leader (also how two split groups merge:
    each leader announces itself to newly discovered controllers).

Steps for the node running the election:
  1. Send ELECTION (with own rank) to every controller.
  2. Anyone with a higher rank replies ANSWER and starts its own election.
  3. No ANSWER within ANSWER_TIMEOUT  -> we are leader: term + 1, send COORDINATOR to all.
     ANSWER received                  -> wait COORDINATOR_TIMEOUT for the winner; if none comes, start again.

Every leader has a term. A COORDINATOR with an older term is ignored (a stale leader).

At most one leader per term (Bully's version of Raft's "one vote per term"):
  Two nodes can both declare themselves leader of the same term (seen at startup: one
  missed the other's ANSWER). A node that already has leader X for term T and then hears
  Y claim the same term T does not switch to Y:
  - a follower keeps X and shows each claimant the other's claim (a COORDINATOR it sends
    itself, with relayed_from set), so both leaders learn about the conflict;
  - the lower-ranked leader steps down (no leader) and waits;
  - the higher-ranked leader takes over with term T + 1 (normal bully takeover), which
    everyone accepts because it is newer.
  So a term never has two accepted leaders, and ACKs of one term always belong to one leader.

Majority rule (at most one leader, even when the network splits):
  - A node only declares itself leader if it can reach a majority of controllers
    (itself included). Majority comes from multicast: more than half of the most
    controllers ever seen, so it never shrinks when nodes disappear.
  - A leader that can no longer reach a majority steps down.
  - A node without a leader keeps checking; as soon as a majority is reachable again
    it starts an election.
  So after a split only the bigger side has a leader; the smaller side waits.
"""

import threading
import time

from common.log import log
from common import messages
from common.settings import ANSWER_TIMEOUT, COORDINATOR_TIMEOUT, HEARTBEAT_INTERVAL, STARTUP_WAIT




class Election:
    def __init__(self, node, heartbeat, discovery, last_seq=lambda: (0, 0), majority=lambda: 1):
        """last_seq: function returning (term of last log entry, last sequence number), i.e. how
        up to date this node's log is: a newer term beats a longer log (Raft's rule).
        majority: function returning how many controllers (including this one) form a majority."""
        self.node = node
        self.last_seq = last_seq
        self.majority = majority
        self._waiting_logged = False         # "no majority" is logged once, not every second
        self._lock = threading.Lock()
        self._running = False
        self._has_run = False                # set by the first election, whatever triggered it
        self._got_answer = threading.Event()
        self._got_coordinator = threading.Event()
        self._claim = None                   # (leader, rank) of the leader we accepted for this term
        self._contested = 0                  # a term we stepped down from: never accept a leader for it

        node.on(messages.ELECTION, self.handle_election)
        node.on(messages.ANSWER, self.handle_answer)
        node.on(messages.COORDINATOR, self.handle_coordinator)
        heartbeat.on_peer_dead(self.handle_peer_dead)
        discovery.on_new_peer(self.handle_new_peer)

    # --- helpers ---------------------------------------------------------
    def my_rank(self) -> tuple:
        return (*self.last_seq(), self.node.node_id)  # ID breaks ties: any fixed order works

    @staticmethod
    def rank_of(msg: dict) -> tuple:
        return tuple(msg["rank"])

    def _controllers(self) -> dict:
        return self.node.membership.peers(role="controller")

    def is_leader(self) -> bool:
        return self.node.membership.leader_id == self.node.node_id

    def reachable(self) -> int:
        """Controllers we can currently reach, including ourselves."""
        return len(self._controllers()) + 1

    def has_majority(self) -> bool:
        return self.reachable() >= self.majority()

    # --- starting --------------------------------------------------------
    def start(self) -> None:
        timer = threading.Timer(STARTUP_WAIT, self._startup_election)
        timer.daemon = True                  # don't block Ctrl+C during the first seconds
        timer.start()
        threading.Thread(target=self._watch_majority, daemon=True).start()

    def _watch_majority(self) -> None:
        """Every heartbeat interval: step down without a majority, or elect once it is back."""
        while self.node.running.is_set():
            time.sleep(HEARTBEAT_INTERVAL)
            m = self.node.membership
            if self.is_leader() and not self.has_majority():
                m.leader_id = None
                log(f"[{self.node.node_id}] lost the majority ({self.reachable()} of "
                    f"{self.majority()} needed), stepping down")
            elif (m.leader_id is None and self._has_run and not self._running
                  and self.has_majority()):
                self.start_election()

    def _startup_election(self) -> None:
        # Skip if an election already ran before the timer fired (e.g. the current leader
        # announced itself to us on discovery). Otherwise every join cost two elections.
        if not self._has_run:
            self.start_election()

    def start_election(self) -> None:
        with self._lock:
            if self._running:
                return                       # one election at a time
            self._running = True
            self._has_run = True
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            while self.node.running.is_set():
                self._got_answer.clear()
                self._got_coordinator.clear()
                log(f"[{self.node.node_id}] starting election, my rank {self.my_rank()}")

                msg = self.node.make(messages.ELECTION, rank=list(self.my_rank()))
                for peer in self._controllers().values():
                    self.node.send(msg, peer["addr"])

                if not self._got_answer.wait(ANSWER_TIMEOUT):
                    self._become_leader()
                    return
                if self._got_coordinator.wait(COORDINATOR_TIMEOUT):
                    return                   # the higher node announced itself
                log(f"[{self.node.node_id}] no COORDINATOR after ANSWER, retrying")
        finally:
            with self._lock:
                self._running = False

    def _become_leader(self) -> None:
        m = self.node.membership
        if not self.has_majority():
            if not self._waiting_logged:
                log(f"[{self.node.node_id}] no majority ({self.reachable()} of {self.majority()} "
                    f"needed), not taking leadership; waiting for more controllers")
                self._waiting_logged = True
            return
        self._waiting_logged = False
        m.term += 1
        m.leader_id = self.node.node_id
        self._claim = (self.node.node_id, list(self.my_rank()))
        log(f"[{self.node.node_id}] I am the leader (term {m.term}, L={self.node.clock.tick()})")
        msg = self.node.make(messages.COORDINATOR, leader=self.node.node_id,
                             rank=list(self.my_rank()), term=m.term)
        for peer in self._controllers().values():
            self.node.send(msg, peer["addr"])

    # --- handlers --------------------------------------------------------
    def handle_election(self, msg: dict, addr) -> None:
        if self.rank_of(msg) < self.my_rank():
            self.node.send(self.node.make(messages.ANSWER, rank=list(self.my_rank())), addr)
            if self.is_leader():
                # Already leader: just re-announce instead of running a full election.
                self._announce_again(addr)
            else:
                self.start_election()

    def _announce_again(self, addr) -> None:
        m = self.node.membership
        msg = self.node.make(messages.COORDINATOR, leader=self.node.node_id,
                             rank=list(self.my_rank()), term=m.term)
        self.node.send(msg, addr)

    def handle_answer(self, msg: dict, addr) -> None:
        self._got_answer.set()

    def handle_coordinator(self, msg: dict, addr) -> None:
        m = self.node.membership
        if msg["term"] < m.term:
            log(f"[{self.node.node_id}] ignored stale COORDINATOR for {msg['leader']} "
                  f"(term {msg['term']} < {m.term})")
            if self.is_leader():
                # The sender is an old leader that missed our election (e.g. it was frozen or
                # cut off). Tell it who leads now, otherwise it keeps believing it is leader.
                self._announce_again(addr)
            return
        if msg["term"] <= self._contested:
            # We stepped down from this term because it had two leaders. Don't accept either;
            # remind the claimant of our claim so it takes over with a newer term.
            self._tell(msg["leader"], self.node.node_id, list(self.my_rank()), msg["term"])
            return
        if self.rank_of(msg) < self.my_rank():
            # A lower node claims leadership: bully rule says we take over.
            m.term = max(m.term, msg["term"])
            self.start_election()
            return
        if msg["term"] == m.term and m.leader_id not in (None, msg["leader"]):
            self._same_term_conflict(msg)
            return
        changed = m.leader_id != msg["leader"]
        self._claim = (msg["leader"], msg["rank"])
        self._waiting_logged = False         # we have a leader again; log "no majority" next time
        m.term = msg["term"]
        m.leader_id = msg["leader"]
        self._got_coordinator.set()
        if changed:
            log(f"[{self.node.node_id}] new leader: {msg['leader']} (term {m.term}, L={self.node.clock.time})")

    def _same_term_conflict(self, msg: dict) -> None:
        """Y claims term T, but we already accepted X for T. Never switch inside a term."""
        m = self.node.membership
        first, other = m.leader_id, msg["leader"]
        if self.is_leader():
            # Only reached when Y outranks us (a lower claimant was taken over above).
            m.leader_id = None
            self._contested = m.term
            log(f"[{self.node.node_id}] {other} also claims term {m.term} and outranks me; "
                f"stepping down, waiting for a newer term")
            self._tell(other, self.node.node_id, list(self.my_rank()), m.term)
            return
        log(f"[{self.node.node_id}] two leaders claim term {m.term}: keeping {first}, "
            f"ignoring {other}; telling both")
        if self._claim and self._claim[0] == first:
            self._tell(other, first, self._claim[1], m.term)   # X's claim -> Y
        self._tell(first, other, msg["rank"], m.term)          # Y's claim -> X

    def _tell(self, to: str, leader: str, rank, term: int) -> None:
        msg = self.node.make(messages.COORDINATOR, leader=leader, rank=rank, term=term,
                             relayed_from=self.node.node_id)
        self.node.send_to(to, msg)

    def handle_new_peer(self, node_id: str, role: str) -> None:
        # Tell every newly found controller who leads here. If two groups were split, each
        # leader announces itself to the other group; the lower-ranked side then hands over
        # through the normal bully rules (see handle_coordinator).
        if role == "controller" and self.is_leader():
            peer = self.node.membership.get(node_id)
            if peer:
                self._announce_again(peer["addr"])

    def handle_peer_dead(self, node_id: str, role: str) -> None:
        # membership.remove() already cleared leader_id if the dead node was leader
        if role == "controller" and self.node.membership.leader_id is None:
            log(f"[{self.node.node_id}] leader {node_id} is gone")
            self.start_election()
