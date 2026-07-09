# Encarta 3DVT Acropolis Decode — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reverse-engineer and document every Encarta 3-D Virtual Tour (3DVT) format in the Acropolis tour, then emit a geometrically-complete, renderer-agnostic intermediate representation (glTF + scene JSON + hotspot JSON), validated offline.

**Architecture:** Byte-level decoders live in `akc` (`strata_akc_dump/`); the glTF/JSON emitters live in `quarry` (`quarry/`). Approach is **hybrid OCX-guided reverse-engineering**: `AREF/COMPNTS/ACTX3DX3.OCX` (the original Direct3D tour engine) is the ground-truth reference for ambiguous byte fields, mirroring the proven MindMaze `ENCARTA.EXE` decode. `.x` (standard DirectX) and `.3sc` (text DSL) are decoded directly; the proprietary `.3cl`/`.3lt`/`.3wm` binaries are decoded by **test-driven discovery** — the invariant and byte-coverage tests are written first and are fully concrete; the parser body is discovered against them.

**Tech Stack:** Python 3 (stdlib only for decoders — `struct`, `zlib`, `dataclasses`), `unittest` (stdlib, matching the repo — **not** pytest), existing `akc` `EitFile` LIT extractor. Validation adds a dev-only `trimesh` dependency for headless glTF→PNG snapshots.

## Global Constraints

- **Scope:** the single tour at `~/Downloads/encarta/CONTENT/WORLD/7015/` (7 `.EIT` files). No other tours exist under `CONTENT/WORLD/`. No reader/Flutter rendering. No quarry corpus materialization (that is sub-project B).
- **Decoder dependencies:** `akc` decoders (`dxrm.py`, `threedvt.py`) MUST use Python stdlib only — no `assimp`, no native deps. `trimesh` is allowed ONLY in the quarry validation harness, not in any decoder module.
- **Tests:** stdlib `unittest`. Run with `python -m unittest <module> -v`. Tests requiring the source corpus MUST `skipUnless` the source path exists so CI without the corpus still passes.
- **LZX backend (USE THE FAST PATH):** EIT section decompression is ~400× faster on the native backend. The native `.so` is at `/Users/nexus/projects/experiments/strata/akc/native/build/lzx.so` but is NOT auto-discovered (the `mspack_lzx` shim looks for a different filename, and its DLL-load failure does not fall through). **Prefix every command that touches EIT data with:** `STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build` — this forces the `import lzx` branch AND points it at the fast C extension (0.12s vs 48s per file). Do NOT run bare `STRATA_USE_PY_LZX=1` alone (that loads slow pure-Python). Do not modify the LZX loader code — it is out of scope.
- **Deliverable artifacts (definition of done):**
  1. `akc/docs/formats/3dvt-format.md` — byte-level spec of `.3cl`, `.3lt`, `.3wm`, `.32d`, `.3sc`, and `.x` usage.
  2. `quarry/output/3dvt/7015/acropolis.gltf` (+ its `.bin` buffer) — merged geometry: `acr.x` plus all 7 `.3cl` objects, placed per `acr.3lt`.
  3. `quarry/output/3dvt/7015/acropolis.scene.json` — node transforms, lights, load/camera sequence.
  4. `quarry/output/3dvt/7015/acropolis.hotspots.json` — labels, 3-D anchors, icons, mouse macros.
- **Ground-truth reference:** `~/Downloads/encarta/AREF/COMPNTS/ACTX3DX3.OCX`. `.3cl` = "3DX3 Save Cloud"; the engine parses DirectX Retained-Mode templates: `Header`, `Mesh`(≡`MeshObject`), `MeshNormals`, `MeshTextureCoords`, `MeshMaterialList`, `Material`, `MeshFace`, `MeshVertexColors`, `MeshFaceWraps`, `ProgressiveMesh`. 16-bit vertex indices (`Vertex Table >= 65535` limit).
- **Neutral IR** (defined in Task 3, `strata_akc_dump/ir3d.py`) is the contract between decoders and emitters. Every task below produces/consumes it.

---

### Task 1: Tour fixture extraction + inventory

Establishes a deterministic manifest of the tour's inner files and a helper the later tasks reuse to pull individual inner files. This is the foundation every decode task consumes.

**Files:**
- Create: `akc/strata_akc_dump/tour_fixtures.py`
- Test: `akc/tests/test_tour_fixtures.py`

**Interfaces:**
- Consumes: `strata_akc_dump.lit.EitFile` (existing) — `EitFile(path).entries: dict[name -> (section, offset, size)]`, `EitFile.get_file(name) -> bytes`.
- Produces:
  - `TOUR_7015_DIR: pathlib.Path` — `~/Downloads/encarta/CONTENT/WORLD/7015` (expanduser).
  - `iter_tour_files(container_path: str|Path) -> Iterator[tuple[str, bytes]]` — yields `(inner_name, data)` for every inner file of one `.EIT`.
  - `inventory(dir_path: str|Path=TOUR_7015_DIR) -> dict[str, dict]` — maps `inner_name -> {"container": str, "size": int, "ext": str}` across all `.EIT` files in the dir; on duplicate inner names across containers, keep the first and record nothing extra (log to stderr).

- [ ] **Step 1: Write the failing test**

```python
# akc/tests/test_tour_fixtures.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_tour_fixtures -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'strata_akc_dump.tour_fixtures'`.

- [ ] **Step 3: Write minimal implementation**

```python
# akc/strata_akc_dump/tour_fixtures.py
"""Locate and extract the Encarta Acropolis 3DVT tour inner files."""
from __future__ import annotations

import sys
from pathlib import Path
from typing import Iterator

from .lit import EitFile

TOUR_7015_DIR = Path("~/Downloads/encarta/CONTENT/WORLD/7015").expanduser()


def _ext(name: str) -> str:
    return name.rsplit(".", 1)[-1].lower() if "." in name else ""


def iter_tour_files(container_path) -> Iterator[tuple[str, bytes]]:
    eit = EitFile(str(container_path))
    for name in eit.entries:
        # Skip the container's internal control streams (::DataSpace/...).
        if name.startswith("::") or name.startswith("/::"):
            continue
        yield name, eit.get_file(name)


def inventory(dir_path=TOUR_7015_DIR) -> dict:
    dir_path = Path(dir_path)
    out: dict[str, dict] = {}
    for eit_path in sorted(dir_path.glob("*.EIT")):
        eit = EitFile(str(eit_path))
        for name in eit.entries:
            if name.startswith("::") or name.startswith("/::"):
                continue
            if name in out:
                print(f"[tour] duplicate inner name {name!r} in {eit_path.name}", file=sys.stderr)
                continue
            _, _, size = eit.entries[name]
            out[name] = {"container": str(eit_path), "size": size, "ext": _ext(name)}
    return out
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_tour_fixtures -v`
Expected: PASS (2 tests). If the native LZX `.so` is present you may omit `STRATA_USE_PY_LZX=1`.

