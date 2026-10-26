from __future__ import annotations

import unittest

from iag.military import MilitaryWorldView
from iag.military.formation import safe_route
from iag.military.tests.support import observation, system


class FormationRouteTests(unittest.TestCase):
    def test_safe_route_preserves_integer_ids_and_excludes_hostile_nodes(self):
        world = MilitaryWorldView.from_observation(
            observation(
                systems=[
                    system(1, [2, 4], owned=True),
                    system(2, [1, 3], owned=True),
                    system(3, [2, 4], owned=True),
                    system(4, [1, 3], owned=False),
                ],
                fleets=[],
            )
        )
        self.assertEqual(safe_route(world, 1, 3), (1, 2, 3))
        self.assertIsNone(safe_route(world, 1, 4))

    def test_asymmetric_observation_keeps_only_the_observed_direction(self):
        world = MilitaryWorldView.from_observation(
            observation(
                systems=[system(1, [2], owned=True), system(2, [], owned=True)],
                fleets=[],
            )
        )
        self.assertEqual(safe_route(world, 1, 2), (1, 2))
        self.assertIsNone(safe_route(world, 2, 1))
