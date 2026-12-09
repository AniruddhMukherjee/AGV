"""Fake AGV for testing the reservation table before the real AGV client exists.

    python tests/fake_agv.py --id A1 --zones Z1,Z2 --hold 10
    python tests/fake_agv.py --id A2 --zones Z2 --hold 5 --crash

1. Broadcasts HELLO (role "agv") and learns the controllers and the leader from PEER_LIST.
2. Sends HEARTBEATs to all controllers, so they know it is alive.
3. Sends RESERVE for the zones to the leader; if no answer comes, resends with the SAME
   req_id to the next controller (followers forward to the current leader).
4. If granted: holds the zones for --hold seconds, then sends RELEASE
   (with --crash it just exits instead, to test that controllers free the zones themselves).
"""

import argparse
import os
import socket
import sys
import threading
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from common import messages, net                     # noqa: E402
from common.settings import BUFFER_SIZE, HEARTBEAT_INTERVAL  # noqa: E402

REPLY_TIMEOUT = 2.0
RETRIES = 5


class FakeAGV:
    def __init__(self, agv_id):
        self.id = agv_id
        self.sock = net.udp_socket()
        self.sock.settimeout(0.5)
        self.ip = net.local_ip()
        self.port = self.sock.getsockname()[1]
        self.controllers = {}            # id -> (ip, port)
        self.leader = None
        self.running = True
        self.replies = {}                # req_id -> message

    def make(self, msg_type, **fields):
        return messages.make(msg_type, self.id, **fields)

    def say(self, text):
        print(f"[{self.id}] {text}", flush=True)

    # --- receiving -------------------------------------------------------------
    def listen(self):
        while self.running:
            try:
                data, addr = self.sock.recvfrom(BUFFER_SIZE)
                msg = messages.decode(data)
            except (socket.timeout, ConnectionResetError, ValueError):
                continue
            except OSError:
                break
            if msg["type"] == messages.PEER_LIST:
                me = msg["me"]
                self.controllers[me["id"]] = (me.get("ip") or addr[0], me["port"])
                for p in msg["peers"]:
                    if p["role"] == "controller":
                        self.controllers[p["id"]] = tuple(p["addr"])
                if msg.get("leader"):
                    self.leader = msg["leader"]
            elif msg["type"] in (messages.GRANT, messages.DENY):
                self.replies[msg["req_id"]] = msg

    def heartbeat(self):
        while self.running:
            beat = self.make(messages.HEARTBEAT, role="agv", ip=self.ip, port=self.port)
            for addr in list(self.controllers.values()):
                net.send(self.sock, beat, addr)
            time.sleep(HEARTBEAT_INTERVAL)

    # --- steps -----------------------------------------------------------------
    def discover(self):
        for _ in range(3):
            net.broadcast(self.sock, self.make(messages.HELLO, role="agv", ip=self.ip, port=self.port))
            time.sleep(0.5)
        self.say(f"controllers: {sorted(self.controllers)}  leader: {self.leader}")
        return bool(self.controllers)

    def request(self, msg_type, zones):
        req_id = uuid.uuid4().hex
        for attempt in range(1, RETRIES + 1):
            # First try the leader; on each retry try the next controller. A follower forwards
            # the request to the current leader, so this still works after the leader died.
            order = ([self.leader] if self.leader in self.controllers else []) + \
                    [c for c in sorted(self.controllers) if c != self.leader]
            target_id = order[(attempt - 1) % len(order)]
            net.send(self.sock, self.make(msg_type, zones=zones, req_id=req_id), self.controllers[target_id])
            deadline = time.time() + REPLY_TIMEOUT
            while time.time() < deadline:
                if req_id in self.replies:
                    return self.replies[req_id]
                time.sleep(0.05)
            self.say(f"no answer from {target_id} to {msg_type} {zones} (attempt {attempt}), "
                     f"resending same req_id to the next controller")
        return None


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", required=True, help="AGV id, e.g. A1")
    parser.add_argument("--zones", required=True, help="comma-separated zones, e.g. Z1,Z2")
    parser.add_argument("--hold", type=float, default=10, help="seconds to hold the zones")
    parser.add_argument("--crash", action="store_true", help="exit without RELEASE")
    args = parser.parse_args()

    agv = FakeAGV(args.id if args.id.startswith("A") else f"A{args.id}")
    threading.Thread(target=agv.listen, daemon=True).start()
    if not agv.discover():
        agv.say("no controllers found")
        return
    threading.Thread(target=agv.heartbeat, daemon=True).start()

    zones = [z.strip() for z in args.zones.split(",") if z.strip()]
    reply = agv.request(messages.RESERVE, zones)
    if reply is None:
        agv.say("gave up, no answer")
        return
    if reply["type"] == messages.DENY:
        agv.say(f"DENIED {zones} (#{reply['seq']}, held: {reply['conflicts']})")
        return

    agv.say(f"GRANTED {zones} (#{reply['seq']}), holding for {args.hold:.0f} s")
    time.sleep(args.hold)
    if args.crash:
        agv.say("crashing without RELEASE")
        os._exit(0)
    reply = agv.request(messages.RELEASE, zones)
    agv.say(f"released {zones}" + (f" (#{reply['seq']})" if reply else " (no answer)"))
    agv.running = False


if __name__ == "__main__":
    main()