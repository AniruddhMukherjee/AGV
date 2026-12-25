# AGV

Distributed traffic control for simulated Automated Guided Vehicles (AGVs).
Controller nodes keep a replicated reservation table of warehouse zones. AGVs
must reserve a zone before entering it. No middleware: discovery, election,
ordering and recovery are all written in our own code.

Course project, Distributed Systems, WS 2026/27, Group 03.

Latest progress, test results and open decisions: [UPDATES.md](UPDATES.md)

## Start here (new team members)
Follow these steps in order. They take about 30–45 minutes and show you everything that already works.

### 1. Get the code
```
git clone <repo-url>        # first time only
cd AGV
git pull origin main        # every time you start working
```

### 2. Check Python
```
python --version
```
Any Python 3.10+ works. Nothing to install: the project uses the standard library only.

### 3. Read the code in this order
Each file is short and has a comment at the top explaining what it does.

| # | File | What to understand |
|---|---|---|
| 1 | `common/settings.py` | ports and timing values (heartbeat 1 s / 3 s, election timeouts) |
| 2 | `common/messages.py` | every message is JSON with `type`, `sender`, `msg_id`; `make()` builds one |
| 3 | `common/net.py` | UDP helpers: `broadcast`, `send`, `receive` |
| 4 | `controller/membership.py` | the peer table: who exists, their address, `last_seen`, `leader_id`, `term` |
| 5 | `controller/node.py` | one controller process: two sockets, listener threads, and `node.on(TYPE, handler)` routing |
| 6 | `controller/discovery.py` | `HELLO` broadcast and `PEER_LIST` reply |
| 7 | `controller/heartbeat.py` | liveness checks and the `on_peer_dead` callback |
| 8 | `controller/election.py` | bully election with ranks and terms |
| 9 | `controller/__main__.py` | how all modules are created and started |
| 10 | `agv/grid.py` | warehouse grid from `GRID_ROWS` x `GRID_COLS`, zone names `Z<row>-<col>`, routes |
| 11 | `agv/link.py` | how an AGV finds controllers, heartbeats, and sends a request with retries |
| 12 | `agv/vehicle.py` | the robot: reserve the whole route, drive, release behind, re-route on repeated `DENY` |

### 4. Run it and check each finished part
Open 3 terminals in the repo root. No IDs or addresses are needed: every node picks its own ID (e.g. `C-3f9a`) and finds the others by broadcast.

**Discovery**
```
python server.py      # first terminal  (same as: python -m controller)
python server.py      # second terminal
python server.py      # third terminal
```
Expected within ~5 s in every terminal: three members, own ID first, e.g. `members: ['C-f4b6', 'C-873d', 'C-a123']`. You will see lines like `discovered C-873d` and `learned about C-a123 from C-873d`.

**Election**
About 2 s after startup every terminal shows the same leader, e.g. `leader: C-f4b6 (term 1)`. With equal logs the tie is broken by the ID, so which node wins is arbitrary but the same everywhere.

**Heartbeat + leader failover**
Press Ctrl+C in the leader's terminal. Within ~3–4 s the other two print `... missed heartbeats, removed` and `leader ... is gone`, then one prints `I am the leader (term 2)` and the other `new leader: ...`.

**Rejoin**
Start `python server.py` again. It comes back with a new ID, catches up the log, and may take over leadership if it ranks higher.

**Follower crash**
Kill a follower. It is removed; the leader does not change.

**AGV client (scripted conflict)**
With the three controllers running, open three more terminals:
```
python -m agv --start Z1-3 --route Z1-3      # parks on Z1-3
python -m agv --start Z1-1 --route Z1-4      # start these two right after each other
python -m agv --start Z4-2 --route Z1-2
```
Expected: the third AGV drives up column 2. The second one is `DENIED (Z1-3 by A-...)`, then prints `re-routing via ...` and drives around. Every controller's status line shows the same three zones, one per AGV (Z1-3, Z1-4, Z1-2). Ctrl+C on an AGV prints `released [...] and left`.

If a node never sees the others, check the *Windows notes* section below (firewall, VPN, Wi-Fi).

### 5. Understand how a new module plugs in
Every module follows the same pattern, so new work (multicast, state, AGV) looks like the existing files:
1. Receive the `node` in the constructor.
2. Register a handler for each message type it cares about: `node.on(messages.SEQ, self.handle_seq)`. Handlers get `(msg, addr)`.
3. Send with `node.send(msg, addr)` or `node.send_to(node_id, msg)`; build messages with `node.make(TYPE, field=value)`.
4. Read peers and the leader from `node.membership` (`peers(role="controller")`, `leader_id`, `term`).
5. React to crashes with `heartbeat.on_peer_dead(callback)`.
6. Create and start the module in `controller/__main__.py`.

Do not change `common/`, `node.py` or `membership.py` without telling the group (see *Working rules*).

### 6. Pick your part
Read [UPDATES.md](UPDATES.md) for the latest changes and open decisions, then see *Status* and *Who owns what* below. Open work: ordered multicast, reservation table + catch-up, simulated AGV, optional viewer.

## Architecture (hybrid)
- **Client-server** between AGVs and controllers: AGVs send reservation requests, controllers grant or deny.
- **Peer-to-peer** among the controller nodes. One controller is elected leader (sequencer) with the bully algorithm.
- **Replicated state machine:** every controller holds a full copy of the reservation table and applies the same commands in the same order.

