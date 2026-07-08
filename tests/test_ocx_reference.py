import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import dump_ocx_reference as d

OCX = Path("~/Downloads/encarta/AREF/COMPNTS/ACTX3DX3.OCX").expanduser()


@unittest.skipUnless(OCX.is_file(), f"OCX not present at {OCX}")
class TestOcxReference(unittest.TestCase):
    def test_extracts_known_markers(self):
        m = d.extract_markers(OCX.read_bytes())
        self.assertIn("MeshNormals", m["rm_templates"])
        self.assertIn("MeshTextureCoords", m["rm_templates"])
        self.assertIn("MeshMaterialList", m["rm_templates"])
        self.assertTrue(any("ProcessMesh" in fn for fn in m["process_fns"]))
        self.assertIn("ANCHORPOINT", [k.upper() for k in m["dsl_keywords"]])
