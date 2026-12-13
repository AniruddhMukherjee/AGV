"""Warehouse geometry: zone names, neighbours and routes. No networking here.

The warehouse is a grid of GRID_ROWS x GRID_COLS zones (common/settings.py).
Zones are named from their coordinates, 1-based:

        col 1  col 2  col 3  col 4
row 1   Z1-1   Z1-2   Z1-3   Z1-4
row 2   Z2-1   Z2-2   Z2-3   Z2-4
row 3   Z3-1   Z3-2   Z3-3   Z3-4
row 4   Z4-1   Z4-2   Z4-3   Z4-4

An AGV moves one zone at a time: up, down, left or right (no diagonals).

Two kinds of route:
  route()          the straight L-shaped route, horizontal part first. Predictable,
                   so demo conflicts can be planned in advance.
  route_avoiding() the shortest route that avoids some zones (breadth-first search),
                   used to re-route after repeated DENYs. None if there is no way.

A route never contains the start zone (the AGV already stands there); it ends with
the target.
"""

import random
from collections import deque

from common.settings import GRID_COLS, GRID_ROWS


def zone(row: int, col: int) -> str:
    return f"Z{row}-{col}"


def coords(name: str) -> tuple[int, int]:
    """'Z2-3' -> (2, 3). Raises ValueError for a bad name or a zone outside the grid."""
    try:
        row_text, col_text = name[1:].split("-")
        row, col = int(row_text), int(col_text)
    except ValueError:
        raise ValueError(f"bad zone name {name!r}, expected e.g. Z2-3") from None
    if not name.startswith("Z") or not (1 <= row <= GRID_ROWS and 1 <= col <= GRID_COLS):
        raise ValueError(f"zone {name!r} is outside the {GRID_ROWS}x{GRID_COLS} grid")
    return row, col


def all_zones() -> list[str]:
    return [zone(r, c) for r in range(1, GRID_ROWS + 1) for c in range(1, GRID_COLS + 1)]


def neighbours(name: str) -> list[str]:
    """Zones reachable in one move, in a fixed order (up, down, left, right)."""
    row, col = coords(name)
    result = []
    for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        r, c = row + dr, col + dc
        if 1 <= r <= GRID_ROWS and 1 <= c <= GRID_COLS:
            result.append(zone(r, c))
    return result


def route(start: str, target: str) -> list[str]:
    """Straight L-shaped route: first along the row to the target column, then along
    the column to the target row. Start excluded, target included."""
    row, col = coords(start)
    target_row, target_col = coords(target)
    path = []
    while col != target_col:
        col += 1 if target_col > col else -1
        path.append(zone(row, col))
    while row != target_row:
        row += 1 if target_row > row else -1
        path.append(zone(row, col))
    return path


def route_avoiding(start: str, target: str, blocked) -> list[str] | None:
    """Shortest route from start to target that doesn't enter any blocked zone.
    Breadth-first search, so the result has the fewest moves. None if no route exists
    (or the target itself is blocked)."""
    coords(start), coords(target)                     # validate both names
    blocked = set(blocked)
    if target in blocked:
        return None
    if start == target:
        return []
    came_from = {start: None}
    queue = deque([start])
    while queue:
        current = queue.popleft()
        for nxt in neighbours(current):
            if nxt in came_from or nxt in blocked:
                continue
            came_from[nxt] = current
            if nxt == target:
                path = [nxt]
                while came_from[path[-1]] != start:
                    path.append(came_from[path[-1]])
                return list(reversed(path))
            queue.append(nxt)
    return None


def random_zone(rng: random.Random, exclude=()) -> str:
    """A random zone, not one of `exclude`. rng is seeded by the caller for repeatable runs."""
    choices = [z for z in all_zones() if z not in set(exclude)]
    return rng.choice(choices)


def draw(marks: dict[str, str] | None = None) -> str:
    """Text picture of the grid; marks maps zone -> short label (e.g. {'Z1-2': 'A1'})."""
    marks = marks or {}
    lines = []
    for r in range(1, GRID_ROWS + 1):
        cells = [f"{marks.get(zone(r, c), '.'):^4}" for c in range(1, GRID_COLS + 1)]
        lines.append(" ".join(cells))
    return "\n".join(lines)