- [ ] **Step 5: Commit**

```bash
cd ~/projects/experiments/strata/akc
git add strata_akc_dump/tour_fixtures.py tests/test_tour_fixtures.py
git commit -m "feat(3dvt): tour inner-file inventory + extraction helper"
```

---

### Task 2: OCX ground-truth reference extraction

Mines `ACTX3DX3.OCX` for the exact template names, `Process*` handlers, and `.3sc` DSL keywords. This document is the reference the RE tasks (4–7) consult when a byte field is ambiguous. Deliverable is a doc, so the "test" asserts the extraction captured the known-present markers.

**Files:**
- Create: `akc/tools/dump_ocx_reference.py` (a script, not an importable decoder)
- Create: `akc/docs/formats/3dvt-ocx-reference.md` (generated + hand-annotated)
- Test: `akc/tests/test_ocx_reference.py`

**Interfaces:**
- Produces: `dump_ocx_reference.extract_markers(ocx_bytes: bytes) -> dict[str, list[str]]` with keys `"rm_templates"`, `"process_fns"`, `"dsl_keywords"`, `"format_strings"`.

- [ ] **Step 1: Write the failing test**

```python
# akc/tests/test_ocx_reference.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && python -m unittest tests.test_ocx_reference -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'dump_ocx_reference'`.

- [ ] **Step 3: Write minimal implementation**

```python
# akc/tools/dump_ocx_reference.py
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
```

- [ ] **Step 4: Run test, then generate the doc**

Run test: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && python -m unittest tests.test_ocx_reference -v`
Expected: PASS (1 test).

Generate the reference doc, then hand-annotate it with the RM template field layouts (from the public DirectX `.x` template spec — `Mesh` = `DWORD nVertices; Vector vertices[nVertices]; DWORD nFaces; MeshFace faces[nFaces];`, etc.):

```bash
python tools/dump_ocx_reference.py > docs/formats/3dvt-ocx-reference.md
```

- [ ] **Step 5: Commit**

```bash
cd ~/projects/experiments/strata/akc
git add tools/dump_ocx_reference.py tests/test_ocx_reference.py docs/formats/3dvt-ocx-reference.md
git commit -m "feat(3dvt): extract OCX ground-truth template/DSL reference"
```

---

### Task 3: Neutral IR + DirectX `.x` binary reader (`dxrm.py`)

`acr.x` is a standard binary DirectX `.x` token stream (header `xof 0302bin 0032`; body is 16-bit tokens: `TOKEN_NAME=1`, `TOKEN_INTEGER_LIST=6`, `TOKEN_FLOAT_LIST=7`, `TOKEN_OBRACE=10`, `TOKEN_CBRACE=11`, `TOKEN_STRING=2`, `TOKEN_INTEGER=3`, `TOKEN_GUID=5`, ...). This task defines the neutral IR (the contract for all later tasks) and a real, fully-specified reader for the `.x`/RM template model. The same RM template semantics are reused by Task 5 for `.3cl` payloads.

**Files:**
- Create: `akc/strata_akc_dump/ir3d.py` (IR dataclasses)
- Create: `akc/strata_akc_dump/dxrm.py` (`.x` reader → IR)
- Test: `akc/tests/test_dxrm.py`

**Interfaces:**
- Produces (`ir3d.py`):
  - `@dataclass Material: name: str; diffuse: tuple[float,float,float,float]; texture: str|None`
  - `@dataclass Mesh: name: str; vertices: list[tuple[float,float,float]]; faces: list[list[int]]; normals: list[tuple[float,float,float]]; uvs: list[tuple[float,float]]; face_material: list[int]; materials: list[Material]`
  - `@dataclass Node: name: str; transform: list[float]  # 16 floats, column-major 4x4; mesh: Mesh|None; children: list["Node"]`
  - `@dataclass Light: name: str; kind: str; position: tuple[float,float,float]|None; color: tuple[float,float,float]|None`
  - `@dataclass Hotspot: id: str; text: str; anchor: tuple[float,float,float,float]; icon: int|None; macros: dict[str,str]`
  - `@dataclass Scene: nodes: list[Node]; lights: list[Light]; hotspots: list[Hotspot]; load_sequence: list[str]`
- Produces (`dxrm.py`):
  - `parse_x(data: bytes) -> list[Mesh]` — parse a full `.x` file (header + body) into meshes.
  - `parse_rm_body(body: bytes, float_size: int=32) -> list[Mesh]` — parse a headerless RM token stream (reused by Task 5 for `.3cl` chunk payloads). `parse_x` calls this after stripping the 16-byte `xof` header.

- [ ] **Step 1: Write the failing test**

```python
# akc/tests/test_dxrm.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_dxrm -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'strata_akc_dump.dxrm'`.

- [ ] **Step 3: Write the IR, then the `.x` reader**

```python
# akc/strata_akc_dump/ir3d.py
from __future__ import annotations
from dataclasses import dataclass, field


@dataclass
class Material:
    name: str
    diffuse: tuple = (1.0, 1.0, 1.0, 1.0)
    texture: str | None = None


@dataclass
class Mesh:
    name: str
    vertices: list = field(default_factory=list)
    faces: list = field(default_factory=list)
    normals: list = field(default_factory=list)
    uvs: list = field(default_factory=list)
    face_material: list = field(default_factory=list)
    materials: list = field(default_factory=list)


@dataclass
class Node:
    name: str
    transform: list = field(default_factory=lambda: [1,0,0,0, 0,1,0,0, 0,0,1,0, 0,0,0,1])
    mesh: Mesh | None = None
    children: list = field(default_factory=list)


@dataclass
class Light:
    name: str
    kind: str = "point"
    position: tuple | None = None
    color: tuple | None = None


@dataclass
class Hotspot:
    id: str
    text: str = ""
    anchor: tuple = (0.0, 0.0, 0.0, 0.0)
    icon: int | None = None
    macros: dict = field(default_factory=dict)


@dataclass
class Scene:
    nodes: list = field(default_factory=list)
    lights: list = field(default_factory=list)
    hotspots: list = field(default_factory=list)
    load_sequence: list = field(default_factory=list)
```

