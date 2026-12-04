# Updates

Running log of progress, tests and decisions. Newest entries first.
For what the project is and how to run it, see [README.md](README.md).

---

## 2026-12-04: Reliable ordered multicast

- New `controller/multicast.py`: the leader is the sequencer. Followers forward commands (`SUBMIT`); the leader numbers them and sends `SEQ`; followers apply strictly in order with a hold-back queue.
- Lost messages: the leader sends `SYNC` ("my log ends at #N") every second; followers that are behind or see a gap send `NACK` and get the entries again. The same mechanism catches up a restarted node.
- Cumulative `ACK`s; an entry is committed once a majority has it.
- Decisions taken (see the open decisions below): full log kept in memory; a new leader continues from its own log; majority = more than half of max(3, most controllers seen this run).
- Election rank now uses the real last sequence number.
- Testing flags: `--test-multicast`, `--drop 0.3`.
- Tested on Linux: same order on all nodes, `NACK` repair with 40 % drops, leader failover mid-stream, restarted node catches up. Windows test pending.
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
6. Deadlock rule (design rule 4 in the README): reserve the whole path at once, or reserve zones in a fixed order.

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