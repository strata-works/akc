import unittest
from pathlib import Path

from strata_akc_dump import tour_fixtures as tf
from strata_akc_dump import dxrm

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()


@unittest.skipUnless(HAVE_SRC, "tour source not present")
class TestDxrm(unittest.TestCase):
    def setUp(self):
        inv = tf.inventory()
        container = inv["/acr.x"]["container"]
        self.acr_x = dict(tf.iter_tour_files(container))["/acr.x"]

    def test_header_is_binary_x(self):
        self.assertEqual(self.acr_x[:4], b"xof ")
        self.assertEqual(self.acr_x[8:12], b"bin ")

    def test_parses_meshes_with_valid_geometry(self):
        meshes = dxrm.parse_x(self.acr_x)
        self.assertGreater(len(meshes), 0)
        m = max(meshes, key=lambda mm: len(mm.vertices))
        self.assertGreater(len(m.vertices), 0)
        self.assertGreater(len(m.faces), 0)
        # Invariant: every face index is within the vertex table.
        nv = len(m.vertices)
        for face in m.faces:
            for idx in face:
                self.assertLess(idx, nv)
                self.assertGreaterEqual(idx, 0)
        # Invariant: at least one named material resolved.
        self.assertTrue(any(mat.name for mat in m.materials))