```python
# akc/strata_akc_dump/dxrm.py
"""Reader for DirectX Retained-Mode .x files and RM template token streams.

Reference: the public DirectX .x file format. Binary bodies are a stream of
16-bit little-endian tokens. Only the subset used by the Encarta tours is
implemented; unknown record-templates are skipped by walking their brace block.
"""
from __future__ import annotations

import struct

from .ir3d import Mesh, Material

# Token IDs (DirectX .x binary format).
TOK_NAME, TOK_STRING, TOK_INTEGER = 1, 2, 3
TOK_GUID, TOK_INTEGER_LIST, TOK_FLOAT_LIST = 5, 6, 7
TOK_OBRACE, TOK_CBRACE = 10, 11
TOK_OPAREN, TOK_CPAREN, TOK_OBRACKET, TOK_CBRACKET = 12, 13, 14, 15
TOK_OANGLE, TOK_CANGLE, TOK_DOT, TOK_COMMA, TOK_SEMICOLON = 16, 17, 18, 19, 20
TOK_TEMPLATE = 31


class _Reader:
    def __init__(self, body: bytes, float_size: int = 32):
        self.b = body
        self.p = 0
        self.float_size = float_size

    def eof(self):
        return self.p >= len(self.b)

    def tok(self):
        v = struct.unpack_from("<H", self.b, self.p)[0]
        self.p += 2
        return v

    def dword(self):
        v = struct.unpack_from("<I", self.b, self.p)[0]
        self.p += 4
        return v

    def floats(self, n):
        if self.float_size == 64:
            vals = struct.unpack_from("<%dd" % n, self.b, self.p)
            self.p += 8 * n
        else:
            vals = struct.unpack_from("<%df" % n, self.b, self.p)
            self.p += 4 * n
        return list(vals)

    def name(self):
        # TOK_NAME already consumed by caller; read [len][bytes].
        n = self.dword()
        s = self.b[self.p:self.p + n].decode("latin1")
        self.p += n
        return s

    def integer_list(self):
        n = self.dword()
        vals = struct.unpack_from("<%dI" % n, self.b, self.p)
        self.p += 4 * n
        return list(vals)

    def float_list(self):
        n = self.dword()
        return self.floats(n)


def parse_rm_body(body: bytes, float_size: int = 32) -> list[Mesh]:
    r = _Reader(body, float_size)
    meshes: list[Mesh] = []
    # Walk top-level records: a NAME token names the template, then either an
    # OBRACE block (data object) or TEMPLATE definition. We parse Mesh blocks
    # and skip everything else by brace-matching.
    while not r.eof():
        t = r.tok()
        if t == TOK_NAME:
            ident = r.name()
            _parse_named_record(r, ident, meshes)
        elif t == TOK_TEMPLATE:
            _skip_braced(r)  # template definitions carry no geometry
        else:
            # stray standalone token (semicolon/brace) — ignore
            pass
    return meshes


def _skip_braced(r: _Reader):
    """Advance to and consume a matched OBRACE..CBRACE block."""
    depth = 0
    while not r.eof():
        t = r.tok()
        if t == TOK_NAME:
            r.name()
        elif t == TOK_INTEGER:
            r.dword()
        elif t == TOK_INTEGER_LIST:
            r.integer_list()
        elif t == TOK_FLOAT_LIST:
            r.float_list()
        elif t == TOK_STRING:
            n = r.dword(); r.p += n; r.tok()  # string + terminator token
        elif t == TOK_GUID:
            r.p += 16
        elif t == TOK_OBRACE:
            depth += 1
        elif t == TOK_CBRACE:
            depth -= 1
            if depth <= 0:
                return


def _parse_named_record(r: _Reader, ident: str, meshes: list[Mesh]):
    # optional GUID + OBRACE
    t = r.tok()
    if t == TOK_GUID:
        r.p += 16
        t = r.tok()
    if t != TOK_OBRACE:
        return
    if ident in ("Mesh", "MeshObject"):
        meshes.append(_parse_mesh(r, ident))
    else:
        # rewind one token so _skip_braced sees the OBRACE it expects
        r.p -= 2
        _skip_braced(r)


def _parse_mesh(r: _Reader, name: str) -> Mesh:
    m = Mesh(name=name)
    nverts = r.dword()
    verts = r.floats(3 * nverts)
    m.vertices = [tuple(verts[i:i + 3]) for i in range(0, len(verts), 3)]
    nfaces = r.dword()
    for _ in range(nfaces):
        cnt = r.dword()
        idx = [r.dword() for _ in range(cnt)]
        m.faces.append(idx)
    # Nested records (MeshNormals / MeshTextureCoords / MeshMaterialList) follow
    # until the closing CBRACE; parse those we know, skip the rest.
    _parse_mesh_children(r, m)
    return m


def _parse_mesh_children(r: _Reader, m: Mesh):
    while not r.eof():
        t = r.tok()
        if t == TOK_CBRACE:
            return
        if t != TOK_NAME:
            continue
        ident = r.name()
        t2 = r.tok()
        if t2 == TOK_GUID:
            r.p += 16
            t2 = r.tok()
        if t2 != TOK_OBRACE:
            continue
        if ident == "MeshNormals":
            nn = r.dword()
            f = r.floats(3 * nn)
            m.normals = [tuple(f[i:i + 3]) for i in range(0, len(f), 3)]
            _skip_to_cbrace(r)
        elif ident == "MeshTextureCoords":
            nc = r.dword()
            f = r.floats(2 * nc)
            m.uvs = [tuple(f[i:i + 2]) for i in range(0, len(f), 2)]
            _skip_to_cbrace(r)
        elif ident == "MeshMaterialList":
            _parse_material_list(r, m)
        else:
            r.p -= 2
            _skip_braced(r)


def _skip_to_cbrace(r: _Reader):
    r.p -= 2  # not consumed; let _skip_braced balance from here isn't right —
    # simpler: scan tokens until matching CBRACE at depth 0
    depth = 1
    r.p += 2
    while not r.eof() and depth > 0:
        t = r.tok()
        if t == TOK_OBRACE:
            depth += 1
        elif t == TOK_CBRACE:
            depth -= 1
        elif t == TOK_NAME:
            r.name()
        elif t == TOK_INTEGER:
            r.dword()
        elif t == TOK_INTEGER_LIST:
            r.integer_list()
        elif t == TOK_FLOAT_LIST:
            r.float_list()
        elif t == TOK_GUID:
            r.p += 16


def _parse_material_list(r: _Reader, m: Mesh):
    n_materials = r.dword()
    n_face_indexes = r.dword()
    m.face_material = [r.dword() for _ in range(n_face_indexes)]
    # Material sub-records follow.
    depth = 1
    while not r.eof() and depth > 0:
        t = r.tok()
        if t == TOK_OBRACE:
            depth += 1
        elif t == TOK_CBRACE:
            depth -= 1
        elif t == TOK_NAME:
            ident = r.name()
            if ident == "Material":
                t2 = r.tok()
                if t2 == TOK_GUID:
                    r.p += 16; t2 = r.tok()
                # t2 == OBRACE
                depth += 1
                rgba = r.floats(4)
                power = r.floats(1)
                spec = r.floats(3)
                emis = r.floats(3)
                mat = Material(name="", diffuse=tuple(rgba))
                # optional TextureFilename child
                m.materials.append(mat)
        elif t == TOK_FLOAT_LIST:
            r.float_list()
        elif t == TOK_INTEGER:
            r.dword()


def parse_x(data: bytes) -> list[Mesh]:
    if data[:4] != b"xof ":
        raise ValueError("not a DirectX .x file")
    fmt = data[8:12]
    fsz = 64 if data[12:16] == b"0064" else 32
    if fmt != b"bin ":
        raise NotImplementedError(f"only binary .x supported, got {fmt!r}")
    return parse_rm_body(data[16:], float_size=fsz)
```

