import math
import struct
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


def _bbox_of(vertices):
    xs = [v[0] for v in vertices]
    ys = [v[1] for v in vertices]
    zs = [v[2] for v in vertices]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


@unittest.skipUnless(HAVE_SRC, f"tour source not present at {SRC}")
class TestDecode3wm(unittest.TestCase):
    def test_exact_file_returns_triangle_mesh_with_valid_indices(self):
        # Floor1.3wm (Azuchi, container 05920) is a header/EXACT file.
        data = _load("/Floor1.3wm")
        mesh, mode = t3.decode_3wm(data)
        self.assertEqual(mode, "exact")
        self.assertGreater(len(mesh.faces), 0)
        self.assertGreater(len(mesh.vertices), 0)
        for tri in mesh.faces:
            self.assertEqual(len(tri), 3)
            for idx in tri:
                self.assertGreaterEqual(idx, 0)
                self.assertLess(idx, len(mesh.vertices))

    def test_exact_file_vertices_are_finite_and_bbox_contained(self):
        data = _load("/Floor1.3wm")
        mesh, mode = t3.decode_3wm(data)
        header_bbox = struct.unpack_from("<6f", data, 4)
        mn = header_bbox[0:3]
        mx = header_bbox[3:6]
        for v in mesh.vertices:
            for c in v:
                self.assertTrue(math.isfinite(c))
        (vmn, vmx) = _bbox_of(mesh.vertices)
        eps = 1e-3
        for i in range(3):
            self.assertGreaterEqual(vmn[i], mn[i] - eps)
            self.assertLessEqual(vmx[i], mx[i] + eps)

    def test_exact_file_no_colors_normals_uvs(self):
        data = _load("/Floor1.3wm")
        mesh, _mode = t3.decode_3wm(data)
        self.assertEqual(mesh.colors, [])
        self.assertEqual(mesh.normals, [])
        self.assertEqual(mesh.uvs, [])

    def test_segmented_file_abu_returns_bounded_heuristic_mesh(self):
        # abu.3wm (Abu Simbel, container 05919) is a SEGMENTED file.
        data = _load("/abu.3wm")
        mesh, mode = t3.decode_3wm(data)
        self.assertEqual(mode, "scan")
        self.assertGreater(len(mesh.faces), 0)
        for tri in mesh.faces:
            self.assertEqual(len(tri), 3)
            for idx in tri:
                self.assertGreaterEqual(idx, 0)
                self.assertLess(idx, len(mesh.vertices))
        for v in mesh.vertices:
            for c in v:
                self.assertTrue(math.isfinite(c))

    def test_segmented_file_1stfloor_bbox_contained(self):
        # 1stFloor.3wm (Rome, container 05285) is a SEGMENTED file.
        data = _load("/1stFloor.3wm")
        mesh, mode = t3.decode_3wm(data)
        self.assertEqual(mode, "scan")
        self.assertGreater(len(mesh.faces), 0)
        header_bbox = struct.unpack_from("<6f", data, 4)
        mn = header_bbox[0:3]
        mx = header_bbox[3:6]
        (vmn, vmx) = _bbox_of(mesh.vertices)
        # Greedy scan is bbox-clipped with a small margin; allow a modest epsilon.
        margin = [(mx[i] - mn[i]) * 0.03 + 0.05 for i in range(3)]
        for i in range(3):
            self.assertGreaterEqual(vmn[i], mn[i] - margin[i])
            self.assertLessEqual(vmx[i], mx[i] + margin[i])

    def test_degenerate_real_file_raises(self):
        # STAIR5.3WM (container 05918) is a 32-byte degenerate file, too small for the .3wm header.
        try:
            inv = tf.inventory()
            data = dict(tf.iter_tour_files(inv["/STAIR5.3WM"]["container"]))["/STAIR5.3WM"]
        except (KeyError, StopIteration):
            self.skipTest("Degenerate STAIR5.3WM not found in tour corpus")
        self.assertEqual(len(data), 32)
        with self.assertRaises(ValueError):
            t3.decode_3wm(data)

    def test_malformed_header_raises(self):
        with self.assertRaises(ValueError):
            t3.decode_3wm(b"\x00" * 10)

    def test_bad_version_raises(self):
        bad = struct.pack("<I", 99) + b"\x00" * 40
        with self.assertRaises(ValueError):
            t3.decode_3wm(bad)


if __name__ == "__main__":
    unittest.main()
