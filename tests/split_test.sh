#!/bin/bash
# Linux only, run as root from the repo root: sudo bash tests/split_test.sh
# Cut-off-leader test: C3 (leader) is isolated from C1/C2 with iptables (one machine),
# gets a request only it sees, the majority side grants the same zone to someone else,
# then the network heals. Expected: all three tables end identical, C3 prints
# "dropped uncommitted". It flushes the OUTPUT chain of iptables at start and end.
cd "$(dirname "$0")/.."
L=/tmp/split; rm -rf $L; mkdir -p $L
iptables -F OUTPUT
for n in 1 2 3; do python3 -u server.py --id $n > $L/c$n.log 2>&1 & eval P$n=$!; sleep 0.3; done
sleep 8
port() { grep -o "unicast port [0-9]*" $L/c$1.log | head -1 | awk '{print $3}'; }
U1=$(port 1); U2=$(port 2); U3=$(port 3)
echo "ports C1=$U1 C2=$U2 C3=$U3; leader: $(grep -h members $L/c1.log | tail -1 | sed 's/.*leader: \([^ ]*\).*/\1/')"
send() {  # send one raw request to one controller port, no retries
python3 - "$@" <<'PY'
import sys, socket, uuid
sys.path.insert(0, ".")
from common import messages, net
agv, zone, port = sys.argv[1], sys.argv[2], int(sys.argv[3])
s = net.udp_socket()
s.sendto(messages.encode(messages.make(messages.RESERVE, agv, zones=[zone], req_id=uuid.uuid4().hex)), (net.local_ip(), port))
PY
}
send A1 Z1-1 $U3; sleep 1                       # normal, committed entry #1
echo "--- split: C3 cut off from C1/C2"
for p in $U1 $U2 50000 50001; do iptables -A OUTPUT -p udp --sport $U3 --dport $p -j DROP; done   # 50001: IP multicast group (SEQ)
for p in $U1 $U2; do iptables -A OUTPUT -p udp --sport $p --dport $U3 -j DROP; iptables -A OUTPUT -p udp --sport $p --dport 50000 -j DROP; iptables -A OUTPUT -p udp --sport $p --dport 50001 -j DROP; done
send A5 Z4-4 $U3                                # only C3 sees this
sleep 6                                         # C1/C2 elect a new leader
send A6 Z4-4 $U1                                # majority side: someone else wants Z4-4
sleep 3
echo "--- heal"
iptables -F OUTPUT
sleep 8
for n in 1 2 3; do echo "C$n: $(grep -h members $L/c$n.log | tail -1 | sed 's/.*\(leader.*\)/\1/')"; done
for n in 1 2 3; do echo "== C$n Z4-4 lines:"; grep -h "Z4-4" $L/c$n.log | grep -v deliver; done
kill $P1 $P2 $P3 2>/dev/null; iptables -F OUTPUT    