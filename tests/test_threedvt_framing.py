import unittest
from strata_akc_dump import tour_fixtures as tf
from strata_akc_dump import threedvt as t3

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()

PROPRIETARY = (".3cl", ".3lt", ".3wm")


@unittest.skipUnless(HAVE_SRC, "tour source not present")
class TestFraming(unittest.TestCase):
    def _all_proprietary(self):
        inv = tf.inventory()
        by_container = {}
        for name, meta in inv.items():
            if name.lower().endswith(PROPRIETARY):
                by_container.setdefault(meta["container"], []).append(name)
        for container, names in by_container.items():
            data_by_name = dict(tf.iter_tour_files(container))
            for name in names:
                yield name, data_by_name[name]

    def test_version_header(self):
        # The leading DWORD is a format-version field, not a fixed magic.
        # Every proprietary file in the corpus is version 3, except the older
        # wordcld.3cl point cloud which is version 2.
        for name, data in self._all_proprietary():
            version = int.from_bytes(data[:4], "little")
            self.assertIn(version, (2, 3), f"{name} header version {version}")

    def test_full_byte_coverage(self):
        for name, data in self._all_proprietary():
            chunks = t3.walk_container(data)
            self.assertTrue(t3.coverage_ok(data, chunks),
                            f"{name}: chunks do not tile the file")