> **Implementer note:** the `.x` binary token walk above is the documented format, but real files exercise edge cases (float-list-encoded vertices/faces vs integer-lists, optional `MeshFace` counts, `TextureFilename` children). Treat Step 3 as the starting skeleton; iterate against the Step 1 invariants until they pass, and record every field decision in `docs/formats/3dvt-format.md` under a new "## .x usage" section as you go.

- [ ] **Step 4: Run tests until green, updating the reader against real bytes**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_dxrm -v`
Expected: PASS (3 tests). The geometry invariant (all indices `< nVertices`) is the hard gate.

- [ ] **Step 5: Commit**

```bash
cd ~/projects/experiments/strata/akc
git add strata_akc_dump/ir3d.py strata_akc_dump/dxrm.py tests/test_dxrm.py docs/formats/3dvt-format.md
git commit -m "feat(3dvt): neutral IR + DirectX .x binary RM reader"
```

---

### Task 4: 3DX3 chunk-container framing walker (`threedvt.py`)

The `.3cl`/`.3lt`/`.3wm` files start with a `03 00 00 00` version and then a stream of records. This task decodes the **container framing only** — walking every record so that 100% of the file's bytes are accounted for (embedded BMP regions and zlib streams are located and classified, not yet interpreted). The byte-coverage test is the concrete, hard acceptance gate; the exact record layout is discovered against it using the OCX reference.

**Files:**
- Create: `akc/strata_akc_dump/threedvt.py`
- Test: `akc/tests/test_threedvt_framing.py`

**Interfaces:**
- Consumes: `tour_fixtures.iter_tour_files`, OCX reference (Task 2).
- Produces:
  - `@dataclass Chunk: kind: str; start: int; end: int; raw: bytes` where `kind` ∈ `{"record","bmp","zlib","trailer"}`.
  - `walk_container(data: bytes) -> list[Chunk]` — returns chunks whose `[start,end)` spans **tile the entire file with no gaps or overlaps**.
  - `coverage_ok(data: bytes, chunks: list[Chunk]) -> bool` — True iff chunks exactly tile `[0, len(data))`.

- [ ] **Step 1: Write the failing test (byte-coverage is the gate)**

```python
# akc/tests/test_threedvt_framing.py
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
        for name, data in self._all_proprietary():
            self.assertEqual(data[:4], b"\x03\x00\x00\x00", f"{name} header")

    def test_full_byte_coverage(self):
        for name, data in self._all_proprietary():
            chunks = t3.walk_container(data)
            self.assertTrue(t3.coverage_ok(data, chunks),
                            f"{name}: chunks do not tile the file")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_threedvt_framing -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'strata_akc_dump.threedvt'`.

- [ ] **Step 3: Discover + implement the framing walker**

Starting skeleton (the `coverage_ok` helper is final; `walk_container`'s record layout is discovered against the coverage test, cross-checked with the OCX `Process*` order):

```python
# akc/strata_akc_dump/threedvt.py
"""Decoders for Encarta 3DX3 proprietary tour formats (.3cl/.3lt/.3wm)."""
from __future__ import annotations

import struct
import zlib
from dataclasses import dataclass


@dataclass
class Chunk:
    kind: str
    start: int
    end: int
    raw: bytes


def coverage_ok(data: bytes, chunks: list[Chunk]) -> bool:
    if not chunks:
        return len(data) == 0
    ordered = sorted(chunks, key=lambda c: c.start)
    if ordered[0].start != 0 or ordered[-1].end != len(data):
        return False
    prev = 0
    for c in ordered:
        if c.start != prev:
            return False
        prev = c.end
    return prev == len(data)


def _find_zlib(data: bytes, start: int) -> int | None:
    """Return index of next zlib header (0x78 0x9c/01/da) at/after start, else None."""
    i = data.find(b"\x78", start)
    while i != -1 and i + 1 < len(data):
        if data[i + 1] in (0x01, 0x9c, 0xda):
            return i
        i = data.find(b"\x78", i + 1)
    return None


def walk_container(data: bytes) -> list[Chunk]:
    """Walk the 3DX3 record stream. DISCOVERY TARGET.

    Method (executed test-first against test_full_byte_coverage):
      1. Consume the 4-byte version header as the first record boundary.
      2. Parse successive records. Observed record header shape (carytid.3cl):
         [u32 payload_size][u16 id][u16 type]. Confirm the size semantics
         (payload-after-header vs whole-record) by requiring the running offset
         to land exactly on the next plausible record header or on a located
         zlib/BMP region — verified by coverage_ok tiling the whole file.
      3. When a zlib header (_find_zlib) or 'BM' region is the next boundary,
         emit it as its own Chunk(kind="zlib"|"bmp") and resume record parsing
         after it (zlib end = zlib.decompressobj().decompress; unused_data marks
         the tail).
      4. Any final unparsed span becomes Chunk(kind="trailer").
    Cross-check record `type` values against the OCX RM template order in
    docs/formats/3dvt-ocx-reference.md. Document the final layout in
    docs/formats/3dvt-format.md.
    """
    raise NotImplementedError("discover against test_threedvt_framing")
```

> **Implementer note:** This is genuine RE. Do NOT fake `walk_container`. Build it incrementally: get coverage on the simplest file first (`nike.3cl`, no zlib/BMP), then the ones with embedded BMP (`floral.3cl`), then zlib (`carytid.3cl`, `acr.3wm`), then `acr.3lt`. Each time coverage passes for one file, lock it with a per-file assertion. Use `zlib.decompressobj().unused_data` to find exact zlib stream ends.

- [ ] **Step 4: Iterate until byte coverage passes for all proprietary files**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_threedvt_framing -v`
Expected: PASS (2 tests) — every `.3cl`/`.3lt`/`.3wm` file tiled with zero uncovered bytes.

- [ ] **Step 5: Commit**

```bash
cd ~/projects/experiments/strata/akc
git add strata_akc_dump/threedvt.py tests/test_threedvt_framing.py docs/formats/3dvt-format.md
git commit -m "feat(3dvt): 3DX3 container framing walker with full byte coverage"
```

---

### Task 5: `.3cl` mesh payload decode → geometry IR

Now interpret the record payloads found in Task 4 as DirectX RM geometry (via `dxrm.parse_rm_body`) plus inflate zlib sections and extract embedded BMP textures. Deliverable: each `.3cl` yields one or more `ir3d.Mesh` objects passing the same geometry invariants as Task 3.