Diagram: `docs/architecture.png`

## How the requirements map to the code
| Requirement | What it does in this system | Where |
|---|---|---|
| Dynamic discovery *(done)* | New controllers and AGVs broadcast `HELLO` over UDP. Existing controllers reply with `PEER_LIST` (members + current leader). | `controller/discovery.py` |
| Leader election *(done)* | Bully election, run when the leader's heartbeats stop. Nodes are compared by *(term of last log entry, last sequence number, node ID)*, so the node with the most up-to-date log wins (Raft's rule: a newer term beats a longer log). A node becomes leader only if it can reach a majority of controllers, so a split network never has two working leaders. | `controller/election.py`, `controller/heartbeat.py` |
| Reliable ordered multicast *(done)* | The leader gives each request a global sequence number and sends it once to an IP multicast group (unicast fallback). Followers keep entries strictly in order, buffer out-of-order ones, and send `NACK` for gaps. Entries are applied only once committed (majority); a node following a new leader drops its uncommitted entries. Duplicates are dropped by request ID. | `controller/multicast.py` |
| Fault tolerance *(heartbeat done)* | Heartbeat failure detection, leader failover, release of locks held by crashed AGVs, and log catch-up for restarted nodes. | `controller/state.py`, `controller/heartbeat.py` |

## Design rules (keep the replicas identical)
1. **Only the leader changes state.** Every change, including releasing a dead AGV's zones, is a sequenced command (`RESERVE`, `RELEASE`). No node changes its table on its own timeout.
2. **Grant only after a majority has the entry.** The leader replies to an AGV only after a majority of controllers have acknowledged the sequenced entry, so a grant survives a leader crash.
3. **Every leader has a term number.** Messages from an older term are ignored, so a restarted old leader can't hand out sequence numbers.
4. **No circular waiting.** An AGV reserves its whole path at once (all-or-nothing `RESERVE` of several zones). It never holds some zones while waiting for others, so a deadlock cannot form.
5. **At least 3 controllers** so a majority still exists after one failure.
6. **Apply only what is committed.** A table only ever sees committed entries, so a decision an old leader made while cut off can be thrown away without having changed anything (see *Ordered multicast*).
7. **At most one leader.** A node becomes leader only if it can reach a majority of controllers; a leader that loses the majority steps down; a leader that hears from a newer term steps down. After a network split only the bigger side has a leader.
8. **At most one leader per term.** A node never switches leaders inside a term. If two nodes claim the same term, the higher-ranked one takes over with a newer term.

## Message types
Every message also carries `lc`, the sender's Lamport clock (see Logical time).

| Message | From → To | Purpose |
|---|---|---|
| `HELLO` | any new node → broadcast | announce itself |
| `PEER_LIST` | controller → new node | current members and leader |
| `LEAVE` | node → all peers, on Ctrl+C / SIGTERM | "remove me now": handled like a heartbeat timeout, but at once |
| `ID_TAKEN` | node → process using the same ID; controller → newer AGV with a clashing ID | duplicate ID (random clash, or the same `--id` twice); the newer process exits |
| `HEARTBEAT` | every node → every known peer | liveness (1 s interval, 3 s timeout) |
| `ELECTION` / `ANSWER` / `COORDINATOR` | controller ↔ controller | bully election |
| `RESERVE` / `RELEASE` | AGV → controller (followers forward to the leader) | request or free a list of zones (`zones`, `req_id`) |
| `SUBMIT` | follower → leader | forward a command to be sequenced |
| `SEQ` | leader → IP multicast group 239.255.0.3:50001 (resends after `NACK`: unicast) | sequenced command (entry + leader's current term, commit point, and how up to date the leader's log is) |
| `SYNC` | leader → followers, every 1 s | "my log ends at #N, committed up to #C" (lets followers spot lost entries and apply committed ones) |
| `ACK` / `NACK` | follower → leader | "my log holds everything up to #N" (with its term) / "send #A..#B again" |
| `GRANT` / `DENY` | leader → AGV, after commit | answer with `req_id`, `seq`, and on `DENY` which AGV holds which zone (`conflicts`) |
| `CATCHUP` | – | reserved; catch-up is done with `SYNC` + `NACK` |

Exact field formats: `common/messages.py`

## Status
Checked against our project proposal (Group03.pdf) and the practical slides (01–05).

