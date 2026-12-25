"""Start one controller:   python -m controller   (or: python server.py)

The controller picks its own ID (e.g. C-3f9a). --id is only for testing."""

import argparse
import threading
import time
import uuid

from common.ids import from_arg
from common.log import log, stop_on_sigterm
from common.net import broadcast_addresses
from common.settings import MULTICAST_GROUP, MULTICAST_PORT
from controller.discovery import Discovery
from controller.election import Election
from controller.heartbeat import Heartbeat
from controller.multicast import Multicast
from controller.node import Node
from controller.state import State


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--id", help="testing only: fixed ID, e.g. 1 -> C1 (default: automatic)")
    parser.add_argument("--test-multicast", action="store_true",
                        help="testing: submit a numbered test command every 3 s")
    parser.add_argument("--drop", type=float, default=0.0,
                        help="testing: fraction of SEQ messages the leader drops on purpose, e.g. 0.3")
    args = parser.parse_args()

    stop_on_sigterm()
    node = Node(from_arg("C", args.id), role="controller")
    discovery = Discovery(node)
    heartbeat = Heartbeat(node)
    multicast = Multicast(node, drop_rate=args.drop)
    election = Election(node, heartbeat, discovery,
                        last_seq=multicast.rank_key, majority=multicast.majority)
    multicast.on_stale_leader(election.start_election)
    state = State(node, multicast)

    node.start()
    discovery.start()
    heartbeat.start()
    election.start()
    multicast.start()
    state.start()
    if args.test_multicast:
        threading.Thread(target=_test_submitter, args=(node, multicast), daemon=True).start()
    seq_via = (f"IP multicast {MULTICAST_GROUP}:{MULTICAST_PORT}" if node.mcast_sock else "unicast")
    log(f"[{node.node_id}] started, unicast port {node.port}, broadcasting to {broadcast_addresses()}, "
        f"SEQ via {seq_via}")

    try:
        while True:
            time.sleep(5)
            members = sorted(node.membership.peers())
            log(f"[{node.node_id}] members: {[node.node_id] + members}  leader: {node.membership.leader_id} "
                  f"(term {node.membership.term})  log: #{multicast.last_received} (committed #{multicast.commit_index})  "
                f"zones: {state.summary()}")
    except KeyboardInterrupt:
        node.stop()
        log(f"[{node.node_id}] stopped")


def _test_submitter(node, multicast):
    """Testing only: submit TEST commands so you can watch them get ordered everywhere."""
    n = 0
    while node.running.is_set():
        time.sleep(3)
        n += 1
        cmd = {"op": "TEST", "n": n, "from": node.node_id}
        if not multicast.submit(cmd, req_id=uuid.uuid4().hex):
            log(f"[{node.node_id}] no leader yet, test command {n} not sent")


if __name__ == "__main__":
    main()