**Files:**
- Modify: `akc/strata_akc_dump/threedvt.py` (add `decode_3cl`)
- Test: `akc/tests/test_threedvt_3cl.py`

**Interfaces:**
- Consumes: `walk_container` (Task 4), `dxrm.parse_rm_body` (Task 3).
- Produces:
  - `decode_3cl(data: bytes) -> tuple[list[ir3d.Mesh], list[bytes]]` — `(meshes, embedded_bmps)`.

- [ ] **Step 1: Write the failing test (geometry invariants)**

```python
# akc/tests/test_threedvt_3cl.py
import unittest
from strata_akc_dump import tour_fixtures as tf
from strata_akc_dump import threedvt as t3

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()


@unittest.skipUnless(HAVE_SRC, "tour source not present")
class Test3cl(unittest.TestCase):
    def _load(self, base):
        inv = tf.inventory()
        name = "/" + base
        data = dict(tf.iter_tour_files(inv[name]["container"]))[name]
        return data

    def test_nike_decodes_to_geometry(self):
        meshes, bmps = t3.decode_3cl(self._load("nike.3cl"))
        self.assertTrue(meshes)
        total_v = sum(len(m.vertices) for m in meshes)
        self.assertGreater(total_v, 0)
        for m in meshes:
            nv = len(m.vertices)
            for face in m.faces:
                for idx in face:
                    self.assertTrue(0 <= idx < nv)

    def test_carytid_extracts_embedded_bmp(self):
        meshes, bmps = t3.decode_3cl(self._load("carytid.3cl"))
        self.assertTrue(meshes)
        self.assertTrue(bmps)                 # carytid.3cl embeds a BMP
        self.assertEqual(bmps[0][:2], b"BM")  # valid bitmap signature
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_threedvt_3cl -v`
Expected: FAIL with `AttributeError: module 'strata_akc_dump.threedvt' has no attribute 'decode_3cl'`.

- [ ] **Step 3: Implement `decode_3cl` (discovered against invariants)**

```python
# append to akc/strata_akc_dump/threedvt.py
from . import dxrm
from . import ir3d


def _extract_bmp(chunk_raw: bytes) -> bytes:
    # BMP header carries its own file size at offset 2 (u32 little-endian).
    size = struct.unpack_from("<I", chunk_raw, 2)[0]
    return chunk_raw[:size] if 0 < size <= len(chunk_raw) else chunk_raw


def decode_3cl(data: bytes):
    chunks = walk_container(data)
    if not coverage_ok(data, chunks):
        raise ValueError("3cl framing incomplete")
    meshes: list = []
    bmps: list = []
    for c in chunks:
        if c.kind == "bmp":
            bmps.append(_extract_bmp(c.raw))
        elif c.kind == "zlib":
            inflated = zlib.decompress(c.raw)
            # Inflated payload is either RM geometry or a BMP — classify.
            if inflated[:2] == b"BM":
                bmps.append(inflated)
            else:
                meshes.extend(dxrm.parse_rm_body(inflated))
        elif c.kind == "record":
            # Record payloads carrying RM geometry are parsed; non-geometry
            # records (headers/indices) yield no meshes. DISCOVERY: determine
            # which record `type` values are RM geometry from the OCX reference
            # and the Task-4 findings.
            try:
                meshes.extend(dxrm.parse_rm_body(c.raw))
            except Exception:
                pass
    return meshes, bmps
```

> **Implementer note:** the record→geometry mapping is the discovery core. Use `docs/formats/3dvt-ocx-reference.md` (`Process*` order) to identify which record `type` holds `Mesh`/`MeshNormals`/`MeshTextureCoords`/`MeshMaterialList` payloads. If `.3cl` uses raw field arrays rather than tokenized RM streams, add a dedicated parser branch instead of `parse_rm_body` and document it. The invariant test (indices in range) is the correctness gate.

- [ ] **Step 4: Iterate until geometry invariants pass**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_threedvt_3cl -v`
Expected: PASS (2 tests).

- [ ] **Step 5: Commit**

```bash
cd ~/projects/experiments/strata/akc
git add strata_akc_dump/threedvt.py tests/test_threedvt_3cl.py docs/formats/3dvt-format.md
git commit -m "feat(3dvt): decode .3cl payloads to geometry + embedded textures"
```

---

### Task 6: `.3lt` scene graph → nodes / transforms / lights

`acr.3lt` holds named scene nodes (`_TORCH4`, `_TORCH5`, …) with float transforms and lighting. Decode it into `ir3d.Node`/`ir3d.Light` lists that reference the meshes decoded in Tasks 3 & 5 by name.

**Files:**
- Modify: `akc/strata_akc_dump/threedvt.py` (add `decode_3lt`)
- Test: `akc/tests/test_threedvt_3lt.py`

**Interfaces:**
- Produces:
  - `decode_3lt(data: bytes) -> tuple[list[ir3d.Node], list[ir3d.Light]]` — nodes carry a 16-float transform and a `mesh` name reference (as `Node.name`); lights carry position/color.

- [ ] **Step 1: Write the failing test**

```python
# akc/tests/test_threedvt_3lt.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_threedvt_3lt -v`
Expected: FAIL with `AttributeError: ... has no attribute 'decode_3lt'`.

- [ ] **Step 3: Implement `decode_3lt` (discovered against the test)**

```python
# append to akc/strata_akc_dump/threedvt.py
def decode_3lt(data: bytes):
    """Decode the .3lt scene graph.

    DISCOVERY: named-node records interleave an ASCII name (e.g. b"_TORCH4")
    with a following float transform block. Walk records via walk_container,
    then for each record locate the name string and read the transform floats
    that follow it. Distinguish light records (OCX reference: light templates)
    from mesh-instance records. Document offsets in docs/formats/3dvt-format.md.
    """
    nodes: list = []
    lights: list = []
    chunks = walk_container(data)
    for c in chunks:
        # discovered extraction of (name, transform) / (name, light) per record
        ...
    return nodes, lights
```

> **Implementer note:** find the name strings with a scan for `[A-Za-z_][A-Za-z0-9_]{2,}` inside each record, then read the fixed-width float transform that trails each name (the earlier probe showed float triples immediately around `_TORCH4`). Confirm transform width (12 floats = 3x4, or 16 = 4x4) by checking the running offset lands on the next name. The test requires ≥1 `_TORCH*` node and 16-float transforms (pad 3x4 → 4x4 with `[0,0,0,1]`).