| Topic | Proposal | Slides | State | Where |
|---|---|---|---|---|
| Message format, sockets, threads | no middleware | 03 | done | `common/`, `controller/node.py` |
| Architectural model (hybrid) | AGVs client-server, controllers P2P with a leader | 03 | done: AGV client and controller group, tested on Windows | `controller/`, `agv/` |
| Dynamic discovery, controllers | `HELLO` broadcast, `PEER_LIST` reply | 04 | done, tested (4 nodes, late join, restart, split groups merge); periodic `HELLO`, subnet broadcast | `controller/discovery.py` |
| Dynamic discovery, AGVs | AGVs broadcast `HELLO` too | 04 | done: `HELLO` -> `PEER_LIST`; controllers that start later are learned from their heartbeats; dead ones are skipped | `agv/link.py` |
| Failure detection | heartbeats, unreachable after missed beats | 04 | done, tested (crash, restart) | `controller/heartbeat.py` |
| Leader election | bully (proposal text still mentions Raft: update it) | 06 (teaches ring algorithms LCR / HS; bully agreed with the professor: our controllers form a complete graph, not a ring) | done; majority rule (at most one leader), duplicate-ID check; tested on Windows, Linux VMs | `controller/election.py` |
| Leader failover keeps reservations | yes | 06 ("plan for leader failures") | done: every follower has the full log; the new leader re-confirms it | `election.py` + `multicast.py` |
| Reliable ordered multicast | sequencer, hold-back queue, `NACK`, dedup | 08 (not taught yet) | done (sequencer, hold-back, `SYNC`/`NACK` repair, `ACK` + majority commit); `SEQ` over IP multicast with unicast repair; tested on Windows and three Linux VMs | `controller/multicast.py` |
| Replicated reservation table | same commands, same order on every controller | – | done; all-or-nothing reservation of a path; rebuilt from the log after a restart | `controller/state.py` |
| Release a dead AGV's zones | after heartbeat timeout | – | done; leader issues a sequenced `RELEASE_ALL` after `AGV_RELEASE_GRACE` (5 s) | `controller/state.py` |
| Catch-up for rejoining nodes | send last sequence number, replay missing entries | – | done: log via `SYNC` + `NACK`, table rebuilt by replaying it | `controller/multicast.py` |
| Retries and duplicate requests | client-side request IDs | – | done: a retried `req_id` is ordered once and the stored answer is re-sent; the AGV resends the same `req_id` to the leader, then to the other live controllers | `controller/state.py`, `agv/link.py` |
| AGV client | simulated vehicles | – | done: configurable grid, whole-route reservation, release-as-you-go, re-routing, scripted and seeded-random modes, clean shutdown | `agv/` |
| Deadlock freedom | ordering prevents deadlock | – | done: whole route reserved at once (no hold-and-wait while moving); parked AGVs hold one zone, conflicts between them resolved by re-routing | `controller/state.py`, `agv/vehicle.py` |
| Durable local store | log on disk | 06 ("durability of leader state" is a design choice) | decided: log kept in memory; a restarted node replays it from its peers. Lost only if every controller crashes at once | – |
| Logical time | not in proposal | 05 | done: Lamport clock on every node and message (`lc` field), `L=` in the logs, `tests/merge_logs.py`; ordering itself stays with the sequencer (see Logical time) | `common/lamport.py` |
| Demo on 2 physical machines | – | 01 | tested on home Wi-Fi: two Windows laptops, and three Linux VMs (eduroam blocks broadcast) | – |

### Known gaps to fix (from the slides)
- No socket timeouts yet (slides 03).
- Proposal says "cells" and Raft-style voting; the code uses "zones" and bully. Align the report with the code.

## Layout
```
AGV/
├── server.py            python server.py = start a controller on this machine (no ID needed)
├── common/
│   ├── ids.py           automatic node IDs (C-3f9a, A-b71c) from a UUID
│   ├── messages.py      message types, make / encode / decode (JSON over UDP)
│   ├── net.py           UDP socket helpers (broadcast, send, receive)
│   ├── lamport.py       Lamport clock: tick on send / local event, max+1 on receive
│   ├── log.py           thread-safe log() so lines from different threads don't merge
│   └── settings.py      ports, broadcast address, HELLO / heartbeat / election timing
├── controller/
│   ├── __main__.py      entry point: python -m controller (or python server.py); ID is automatic
│   ├── node.py          sockets, listener threads, routes messages by type
│   ├── membership.py    thread-safe peer table + leader_id + term
│   ├── discovery.py     HELLO / PEER_LIST
│   ├── heartbeat.py     HEARTBEAT, timeout detection, on_peer_dead callbacks
│   ├── election.py      bully election (ELECTION / ANSWER / COORDINATOR), leader terms
│   ├── multicast.py     sequencer-based total order: SUBMIT / SEQ / SYNC / ACK / NACK
│   └── state.py         replicated reservation table, GRANT / DENY, releases zones of crashed AGVs
├── agv/
│   ├── __main__.py      entry point: python -m agv --start Z1-1 --route Z1-4 (or --random --seed N)
│   ├── grid.py          warehouse geometry: zone names, neighbours, straight route, route around blocked zones
│   ├── link.py          talking to the controllers: HELLO, heartbeats, request with retries, leader tracking
│   └── vehicle.py       one robot: claim start zone, reserve route, drive, release behind, re-route, shutdown
├── viewer/              optional display
├── tests/
│   ├── test_grid.py     unit tests for agv/grid.py (python -m unittest tests.test_grid -v)
│   ├── split_test.sh    cut-off-leader test with iptables (Linux, root)
│   ├── mcast_check.py   does IP multicast work on this network? (recv on every machine, then send)
│   ├── merge_logs.py    merge logs of several nodes/machines into one order by Lamport time
│   └── fake_agv.py      low-level test tool: reserve given zones, hold, release or crash
└── docs/
```

