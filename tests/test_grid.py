"""Tests for agv/grid.py. Run from the repo root:  python -m unittest tests.test_grid -v

The tests assume the default 4x4 grid from common/settings.py.
"""

import random
import unittest

from agv import grid


class GridTest(unittest.TestCase):

    def test_names_and_coords(self):
        self.assertEqual(grid.zone(2, 3), "Z2-3")
        self.assertEqual(grid.coords("Z2-3"), (2, 3))
        self.assertEqual(len(grid.all_zones()), 16)

    def test_bad_names_rejected(self):
        for bad in ["Z0-1", "Z5-1", "Z1-5", "Z12", "X1-1", "Z1-a", ""]:
            with self.assertRaises(ValueError, msg=bad):
                grid.coords(bad)

    def test_neighbours(self):
        self.assertEqual(grid.neighbours("Z1-1"), ["Z2-1", "Z1-2"])                  # corner: 2
        self.assertEqual(sorted(grid.neighbours("Z2-2")), ["Z1-2", "Z2-1", "Z2-3", "Z3-2"])  # middle: 4

    def test_route_is_L_shaped_horizontal_first(self):
        self.assertEqual(grid.route("Z1-1", "Z3-4"), ["Z1-2", "Z1-3", "Z1-4", "Z2-4", "Z3-4"])
        self.assertEqual(grid.route("Z4-4", "Z4-1"), ["Z4-3", "Z4-2", "Z4-1"])     # backwards
        self.assertEqual(grid.route("Z2-2", "Z2-2"), [])                          # already there

    def test_route_moves_one_step_at_a_time(self):
        rng = random.Random(1)
        for _ in range(200):
            a, b = grid.random_zone(rng), grid.random_zone(rng)
            path = [a] + grid.route(a, b)
            for x, y in zip(path, path[1:]):
                self.assertIn(y, grid.neighbours(x))

    def test_route_avoiding_goes_around(self):
        # straight route Z1-1 -> Z1-3 passes Z1-2; with Z1-2 blocked it must go round (4 moves)
        path = grid.route_avoiding("Z1-1", "Z1-3", {"Z1-2"})
        self.assertNotIn("Z1-2", path)
        self.assertEqual(path[-1], "Z1-3")
        self.assertEqual(len(path), 4)

    def test_route_avoiding_none_when_walled_in(self):
        # Z1-1 has only two neighbours; block both -> no way out
        self.assertIsNone(grid.route_avoiding("Z1-1", "Z4-4", {"Z1-2", "Z2-1"}))
        self.assertIsNone(grid.route_avoiding("Z1-1", "Z4-4", {"Z4-4"}))           # target blocked

    def test_route_avoiding_without_blocks_is_shortest(self):
        self.assertEqual(len(grid.route_avoiding("Z1-1", "Z4-4", set())), 6)

    def test_random_zone_is_repeatable_with_seed(self):
        a = [grid.random_zone(random.Random(42)) for _ in range(3)]
        self.assertEqual(len(set(a)), 1)                                           # same seed, same zone
        self.assertNotEqual(grid.random_zone(random.Random(7), exclude=["Z1-1"]), "Z1-1")


if __name__ == "__main__":
    unittest.main()