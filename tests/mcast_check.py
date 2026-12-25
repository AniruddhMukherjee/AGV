"""Does IP multicast work on this network? (decides whether SEQ can go over IP multicast)

Run a receiver on every machine first, then one sender:
    python tests/mcast_check.py recv
    python tests/mcast_check.py send
The sender sends 10 numbered messages to the group 239.255.0.3:50003 (TTL 1 = local
network only, slides 07). Each receiver prints what it gets and a summary after 15 s.
"""

import os
import socket
import struct
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from common import net  # noqa: E402

GROUP, PORT, COUNT = "239.255.0.3", 50003, 10


def recv() -> None:
    me = net.local_ip()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(("", PORT))
    # join the group on the interface that has our LAN address (not "any": VMs and laptops
    # often have several interfaces and the OS may pick the wrong one)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP,
                    socket.inet_aton(GROUP) + socket.inet_aton(me))
    sock.settimeout(1.0)
    print(f"receiver on {me}, joined {GROUP}:{PORT}; start the sender now (waiting 15 s after the first message, 60 s max)")
    got, first, start = set(), None, time.time()
    while time.time() - start < 60 and (first is None or time.time() - first < 15):
        try:
            data, addr = sock.recvfrom(1024)
        except socket.timeout:
            continue
        text = data.decode(errors="replace")
        print(f"  got '{text}' from {addr[0]}")
        first = first or time.time()
        if text.startswith("mcast-check "):
            got.add(int(text.split()[1]))
    print(f"RESULT on {me}: received {len(got)} of {COUNT}"
          + ("  -> IP multicast works here" if len(got) >= COUNT - 1 else
             "  -> nothing arrived: multicast blocked here" if not got else
             "  -> partly: multicast is lossy here"))


def send() -> None:
    me = net.local_ip()
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack("b", 1))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(me))
    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    print(f"sender on {me} -> {GROUP}:{PORT}")
    for i in range(1, COUNT + 1):
        sock.sendto(f"mcast-check {i} from {me}".encode(), (GROUP, PORT))
        print(f"  sent {i}")
        time.sleep(0.5)


if __name__ == "__main__":
    {"recv": recv, "send": send}.get(sys.argv[1] if len(sys.argv) > 1 else "", lambda: print(__doc__))()