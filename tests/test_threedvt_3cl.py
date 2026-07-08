import math
import unittest

from strata_akc_dump import tour_fixtures as tf
from strata_akc_dump import threedvt as t3

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()


def _load(name: str) -> bytes:
    inv = tf.inventory()
    container = inv[name]["container"]
    data_by_name = dict(tf.iter_tour_files(container))
    return data_by_name[name]


def _extent(values):
    return max(values) - min(values)


@unittest.skipUnless(HAVE_SRC, f"tour source not present at {SRC}")
class TestDecode3cl(unittest.TestCase):
    def test_nike_returns_single_point_cloud_mesh(self):
        data = _load("/nike.3cl")
        meshes = t3.decode_3cl(data)
        self.assertEqual(len(meshes), 1)
        mesh = meshes[0]
        self.assertEqual(len(mesh.vertices), 7378)
        self.assertEqual(mesh.faces, [])

    def test_nike_colors_match_vertex_count_and_are_valid_rgb(self):
        data = _load("/nike.3cl")
        mesh = t3.decode_3cl(data)[0]
        self.assertEqual(len(mesh.colors), len(mesh.vertices))
        for r, g, b in mesh.colors:
            for c in (r, g, b):
                self.assertGreaterEqual(c, 0)
                self.assertLessEqual(c, 255)

    def test_nike_bbox_is_nondegenerate_and_y_is_tallest_axis(self):
        data = _load("/nike.3cl")
        mesh = t3.decode_3cl(data)[0]
        xs = [v[0] for v in mesh.vertices]
        ys = [v[1] for v in mesh.vertices]
        zs = [v[2] for v in mesh.vertices]
        for v in mesh.vertices:
            for c in v:
                self.assertTrue(math.isfinite(c))
        x_extent, y_extent, z_extent = _extent(xs), _extent(ys), _extent(zs)
        self.assertGreater(x_extent, 0)
        self.assertGreater(y_extent, 0)
        self.assertGreater(z_extent, 0)
        self.assertGreater(y_extent, x_extent)
        self.assertGreater(y_extent, z_extent)

    def test_carytid_point_count_and_tall_statue_bbox(self):
        data = _load("/carytid.3cl")
        mesh = t3.decode_3cl(data)[0]
        self.assertEqual(len(mesh.vertices), 86931)
        self.assertEqual(mesh.faces, [])
        xs = [v[0] for v in mesh.vertices]
        ys = [v[1] for v in mesh.vertices]
        zs = [v[2] for v in mesh.vertices]
        x_extent, y_extent, z_extent = _extent(xs), _extent(ys), _extent(zs)
        self.assertGreater(y_extent, x_extent)
        self.assertGreater(y_extent, z_extent)


if __name__ == "__main__":
    unittest.main()
