import os
import unittest
from pathlib import Path

from strata_akc_dump import tour_fixtures as tf

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()


@unittest.skipUnless(HAVE_SRC, f"tour source not present at {SRC}")
class TestTourFixtures(unittest.TestCase):
    def test_inventory_finds_known_assets(self):
        inv = tf.inventory()
        # The Acropolis tour's signature inner files must be present.
        names = set(inv)
        self.assertIn("/acr.x", names)
        self.assertIn("/carytid.3cl", names)
        self.assertIn("/setText.3sc", names)
        # Extension classification is populated.
        self.assertEqual(inv["/acr.x"]["ext"], "x")
        self.assertEqual(inv["/carytid.3cl"]["ext"], "3cl")
        self.assertGreater(inv["/acr.x"]["size"], 1_000_000)

    def test_iter_tour_files_roundtrips_sizes(self):
        # Pick the container that holds acr.x and confirm sizes match the inventory.
        inv = tf.inventory()
        container = inv["/acr.x"]["container"]
        got = {name: len(data) for name, data in tf.iter_tour_files(container)}
        self.assertEqual(got["/acr.x"], inv["/acr.x"]["size"])
