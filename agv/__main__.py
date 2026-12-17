"""Run one AGV.

Scripted (for planned demo scenarios): visit the targets in order, then park.
    python -m agv --start Z1-1 --route Z1-4,Z4-4

Random (for load runs; the same seed gives the same targets):
    python -m agv --random --seed 42            # random start and targets, forever
    python -m agv --start Z4-1 --random --seed 7 --trips 5

After the last target the AGV stays parked (it still holds the zone it stands on).
Ctrl+C: release the zones and leave cleanly. Closing the window instead = a crash:
the controllers free the zones once its heartbeats stop.

The AGV picks its own ID (e.g. A-b71c). --id is only for testing.
"""

import argparse
import random
import sys
import time

from agv import grid
from agv.link import Link
from agv.vehicle import StartZoneTaken, Vehicle
from common.ids import from_arg
from common.log import log, stop_on_sigterm
from common.settings import AGV_BACKOFF_MAX, GRID_COLS, GRID_ROWS


def main() -> None:
    parser = argparse.ArgumentParser(description="Simulated AGV")
    parser.add_argument("--id", help="testing only: fixed ID, e.g. 1 -> A1 (default: automatic)")
    parser.add_argument("--start", help="start zone, e.g. Z1-1 (random if omitted with --random)")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--route", help="comma-separated targets, e.g. Z1-4,Z4-4")
    mode.add_argument("--random", action="store_true", help="random targets")
    parser.add_argument("--seed", type=int, help="random seed (repeatable runs)")
    parser.add_argument("--trips", type=int, help="with --random: stop after this many trips")
    args = parser.parse_args()

    stop_on_sigterm()
    agv_id = from_arg("A", args.id)
    rng = random.Random(args.seed)
    try:
        start = args.start or (grid.random_zone(rng) if args.random else None)
        if start is None:
            parser.error("--start is required with --route")
        targets = [t.strip() for t in args.route.split(",") if t.strip()] if args.route else None
        for z in [start] + (targets or []):
            grid.coords(z)
    except ValueError as e:
        parser.error(str(e))

    log(f"[{agv_id}] warehouse {GRID_ROWS}x{GRID_COLS}, start {start}, "
        + (f"route {' -> '.join(targets)}" if targets else f"random targets (seed {args.seed})"))

    link = Link(agv_id)
    if not link.start():
        log(f"[{agv_id}] no controllers found; are they running on this network?")
        link.stop()
        sys.exit(1)

    vehicle = Vehicle(link, start, rng)
    try:
        for attempt in range(10):
            try:
                vehicle.claim_start()
                break
            except StartZoneTaken as e:
                if args.start:                       # the user chose it: don't silently move
                    raise
                vehicle.position = grid.random_zone(rng, exclude=[vehicle.position])
                log(f"[{agv_id}] {e}, trying random start {vehicle.position} instead")
        if targets:
            for target in targets:
                while vehicle.running and not vehicle.go_to(target):
                    log(f"[{agv_id}] will try {target} again shortly")
                    time.sleep(AGV_BACKOFF_MAX)
        else:
            trip = 0
            while vehicle.running and (args.trips is None or trip < args.trips):
                target = grid.random_zone(rng, exclude=[vehicle.position])
                if vehicle.go_to(target):
                    trip += 1
        log(f"[{agv_id}] parked at {vehicle.position}. Ctrl+C to leave.")
        while True:
            time.sleep(1)
    except StartZoneTaken as e:
        log(f"[{agv_id}] {e}. Start this AGV somewhere else.")
        link.stop()
        sys.exit(1)
    except KeyboardInterrupt:
        log(f"[{agv_id}] stopping")
        try:
            vehicle.shutdown()
        except KeyboardInterrupt:
            log(f"[{agv_id}] stopped without releasing; controllers will free my zones once my heartbeats stop")
        link.stop()


if __name__ == "__main__":
    main()