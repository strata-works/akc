import unittest
from strata_akc_dump import tour_fixtures as tf
from strata_akc_dump import threedvt as t3

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()


@unittest.skipUnless(HAVE_SRC, "tour source not present")
class Test3lt(unittest.TestCase):
    def _load(self):
        inv = tf.inventory()
        return dict(tf.iter_tour_files(inv["/acr.3lt"]["container"]))["/acr.3lt"]

    def test_scene_has_named_nodes_and_valid_transforms(self):
        nodes, lights = t3.decode_3lt(self._load())
        self.assertTrue(nodes)
        names = {n.name for n in nodes}
        self.assertTrue(any(n.startswith("_TORCH") for n in names),
                        f"expected torch nodes, got {sorted(names)[:10]}")
        for n in nodes:
            self.assertEqual(len(n.transform), 16)
            for v in n.transform:
                self.assertEqual(v, v)  # not NaN

    def test_node_count_matches_header_and_lights_present(self):
        data = self._load()
        nodes, lights = t3.decode_3lt(data)
        import struct
        _ver, node_count = struct.unpack_from("<II", data, 0)
        self.assertEqual(len(nodes), node_count)
        # Every record in .3lt (LIGHTS.LOAD) carries a color -> a Light.
        self.assertEqual(len(lights), node_count)
        for l in lights:
            self.assertIsNotNone(l.position)
            self.assertIsNotNone(l.color)
            self.assertEqual(len(l.color), 3)