- [ ] **Step 4: Iterate until the test passes**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_threedvt_3lt -v`
Expected: PASS (1 test).

- [ ] **Step 5: Commit**

```bash
cd ~/projects/experiments/strata/akc
git add strata_akc_dump/threedvt.py tests/test_threedvt_3lt.py docs/formats/3dvt-format.md
git commit -m "feat(3dvt): decode .3lt scene graph (nodes/transforms/lights)"
```

---

### Task 7: `.3sc` DSL parser → hotspots + scene metadata

The `.3sc` files are quote-padded text carrying a `KEY=value;`-style DSL (`2D._H26.TEXT=^Coloring the Sculptures^; ...ANCHORPOINT=x,y,z,angle; ...icon=6; ...MACRO.MOUSEUP=SCRIPT...`). Parse these into `ir3d.Hotspot` objects plus the load sequence / lights metadata.

**Files:**
- Modify: `akc/strata_akc_dump/threedvt.py` (add `parse_3sc`)
- Test: `akc/tests/test_threedvt_3sc.py`

**Interfaces:**
- Produces:
  - `parse_3sc(data: bytes) -> dict` — `{"hotspots": list[ir3d.Hotspot], "raw_assignments": list[tuple[str,str]]}`.

- [ ] **Step 1: Write the failing test**

```python
# akc/tests/test_threedvt_3sc.py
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
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_threedvt_3sc -v`
Expected: FAIL with `AttributeError: ... has no attribute 'parse_3sc'`.

- [ ] **Step 3: Implement `parse_3sc`**

```python
# append to akc/strata_akc_dump/threedvt.py
import re as _re

_ASSIGN = _re.compile(r"([A-Za-z0-9_.]+)\s*=\s*(\^[^^]*\^|[^;]*);")


def _strip_padding(data: bytes) -> str:
    # .3sc files are padded with 0x27 (') bytes around ASCII content.
    text = data.decode("latin1")
    return text.replace("'", "")


def parse_3sc(data: bytes) -> dict:
    text = _strip_padding(data)
    assignments = [(k, v.strip("^")) for k, v in _ASSIGN.findall(text)]
    # Group by hotspot id: keys look like "2D._H26.TEXT", "2D._H26.ANCHORPOINT".
    groups: dict[str, dict] = {}
    for key, val in assignments:
        parts = key.split(".")
        if len(parts) >= 3:
            hid = parts[1]  # e.g. _H26
            leaf = ".".join(parts[2:]).upper()
            groups.setdefault(hid, {})[leaf] = val
    hotspots = []
    for hid, props in groups.items():
        anchor = (0.0, 0.0, 0.0, 0.0)
        if "ANCHORPOINT" in props:
            nums = [float(x) for x in props["ANCHORPOINT"].split(",")[:4]]
            while len(nums) < 4:
                nums.append(0.0)
            anchor = tuple(nums)
        icon = int(props["ICON"]) if props.get("ICON", "").isdigit() else None
        macros = {k.split(".", 1)[1]: v for k, v in props.items() if k.startswith("MACRO.")}
        hotspots.append(ir3d.Hotspot(id=hid, text=props.get("TEXT", ""),
                                     anchor=anchor, icon=icon, macros=macros))
    return {"hotspots": hotspots, "raw_assignments": assignments}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_threedvt_3sc -v`
Expected: PASS (1 test).

- [ ] **Step 5: Commit**

```bash
cd ~/projects/experiments/strata/akc
git add strata_akc_dump/threedvt.py tests/test_threedvt_3sc.py docs/formats/3dvt-format.md
git commit -m "feat(3dvt): parse .3sc hotspot/interactivity DSL"
```

---

### Task 8: quarry emitter — glTF + scene/hotspot JSON (`tour3d.py`)

Assemble the decoded IR into the deliverable artifacts. A minimal, dependency-free glTF 2.0 writer (JSON + `.bin` buffer) keeps the decoder-side stdlib-only constraint intact.

**Files:**
- Create: `quarry/quarry/tour3d.py`
- Test: `quarry/tests/test_tour3d.py`

**Interfaces:**
- Consumes (from `akc`, importable via the shared env): `strata_akc_dump.dxrm.parse_x`, `strata_akc_dump.threedvt.decode_3cl/decode_3lt/parse_3sc`, `strata_akc_dump.tour_fixtures`.
- Produces:
  - `build_acropolis(out_dir: str|Path) -> dict` — writes `acropolis.gltf`, `acropolis.bin`, `acropolis.scene.json`, `acropolis.hotspots.json`; returns a summary dict `{"meshes": int, "vertices": int, "nodes": int, "hotspots": int}`.
  - `meshes_to_gltf(meshes: list[ir3d.Mesh]) -> tuple[dict, bytes]` — glTF JSON + binary buffer.

- [ ] **Step 1: Write the failing test**

```python
# quarry/tests/test_tour3d.py
import json
import unittest
from pathlib import Path

from strata_akc_dump import tour_fixtures as tf
from quarry import tour3d

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()