### How the controller code fits together
- `Node` owns two UDP sockets: one bound to the shared discovery port (broadcasts) and one on a random free port (direct messages). A listener thread runs on each.
- Modules register handlers per message type with `node.on(TYPE, handler)`; the node calls `handler(msg, addr)` for every matching message. New modules plug in the same way.
- `Membership` stores `node_id -> {addr, role, last_seen}` and `leader_id`. Discovery fills it, heartbeat refreshes and prunes it, election sets `leader_id` and `term`.
- `Heartbeat.on_peer_dead(callback)` lets other modules react to a crash (election: dead leader; state: release a dead AGV's zones).
- Node IDs: controllers are `C1`, `C2`, ...; AGVs will be `A1`, `A2`, ...

### Discovery
1. A new node broadcasts `HELLO` (role + its direct port) three times, 0.5 s apart, because UDP can drop packets. After that it re-announces every 5 s (`HELLO_INTERVAL`) for as long as it runs.
2. A controller that hears a `HELLO` from a node it doesn't know (or a known node on a new port, i.e. restarted) adds it and replies directly with `PEER_LIST`: itself, every peer it knows, the current leader and term. Re-announcements from known nodes get no reply.
3. The new node merges the list, so it also learns about peers whose `HELLO` replies it missed. Second-hand entries are only added, never refreshed, so a crashed node isn't kept alive by someone else's old list.
4. **Split groups merge.** A node can't tell "I'm the first" from "my broadcast was lost", so two groups with two leaders can form. The periodic `HELLO` lets them find each other within 5 s; each leader announces itself to newly found controllers, and the bully rules leave one leader.
5. **Where broadcasts go.** `BROADCAST_ADDR = "auto"` sends to the subnet broadcast of this machine (e.g. `192.168.29.255`, from its IP and `SUBNET_PREFIX`) and to `255.255.255.255` as a fallback. The subnet address leaves through the right adapter even with a VPN or virtual adapters. Each node prints the addresses it uses at startup.

### Election (bully)
- Rank = (term of last log entry, last sequence number, node ID); higher wins. A newer term beats a longer log, so a node holding stale entries from an old term can't win. With equal logs the ID breaks the tie (string order), so the winner is arbitrary but the same on every node.
- Triggers: 2 s after startup, when heartbeat reports the leader dead, when a lower node sends `ELECTION`, or when a lower node claims to be leader.
- The node sends `ELECTION` to all controllers. Higher-ranked nodes reply `ANSWER` and run their own election. No `ANSWER` within 1 s: it becomes leader and sends `COORDINATOR`. `ANSWER` but no `COORDINATOR` within 3 s: it retries.
- Every new leader increments the term. A `COORDINATOR` with an older term is ignored, and the current leader answers it with its own `COORDINATOR` so the old leader learns. `PEER_LIST` carries the term, so a restarted node never starts from an old one.
- **One leader per term:** two nodes can both declare themselves leader of the same term (seen once at startup on Windows: one missed the other's `ANSWER`). A node that already accepted leader X for term T and hears Y claim T does not switch. A follower keeps X, prints `two leaders claim term T: keeping X, ignoring Y; telling both`, and sends each claimant the other's claim. The lower-ranked leader steps down (`Y also claims term T and outranks me; stepping down`) and accepts no leader for T any more. The higher-ranked one takes over with term T+1 (normal bully takeover), which everyone accepts. So the `ACK`s of one term always belong to one leader.
- **Majority rule:** a node only becomes leader if it can reach a majority of controllers (itself included; majority = more than half of the most controllers seen, at least 3). Every second the node checks: a leader without a majority steps down; a node without a leader starts an election once a majority is reachable again. A leader that receives `SEQ`, `SYNC` or `COORDINATOR` from a newer term also steps down. So a lone first controller waits for a second one, and after a split only the bigger side has a leader.
- **Automatic IDs:** every process makes its own short random ID from a UUID (`common/ids.py`, `uuid4`: random bits from the OS's secure random source): `C-3f9a` for controllers (4 hex digits), `A-07c6a9` for AGVs (6 hex digits, since there can be more of them). Lecture 06 recommends UUIDs over hand-given numbers. `--id` still exists for testing.
- **Duplicate IDs:**
  - Controllers: a node that hears a `HELLO` with its own ID from another IP:port sends `ID_TAKEN` with its uptime; the younger process exits.
  - AGVs: two AGVs with the same ID would share one set of reservations (an AGV never conflicts with itself). AGVs send `HELLO` only at startup, so a controller that gets a `HELLO` with a known AGV ID from another address, while the first one is still alive, sends `ID_TAKEN` to the newcomer, ignores its heartbeats and keeps the original's address. The newcomer exits; starting it again gives a new ID.
- **Leaving and restarts:** on Ctrl+C (or SIGTERM) a node sends `LEAVE` to all peers, which remove it at once (`... left`) and ignore that ID's late heartbeats and second-hand `PEER_LIST` entries. A fresh `HELLO` with that ID (a new process, e.g. the same `--id` started again) is accepted normally. A restarted node comes back with a new ID, so without this the old ID would count as a member until its timeout and raise the majority for good. The "largest group seen" also counts only controllers heard within the last 1.5 s. As a third safety net, a new node from the same IP as a silent node of the same role replaces it (`... looks like a restart of silent ..., dropping ...`). Remaining gap: a real crash plus a restart within ~1.5 s.

### Ordered multicast
Three words: an entry is *received* (in this node's log, may still be thrown away), *committed* (a majority holds it: never lost or changed), *applied* (executed on the table).
1. Any controller can submit a command; followers forward it to the leader (`SUBMIT`).
2. The leader gives it the next sequence number and its term, adds it to its log and sends `SEQ` to all followers: **once, to the IP multicast group** (see IP multicast below).
3. Followers add entries strictly in order. Early entries wait in a hold-back queue; a gap triggers `NACK` and the leader resends. A `NACK` for the same range is not repeated within 1 s (`NACK_RETRY`), so catching up doesn't flood the leader.
4. Followers send cumulative `ACK`s (with their term; the leader ignores ACKs from older terms). An entry is committed once a majority has it. Majority = more than half of max(3, most controllers seen this run).
5. **Every node applies an entry only once it is committed.** The leader sends its commit point with every `SEQ` and `SYNC`. The leader answers the AGV right after applying.
6. Every second the leader sends `SYNC` with the end of its log and its commit point, so a follower that missed the *last* entry, or restarted with an empty log, notices and catches up with `NACK`.
7. Duplicates: entries already in the log are ignored; a request ID submitted twice gets one sequence number.
8. **Leader changes and network splits (Raft's safety rules):**
   - **Truncation:** a node that starts following a leader of a new term drops every entry above its commit point and fetches them again from that leader (`following ... dropped uncommitted #a..#b`). This repairs an old leader that numbered requests while it was cut off: those entries never committed, so they never reached its table, and the new leader's version replaces them.
   - **Up-to-date rank:** the election rank is (term of last entry, last sequence number). A node also refuses to follow a "new leader" whose log is behind its own, and starts an election instead (`not following, starting an election`).
   - **NOOP:** a new leader first adds a `NOOP` entry in its own term, and only counts entries as committed through an entry of its *own* term; earlier entries commit together with it. Without this, an entry from an old term could look committed and later be replaced (Raft paper, figure 8). `NOOP` entries show up in the logs; the table ignores them.

### IP multicast (slides 07)

**What goes over IP multicast:** only `SEQ`, sent once by the leader to `239.255.0.3:50001` (settings: `USE_IP_MULTICAST`, `MULTICAST_GROUP`, `MULTICAST_PORT`, `MULTICAST_TTL`). Controllers join the group with `IP_ADD_MEMBERSHIP` on their LAN adapter; the leader's unicast socket sends with `IP_MULTICAST_TTL = 1` (local network only), `IP_MULTICAST_IF` (LAN adapter) and `IP_MULTICAST_LOOP` on, so controllers on the same PC get it too (the sender ignores its own copy). `SEQ` leaves from the leader's unicast port, so followers `ACK` to the right address. The startup line says which mode is active: `SEQ via IP multicast 239.255.0.3:50001` or `SEQ via unicast`.

**What stays unicast:** `SYNC`, `ACK`, `NACK`, resends after `NACK`, and everything else. `ACK` and `NACK` are point-to-point by nature, and AGVs are not members of the group.

**Why IP multicast alone is not enough, and why that's fine:** the slides list three problems of sending to a group by unicast. IP multicast fixes only the first:

| Problem (slides 07) | IP multicast | Our protocol |
|---|---|---|
| One message per receiver | fixed: one send, the network copies it | – |
| Sender crashes halfway, some receivers miss it | not fixed (still UDP: loss can differ per receiver) | majority commit + truncation: an entry is either kept by everyone or by no one |
| Receivers see different orders | not fixed | sequence numbers + hold-back queue |

So the reliability layer (hold-back, `NACK`, `SYNC`, commit) is needed in any case, and it also makes IP multicast safe to use:
- **The network drops multicast silently** (some Wi-Fi access points, VM network modes): followers notice the gap from the next `SYNC` (within 1 s) and fetch the entries by `NACK` over unicast. Correct, only slower.
- **This machine can't join the group:** the node logs `IP multicast not available` and sends `SEQ` by unicast to each follower.
- **Sending to the group fails** (e.g. a firewall rule rejects it): the leader falls back to unicast for that entry.

`python tests/mcast_check.py recv` on every machine, then `python tests/mcast_check.py send` on one, checks whether multicast gets through a network (our home network with 3 VMs and Windows: yes, everywhere).

### Logical time (slides 05)

**Lamport clock on every node** (`common/lamport.py`): every controller and every AGV has one. Every message carries the sender's clock in `lc` (slide 32: one extra JSON field).
- Send (each unicast, broadcast or multicast separately): clock + 1, and the new value goes in the message.
- Receive: clock = max(clock, `lc`) + 1.
- Local events: applying a committed entry (`deliver`) and winning an election: clock + 1.

The value is shown as `L=` on the important lines: `deliver`, `I am the leader`, `new leader`, and the AGV's `standing on` / `GRANTED`. `python tests/merge_logs.py c1.log c2.log c3.log a1.log` merges logs (also from different machines) into one order by (L, node ID). This order is consistent with happened-before: the leader's `deliver #n` comes before the AGV's `GRANTED (#n)`, which comes before the followers' `deliver #n`.

**The clock changes no decision.** Ordering comes from the sequencer, because:
- **Lamport-based total order (slide 34) would break fault tolerance.** It delivers a message only when *every* process has acknowledged it, so one crashed controller blocks all deliveries. It also needs n² acknowledgements and reliable FIFO channels, which UDP doesn't give. Sequencer + majority commit tolerates a crash.
- **We already use Lamport's rule where it matters.** The leader **term** follows it: a new leader increments it, every node takes `max(mine, received)`, and older terms are ignored. **(term, seq)** totally orders every log entry, and the election rank (term, seq, ID) uses the node ID as tie-breaker, like Lamport's total order (slide 26).
- **No vector clocks needed.** The only causal chains are request → reply → next request of the same AGV, and they always pass through the sequencer (an AGV sends its next request only after the reply, which comes after commit), so total order already respects causality. Vector clocks give only a partial order and would have to handle controllers joining and leaving (slide 33).
- **Slide 33's restart rule:** a node restarting with the same ID and counter 0 breaks monotonicity, so use a new ID per start. Every `server.py` start already gets a fresh UUID-based ID.

### Reservation table
1. An AGV sends `RESERVE {zones, req_id}` to the leader (a follower forwards it unchanged and remembers where to answer).
2. The leader submits it to the ordered log. Once committed, every controller applies it in log order: **granted only if every zone is free or already held by that AGV**, otherwise denied. All-or-nothing, so an AGV never waits while holding zones (deadlock rule).
3. Right after applying it, the leader replies `GRANT` or `DENY`. `RELEASE` frees zones the same way.
4. **Retries:** an AGV without an answer resends with the same `req_id` to the next controller. A request already in the log is not ordered again; the stored answer is re-sent. Answers may arrive twice (e.g. a new leader re-confirming); the AGV matches them by `req_id`.
5. **Crashed AGVs:** the leader checks every second which AGVs hold zones. One missing from the membership table for `AGV_RELEASE_GRACE` (5 s) gets a sequenced `RELEASE_ALL`, so every copy frees its zones at the same point in the order.
6. The table is only changed by log entries, so a restarted controller rebuilds it by catching up the log.

### AGV client
Rules (these are what keeps the warehouse safe):
1. **Never enter a zone without a `GRANT` for it.** No answer means wait, not move. With no majority reachable (e.g. a lone controller), nobody answers, so AGVs stop safely.
2. **Reserve the whole route at once.** A moving AGV never holds part of a route while waiting for the rest (no hold-and-wait), so moving AGVs can't deadlock.
3. **Release each zone right after leaving it**, so others can use it sooner. Releasing can't cause a deadlock.
4. **FIFO per AGV.** A new `RESERVE` is sent only after all of the AGV's earlier `RELEASE`s are confirmed. Total order gives every controller the same order, but not necessarily the order one AGV sent its requests in (lecture 07, "total vs FIFO"). Without this, a late `RELEASE` of a zone could wipe out a new `RESERVE` of the same zone.
5. **A parked AGV holds only its own zone.** Two parked AGVs can block each other's routes; after `AGV_DENIES_BEFORE_REROUTE` (3) denies in a row, an AGV plans the shortest route around the zones named in the `DENY`. If no route exists, it gives up that target (scripted mode retries it later).

One trip: straight L-shaped route (horizontal first) -> `RESERVE` all of it -> `GRANT`: drive one zone per `AGV_MOVE_TIME` (1 s), releasing the zone behind; `DENY`: wait a random 0.5–2 s, retry; no answer: resend the same `req_id`, keep waiting.

The grid size is set once in `common/settings.py` (`GRID_ROWS`, `GRID_COLS`) so every AGV plans in the same warehouse. Controllers don't use it: to them a zone is just a name.

**Start zone:** at startup an AGV reserves the zone it stands on. If it's taken, an explicit `--start` stops with a message; a random start picks another zone.

**Leaving:** Ctrl+C releases the zone it stands on plus any granted zones not reached yet. Closing the window instead is a crash: controllers free its zones about 5 s after its heartbeats stop.

### Heartbeat
- Every `HEARTBEAT_INTERVAL` (1 s) each node sends `HEARTBEAT` to all known peers.
- A peer not heard from for `HEARTBEAT_TIMEOUT` (3 s) is removed and the `on_peer_dead` callbacks run.
- A heartbeat from an unknown node adds it back (covers a node dropped during a short network hiccup), unless that node said `LEAVE`.
- `LEAVE` (sent on Ctrl+C / SIGTERM) removes the sender at once and runs the same `on_peer_dead` callbacks.

## Team
| Member |
|---|
| Aniruddh Mukherjee |
| Anushka Mukherjee |
| Arishti Salaria |
| Anish Tangadpalliwar |

## Who owns what
| Part | Files | Owner |
|---|---|---|
| Discovery | `controller/discovery.py` | |
| Leader election and heartbeat | `controller/election.py`, `controller/heartbeat.py` | |
| Ordered multicast | `controller/multicast.py` | |
| Fault tolerance, state, AGV | `controller/state.py`, `agv/` | |
| Shared code | `common/`, `controller/node.py`, `controller/membership.py` | everyone, changes agreed in the group chat |

## Working rules
For now everyone works on `main` (no separate branches yet).
1. Pull the latest `main` before you start work each day: `git pull origin main`.
2. Pull again right before you push, so you don't overwrite someone else's work.
3. Only edit your own files unless you have agreed it in the group chat first.
4. Changes to shared code (`common/`, `node.py`, `membership.py`) affect everyone: announce them before pushing.
5. Only push code that runs: start 3 controllers and check nothing broke.
6. Write short commit messages that say what changed.

Once several people are coding at the same time, switch to one branch per person and pull requests reviewed by at least one other member.

## Requirements
- Python 3 (developed and tested on Windows)
- Standard library only, no middleware

## Running
From the repo root, one terminal (or machine) per controller:
```
python server.py          # same as: python -m controller
```
No ID or address needed. `--id 1` (-> `C1`) still works for testing.
Each node prints its member list, leader, term and log position every 5 seconds.

AGV client, from the repo root while controllers run (zones are `Z<row>-<col>`, default grid 4x4):
```
python -m agv --start Z1-1 --route Z1-4,Z4-4      # visit targets in order, then park
python -m agv --random --seed 2                   # random start and targets, forever
python -m agv --start Z4-1 --random --seed 3 --trips 5
```
Same seed, same targets (repeatable runs). Ctrl+C leaves cleanly.

Fake AGV (low-level test tool: reserve exactly the given zones, hold, release or crash):
```
python tests/fake_agv.py --id A1 --zones Z1-1,Z1-2 --hold 10      # reserve, hold 10 s, release
python tests/fake_agv.py --id A2 --zones Z3-3 --hold 5 --crash    # reserve, then exit without releasing
```
Start two fake AGVs for the same zone at the same moment to see exactly one `GRANTED` and one `DENIED`. With only one controller left (no majority), a fake AGV gets no answer and gives up after 5 tries.

Unit tests: `python -m unittest tests.test_grid -v`.

Network split test (Linux only, root, uses `iptables`, e.g. on a VM): `sudo bash tests/split_test.sh`. Expected: all three tables identical at the end, and C3 prints `dropped uncommitted`.

Testing flags:
- `--test-multicast`: this node submits a numbered TEST command every 3 s (use on one node).
- `--drop 0.3`: when this node is leader, it drops 30 % of `SEQ` messages on purpose, to show `NACK` repair. Always use `python -m controller`; running `controller/__main__.py` directly breaks the `common` imports.

### Linux notes
- Use `python3 server.py`. Add `2>&1 | tee c.log` to keep a log file.
- VirtualBox: use a **Bridged Adapter** (or a NAT Network), one adapter per VM, and give cloned VMs new MAC addresses. Plain "NAT" gives every VM the same address and broadcasts don't reach the others.
- Kali's netcat listens with `nc -u -l -p 50000` (needs `-p`).

### Windows notes
- Allow Python through Windows Defender Firewall the first time, or broadcasts are blocked.
- Check the startup line `broadcasting to [...]`: the first address should be your network's (e.g. `192.168.29.255`). If your network isn't /24, change `SUBNET_PREFIX` in `common/settings.py`, or set `BROADCAST_ADDR` to the right address.
- Discovery needs an active network adapter (Wi-Fi on). A VPN or virtual adapters (Hyper-V, WSL, Docker) can send broadcasts out the wrong interface.
- Several nodes share the discovery port via `SO_REUSEADDR` (and `SO_REUSEPORT` where it exists).
- Laptops with Windows Mobile Hotspot / Internet Connection Sharing have an extra adapter (`192.168.137.1`). Broadcasts go out of it too, with a different source IP. Nodes therefore advertise their own IP in `HELLO`, `PEER_LIST` and `HEARTBEAT`, and receivers use that instead of the packet's source address (otherwise the stored address flipped every few seconds).
- After sending UDP to a crashed peer's port, Windows makes the next receive fail with `ConnectionResetError` (WinError 10054). `node.py` ignores it; without that, one dead peer made a node stop receiving entirely.

## Tests done so far
| Test | Result |
|---|---|
| One controller alone | starts, lists only itself; no leader (needs a majority, i.e. 2 of 3) |
| Three controllers | all list all three, no IPs configured |
| Fourth controller joins late | everyone lists it, it lists everyone |
| Kill one controller | the others remove only that node within ~3 s |
| Restart it | rejoins on a new port, nobody removed afterwards |
| Kill two of three | the survivor removes both |
| Election at startup | highest ID becomes leader (tested on Windows) |
| Kill the leader | next highest takes over within ~4 s, term increases |
| Restart old leader | it takes leadership back with a higher term |
| Kill a follower | only that node is removed, leader unchanged |
| Two laptops (C1, C2 on A; C3 on B) | discovery, failover and rejoin work across machines |
| Multicast: C1 submits, C3 leads | every node delivers #1, #2, #3 ... in the same order; leader prints `committed #N` |
| Multicast with `--drop 0.4` on the leader | followers notice the gap, send `NACK`, receive the entry; order unchanged |
| Kill the leader during multicast | new leader continues numbering from its log (#7 after #6) |
| Restart a controller | it catches up #1..#N via `SYNC` + `NACK` before winning back leadership |
| Three Linux VMs (VirtualBox, bridged) | discovery, multicast with drops, failover, restart catch-up, real network split all work |
| Network split (`ip link set eth0 down`) | majority side elects a new leader and continues; isolated old leader commits nothing; after reconnecting it follows the new leader (higher term) and catches up |
| Fake AGV reserves Z1+Z2, then releases | `GRANTED` (#1), every controller applies #1 and #2 identically |
| Two AGVs request Z3 at the same moment | exactly one `GRANTED`, the other `DENIED` with `held: {'Z3': 'A3'}`; same decision on every controller |
| AGV crashes while holding Z5 | ~8 s later the leader issues `RELEASE_ALL A4`; every controller frees Z5 |
| Leader killed while an AGV holds Z6 | new leader has the same table; the AGV's `RELEASE` to the dead leader times out, the retry via a follower is forwarded and succeeds |
| Same `req_id` sent three times | ordered once (#1), answered three times with `GRANT #1` |
| Controller restarted | catches up the log and has the same table |
| Split groups (startup broadcasts lost) | merged under one leader within ~5 s of the next `HELLO` (since the majority rule, only the bigger group has a leader in the meantime) |
| Leader cut off from both followers (followers frozen) | leader steps down: `lost the majority (1 of 2 needed)` |
| **Cut-off leader numbers a request (iptables split, Linux):** C3 isolated, a request for Z4-4 sent only to C3, the majority side (new leader C2) grants Z4-4 to someone else, network healed | before the fix: C3 kept its own #3 and its table said `A5:Z4-4` while the others said `none` (permanent divergence). After: C3 never applied its uncommitted #3, printed `dropped uncommitted #3..#3`, fetched C2's version; all applied logs identical |
| Regression after the Raft rules: `--drop 0.4` on the leader, 4 random AGVs, leader `kill -9` mid-run, then restarted with an empty log | 62 SEQs dropped, 46 NACKs repaired them; restarted C3 caught up all 193 entries, applied log identical to C1's; 33 trips, no errors; tables identical |
| Same-term claim injected at a follower (claimant ranked below the leader) | follower keeps the leader and tells it; leader takes over with term 2 |
| Same-term claim injected at the leader (claimant ranked above it) | leader steps down; the fake claimant never acts, so the leader re-elects itself with term 3; followers follow |
| IP multicast for `SEQ`: 3-AGV conflict scenario + leader stop | 0 `NACK`s (every `SEQ` arrived over the group), identical tables |
| IP multicast silently dropped (iptables INPUT drop on port 50001) | all 20 multicast copies lost; followers repaired everything with `SYNC` + 26 `NACK`s; identical tables, AGVs completed |
| Frozen leader (SIGSTOP 7 s) after the Raft rules | C2 took over (term 2), conflicting request denied and re-routed; after C3 resumed all three applied logs identical |
| Leader frozen, then resumed | the other two elect a new leader (term 2) and serve AGVs; the old leader wakes up, is told about term 2, follows and catches up. One leader throughout, identical tables |
| Second process started with an existing `--id` | the younger one exits within ~1 s (`ID_TAKEN`) |
| Automatic IDs: 3× `python server.py`, 3 AGVs without `--id` | IDs like `C-f4b6`, `A-f744`; election, scripted conflict and re-routing work as before |
| Two AGVs started with the same ID (`--id A9`) | all controllers send `ID_TAKEN` to the second; it exits with a message; the first keeps its zone and works normally |
| Two quick Ctrl+C restarts of a follower in a row (0.4 s each) | others print `... (controller) left` at once; commits stay at `majority 2`; AGV granted afterwards |
| Ctrl+C on the leader | followers print `... left`; new leader after about 1 s (was 3–4 s via timeout) |
| Leader killed, then a follower restarted within 1.6 s (new ID) | `... looks like a restart of silent C-873d, dropping C-873d`; majority stays 2, a new AGV is granted (#19) |
| `agv/grid.py` unit tests | 9 tests pass (names, neighbours, routes, routing around blocks, seeded randomness) |
| AGV link against 3 controllers | `GRANT`, conflicting request `DENY`; leader killed -> `RELEASE` via the next controller, new leader learned from the reply; controller started later learned from its heartbeats; only one controller left -> no answer after 5 tries |
| Scripted conflict (Windows): A2 parked on Z1-3, A3 crossing column 2, A1 from Z1-1 to Z1-4 | A1 denied, re-routed via row 2, denied again (A3 still there), re-routed via row 3 and granted 7 zones; every zone released after leaving; entries #1–#24 identical on all three controllers |
| Four AGVs, random targets, 30 s (Linux) | ~25 trips, many `DENY`s and several re-routes, no errors, identical logs on all controllers |
| Ctrl+C while driving | the AGV releases its current zone and the granted zones it had not reached; table ends empty |
| AGV drives back to the zone it just left (`--route Z1-2,Z1-1`), 3 AGVs | before the FIFO fix: `RESERVE Z1-1` ordered before the late `RELEASE Z1-1`, which then freed it, so the table lost the parked AGVs' zones. After: every `RELEASE` is ordered before the new `RESERVE`; final table correct |
| Two random AGVs pick the same start zone | the second one is denied and picks another start zone |
| Three Linux VMs: real split of the leader (`nmcli device disconnect eth0`) while an AGV holds zones | cut-off leader steps down, the other two elect a new leader and keep the reservation (a conflicting request is denied); after reconnecting the old leader follows and catches up |

## Demo scenarios (target)
1. Start 3 controllers and 3 AGVs; they find each other with no IPs configured.
2. Scripted conflict: a parked AGV blocks another's route; it is denied, re-routes and drives around. Every replica shows the same table.
3. Kill the leader while AGVs drive; a new one is elected, reservations are kept, AGVs keep driving and their releases reach the new leader.
4. Close an AGV's window (crash); its zones are released about 5 s later.
5. Restart a crashed controller; it catches up on the log.
6. Cut off controllers until no majority is left: AGVs get no answer and stop safely; bring one back and they continue.
