# Updates

Running log of progress, tests and decisions. Newest entries first.
For what the project is and how to run it, see [README.md](README.md).

---

## 2026-12-25: SEQ over IP multicast (slides 07)

- **Decision:** the open question "IP multicast vs unicast" (slides 07). IP multicast only fixes the efficiency problem of sending to a group by unicast; loss and ordering are still our protocol's job (hold-back, `NACK`, `SYNC`, majority commit, truncation). So: send `SEQ` once over IP multicast, keep everything else unicast, and let the existing repair cover lost multicast. Rejected: all messages over multicast (`ACK`/`NACK` are point-to-point, AGVs aren't group members).
- **Measured first:** `tests/mcast_check.py` (receiver on every machine, one sender): IP multicast worked on all four machines (3 Kali VMs + Windows), with the sender on a VM and on Windows.
- **Code:**
  - `common/settings.py`: `USE_IP_MULTICAST = True`, group `239.255.0.3`, port `50001`, TTL 1.
  - `common/net.py`: `multicast_receive_socket()` (`IP_ADD_MEMBERSHIP` on the LAN adapter) and `enable_multicast_send()` (TTL, `IP_MULTICAST_IF`, loopback on).
  - `controller/node.py`: joins the group at startup (falls back to unicast with a log line if it can't), listens on it, `node.multicast(msg)`.
  - `controller/multicast.py`: a new entry goes to the group once; unicast per follower only if multicast is off or the send fails. Resends after `NACK` and `SYNC` stay unicast.
  - Startup line shows `SEQ via IP multicast 239.255.0.3:50001` or `SEQ via unicast`.
  - `tests/split_test.sh`: also blocks the group port, otherwise the isolated leader's `SEQ`s would cross the simulated split.
- **Tested (Linux):**
  - 3-AGV conflict scenario + leader stop: 0 `NACK`s (every `SEQ` arrived over the group), identical tables.
  - Multicast silently dropped (iptables INPUT drop on port 50001): all 20 copies lost, followers repaired everything with `SYNC` + 26 `NACK`s, identical tables, AGVs completed their trips.
  - (An OUTPUT drop rule makes `sendto` fail on Linux; the leader then fell back to unicast by itself. Also correct.)
  - Regression: `split_test.sh` passed (`dropped uncommitted #3..#3`, all `committed #6`); `--drop 0.4` + 4 random AGVs + leader `kill -9` and restart: all three `#153 (committed #153)`, applied logs identical, 24/24 trips, 61 dropped SEQs repaired by 81 NACKs, 0 tracebacks; unit tests OK.
- **Windows test** (3 controllers on one PC + 3 AGVs + leader stop and restart): every startup line `SEQ via IP multicast 239.255.0.3:50001`; only 2 NACKs, both catch-ups (late joiner `#1..#1`, restarted node `#1..#23`), none for #2–#26. Same decisions everywhere, all `committed #27`, `zones: none`.
- **VM test** (one controller per Kali VM, AGVs on Windows): `split_test.sh` passed with the group port blocked (all `committed #6`, A5 never granted). Across machines: #2–#22 reached both followers over the group with 0 NACKs. Real split (`ip link set eth0 down` on the leader's VM): it stepped down and kept its committed table; majority elected C-9f91 (term 2, NOOP #23); after healing the old leader followed term 2 and fetched #23 by NACK. One NACK per leader change for the new leader's first entry (its multicast SEQ can arrive before the unicast COORDINATOR), repaired within 1 s. All `committed #26`, `zones: none`.

---

## 2026-12-24: Logical time (Lamport clocks)

- **Decision** (after reading slides 05): a Lamport clock on every node and message, shown in the logs; ordering stays with the sequencer. Rejected: Lamport-based totally ordered multicast (slide 34): one crashed controller blocks all deliveries, n² messages, needs reliable FIFO channels. Rejected: vector clocks: only a partial order, membership changes (slide 33), and causality already follows from request → reply → request through the sequencer.
- **Code:** `common/lamport.py` (tick / receive / stamp); `controller/node.py` and `agv/link.py` stamp every message (`lc` field) and apply the receive rule; local events: `deliver` and winning an election; `L=` on `deliver`, `I am the leader`, `new leader`, AGV `standing on` / `GRANTED`; `tests/merge_logs.py` merges logs from several machines by (L, node ID), also PowerShell's UTF-16 logs.
- **Already Lamport-like, now documented:** term follows the max rule; (term, seq) totally orders entries; election rank breaks ties by ID; new UUID-based ID per start (slide 33).
- **Tested (Linux):** 3 controllers + 3-AGV conflict scenario + leader stop; merged log in happened-before order (leader `deliver #12 (L=381)` → A2 `GRANTED (#12, L=383)` → followers' `deliver #12`). `split_test.sh` passed, unit tests OK, 0 tracebacks.
- **Windows test** (3 controllers + 3 AGVs + leader stop and restart, logs saved with Tee-Object, merged with merge_logs.py): every RESERVE in happened-before order, e.g. #8: leader deliver L=1844 → A-a54162 GRANTED L=1846 → followers L=1851/1852; restarted node applied #1–#21 later (L=3243–3303) during catch-up. All decisions #1–#25 identical; terms 2–5 each with a NOOP (term 2 and 4 from the new-member election rule, higher ID wins on equal logs).

---

## 2026-12-23: Cross-machine test with a real network split (3 VMs + Windows)

- **Setup:** one controller per Kali VM (192.168.29.146 / .121 / .193), AGVs on the Windows laptop (192.168.29.219). All on commit `13e6bd7`.
- **Split test script on one VM** (`sudo bash tests/split_test.sh`): passed, same as on Linux before (all `committed #6`, `zones: none`, A5 never granted).
- **Conflict scenario across machines:** same result as on one PC: A-10dacd denied 3x (#4–#6), re-routed, granted (#7); A-9ccdf8 granted (#14). All three tables identical at #17.
- **Real split** (`sudo ip link set eth0 down` on the leader's VM, C-d836):
  - C-d836: `lost the majority (1 of 2 needed), stepping down`, kept its committed table (#17), did not release any AGV's zones (only a leader does).
  - Majority side: C-783d leader of term 2, NOOP #18; a new AGV started during the split (A-ee5aba) saw only the two reachable controllers and was granted and completed its trip (#19–#23).
- **Heal** (`ip link set eth0 up`): C-d836 rediscovered the others, followed term 2, caught up with `missing #18..#23`, AGV heartbeats `is back`. No `dropped uncommitted` (nothing was sent to the isolated leader; that case is covered by `split_test.sh`).
- **End:** all three `log: #27 (committed #27)`, `zones: none` after the AGVs left. Later leader stop: term 3, NOOP #28; last controller alone refused to lead.
- **Result:** every course requirement is now demonstrated across real machines: discovery, Bully election with majority, fault tolerance (crash and network split), and ordered multicast with identical replicated tables.

---

## 2026-12-23: At most one leader per term

- **Seen** in the Windows test of the Raft rules: at startup C-8e51 and C-b98b both declared themselves leader of term 2 (C-b98b, with an empty log, did not get C-8e51's `ANSWER` in time). C-4283 accepted one, then the other, in the same term. Nothing was committed in term 2 and term 3 settled it, but two leaders in one term could in theory both count the same follower's `ACK` (the term check can't tell them apart). Raft prevents this with "one vote per term".
- **Rule** (`election.py`): a node never switches leaders inside a term.
  - Follower with leader X for term T hears Y claim T: keeps X, sends each claimant the other's claim (a `COORDINATOR` it sends itself, marked `relayed_from`).
  - Lower-ranked leader hears a higher one claim its term: steps down and accepts no leader for that term any more (it reminds claimants instead).
  - Higher-ranked leader hears a lower one claim its term: normal bully takeover, term T+1, which everyone accepts.
- **Tested (Linux):**
  - Fake same-term claim at a follower, ranked below the leader: follower kept C3 and told it; C3 took over with term 2.
  - Fake same-term claim at the leader, ranked above it: C3 stepped down; the fake never acts, so C3 re-elected itself with term 3 and the followers followed.
  - The real race didn't happen in 6 rounds of starting three controllers at once on one Linux machine (too fast); Windows/VMs may show it.
  - Regression: `split_test.sh` passed (all `committed #6`, `zones: none`); `--drop 0.4` + 4 random AGVs + leader `kill -9` and restart: all three at `#154 (committed #154)`, applied logs identical, 24/24 trips, 0 tracebacks.
- **Windows test:** 3 controllers + 1 AGV, leader stopped and restarted: one leader throughout, handover to term 2 with NOOP, restarted node caught up and followed, all tables identical (`#8 committed #8`, `zones: none`). The startup race didn't occur in this run.

---

## 2026-12-22: Cut-off-leader gap closed (Raft's safety rules)

The last known correctness gap: a leader that is cut off keeps numbering requests for up to ~3 s (until its heartbeat timeout). It applied them to its own table at once, so after the network healed its table could differ from everyone else's for good.

- **Reproduced first** (Linux, `iptables` split; script `tests/split_test.sh`, Linux, needs root): C3 (leader) isolated from C1/C2, a request for Z4-4 sent only to C3, the majority side (new leader C2, term 2) granted Z4-4 to another AGV, network healed. Result: C3 kept its own #2 and its table said `A5:Z4-4` while C1 and C2 said `none`, a permanent divergence.
- **Fix** (`multicast.py` rewritten at its core; `election.py`, `__main__.py`, `state.py` docs):
  - **Apply only committed entries.** The log holds *received* entries; an entry is *applied* to the table only once a majority holds it. The leader sends its commit point with every `SEQ` and `SYNC`. So a decision that is later thrown away never reaches any table. The leader still answers the AGV at the same moment (right after commit).
  - **Truncation:** a node that starts following a leader of a new term drops every entry above its commit point and fetches them again with `NACK` (simple rule, chosen over a per-entry term comparison).
  - **Up-to-date election rank:** (term of last entry, last sequence number, ID), Raft's rule. A node also refuses to follow a "new leader" whose log is behind its own and starts an election instead.
  - **NOOP:** a new leader first adds a `NOOP` entry in its own term and only counts entries as committed through an entry of its own term (Raft paper, figure 8).
  - `ACK` now carries the term; the leader ignores ACKs from older terms. Status line shows `log: #N (committed #C)`.
- **Retested (Linux):**
  - Split test: C3 never applied its uncommitted #3, printed `following C2 (term 2): dropped uncommitted #3..#3, fetching the leader's version`; all three tables and applied logs identical.
  - `--drop 0.4` on the leader, 4 random AGVs, leader `kill -9` mid-run and restarted with an empty log: 62 SEQs dropped, 46 NACKs repaired them; restarted C3 caught up 193 entries, identical to C1; 33 AGV trips, no errors.
  - Frozen leader (SIGSTOP 7 s): C2 took over, conflicting request denied and re-routed, all applied logs identical after C3 resumed.
- **For the report:** our Bully election plus sequencer now carries Raft's safety rules (apply on commit, log truncation, up-to-date rank, commit only through the current term). A committed decision is never lost or changed, and every controller's table is built from exactly the same committed entries, also across network splits.
- **Windows test (3 controllers, 3 AGVs, one PC):** NOOP per term (#1–#5, #27), C-b98b dropped an uncommitted entry on following C-8e51, followers showed `committed` lagging `log` until commit, late joiner C-6f7e caught up #1..#5, same conflict/re-route outcome as before (#8–#18), handovers term 4→5→6, last controller alone refused to lead. All tables identical, ended `zones: none`. Seen at startup: two leaders briefly in term 2 (no harm, nothing committed); fixed in the next entry.
- The split itself needs two machines or the VMs.

---

## 2026-12-18: AGV ID clashes

While explaining how the random IDs are made, a gap showed up: the duplicate-ID check only covered controllers. Two AGVs with the same ID would be treated as one robot, and since an AGV never conflicts with its own reservations, one could be granted a zone the other holds.

- **Longer AGV IDs** (`common/ids.py`): AGVs now get 6 hex digits (`A-07c6a9`, 16.7 million IDs); controllers keep 4 (`C-3f9a`), since there are only a few and they have their own clash check. IDs come from `uuid.uuid4()`, i.e. random bits from the operating system's secure random source.
- **Clash detection for AGVs** (`discovery.py`, `heartbeat.py`, `agv/link.py`): AGVs send `HELLO` only at startup. A controller that gets a `HELLO` with a known AGV ID from another address, while the first AGV is still alive, sends `ID_TAKEN` to the newcomer, ignores the newcomer's heartbeats and keeps the original's address. The newcomer's link prints a message and exits; starting it again gives it a new ID.
- **Tested (Linux):** two AGVs started with `--id A9`: all three controllers sent `ID_TAKEN` to the second, which exited with code 1; the first kept Z1-1 and released it cleanly at the end. A normal AGV got `A-20a43c` and worked as before; logs identical on all controllers.
- **Tested on Windows:** the clash was detected (`another AGV already uses the ID A9 ... Exiting.`). Continuing the test found a **bug from the `LEAVE` change**: after the first A9 left, a new A9 (same `--id`) was never accepted as a member, because left IDs were blocked for good. It got no heartbeats (`no live controller known`), and the leader freed its zones while it was still parked (`A9 is gone, releasing its zones`, #7), a safety bug. Ctrl+C then retried the release for 10 s, and a second Ctrl+C gave a traceback.
- **Fixes:**
  - `membership.py` / `discovery.py`: a left ID only blocks stale messages (late heartbeats, second-hand `PEER_LIST`). A fresh `HELLO` means a new process and clears the block.
  - `vehicle.py` / `agv/__main__.py`: on Ctrl+C with no reachable controller, the AGV says the controllers will free its zones and exits at once; a second Ctrl+C no longer gives a traceback.
- **Retested (Linux), the exact Windows sequence:** A9 parks, second A9 rejected, first A9 stopped, A9 started again: accepted (one `discovered` per controller), kept Z4-1 while parked, no `RELEASE_ALL`, released cleanly. AGV stopped after all controllers were killed: clean message, no traceback. **Retested on Windows:** same sequence: second A9 rejected (`ID_TAKEN`); after the first left, A9 started again was accepted (one `discovered` per controller), drove Z4-4 -> Z4-1, kept Z4-1 while parked, no `RELEASE_ALL`, released cleanly; logs #1–#8 identical on all controllers.

---

## 2026-12-18: `LEAVE` on shutdown (fixes the quick-restart issue)

Fixes the known issue from the entry below: a controller restarted within ~1.5 s was counted next to its new ID, so the majority rose from 2 to 3 for good.

- **New message `LEAVE`:** on Ctrl+C (and on SIGTERM, the normal Linux stop) a node sends `LEAVE` to every peer, twice because UDP can drop one, then exits. AGVs do the same towards the controllers.
- **Receivers** (`heartbeat.py`) treat `LEAVE` exactly like a heartbeat timeout, only at once: remove the node, log `... left`, and run the same reactions (a new election if it was the leader).
- **Left IDs are remembered** (`membership.py`): a late heartbeat or a second-hand `PEER_LIST` can't bring a node back that said `LEAVE`. Safe because automatic IDs are random and never reused.
- **Group size counts only recently heard controllers** (`multicast.py`): the "largest group seen" now counts controllers heard within 1.5 heartbeat intervals, not everything still in the member list. Second-hand `PEER_LIST` entries count only once their own heartbeat arrives (`discovery.py`), so a newcomer doesn't count a node that just crashed.
- **Side benefit:** stopping the leader with Ctrl+C now gives a new leader in about 1 s instead of 3–4 s.
- **Remaining window, documented:** a real crash (killed process, closed window) followed by a restart within ~1.5 s can still be counted twice. Restarting a crashed process that fast by hand is unrealistic; Ctrl+C restarts are fully covered.
- **Tested (Linux):**
  - Two quick restarts of a follower in a row (0.4 s each): the others print `... (controller) left` at once, commits stay at `majority 2`, an AGV is granted afterwards.
  - Graceful stop of the leader: new leader after 1.0 s.
  - Real crash (`kill -9`) of the leader and restart after 5 s: new leader, AGV granted, majority 2.
  - Regression: multicast with `--drop 0.4` plus 4 random AGVs for 25 s, no errors, identical logs on all controllers, empty table at the end; grid unit tests pass.
- **Test tooling note:** background processes started from a shell script ignore SIGINT, so a scripted "Ctrl+C" (`kill -INT`) never arrived and the old controllers kept running. Use `kill -TERM` in scripts; SIGTERM now means a clean stop.
- **Tested on Windows:** a follower restarted twice in a row (C-e303 -> C-c0fa -> C-5ac0); others printed `... left` at once, member list never grew past 3, AGV granted with `majority 2`. AGV Ctrl+C -> `A-... (agv) left` at once. Ctrl+C on the leader -> `left`, new leader (term 2) re-confirmed #1..#6 with majority 2. Last controller alone -> `no majority (1 of 2 needed)`.

---

## 2026-12-17: Automatic IDs, `server.py`

Nodes are now started without an ID: `python server.py` (or `python -m controller`) on each machine, `python -m agv --start ... --route ...` for AGVs. Lecture 06 (slide 9) calls hand-given integer IDs naive and recommends UUIDs or IP:port.

- **`common/ids.py`:** each process makes a short random ID from a UUID: `C-3f9a` (controller), `A-b71c` (AGV). `--id` is still accepted for testing (`--id 1` -> `C1`).
- **`server.py`** in the repo root: same as `python -m controller`.
- **Election:** rank = (last applied sequence number, node ID). With equal logs the ID breaks the tie in string order, so the winner is arbitrary but identical on every node (previously the number after "C").
- **Restart rule** (`discovery.py`): a restarted node returns with a new ID. Until the heartbeat timeout, the old ID would still count, e.g. 4 controllers instead of 3, which would raise the majority from 2 to 3 for good. Now a new node from the same IP as a silent node (no heartbeat for 1.5 s) of the same role replaces it immediately. Nodes still sending heartbeats are never dropped, so several controllers on one machine are fine. (Only works if the old node has already been silent for 1.5 s; see the known issue below.)
- **Duplicate IDs:** the `ID_TAKEN` check stays; with random IDs it covers the rare clash (start the younger process again for a new ID).
- **Tested (Linux, 3 controllers, 4 AGVs):** automatic IDs everywhere; scripted conflict with re-routing; leader killed (new leader, term 2); a follower restarted within 1.6 s was recognised as a restart, the majority stayed 2 and a new AGV was granted. Grid unit tests still pass.
- **Tested on Windows:** automatic IDs, election and the scripted AGV conflict work. **Known issue found:** a controller restarted within ~1.5 s is still counted next to its new ID, so the group briefly sees 4 controllers and the majority rises to 3 for good (seen as `committed #N (majority 3)`, then `lost the majority (2 of 3 needed)` when one controller stopped). Fix next: a `LEAVE` message on Ctrl+C, and counting only recently heard controllers.

---

## 2026-12-17: FIFO per AGV (from lecture 07)

Lecture 07 (reliable ordered multicast), slide 42, asks: if one client sends two updates, does **total** ordering guarantee the replicas apply them in the client's order? No. Total order only means every replica applies the same order. We had exactly this case.

- **Bug:** an AGV releases the zone behind it in the background while it starts its next trip. If its next route returns to that zone, the new `RESERVE` could be ordered before the late `RELEASE`. The `RELEASE` then freed a zone the AGV had just reserved and was driving into, so another AGV could have been granted it.
- **Reproduced:** 3 AGVs with `--route Zn-2,Zn-1` (drive one zone and straight back). Log: `#7 RESERVE A1 ['Z1-1'] -> granted`, `#8 RELEASE A1 ['Z1-1'] -> freed`. Final table was missing A1 and A3 although they were parked on their zones.
- **Fix** (`agv/vehicle.py`): FIFO per AGV. The vehicle counts its unconfirmed `RELEASE`s and sends a new `RESERVE` only when the count is zero (usually instant; logs `waiting for my releases to be confirmed before reserving`). Controllers unchanged.
- **Result:** every `RELEASE` is now ordered before the new `RESERVE`; final table correct (`A1:Z1-1, A2:Z2-1, A3:Z3-1`). 4 random AGVs for 25 s: no errors, identical logs on all controllers, empty table after Ctrl+C.
- **For the report:** total order across all clients plus FIFO per client. The lecture's slide 40, case 5 ("both") applies to us.
- **Also checked against lecture 07:** hold-back queue, duplicate discarding, NACK, heartbeat-style detection of a lost last message (our `SYNC`), re-sending lost NACKs, keeping sent messages (whole log, needed for catch-up), sequencer-based total order, sequencer crash, dynamic membership and non-member senders all match. Open: the lecture uses IP multicast (group address); we send `SEQ` to each controller separately.

---

## 2026-12-14: AGV client

The real AGV client replaces `tests/fake_agv.py` for demos (the fake stays as a low-level test tool). No controller changes were needed: to the controllers a zone is just a name.

- **`agv/grid.py`**: warehouse grid, size set once in `common/settings.py` (`GRID_ROWS`, `GRID_COLS`, default 4x4), zone names `Z<row>-<col>`. Straight L-shaped route (horizontal first, predictable for demos) and a shortest route around blocked zones (breadth-first search). Unit tests in `tests/test_grid.py` (9 pass).
- **`agv/link.py`**: talking to the controllers. `HELLO` -> `PEER_LIST`, heartbeats to all controllers, and controllers' heartbeats tell the AGV which controllers are alive (late joiners are learned, dead ones skipped). A request goes to the leader first, then to the other live controllers, always with the same `req_id`. Whoever answers `GRANT` / `DENY` is the leader. No answer at all returns `None`.
- **`agv/vehicle.py`**: the robot. Claims its start zone, reserves the whole route at once, drives one zone per second, releases each zone after leaving it (in the background), waits a random 0.5–2 s after a `DENY`, re-routes around the zones named in the `DENY` after 3 denies in a row. No answer -> keep the same `req_id` and wait; it never moves without a `GRANT`.
- **`agv/__main__.py`**: `python -m agv --id A1 --start Z1-1 --route Z1-4` (scripted) or `--random --seed N [--trips K]` (repeatable random). After the last target the AGV parks and keeps its zone. Ctrl+C releases everything it holds.
- **New settings**: grid size, `AGV_MOVE_TIME`, `AGV_REPLY_TIMEOUT`, `AGV_RETRIES`, `AGV_DENIES_BEFORE_REROUTE`, `AGV_BACKOFF_MIN/MAX`.
- **Decisions**:
  - Grid size is a global setting, not a command-line option, so all AGVs always plan in the same warehouse.
  - Whole-route reservation: no hold-and-wait while moving, so no deadlock between moving AGVs. Trade-off: a moving AGV blocks its whole route. Reserving step by step in a fixed zone order would use zones better (possible future work).
  - Parked AGVs hold the zone they stand on (realistic). Two parked AGVs blocking each other's routes are resolved by re-routing.
- **Bugs found and fixed while testing**: Ctrl+C during a drive forgot the granted zones not reached yet; two random AGVs could pick the same start zone (now the second picks another); after a re-route the log printed the old `DENY` reason.
- **Tested**:
  - Linux: link against 3 controllers (grant, conflict, leader killed, late controller, no majority -> no answer); scripted 3-AGV conflict; 4 random AGVs for 30 s with identical controller logs; Ctrl+C mid-drive leaves an empty table.
  - Windows (3 controllers + 3 AGVs, 6 terminals): A2 parked on Z1-3, A3 crossing column 2, A1 from Z1-1 to Z1-4. A1 was denied, re-routed via row 2, denied again while A3 was still there, re-routed via row 3 and was granted 7 zones. All zones released after leaving and on Ctrl+C; entries #1–#24 identical on all three controllers.
- **Observation**: with 3 denies before re-routing, AGVs sometimes detour around a *moving* AGV that would have passed a second later. A tuning choice (`AGV_DENIES_BEFORE_REROUTE`), not a correctness issue; left at 3 because re-routing is good to show in the demo.
- **Next**: fix the known gap (a cut-off leader keeps uncommitted entries), logical time decision, AGV client on the VMs, demo script.

---

## 2026-12-10: At most one leader, duplicate-ID check

Prompted by the leader election slides (06, slide 47: "ensuring one active leader under the uncertainty of failure versus network issues") and the professor's comment on our proposal ("there shouldn't be multiple leaders at the same time").

- **Majority rule** (`election.py`): a node only becomes leader if it can reach a majority of controllers (itself included). A leader that loses the majority steps down; a node without a leader starts an election as soon as a majority is reachable again. Majority comes from `multicast.majority()`, which now also counts the controllers currently visible.
- **Old leaders step down** (`multicast.py`, `election.py`): a leader that gets `SEQ` / `SYNC` from a newer term follows the new leader. A leader that receives a stale `COORDINATOR` answers with its own, so the old leader learns who leads now. Before this fix, a leader that had been frozen kept believing it was leader alongside the new one.
- **Second guard** (`multicast.py`): a leader without a reachable majority refuses to number new commands.
- **Duplicate IDs** (`discovery.py`, new message `ID_TAKEN`): a node that hears a `HELLO` with its own ID from another IP:port replies with its uptime; the younger process exits. Covers slide 06 on unique IDs without switching to UUIDs.
- **Behaviour change:** a single controller no longer becomes leader on its own; it waits for a second one (majority 2 of 3).
- Tested on Linux (3 controllers on one machine): lone C1 waits; C2 then C3 take over as they join; A1 reserves and releases; leader cut off steps down; leader frozen while A1 held Z1+Z2 → C2 elected (term 2), A2 correctly denied Z2; C3 resumed, followed C2 and caught up, tables identical; duplicate `--id 1` exited in ~1 s; multicast with `--drop 0.4` still gives identical logs.
- **Tested on Windows** (3 controllers): lone C1 waits; C2, then C3 take over; duplicate `--id 1` exits; after stopping C3 then C2, C1 stays without a leader (`no majority (1 of 2 needed)`).
- **Tested on three Linux VMs** (Kali, VirtualBox bridged, `192.168.1.11–13`), together with the reservation table:
  - C1 alone waits; C2 then C3 take over as they join.
  - A1 (fake AGV on VM1) granted Z1+Z2 across machines; all three tables identical.
  - **Real network split:** VM3 (leader C3) cut off with `nmcli device disconnect eth0` while A1 held Z1+Z2. C3 stepped down (lost the majority); C1 and C2 elected C2. A2 asked for Z2+Z3 during the split and was correctly denied (Z2 held by A1). After reconnecting, C3 followed C2 and caught up. One leader throughout, identical logs and tables.
  - Duplicate `--id 1` started on VM3 exited (`ID_TAKEN`).
- Note: after `ip link set eth0 down/up` a VM can come back with only IPv6 (no IPv4, so no broadcast and no GitHub). Use `nmcli device disconnect/connect eth0` for split tests; `sudo systemctl restart NetworkManager` fixes a VM stuck without IPv4.
- **Known gap found:** entries a cut-off leader numbers before its heartbeat timeout stay in its own log (never committed). To fix: drop uncommitted entries on rejoin.
- **Decided:** the log stays in memory (no durable store); a restarted node replays it from its peers.

---

## 2026-12-10: Reservation table (`controller/state.py`)

- New `controller/state.py`: every controller keeps the full table (zone → AGV). It changes only through entries of the ordered log, so all copies stay identical and a restarted node rebuilds it by catching up.
- `RESERVE` is **all-or-nothing** for a list of zones (a whole path). This settles the **deadlock rule**: an AGV never holds some zones while waiting for others.
- The leader replies `GRANT` / `DENY` after commit. Followers forward AGV requests to the leader.
- **Retries:** a request with a `req_id` already in the log is not ordered again; the stored answer is re-sent.
- **Crashed AGVs:** the leader issues a sequenced `RELEASE_ALL` for an AGV missing from membership for `AGV_RELEASE_GRACE` (5 s, new setting).
- New `tests/fake_agv.py`: stand-in AGV that discovers controllers, reserves zones, sends heartbeats, retries via the next controller, and can `--crash`.
- `controller/__main__.py` creates the state module; the status line shows the zones held.
- Tested on Linux (3 controllers): reserve + release; two AGVs racing for Z3 (one granted, one denied, same everywhere); AGV crash frees its zone; leader killed while an AGV holds a zone (release succeeds via a follower); same `req_id` three times (ordered once, answered three times); restarted controller rebuilds the table.
- **Tested on Windows** (3 controllers + 4 fake AGVs, 7 terminals): reserve/release, conflict (`A3` denied `Z3+Z4` because `A2` held `Z3`, and `Z4` not taken: all-or-nothing), crashed AGV's zone freed by `RELEASE_ALL`, **leader killed while `A1` held `Z1+Z2`**: the new leader kept the reservation and `A1`'s `RELEASE` reached it via a follower. All controllers had identical logs and tables. Also tested on three Linux VMs (see the entry above).

---

## 2026-12-10: Test on three Linux VMs, catch-up fix

**Test setup:** three Kali Linux VMs in VirtualBox (Bridged Adapter) on home Wi-Fi: C1 `192.168.29.146` (`--test-multicast`), C2 `192.168.29.121`, C3 `192.168.29.193` (`--drop 0.3`).

| Test | Result |
|---|---|
| C1 alone | ordered #1..#8 but committed nothing (no majority) |
| C2 joins | caught up #1..#8, C1 committed them, C2 took over (rank (8, 2)) |
| C3 joins with 30 % drops | caught up, became leader; every dropped `SEQ` repaired by `NACK`, also when dropped to both followers |
| Kill the leader (C3) | C2 continued at #42; two test commands lost in the ~3 s without a leader (expected) |
| Restart C3 | caught up #1..#51 and took leadership back |
| Network split (`ip link set eth0 down` on VM 3) | C1 + C2 elected C2 (term 6) and continued; isolated C3 stayed "leader" alone but committed nothing |
| Network back | C1 ignored C3's stale `COORDINATOR` (term 5 < 6); C3 followed C2 and caught up |
| Stop C3 and C2 | C1 alone became leader, kept ordering, committed nothing |

Every sequence number mapped to the same command on all three VMs (e.g. #42 = n44, #69 = n72, #90 = n93).

**Fixes after this test**
- **Catch-up sent far too many messages.** While catching up, new entries sat in the hold-back queue, so after each applied entry the follower sent the same `NACK` again and the leader resent the whole range: catching up 50 entries cost 1,275 resends. Followers now don't repeat a `NACK` for the same range within `NACK_RETRY` (1 s). Retested: catching up 13 entries took 2 `NACK`s and 13 resends.
- **Commit log:** a new leader re-confirming many entries now prints one line, `committed #1..#51 (51 entries, ...)`.
- **Merged log lines:** threads printing at the same time could merge two lines. New `common/log.py` with a thread-safe `log()`, used everywhere in `controller/`.
- Files: `common/log.py` (new), `common/settings.py`, `controller/multicast.py`, and the `print` → `log` change in all controller files.
- **Retested on the three VMs (commit `5fc3da9`):** C3 caught up 72 entries with 1 `NACK` and 72 resends (before: one `NACK` per entry, about 990 resends for 44 entries); after a network split it caught up 24 entries with 1 `NACK`. Re-confirmations print one line (`committed #1..#73 (73 entries, ...)`), no merged log lines. All other tests unchanged; all three VMs agree (#38 = n41, #102 = n107, #136 = n141).

---

## 2026-12-04: Reliable ordered multicast

- New `controller/multicast.py`: the leader is the sequencer. Followers forward commands (`SUBMIT`); the leader numbers them and sends `SEQ`; followers apply strictly in order with a hold-back queue.
- Lost messages: the leader sends `SYNC` ("my log ends at #N") every second; followers that are behind or see a gap send `NACK` and get the entries again. The same mechanism catches up a restarted node.
- Cumulative `ACK`s; an entry is committed once a majority has it.
- Decisions taken (see the open decisions below): full log kept in memory; a new leader continues from its own log; majority = more than half of max(3, most controllers seen this run).
- Election rank now uses the real last sequence number.
- Testing flags: `--test-multicast`, `--drop 0.3`.
- Tested on Linux, on Windows (3 terminals) and on three Linux VMs (see 2026-12-10).
- New message types `SUBMIT` and `SYNC` (`common/messages.py`); new settings `SYNC_INTERVAL`, `MIN_CONTROLLERS` meaning updated.
- Known: commands submitted while there is no leader (a few seconds during failover) are dropped; AGVs will retry with the same request ID.

---

## 2026-12-02: Status check against the team's Notion pages

Compared the code with Aniruddh's Notion pages ("Aniruddh", "STUFF TO LEARN", "Other options").

### Professors' suggestions
| Suggestion | Status | Notes |
|---|---|---|
| Hybrid client-server architecture | half done | Controller ↔ controller (P2P) works; AGV clients not built |
| Bully or Raft | done: bully | Tested on two laptops. Proposal text still mentions Raft: update it |
| No multiple leaders at the same time | mostly | Terms reject stale leaders; split groups merge into one leader. After a real network split, two leaders can exist for a few seconds until the next `HELLO` |
| New member joining triggers an election | done | Every new controller runs an election and the leader announces itself to it; a higher-ranked newcomer takes over |
| Keep the chart / UML diagram clear | to do | Proposal diagram still says "FleetLock" and draws multicast as a chain |
| Project should be scalable | mostly | No fixed number of nodes or IPs. Multicast majority must not assume exactly 3 controllers (see open decisions) |

### "STUFF TO LEARN" checklist (project items)
| Stage | Status |
|---|---|
| Preliminary form | done (Group03.pdf) |
| 1. Sockets | done; UDP, tested on a second physical machine |
| 2. Dynamic discovery | done; announce + listen, node list, silent nodes removed, two machines, non-eduroam network |
| 3. Logical time | not in code; sequence numbers do the ordering. Decide: add Lamport timestamps or explain the sequencer |
| 4. Leader election | done; dead-leader detection, bully, failover, simultaneous elections resolve. Compare with lecture slides (09.12) |
| 5. Reliable ordered multicast | done 2026-12-04 (see above) |
| 6. Putting it together | partly; rejoin works, catch-up does not; demo scenarios drafted; updated form, diagram and report to do |

Personal items on that page (type it yourself, debug drill, rebuild from memory, "I can explain every part of the system") are for each member to tick.

### Robot traffic demo plan ("Other options")
| Demo step | Status |
|---|---|
| 1. Controllers on two laptops, screen shows robots moving | controllers on two laptops work; viewer postponed |
| 2. New robot starts and is discovered | AGV client not built |
| 3. Two robots request the same corridor, exactly one wins | needs multicast + reservation table |
| 4. Kill the leader, new one elected, no collisions | election works; "no collisions" needs multicast |
| 5. Restart dead node, it catches up | rejoin works; catch-up needs multicast |

### Open decisions (before multicast)
1. Keep a full log of commands (not only the table): needed for election rank and catch-up.
2. Log in memory; catch-up from peers covers recovery (disk optional).
3. A new leader continues from its own log (bully picks the longest log).
4. **Majority:** counted over the controllers in the cluster, not a fixed 3, so the system scales.
5. Logical time: Lamport timestamps in messages, or explain why the sequencer replaces them.
6. ~~Deadlock rule~~ decided 2026-12-10: an AGV reserves its whole path at once (all-or-nothing).

---

## 2026-12-02: Two-laptop test, discovery fixes

- **Tested on two Windows laptops** on home Wi-Fi (C1, C2 on laptop A; C3 on laptop B): discovery, failover, rejoin, follower crash and split-group merge all work across machines.
- **Periodic `HELLO`** every 5 s after the 3 startup announcements, so groups that missed each other's broadcasts find each other and merge under one leader.
- **Subnet broadcast:** broadcasts go to the subnet address (e.g. `192.168.29.255`) and `255.255.255.255`.
- **Fix:** on a laptop with Windows Mobile Hotspot (`192.168.137.1`), peer addresses flipped every few seconds. Nodes now advertise their own IP in `HELLO`, `PEER_LIST` and `HEARTBEAT`.
- **Fix:** each join caused two elections (term went up by 2). The startup election is now skipped if one already ran.
- Files: `common/net.py`, `common/settings.py`, `controller/discovery.py`, `controller/heartbeat.py`, `controller/election.py`, `controller/__main__.py`.

## 2026-11-30: Coverage check against the practical slides (01–05)

- Covered: message format, sockets and threads (03); broadcast discovery procedure incl. lost UDP, concurrent joins, crashes, own broadcast (04).
- Gaps found: periodic announcements and subnet broadcast (fixed 2026-12-02); socket timeouts (open); logical time not used (open); two-machine test (done 2026-12-02).
- README gained a "Start here" guide for new team members.

## 2026-11-26: Leader election

- Bully election with rank = (last applied sequence number, node number) and leader terms.
- Tested on Windows: startup, leader crash, old leader returns, follower crash.

## 2026-11-25: Foundation, discovery, heartbeat

- `common/`: message format (JSON), UDP helpers, settings.
- `controller/`: node with message routing, membership table, broadcast discovery (`HELLO` / `PEER_LIST`), heartbeat failure detection.
- **Fix:** on Windows, sending to a crashed peer made the next receive fail (WinError 10054) and the node stopped receiving. `node.py` now ignores that error.