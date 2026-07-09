"""Extract ground-truth 3DVT markers from ACTX3DX3.OCX (the Direct3D tour engine)."""
from __future__ import annotations

import re
import sys
from pathlib import Path

RM_TEMPLATES = [
    "Header", "Mesh", "MeshObject", "MeshNormals", "MeshTextureCoords",
    "MeshMaterialList", "Material", "MeshFace", "MeshVertexColors",
    "MeshFaceWraps", "ProgressiveMesh", "Frame", "FrameTransformMatrix",
    "TextureFilename", "Vector", "Coords2d",
]
DSL_KEYWORDS = [
    "ANCHORPOINT", "ANCHORED", "MACRO", "MOUSEUP", "MOUSEDOWN", "TEXT",
    "icon", "SCRIPT", "2D", "3D",
]


def _strings(data: bytes, minlen: int = 4):
    return [m.decode("latin1") for m in re.findall(rb"[\x20-\x7e]{%d,}" % minlen, data)]


def extract_markers(ocx_bytes: bytes) -> dict:
    strs = _strings(ocx_bytes)
    present = set(strs)
    joined = "\n".join(strs)
    return {
        "rm_templates": [t for t in RM_TEMPLATES if t in present],
        "process_fns": sorted({s for s in strs if s.startswith("Process")}),
        "dsl_keywords": [k for k in DSL_KEYWORDS if re.search(re.escape(k), joined, re.I)],
        "format_strings": [s for s in strs if ".3cl" in s or ".3sc" in s or "3DX3" in s],
    }


def main():
    ocx = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(
        "~/Downloads/encarta/AREF/COMPNTS/ACTX3DX3.OCX").expanduser()
    m = extract_markers(ocx.read_bytes())
    for k, v in m.items():
        print(f"## {k}\n" + "\n".join(f"- `{x}`" for x in v) + "\n")


if __name__ == "__main__":
    main()
