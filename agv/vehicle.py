"""Vehicle: the behaviour of one simulated AGV.

Rules (the ones we defend in the report):
  1. Never enter a zone without a GRANT for it. No answer means wait, not move.
  2. Reserve the whole route at once (all or nothing), so a moving AGV never waits
     while holding part of a route (no hold-and-wait -> no deadlock between moving AGVs).
  3. Release each zone as soon as the AGV has left it, so others can use it sooner.
  4. FIFO per AGV: a new RESERVE is sent only after all earlier RELEASEs are confirmed.
     Total order makes every controller apply the same order, but not necessarily the order
     this AGV sent them in: a late RELEASE of a zone could otherwise wipe out a new
     RESERVE of the same zone (seen in testing when an AGV drives back where it came from).
  5. A parked AGV holds only the zone it stands on. If two parked AGVs block each other's
     routes, repeated DENYs make them re-route around the blocked zones.

One trip (go_to):
    plan straight route -> RESERVE all of it
      GRANT  -> drive zone by zone, release each zone left behind
      DENY   -> wait a random short time, try again;
                after AGV_DENIES_BEFORE_REROUTE denies, plan around the zones the DENY named
      no answer -> keep the same req_id, wait, try again (the controllers can't decide right now)
"""

import queue
import random
import threading
import time

from agv import grid
from agv.link import Link
from common import messages
from common.log import log
from common.settings import (AGV_BACKOFF_MAX, AGV_BACKOFF_MIN, AGV_DENIES_BEFORE_REROUTE,
                             AGV_MOVE_TIME, AGV_REPLY_TIMEOUT)


class StartZoneTaken(Exception):
    pass


class Vehicle:
    def __init__(self, link: Link, start: str, rng: random.Random):
        grid.coords(start)                           # validates the name
        self.link = link
        self.id = link.id
        self.position = start
        self.rng = rng
        self.running = True
        self._releases = queue.Queue()               # zones left behind, released in the background
        self._releasing = None                       # the zone being released right now
        self._ahead = []                             # granted zones not entered yet
        self._unconfirmed = 0                        # RELEASEs sent to the queue but not confirmed yet
        self._count_lock = threading.Lock()
        threading.Thread(target=self._release_loop, daemon=True).start()

    def say(self, text: str) -> None:
        log(f"[{self.id}] {text}")

    # --- start: claim the zone we stand on ------------------------------------------
    def claim_start(self) -> None:
        reply = self._ask(messages.RESERVE, [self.position], Link.new_request_id())
        if reply is None:
            return                                   # stopped while waiting
        if reply["type"] == messages.DENY:
            holder = reply["conflicts"].get(self.position)
            raise StartZoneTaken(f"start zone {self.position} is held by {holder}")
        self.say(f"standing on {self.position} (#{reply['seq']}, L={reply['L']})")

    # --- one trip -------------------------------------------------------------------
    def go_to(self, target: str) -> bool:
        """Drive to target. Returns True on arrival, False if no route exists."""
        grid.coords(target)
        if target == self.position:
            self.say(f"already at {target}")
            return True
        path = grid.route(self.position, target)
        blocked, denies = set(), 0
        self.say(f"at {self.position}, target {target}, route {' '.join(path)}")
        while self.running:
            self._wait_for_releases()                # FIFO: earlier RELEASEs are ordered first
            reply = self._ask(messages.RESERVE, path, Link.new_request_id())
            if reply is None:
                return False                         # stopped
            if reply["type"] == messages.GRANT:
                self.say(f"GRANTED {len(path)} zones (#{reply['seq']}, L={reply['L']})")
                self._drive(path)
                return True

            denies += 1
            blocked |= set(reply["conflicts"])
            held = ", ".join(f"{z} by {a}" for z, a in reply["conflicts"].items())
            if denies >= AGV_DENIES_BEFORE_REROUTE:
                new_path = grid.route_avoiding(self.position, target, blocked)
                if new_path is None:
                    self.say(f"DENIED ({held}); no route to {target} around {sorted(blocked)}, giving up this target")
                    return False
                denies = 0                           # keep `blocked`: don't flip back to a blocked route
                if new_path != path:
                    path = new_path
                    self.say(f"DENIED {AGV_DENIES_BEFORE_REROUTE}x ({held}); re-routing via {' '.join(path)}")
                    continue                         # try the new route right away
            wait = self.rng.uniform(AGV_BACKOFF_MIN, AGV_BACKOFF_MAX)
            self.say(f"DENIED ({held}), retrying in {wait:.1f} s")
            self._sleep(wait)
        return False

    def _drive(self, path: list[str]) -> None:
        self._ahead = list(path)
        for zone in path:
            self._sleep(AGV_MOVE_TIME)
            if not self.running:
                return                               # shutdown() releases self._ahead
            left = self.position
            self.position = zone
            self._ahead.pop(0)
            self.say(f"moved {left} -> {zone}")
            with self._count_lock:
                self._unconfirmed += 1
            self._releases.put(left)                 # the zone behind us is free for others
        self.say(f"arrived at {self.position}")

    # --- leaving cleanly (Ctrl+C) ----------------------------------------------------
    def shutdown(self) -> None:
        """Stop driving and give back the zone we stand on (and anything not yet released)."""
        self.running = False
        zones = [self.position] + list(self._ahead)  # where we stand + granted zones not reached
        if self._releasing:                          # releasing twice is harmless
            zones.append(self._releasing)
        while not self._releases.empty():
            zones.append(self._releases.get_nowait())
        if not self.link.controllers():
            self.say(f"no controller reachable; they will free {zones} once my heartbeats stop")
            return
        reply = self.link.request(messages.RELEASE, zones, Link.new_request_id())
        self.say(f"released {zones} and left" if reply else
                 f"could not release {zones} (no answer); controllers will free them when my heartbeats stop")

    # --- helpers ------------------------------------------------------------------------
    def _ask(self, msg_type: str, zones: list[str], req_id: str) -> dict | None:
        """Send a request; if nobody answers, keep waiting and resend with the SAME req_id.
        Returns None only if the vehicle is stopped."""
        while self.running:
            reply = self.link.request(msg_type, zones, req_id)
            if reply is not None:
                return reply
            self.say(f"no controller can decide right now, waiting (not moving)")
            self._sleep(AGV_REPLY_TIMEOUT)
        return None

    def _release_loop(self) -> None:
        while self.running:
            try:
                zone = self._releases.get(timeout=0.5)
            except queue.Empty:
                continue
            self._releasing = zone
            req_id = Link.new_request_id()
            while self.running:                      # same req_id on every resend
                if self.link.request(messages.RELEASE, [zone], req_id) is not None:
                    break
                time.sleep(AGV_REPLY_TIMEOUT)
            self._releasing = None
            with self._count_lock:
                self._unconfirmed -= 1

    def _wait_for_releases(self) -> None:
        """Block until every RELEASE we queued has been confirmed (usually instant)."""
        logged = False
        while self.running:
            with self._count_lock:
                if self._unconfirmed == 0:
                    return
            if not logged:
                self.say("waiting for my releases to be confirmed before reserving")
                logged = True
            time.sleep(0.05)

    def _sleep(self, seconds: float) -> None:
        end = time.time() + seconds
        while self.running and time.time() < end:
            time.sleep(min(0.1, end - time.time()))
