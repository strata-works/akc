import unittest

from strata_akc_dump import tour_fixtures as tf
from strata_akc_dump import threedvt as t3

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()


@unittest.skipUnless(HAVE_SRC, "tour source not present")
class Test3sc(unittest.TestCase):
    def _load(self, base):
        inv = tf.inventory()
        name = "/" + base
        return dict(tf.iter_tour_files(inv[name]["container"]))[name]

    def test_settext_parses_hotspots(self):
        out = t3.parse_3sc(self._load("setText.3sc"))
        hs = out["hotspots"]
        self.assertTrue(hs)
        labelled = [h for h in hs if h.text]
        self.assertTrue(any("Coloring" in h.text for h in labelled))
        # Hotspots with an anchor have a 4-tuple (x,y,z,angle).
        anchored = [h for h in hs if h.anchor != (0.0, 0.0, 0.0, 0.0)]
        self.assertTrue(anchored)
        for h in anchored:
            self.assertEqual(len(h.anchor), 4)

    def test_settext_macro_captures_hotspot_id_script(self):
        out = t3.parse_3sc(self._load("setText.3sc"))
        by_id = {h.id: h for h in out["hotspots"]}
        h26 = by_id["_H26"]
        self.assertEqual(h26.icon, 6)
        self.assertIn("MOUSEUP", h26.macros)
        self.assertIn("hotSpotID=701504853", h26.macros["MOUSEUP"])

    def test_settext_raw_assignments_do_not_bleed_across_lines(self):
        # Every assignment value in setText.3sc is single-line; the parser
        # must not let a greedy match swallow subsequent KEY=value lines.
        out = t3.parse_3sc(self._load("setText.3sc"))
        for key, val in out["raw_assignments"]:
            self.assertNotIn("\n", val)
            self.assertNotIn("\r", val)

    def test_statues_3sc_assignments_are_newline_terminated_not_semicolon(self):
        # statues.3sc (and lights.3sc/load.3sc) use bare `KEY=value` lines
        # with NO trailing semicolon -- terminated by newline instead. A
        # parser that requires ';' will merge many lines into one bogus
        # "value". Guard against that regression explicitly.
        out = t3.parse_3sc(self._load("statues.3sc"))
        raw = dict(out["raw_assignments"])
        self.assertIn("3d.n_00statue.cloudscaled", raw)
        self.assertEqual(raw["3d.n_00statue.cloudscaled"], "cartidm.3cl,0.88")
        for key, val in out["raw_assignments"]:
            self.assertNotIn("\n", val)
            self.assertNotIn("\r", val)

    def test_statues_3sc_exposes_cloud_scale_placements(self):
        # Bonus for Task 8: statues.3sc's CLOUDSCALED=file.3cl,scale lines
        # are the model->world scale factor for .3cl point clouds.
        out = t3.parse_3sc(self._load("statues.3sc"))
        placements = out.get("placements", [])
        self.assertTrue(placements)
        names = {p["cloud"] for p in placements}
        self.assertIn("cartidm.3cl", names)
        brzath = [p for p in placements if p["cloud"] == "brzath.3cl"][0]
        self.assertAlmostEqual(brzath["scale"], 0.65)

    def test_parses_all_3sc_files_without_error(self):
        for base in (
            "geo.3sc",
            "lhfuncs.3sc",
            "lights.3sc",
            "load.3sc",
            "setText.3sc",
            "statues.3sc",
        ):
            with self.subTest(base=base):
                out = t3.parse_3sc(self._load(base))
                self.assertIn("hotspots", out)
                self.assertIn("raw_assignments", out)