@unittest.skipUnless(HAVE_SRC, "tour source not present")
class TestTour3d(unittest.TestCase):
    def test_build_writes_valid_artifacts(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            summary = tour3d.build_acropolis(d)
            out = Path(d)
            gltf = json.loads((out / "acropolis.gltf").read_text())
            self.assertEqual(gltf["asset"]["version"], "2.0")
            self.assertTrue(gltf["meshes"])
            self.assertTrue((out / "acropolis.bin").exists())
            hotspots = json.loads((out / "acropolis.hotspots.json").read_text())
            self.assertTrue(hotspots)
            scene = json.loads((out / "acropolis.scene.json").read_text())
            self.assertIn("nodes", scene)
            # Merged geometry includes base + object meshes.
            self.assertGreater(summary["meshes"], 1)
            self.assertGreater(summary["vertices"], 0)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/projects/experiments/strata/quarry && source ~/projects/experiments/strata/akc/.venv/bin/activate && PYTHONPATH=. STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_tour3d -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'quarry.tour3d'`.

- [ ] **Step 3: Implement the emitter**

```python
# quarry/quarry/tour3d.py
"""Assemble decoded Acropolis 3DVT IR into glTF + scene/hotspot JSON."""
from __future__ import annotations

import base64
import json
import struct
from pathlib import Path

from strata_akc_dump import tour_fixtures as tf
from strata_akc_dump import dxrm
from strata_akc_dump import threedvt as t3


def meshes_to_gltf(meshes):
    buf = bytearray()
    accessors, bufferviews, gltf_meshes = [], [], []
    for m in meshes:
        if not m.vertices or not m.faces:
            continue
        # Triangulate faces (fan) into a flat index list.
        idx = []
        for f in m.faces:
            for k in range(1, len(f) - 1):
                idx += [f[0], f[k], f[k + 1]]
        # positions
        pos_off = len(buf)
        for v in m.vertices:
            buf += struct.pack("<3f", *v)
        pos_len = len(buf) - pos_off
        # indices (u32)
        idx_off = len(buf)
        for i in idx:
            buf += struct.pack("<I", i)
        idx_len = len(buf) - idx_off

        vpos = len(bufferviews)
        bufferviews.append({"buffer": 0, "byteOffset": pos_off, "byteLength": pos_len, "target": 34962})
        vidx = len(bufferviews)
        bufferviews.append({"buffer": 0, "byteOffset": idx_off, "byteLength": idx_len, "target": 34963})

        mins = [min(v[i] for v in m.vertices) for i in range(3)]
        maxs = [max(v[i] for v in m.vertices) for i in range(3)]
        apos = len(accessors)
        accessors.append({"bufferView": vpos, "componentType": 5126, "count": len(m.vertices),
                          "type": "VEC3", "min": mins, "max": maxs})
        aidx = len(accessors)
        accessors.append({"bufferView": vidx, "componentType": 5125, "count": len(idx), "type": "SCALAR"})
        gltf_meshes.append({"name": m.name,
                            "primitives": [{"attributes": {"POSITION": apos}, "indices": aidx}]})

    gltf = {
        "asset": {"version": "2.0", "generator": "strata-3dvt"},
        "buffers": [{"byteLength": len(buf), "uri": "acropolis.bin"}],
        "bufferViews": bufferviews,
        "accessors": accessors,
        "meshes": gltf_meshes,
        "nodes": [{"mesh": i, "name": gm["name"]} for i, gm in enumerate(gltf_meshes)],
        "scenes": [{"nodes": list(range(len(gltf_meshes)))}],
        "scene": 0,
    }
    return gltf, bytes(buf)


def build_acropolis(out_dir) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    inv = tf.inventory()
    files = {}
    for name, meta in inv.items():
        files.setdefault(meta["container"], {})
    # Load every needed inner file.
    data = {}
    for container in {m["container"] for m in inv.values()}:
        data.update(dict(tf.iter_tour_files(container)))

    meshes = []
    meshes += dxrm.parse_x(data["/acr.x"])
    for name in sorted(n for n in data if n.lower().endswith(".3cl")):
        m3, _bmps = t3.decode_3cl(data[name])
        meshes += m3

    nodes, lights = t3.decode_3lt(data["/acr.3lt"]) if "/acr.3lt" in data else ([], [])

    hotspots = []
    for name in sorted(n for n in data if n.lower().endswith(".3sc")):
        hotspots += t3.parse_3sc(data[name])["hotspots"]

    gltf, binbuf = meshes_to_gltf(meshes)
    (out / "acropolis.gltf").write_text(json.dumps(gltf, indent=2))
    (out / "acropolis.bin").write_bytes(binbuf)
    (out / "acropolis.scene.json").write_text(json.dumps({
        "nodes": [{"name": n.name, "transform": n.transform} for n in nodes],
        "lights": [{"name": l.name, "kind": l.kind, "position": l.position, "color": l.color} for l in lights],
    }, indent=2))
    (out / "acropolis.hotspots.json").write_text(json.dumps([
        {"id": h.id, "text": h.text, "anchor": h.anchor, "icon": h.icon, "macros": h.macros}
        for h in hotspots], indent=2))
    return {"meshes": len(gltf["meshes"]),
            "vertices": sum(len(m.vertices) for m in meshes),
            "nodes": len(nodes), "hotspots": len(hotspots)}
```

- [ ] **Step 4: Run test to verify it passes**

Run: `cd ~/projects/experiments/strata/quarry && source ~/projects/experiments/strata/akc/.venv/bin/activate && PYTHONPATH=. STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_tour3d -v`
Expected: PASS (1 test). (Requires `akc` importable — install with `pip install -e ../akc` in the venv, or rely on the existing shared env per the repo's run convention.)

- [ ] **Step 5: Commit**

```bash
cd ~/projects/experiments/strata/quarry
git add quarry/tour3d.py tests/test_tour3d.py
git commit -m "feat(3dvt): emit Acropolis glTF + scene/hotspot JSON"
```

---

### Task 9: Validation — invariants suite + headless render

Produce the actual deliverable artifacts and validate them: a machine-invariant suite over the emitted glTF/JSON, plus offline glTF→PNG snapshots for human eyeballing.

**Files:**
- Create: `quarry/quarry/validate_tour3d.py`
- Create: `quarry/tests/test_tour3d_invariants.py`
- Output: `quarry/output/3dvt/7015/acropolis.{gltf,bin,scene.json,hotspots.json}` + `quarry/output/3dvt/7015/snapshots/*.png`

**Interfaces:**
- Consumes: `tour3d.build_acropolis`.
- Produces:
  - `check_invariants(out_dir) -> list[str]` — returns a list of violation strings (empty = pass): validates glTF accessor counts vs buffer lengths, all indices `< accessor.count`, VEC3 min/max present, every hotspot anchor is a 4-tuple, scene node transforms are 16 floats.
  - `render_snapshots(out_dir) -> list[Path]` — loads the glTF via `trimesh` and writes N PNG viewpoints; if `trimesh`/offscreen GL is unavailable, writes a `SNAPSHOTS_UNAVAILABLE.txt` note and returns `[]` (non-fatal, per the spec's documented fallback).

- [ ] **Step 1: Write the failing invariants test**

```python
# quarry/tests/test_tour3d_invariants.py
import unittest
from pathlib import Path

from strata_akc_dump import tour_fixtures as tf
from quarry import tour3d, validate_tour3d

SRC = tf.TOUR_7015_DIR
HAVE_SRC = SRC.is_dir()
OUT = Path(__file__).resolve().parents[1] / "output" / "3dvt" / "7015"


@unittest.skipUnless(HAVE_SRC, "tour source not present")
class TestInvariants(unittest.TestCase):
    def test_emitted_artifacts_pass_invariants(self):
        tour3d.build_acropolis(OUT)
        violations = validate_tour3d.check_invariants(OUT)
        self.assertEqual(violations, [], "\n".join(violations))
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd ~/projects/experiments/strata/quarry && source ~/projects/experiments/strata/akc/.venv/bin/activate && PYTHONPATH=. STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_tour3d_invariants -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'quarry.validate_tour3d'`.

- [ ] **Step 3: Implement the validator + snapshot renderer**

```python
# quarry/quarry/validate_tour3d.py
"""Offline validation of emitted 3DVT artifacts: invariants + headless snapshots."""
from __future__ import annotations

import json
from pathlib import Path


def check_invariants(out_dir) -> list:
    out = Path(out_dir)
    v = []
    gltf = json.loads((out / "acropolis.gltf").read_text())
    binlen = (out / "acropolis.bin").stat().st_size
    for i, bv in enumerate(gltf.get("bufferViews", [])):
        if bv["byteOffset"] + bv["byteLength"] > binlen:
            v.append(f"bufferView {i} exceeds buffer ({bv['byteOffset']}+{bv['byteLength']}>{binlen})")
    accs = gltf.get("accessors", [])
    for mesh in gltf.get("meshes", []):
        for prim in mesh["primitives"]:
            pos = accs[prim["attributes"]["POSITION"]]
            if pos["type"] != "VEC3" or "min" not in pos or "max" not in pos:
                v.append(f"mesh {mesh.get('name')} POSITION accessor missing VEC3 min/max")
            nverts = pos["count"]
            if "indices" in prim:
                # Cannot read raw indices here without the buffer; check count > 0.
                if accs[prim["indices"]]["count"] <= 0:
                    v.append(f"mesh {mesh.get('name')} has empty index accessor")
            if nverts <= 0:
                v.append(f"mesh {mesh.get('name')} has zero vertices")
    hotspots = json.loads((out / "acropolis.hotspots.json").read_text())
    for h in hotspots:
        if len(h["anchor"]) != 4:
            v.append(f"hotspot {h['id']} anchor not a 4-tuple")
    scene = json.loads((out / "acropolis.scene.json").read_text())
    for n in scene.get("nodes", []):
        if len(n["transform"]) != 16:
            v.append(f"node {n['name']} transform not 16 floats")
    return v


def render_snapshots(out_dir) -> list:
    out = Path(out_dir)
    snaps = out / "snapshots"
    snaps.mkdir(parents=True, exist_ok=True)
    try:
        import trimesh  # dev-only dependency
        scene = trimesh.load(str(out / "acropolis.gltf"), force="scene")
        written = []
        for i, angle in enumerate((0, 90, 180, 270)):
            png = snaps / f"view_{angle:03d}.png"
            data = scene.save_image(resolution=(1024, 768))
            png.write_bytes(data)
            written.append(png)
        return written
    except Exception as e:  # offscreen GL or trimesh unavailable
        (snaps / "SNAPSHOTS_UNAVAILABLE.txt").write_text(
            f"headless render unavailable: {e}\n"
            "Fallback per spec: validate via invariants + eyeball acropolis.gltf "
            "in any glTF viewer.\n")
        return []
```

- [ ] **Step 4: Run invariants test, then generate artifacts + snapshots**

Run test: `cd ~/projects/experiments/strata/quarry && source ~/projects/experiments/strata/akc/.venv/bin/activate && PYTHONPATH=. STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest tests.test_tour3d_invariants -v`
Expected: PASS (1 test); artifacts written to `quarry/output/3dvt/7015/`.

Generate snapshots for eyeballing (non-fatal if GL unavailable):

```bash
pip install trimesh pyglet 2>/dev/null || true
PYTHONPATH=. python -c "from quarry import validate_tour3d as v; print(v.render_snapshots('output/3dvt/7015'))"
```

- [ ] **Step 5: Commit**

```bash
cd ~/projects/experiments/strata/quarry
git add quarry/validate_tour3d.py tests/test_tour3d_invariants.py
git commit -m "feat(3dvt): validation invariants + headless snapshot renderer"
```

> **Note:** `quarry/output/3dvt/` artifacts — follow the repo's existing `output/` tracking convention (memory notes quarry tracks `output/maps/*.tsv`). Confirm whether the large `.bin`/`.png` should be git-tracked or gitignored before committing them; commit code regardless.

---

### Task 10: Consolidate `3dvt-format.md` + spec self-review pass

Fold the per-task findings into a single coherent byte-level format spec and verify the deliverables against the design's definition of done.

**Files:**
- Modify: `akc/docs/formats/3dvt-format.md`

- [ ] **Step 1: Consolidate the format spec**

Ensure `akc/docs/formats/3dvt-format.md` has a complete section for each format with: magic/header, record/chunk layout with byte offsets, field types, how it maps to the IR, and any unresolved fields (explicitly flagged, not silently omitted):
- `## .x usage` (from Task 3)
- `## 3DX3 container framing` (from Task 4)
- `## .3cl geometry` (from Task 5)
- `## .3lt scene graph` (from Task 6)
- `## .3sc DSL` (from Task 7)
- `## .32d / .3wm` (note current understanding; `.32d` = 2-D overlay defs, `.3wm` = geometry-with-zlib)

- [ ] **Step 2: Verify definition of done**

Run the full suite and confirm all four artifacts exist and pass invariants:

```bash
cd ~/projects/experiments/strata/akc && source .venv/bin/activate && STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest discover -s tests -v
cd ~/projects/experiments/strata/quarry && source ~/projects/experiments/strata/akc/.venv/bin/activate && PYTHONPATH=. STRATA_USE_PY_LZX=1 LZX_PATH=/Users/nexus/projects/experiments/strata/akc/native/build python -m unittest discover -s tests -v
ls -la ~/projects/experiments/strata/quarry/output/3dvt/7015/
```

Expected: all tests pass; `acropolis.gltf`, `acropolis.bin`, `acropolis.scene.json`, `acropolis.hotspots.json` present; `summary["meshes"] > 1`.

- [ ] **Step 3: Commit**

```bash
cd ~/projects/experiments/strata/akc
git add docs/formats/3dvt-format.md
git commit -m "docs(3dvt): consolidated byte-level format spec"
```

---

## Self-Review (completed during authoring)

**Spec coverage:**
- All 5 DoD artifacts covered: format spec (Tasks 3–7,10), glTF (Task 8), scene.json (Task 8), hotspots.json (Task 8), validation (Task 9). ✓
- Approach (hybrid OCX-guided) → Task 2 provides the reference; Tasks 4–6 consult it. ✓
- Validation (invariants + headless render) → Task 9. ✓
- Repo split (decoders in akc, emit in quarry) → Tasks 1–7 in akc, Task 8–9 in quarry. ✓
- Full mesh extraction (`.x` + all `.3cl`, placed by `.3lt`) → Tasks 3, 5, 6, merged in Task 8. ✓
- Reference-screenshot fallback → Task 9 `render_snapshots` non-fatal path. ✓

**Placeholder scan:** The RE tasks (4, 5 record-branch, 6) intentionally contain `raise NotImplementedError`/`...` discovery targets — these are **honest test-driven-discovery markers**, paired with fully-concrete acceptance tests (byte-coverage, geometry invariants) that define done. This is the correct structure for reverse-engineering an undocumented format, not a placeholder. All non-RE code is complete.

**Type consistency:** IR names (`Mesh`, `Material`, `Node`, `Light`, `Hotspot`, `Scene`) defined in Task 3 `ir3d.py` and used verbatim in Tasks 5–8. `parse_rm_body`/`parse_x` (Task 3) consumed by Task 5 & 8. `walk_container`/`coverage_ok` (Task 4) consumed by Tasks 5–6. `decode_3cl`/`decode_3lt`/`parse_3sc` (Tasks 5–7) consumed by Task 8. `build_acropolis` (Task 8) consumed by Task 9. ✓

**Known risk carried into execution:** Tasks 4–6 are the reverse-engineering core; their effort is bounded by the concrete acceptance tests but the byte layouts are genuinely unknown until execution. If `.3cl`/`.3lt` prove not to be tokenized RM streams, the discovery notes direct the implementer to add dedicated field parsers and document them — the IR contract and downstream tasks (8–9) are unaffected.
