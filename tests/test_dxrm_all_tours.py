"""Verify dxrm.parse_x cleanly parses the base .x mesh for all 7 Encarta 3DVT tours.

`dxrm.parse_x` was built and verified against `/acr.x` (the Acropolis tour;
see test_dxrm.py). This test extends that verification to the other 6
tours' base `.x` meshes to confirm they use the same binary DirectX
Retained-Mode format (not a text `.x` or float64 header variant).
"""
import math
import unittest

from strata_akc_dump import tour_fixtures as tf
from strata_akc_dump import dxrm

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()

# The 7 tours' base .x meshes (inner-archive name -> tour label).
TOUR_X_FILES = [
    "/acr.x",     # 04257 Acropolis
    "/rom.x",     # 05285
    "/bea.x",     # 05916
    "/per.x",     # 05917
    "/col.x",     # 05918
    "/abu.x",     # 05919
    "/azuchi.x",  # 05920
]


@unittest.skipUnless(HAVE_SRC, f"tour source not present at {SRC}")
class TestDxrmAllTours(unittest.TestCase):
    def setUp(self):
        self.inv = tf.inventory()
        # Cache extracted bytes per container so each .EIT is only opened once.
        self._file_cache: dict[str, dict[str, bytes]] = {}

    def _load(self, name: str) -> bytes:
        container = self.inv[name]["container"]
        if container not in self._file_cache:
            self._file_cache[container] = dict(tf.iter_tour_files(container))
        return self._file_cache[container][name]

    def test_all_tours_present_in_inventory(self):
        names = set(self.inv)
        for name in TOUR_X_FILES:
            self.assertIn(name, names)

    def test_parse_x_handles_all_seven_tours(self):
        for name in TOUR_X_FILES:
            with self.subTest(tour=name):
                data = self._load(name)
                meshes = dxrm.parse_x(data)

                self.assertGreaterEqual(len(meshes), 1, f"{name}: expected >=1 mesh")

                has_geometry = any(m.vertices and m.faces for m in meshes)
                self.assertTrue(
                    has_geometry,
                    f"{name}: expected at least one mesh with non-empty vertices and faces",
                )

                for m in meshes:
                    nv = len(m.vertices)
                    for face in m.faces:
                        for idx in face:
                            self.assertGreaterEqual(idx, 0, f"{name}/{m.name}: negative face index")
                            self.assertLess(idx, nv, f"{name}/{m.name}: face index out of range")
                    for vertex in m.vertices:
                        for coord in vertex:
                            self.assertTrue(
                                math.isfinite(coord),
                                f"{name}/{m.name}: non-finite vertex coordinate {coord!r}",
                            )
