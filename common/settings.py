"""Shared settings. Change values here, not in individual modules."""

DISCOVERY_PORT = 50000          # UDP broadcast port for HELLO / PEER_LIST
BROADCAST_ADDR = "auto"         # "auto": subnet broadcast of this machine + 255.255.255.255
                                # or set a fixed address, e.g. "192.168.29.255"
SUBNET_PREFIX = 24              # used for "auto"; most home routers and hotspots use /24
                                # (an iPhone hotspot uses /28 -> set 28)
HELLO_STARTUP_REPEATS = 3       # quick HELLOs at startup (UDP can drop packets)
HELLO_STARTUP_GAP = 0.5         # seconds between them
HELLO_INTERVAL = 5.0            # then re-announce this often, so split groups find each other

HEARTBEAT_INTERVAL = 1.0        # seconds between heartbeats
HEARTBEAT_TIMEOUT = 3.0         # missed for this long -> node is unreachable

STARTUP_WAIT = 2.0              # let discovery settle before the first election
ANSWER_TIMEOUT = 1.0            # wait this long for ANSWER after sending ELECTION
COORDINATOR_TIMEOUT = 3.0       # after an ANSWER, wait this long for COORDINATOR, else retry

MIN_CONTROLLERS = 3             # majority is never computed over fewer than this
SYNC_INTERVAL = 1.0             # leader announces the end of its log this often
NACK_RETRY = 1.0                # don't repeat a NACK for the same range sooner than this
BUFFER_SIZE = 65535

# IP multicast for SEQ (slides 07): the leader sends each entry once to the group instead of
# once per follower. SYNC, ACK, NACK and resends stay unicast, so if a network drops
# multicast, followers still get every entry through SYNC + NACK (only slower).
USE_IP_MULTICAST = True         # False: one unicast SEQ per follower
MULTICAST_GROUP = "239.255.0.3" # administratively scoped range (239.x): local use only
MULTICAST_PORT = 50001
MULTICAST_TTL = 1               # 1 = stays on the local network, never crosses a router

AGV_RELEASE_GRACE = 5.0         # an AGV gone this long (after heartbeat removed it) loses its zones

# --- Warehouse and AGV client ---------------------------------------------------
# The grid is defined here only, so every AGV plans in the same warehouse.
# Controllers don't use it: to them a zone is just a name.
GRID_ROWS = 4                   # zones are named Z<row>-<col>, 1-based: Z1-1 ... Z4-4
GRID_COLS = 4
AGV_MOVE_TIME = 1.0             # seconds an AGV needs to drive through one zone
AGV_REPLY_TIMEOUT = 2.0         # wait this long for GRANT / DENY before resending
AGV_RETRIES = 5                 # resends of one request (same req_id) before giving up
AGV_DENIES_BEFORE_REROUTE = 3   # after this many DENYs in a row, plan a route around the conflict
AGV_BACKOFF_MIN = 0.5           # wait a random time in this range after a DENY,
AGV_BACKOFF_MAX = 2.0           # so two blocked AGVs don't retry in lockstep