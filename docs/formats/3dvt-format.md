# Encarta 3-D Virtual Tour Format Notes

Byte-level format spec for the on-disk formats used by Encarta's 3-D Virtual
Tour ("3DX3") asset family, consolidated from the task-by-task RE notes
produced while implementing the readers in `strata_akc_dump/`. See
[`3dvt-ocx-reference.md`](3dvt-ocx-reference.md) for the ground-truth template
names and field layouts mined statically from `ACTX3DX3.OCX` (strings +
public DirectX `.x` token spec, no disassembly), and
[`3dvt-3cl-loader-re.md`](3dvt-3cl-loader-re.md) for the disassembly-level
trace that pinned down the `.3cl` record grammar (the two documents disagree
in places because the loader-re doc records the investigation's dead ends —
this document reflects only the settled, confirmed conclusions).

**Summary.** A tour is a set of `.EIT` containers, each holding one
self-contained 3-D Virtual Tour: a DirectX `.x` binary mesh (building/temple
geometry), a handful of `.3cl` quantized point clouds (statues, rendered as
colored points, not triangles), a `.3lt` lighting scene (point lights only),
`.3sc` plaintext scripts (hotspots + a couple of scale placements), and
`.3wm` (per-floor "world mesh" geometry — walls/floors/stairs, now fully
decoded as a triangle mesh; see [`## .32d / .3wm`](#32d--3wm)). `.32d`
(2-D overlay/icon layer) also exists in the corpus and is framed enough to
prove byte coverage, but its record body is **not decoded** and **not
consumed** by the emitter — see [`## .32d / .3wm`](#32d--3wm) below for
exactly what is and isn't known.

**The 7-tours discovery.** `CONTENT/WORLD/7015/` is not one tour — it holds
**7 sibling `.EIT` containers** (`04257.EIT`, `05285.EIT`, `05916.EIT`,
`05917.EIT`, `05918.EIT`, `05919.EIT`, `05920.EIT`), **each a completely
different 3-D Virtual Tour**. The `.3lt` per-file node-count table (`## .3lt
scene graph` below) surfaces all 7 short codes at once: `acr` (Acropolis),
`abu` (Abu Simbel), `col` (Colosseum), `per` (Persepolis), `rom` (Rome),
`Azuchi` (Azuchi Castle), and `bea` — six of the seven map cleanly to the
named tours found in prose elsewhere in the design docs/tests; **`bea` does
not obviously match any of those six names and its full tour identity is an
open gap** — flagged here `[I]` rather than guessed, as is the mapping from
each short code to which of the 7 numeric `.EIT` filenames it lives in
(only `04257.EIT` is pinned down, below). This spike decodes **only the
Acropolis tour**, identified as `04257.EIT` because it is the sole container
whose inner-file list includes `/acr.x` (`_find_acropolis_container` in
`quarry/tour3d.py` performs this lookup by content, not by numeric ID); the
other six containers use the same on-disk formats but are not individually
decoded or validated here. Generalizing beyond the Acropolis (if ever
desired) is expected to be near-zero additional RE work — same formats,
same loader — just re-running the same pipeline against a different
container's inner files.

## .x usage

Reader: `strata_akc_dump/dxrm.py` (`parse_x`, `parse_rm_body`). Verified
against the real `/acr.x` from tour 7015 (Acropolis Parthenon), a 2,082,194
byte standard binary DirectX `.x` file (header `xof 0302bin 0032`, i.e.
version 3.2, binary format, 32-bit floats).

The public DirectX `.x` binary token spec allows individual scalar fields to
be encoded as bare `TOKEN_INTEGER` (3) tokens and arrays as `TOKEN_INTEGER_LIST`
(6) / `TOKEN_FLOAT_LIST` (7). In `acr.x`, the exporter consistently prefers
the list-token encoding — **every** array-shaped field, including
single-value "counts" that precede an array, is wrapped in its own
`INTEGER_LIST`/`FLOAT_LIST` record rather than emitted as a bare `DWORD`/
`FLOAT`. Concretely, per template:

- **`Header`**: body is a single `INTEGER_LIST` of exactly 3 values
  (`major`, `minor`, `flags`) — not 3 separate `TOKEN_INTEGER` reads.
  Observed: `(1, 0, 0)`.

- **`Material`**: the template `NAME` token is always immediately followed
  by a second `NAME` token carrying the *instance* name (i.e. binary `.x`
  still emits `Material <instance-name> { ... }` the same way text-mode `.x`
  would print it), then optionally a `GUID`, then `OBRACE`. The body is a
  single `FLOAT_LIST` of exactly 11 floats: `faceColor.rgba(4)`, `power(1)`,
  `specularColor.rgb(3)`, `emissiveColor.rgb(3)` — matching the
  `ColorRGBA`/`FLOAT`/`ColorRGB`/`ColorRGB` layout in
  `3dvt-ocx-reference.md`. An optional nested `TextureFilename { STRING; }`
  child follows (see below). All materials referenced by meshes in `acr.x`
  are declared once, up front, as top-level records before any `Mesh`
  record — there is no inline `Material { ... }` definition nested inside a
  mesh's `MeshMaterialList` anywhere in this file (the reader supports that
  shape too, defensively, for other `.x`/`.3cl` sources that might use it).

- **`TextureFilename`**: `NAME("TextureFilename") OBRACE STRING(filename)
  SEMICOLON CBRACE`. The string's own terminator token (a `SEMICOLON`) is
  part of the `TOKEN_STRING` record itself and must be consumed along with
  the string bytes.

- **`Mesh`**: `NAME("Mesh") NAME(instance-name) OBRACE`, then:
  1. `INTEGER_LIST` of exactly 1 value = `nVertices`.
  2. `FLOAT_LIST` of exactly `3 * nVertices` floats (vertex xyz, flattened).
  3. A **single** `INTEGER_LIST` encoding the *entire* face table packed as
     `[nFaces, (faceVertexCount, faceVertexIndices[faceVertexCount])
     for each face]` — i.e. `MeshFace` records are not separate RM data
     objects with their own tokens; they are flattened into one list whose
     length is `1 + sum(1 + count_i for each face i)`. Observed first mesh:
     `nVertices=16`, 4 faces, face-list `count=21` matching
     `1 + 4*(1+4) = 21` exactly (all 4 faces are quads here).
  4. Zero or more nested child records (`MeshNormals`, `MeshTextureCoords`,
     `MeshMaterialList`) before the closing `CBRACE`. No `Frame`/
     `FrameTransformMatrix` wrapper, `MeshVertexColors`, `ProgressiveMesh`,
     or `MeshFaceWraps` records appear anywhere in `acr.x` — every `Mesh` is
     a direct top-level sibling of the file-scope `Material` list, and the
     reader does not need to implement those templates for this file (it
     still resolves `Mesh`/`MeshObject` interchangeably per the OCX ground
     truth, and gracefully skips any template it doesn't recognize).

- **`MeshNormals`**: same shape as `Mesh`'s vertex block — `INTEGER_LIST[1]`
  = `nNormals`, then `FLOAT_LIST` of `3 * nNormals` floats — followed by an
  optional trailing per-face normal-index table (another `INTEGER_LIST`,
  same packed-face-table shape as `Mesh`'s face list) which this reader
  intentionally does not decode (the IR's `Mesh.normals` is a flat vertex
  normal list; per-face-vertex normal indices are not part of the IR
  contract) — it is skipped by scanning to the record's closing `CBRACE`.

- **`MeshTextureCoords`**: `INTEGER_LIST[1]` = `nTextureCoords`, then
  `FLOAT_LIST` of `2 * nTextureCoords` floats (u, v pairs).

- **`MeshMaterialList`**: one `INTEGER_LIST` of `[nMaterials, nFaceIndexes,
  faceIndexes[nFaceIndexes]...]`, followed by `nMaterials` material
  *references*, each shaped `OBRACE NAME(existing top-level Material
  instance name) CBRACE` — a reference into the file-scope material table
  by name, not an inline `Material { ... }` body. Observed: `nMaterials=1`,
  `nFaceIndexes=1` even on meshes with dozens of faces — this exporter
  collapses a single per-mesh material assignment into a 1-element face
  index list rather than one entry per face. **Not every reference resolves
  to a declared top-level `Material`**: 12 of 1542 meshes reference
  synthetic/default names like `Material_4` that have no matching top-level
  `Material <name> { ... }` declaration anywhere in the file (verified: the
  literal byte pattern `Material_4` appears exactly where referenced and
  nowhere as a top-level declaration). This looks like exporter-side
  leftover/orphaned material slots rather than a parser bug; the reader
  treats an unresolved reference as a `Material` with only `name` populated
  (default white diffuse, no texture) rather than raising, since the IR
  contract only requires `mat.name` to be truthy.

## Parsing algorithm notes (`dxrm.py`)

- The reader is a hand-rolled recursive-descent walk over the flat token
  stream (`_Reader` wraps a `bytes` buffer + cursor). There is no separate
  tokenizer pass; each RM template handler consumes exactly the tokens it
  expects and calls `_skip_to_cbrace()` to fast-forward past any trailing
  sub-records it doesn't need to interpret (e.g. `MeshNormals`' optional
  face-normal-index table).
- `_skip_to_cbrace(r, depth=1)` is the single generic "skip a balanced brace
  region" primitive, reused both for unrecognized top-level templates (e.g.
  a `TOKEN_TEMPLATE` definition block) and for fast-forwarding past parts of
  a record this reader has already extracted the fields it needs from.
- `parse_rm_body(body, float_size=32)` is deliberately separated from
  `parse_x(data)` (which just validates/strips the 16-byte `xof ` header and
  picks `float_size` from the `0064`/`0032` marker) so that Task 5's `.3cl`
  chunk-payload reader can feed a headerless RM token stream straight into
  the same template-parsing logic.

## Validation

`tests/test_dxrm.py::test_parses_meshes_with_valid_geometry` is the hard
gate: it requires `parse_x(acr_x)` to yield at least one mesh with nonempty
vertices and faces, every face index within the vertex table bounds, and at
least one mesh with a named material. Against the full `/acr.x` (not just
the largest mesh), the invariants hold across all parsed meshes:

- 1,542 meshes parsed, 40,777 total vertices, 20,059 total faces.
- Largest mesh (`athene`): 1,694 vertices, 2,373 faces.
- 88 distinct named materials referenced across all meshes.
- Zero out-of-range face indices across every mesh (not just the largest).

## 3DX3 container framing

`strata_akc_dump/threedvt.py` (`walk_container`) walks the three proprietary
tour formats into a list of `Chunk(kind, start, end, raw)` whose `[start,end)`
spans tile the whole file with no gaps or overlaps (verified by
`coverage_ok`). This decodes **container framing only** — every byte is
assigned to a region and classified as `record` / `bmp` / `zlib` / `trailer`;
geometry is not yet interpreted.

`kind` is one of `{"record", "bmp", "zlib", "trailer"}`. Despite the earlier
probe notes, **no genuine embedded zlib streams or BMP images exist in this
corpus**: every candidate `78 9c` byte pair fails the zlib FCHECK/CMF
validation and every `BM` fails BITMAPFILEHEADER validation (they are
incidental byte coincidences inside float/geometry data). `walk_container`
validates both (`_find_zlib` checks `(CMF*256+FLG) % 31 == 0` and deflate CM;
`_find_bmp` checks reserved==0 + known DIB header size + `dataOffset < size`),
so the `bmp`/`zlib` kinds are supported but unused in practice.

All three families share a leading version DWORD (little-endian): `3` for
every file except the older `wordcld.3cl` point cloud, which is `2`. The
family is dispatched on the DWORD at offset 4.

### `.3cl` — "3DX3 Save Cloud" (fully framed, validated)

```text
offset  size            field
0       u32             version (2 or 3)
4       u32             count   (number of 16-byte records)
8       count * 16      record block (fixed 16-byte records)
8+16n   u32 (optional)  trailer DWORD  (present iff bytes remain)
```

`8 + count*16` lands exactly on EOF (`wordcld.3cl`, count=31425, no trailer)
or leaves exactly one trailing 4-byte DWORD (all other `.3cl`). This model
was validated to tile **every** `.3cl` in the tour byte-for-byte. The 16-byte
record's internal field layout (an id/type/payload tuple — cf. the recurring
`type` word and the OCX `Process*` order) is left to the geometry task; here
the record *block* is emitted as one `record` chunk and the trailing DWORD as
a `trailer` chunk.

Per-file: `nike.3cl` count=7378 (+4 trailer); `carytid.3cl` 86931 (+4);
`cartidm.3cl` 86971 (+4); `chariot.3cl` 124867 (+4); `brzath.3cl` 185678 (+4);
`floral.3cl` 6300 (+4); `wordcld.3cl` 31425 (v2, no trailer).

## .3cl geometry

Cracked in sub-task 5b, confirmed by disassembling the OCX loader (conversion
loop `0x100198ca`, bbox loop `0x1001f9c0` — see `3dvt-3cl-loader-re.md`) **and**
validated empirically against decoded bytes. Legend: **[C]** confirmed by
disasm + bytes, **[I]** inferred.

**Verdict — POINTS, not a mesh. [C]** `.3cl` encodes a *quantized, colored point
cloud* ("Save **Cloud**"). There are **no faces and no vertex indices** anywhere
in the file: the framing `8 + count*16 + 4 == filelen` tiles exactly, leaving no
room for an index array, and no OCX code path reads a face list out of the `.3cl`
record buffer (the Mesh/MeshFace machinery is the *sibling* DXFILE `.x` path,
§ `3dvt-3cl-loader-re.md`). `decode_3cl_prototype.py` reports `face_count == 0`.

**Record grammar — one 16-byte record = one point. [C]**

```text
off  size     field
0    int16    X   (signed quantized coordinate)
2    int16    Y   (signed; always >= 1 — the up / height axis)
4    int16    Z   (signed quantized coordinate)
6    int16    0   (padding; all-zero across every file)
8    float32  per-point angle in [0,360) — normal azimuth / orientation [I]
12   uint16   RGB565 color  (r5 g6 b5)
14   uint16   0   (padding; all-zero)
```

Confirmed by the loader: the conversion loop reads `movsx word` at record
offsets 0/2/4 and `fild`s each to float (the three coordinate axes), copies the
dword at +8 verbatim, and copies the word at +12 verbatim (color). The bbox
loop `0x1001f9c0` walks the same buffer with a 16-byte stride reading a `word`
coordinate and min/max-ing it (`fild`/`fcomp`) — independently confirming both
the 16-byte stride and the int16-coordinate interpretation.

**Dequantization — scale = 1.0 (identity), offset = 0. [C for geometry path / [I] for world scale]**
The geometry loader `fild`s the int16 axes to float with **no multiply**: the
stored integers *are* the model-space coordinates. (The `fmul 0x100fc264`
= `524288.0` = 2^19 at `0x10019927` is a *secondary* re-quantization into an
internal fixed-point integer buffer via `_ftol` `0x100c2ba8`, not a display
scale.) Any real-world size/placement is applied later from the sibling `.3sc`
scene transform, not from `.3cl`. So coordinates are reported in raw quantized
units; the model→world scale factor lives outside the `.3cl` and is **[I]**.

**Color — RGB565 at record offset 12. [C]** e.g. `carytid` record 0
`0x31a6 → (49,53,49)` marble gray. Whole-cloud averages are physically
sensible: caryatid `(85,84,82)` gray marble, nike `(142,140,142)` lighter
marble, chariot `(104,92,70)` bronze/brown.

**Field at offset 8 (float32 angle). [I]** Uniformly distributed in `[0,360)`
with mean ~180 across all files (caryatid/nike/chariot). Copied verbatim by the
loader alongside the point; most consistent with a per-point normal *azimuth*
(orientation for splat/lighting), not a coordinate. Exact meaning unconfirmed.

**Empirical validation. [C]** Decoding X/Y/Z as int16 yields bounded,
object-plausible clouds: caryatid `X[-45,42] Y[1,285] Z[-51,35]` (tall narrow
column figure), nike `X[-34,28] Y[1,82] Z[-8,29]` (small), chariot
`X[-79,77] Y[1,117] Z[-213,45]` (elongated in Z). A coarse X–Y occupancy
projection of `carytid.3cl` renders a clear anthropomorphic silhouette (head/
capital, shoulders, draped body column) — a caryatid, exactly as expected.

**Production decoder (sub-task 5c). [C]** `threedvt.decode_3cl(data: bytes) ->
list[ir3d.Mesh]` implements the grammar above directly on the extracted inner
bytes (no filesystem path required) and returns a single-element list holding
one point-cloud `Mesh`: `vertices` are `(float(x), float(y), float(z))` per
record (identity scale, per the dequantization note above), `faces` is always
`[]`, and `colors` holds one `(r, g, b)` 0–255 tuple per vertex unpacked from
the record's RGB565 field. The offset-8 float32 azimuth angle is intentionally
dropped from the IR (unused downstream; see `## What remains` in the 5b
report). This establishes the IR convention: a `Mesh` with non-empty
`vertices` and empty `faces` is a point cloud, with `colors[i]` corresponding
to `vertices[i]`.

### `.3wm` container framing (header + prefix framed; body opaque)

See [`## .32d / .3wm`](#32d--3wm) below for the full byte layout and current
status. In short: the 32-byte header (version + bounding box + subobject
count) is framed everywhere, and a minority of files additionally frame a
leading run of fixed-stride vertex records; the remaining geometry body is
opaque and not consumed downstream.

### `.3lt` container framing (header framed; body opaque at the framing layer)

```text
offset  size   field
0       u32    version (3)
4       u32    node count  (71–299 across the corpus)
8       ...    scene body: light records (see `## .3lt scene graph` below)
```

At the container-framing layer (Task 4, before the record grammar was
decoded) the header (8 bytes) is emitted as a `record` chunk and the scene
body as one opaque `record` chunk. Task 6 (below) subsequently decoded the
body's per-record grammar byte-for-byte — `.3lt` is now fully understood as a
**lighting-only** scene graph (point lights, not general meshes/transforms);
see `## .3lt scene graph` for the confirmed record layout.

### Family dispatch

`walk_container` tests the `.3cl` record-count model first (offset-4 DWORD
`count` with `8 + count*16` landing at EOF or leaving a ≤4-byte tail). If that
fails, a small offset-4 DWORD (`< 4096`) is a `.3lt` node count; a large one
is the low DWORD of the `.3wm` bounding-box floats. Unknown/truncated inputs
(or a version not in `{2,3}`) fall back to a single opaque `record` chunk so
coverage stays honest.

## .3lt scene graph

Decoded in Task 6 by `threedvt.decode_3lt(data) -> (list[ir3d.Node],
list[ir3d.Light])`. `.3lt` is the whole-tour **lighting** scene emitted by the
OCX's `LIGHTS.LOAD(...3lt)` path (the format string `.3lt)` lives at OCX VA
`0x10115d09`, inside the composite log literal
`... .3wm) WALKMAP.LOAD( .3lt) LIGHTS.LOAD( .32d) 2D.LOAD(`; the loader
orchestrator that pushes `LIGHTS.LOAD(` at `0x10044dae` is a high-level scene
loader, not the per-record parser). The file is:

```text
offset  size                       field
0       u32                        version (3)
4       u32                        node_count  (71-299 across the corpus)
8       node_count * light record  scene body
```

Each **light record** is a serialized C++ object (its interior holds embedded
per-node mesh/geometry and heap-serialized pointer fields that are irrelevant
to placement — Task 8 links meshes by name). Its stable, self-delimiting
*tail*, verified byte-for-byte, is:

```text
off   size      field
-20   float32   position X
-16   float32   position Y
-12   float32   position Z
-8    float32   range / intensity  (D3D-light Range: ~0.5 torch, ~100-1300
                                    fill, 10000 sun)
-4    u8        color R
-3    u8        color G
-2    u8        color B
-1    u8        color A  (always 0xff)
 0    char[]    node name, NUL-terminated  (e.g. "_TORCH4", "_SUN", "sun_0",
                                            "fill_8", "Untitled_3")
```

(offsets relative to the start of the name string). Records are located by
their name token — a printable identifier `[A-Za-z_][A-Za-z0-9_ ]{1,63}\x00`
whose immediately preceding byte is the `0xff` color-alpha — and the four
float32s + RGBA are read backwards from the name start. This discriminator
recovers **exactly `node_count` records on every `.3lt` in the corpus**
(acr=71, abu=128, bea=228, col=299, per=80, rom=105, Azuchi=203 — all equal to
their header `node_count`), with all positions finite. The `0xff` alpha + a
finite-position guard reject incidental name-like byte runs inside the embedded
geometry.

The color semantics confirm these are lights: `_SUN*` records are white
`(255,255,255)` with a huge range (`rom.3lt` sun range = 10000), `_TORCH*`
records are warm/dim (`acr.3lt` torch `_TORCH4` = `(1,30,83)`, range 0.53).

**IR mapping.** Every record yields both:
- an `ir3d.Node(name, transform, mesh=None)` — `transform` is a column-major
  4x4 with identity basis and `(x, y, z)` in the translation column (the record
  stores a light *position* + range, not an orientation basis, so rotation/scale
  are identity); `mesh=None` because `.3lt` is placement-only.
- an `ir3d.Light(name, kind="point", position=(x,y,z), color=(r,g,b))`.

Lights are cleanly separable — in fact **every** `.3lt` record *is* a light, so
`len(nodes) == len(lights) == node_count`. The 4th float (range/intensity) and
alpha are not carried into the IR `Light` (the IR `Light.color` is RGB only);
they are documented here for completeness.

### Coverage results

`tests/test_threedvt_framing.py::test_full_byte_coverage` passes for all 45
proprietary entries (`.3cl`/`.3lt`/`.3wm`) across the tour EIT containers:
every file's chunks tile `[0, len)` with zero uncovered bytes. `.3cl` framing
is genuine and complete; at the container-framing layer, `.3wm`/`.3lt`
framing is genuine at the header (and, for `.3wm`, the vertex-record prefix)
with the remaining geometry body classified as opaque `record` data — that
framing-layer chunker (`walk_container`/`_walk_3wm`) is unchanged. `.3wm`'s
actual geometry, however, **has** since been decoded byte-precisely by
`threedvt.decode_3wm` (tasks P2-A1/P2-A2; see [`## .32d /
.3wm`](#32d--3wm)) — the "opaque body" framing above only describes the
earlier coverage-proving pass, not the current state of `.3wm` decoding.

## .3sc DSL

Unlike `.3cl`/`.3wm`/`.3lt`, `.3sc` is **plaintext**, not a binary format —
parsing it (Task 7) is straightforward DSL parsing, not reverse-engineering.
Files are padded with runs of the `0x27` (`'`) byte around the ASCII content
(e.g. `setText.3sc` opens with 33 `'` bytes, then `Athena Parthenos\r\n...`);
`threedvt._strip_padding` removes every `'` byte before parsing (safe because
none of the DSL's own values contain a literal apostrophe in the corpus).

`.3sc` carries a line-oriented `KEY=value` assignment DSL. **Two assignment
styles coexist** in the corpus and a parser must handle both:

- **Semicolon-terminated**, often several per physical line — used for
  hotspot/label properties (`setText.3sc`, `lhfuncs.3sc`):
  ```text
  2D._H26.TEXT=^Coloring the Sculptures^;2D._H26.ANCHORPOINT=0.422562,1.442125,3.977404,183.640060;2D._H26.ANCHORED=1;2D._H26.icon=6;2d._H26.MACRO.MOUSEUP=SCRIPT.EVENT(HotSpotClicked:hotSpotID=701504853);
  ```
- **Bare newline-terminated**, one assignment per physical line, **no
  trailing `;`** — used for scene setup (`statues.3sc`, `lights.3sc`,
  `load.3sc`):
  ```text
  3d.n_00statue.cloudscaled=cartidm.3cl,0.88
  LIGHTS._TORCH1.FLICKER=.1
  ```
  Free-text comment/title lines with no `=` also appear standalone (e.g. a
  bare `Athena Parthenos` line before a `2D._H26...` group, or `this line
  loads bronze athena` in `statues.3sc`); these simply don't match the
  assignment grammar and are ignored.

**Grammar** implemented as `_ASSIGN = re.compile(r"([A-Za-z0-9_.]+)\s*=\s*(\^[^^]*\^|[^;\r\n]*)[;]?")`:
a dotted `KEY`, `=`, then either a `^...^`-delimited string (may contain
spaces/punctuation/commas) or a bare run of non-terminator characters,
terminated by whichever comes first: `;` or end-of-line. **This differs from
an earlier draft that required a literal `;` terminator** — that version's
`[^;]*` greedily matched across newlines for the bare-line style, merging a
`CLOUDSCALED=...` assignment with several unrelated following lines into one
garbage "value". Terminating at end-of-line as well as `;` fixes this and
was verified against the real `statues.3sc`/`lights.3sc`/`load.3sc` bytes
(`tests/test_threedvt_3sc.py::test_statues_3sc_assignments_are_newline_terminated_not_semicolon`).

Key names are matched case-insensitively where it matters (`2D._H26.TEXT` vs.
`2d._H26.MACRO.MOUSEUP` both appear in the same file for the same hotspot).

**Hotspot grouping.** Keys of the form `2D._<id>.<LEAF>` (case-insensitive on
the `2D` segment, hotspot id always `_`-prefixed, e.g. `_H26`, `_L17`) are
grouped by `<id>` into an `ir3d.Hotspot`:

| DSL leaf | `Hotspot` field | notes |
|---|---|---|
| `TEXT=^...^` | `text` | label/tooltip string, `^`-delimited |
| `ANCHORPOINT=x,y,z,angle` | `anchor` | 4 comma-separated floats; hotspots with no `ANCHORPOINT` keep the default `(0.0, 0.0, 0.0, 0.0)` |
| `ICON=n` / `icon=n` | `icon` | small int (e.g. `6`); `None` if absent/non-numeric |
| `MACRO.<EVENT>=...` | `macros[<EVENT>]` | e.g. `macros["MOUSEUP"] == "SCRIPT.EVENT(HotSpotClicked:hotSpotID=701504853)"` |
| `ANCHORED=1` | *(unused)* | present on every anchored hotspot; not carried into the IR (redundant with a non-default `anchor`) |

Keys outside the `2D._<id>.*` shape (e.g. `3D.Cloud05.NOILLUMINATION=1`,
`3d.n_00statue.sprite=1` in `geo.3sc`/`statues.3sc`) are **not** grouped into
hotspots — they're scene/object flags, out of scope for `ir3d.Hotspot`, but
still returned verbatim in `raw_assignments` for later tasks.

`threedvt.parse_3sc(data: bytes) -> dict` returns:

```python
{
    "hotspots": list[ir3d.Hotspot],
    "raw_assignments": list[tuple[str, str]],  # every KEY=value pair, in file order
    "placements": list[dict],                   # see below; usually []
}
```

### Placement/scale bonus: `CLOUDSCALED` in `statues.3sc`

`statues.3sc` (loaded via `SCENE.LOAD(statues.3sc)` from `load.3sc`) contains
the model→world **scale factor** for `.3cl` point clouds that Task 5b/8 need
to place statues into the scene, in exactly this shape:

```text
3d.n_00statue.cloudscaled=cartidm.3cl,0.88
3d.statue_plan02.cloudscaled=brzath.3cl,.65
3d.statue_plan04.cloudscaled=nike.3cl,0.35
```

i.e. `<node>.CLOUDSCALED=<cloud_file>.3cl,<scale>` — the named scene node
loads the given `.3cl` cloud file and uniformly scales it by `<scale>`
(floats like `.65`, missing the leading `0`, parse fine with `float()`).
`parse_3sc` recognizes any `*.CLOUDSCALED=<name>.3cl,<scale>` assignment and
returns it under `"placements"` as `{"node": ..., "cloud": ..., "scale":
...}`, e.g. `{"node": "3d.n_00statue", "cloud": "cartidm.3cl", "scale":
0.88}`. This is the *scale* half of Task 8's model→world placement; the
node's *position* still comes from elsewhere (`.3wm`/`.3lt` or the `.3sc`
object's own transform, not yet located) — only the scale factor was
"trivially evident" here per the Task 7 brief, so nothing further is
inferred. Every other `.3sc` file in the corpus yields an empty
`"placements"` list.

### Coverage results

`parse_3sc` was run over every `.3sc` file in tour 7015 without error
(`tests/test_threedvt_3sc.py::test_parses_all_3sc_files_without_error`):

| file | hotspots | raw_assignments | placements |
|---|---:|---:|---:|
| `geo.3sc` | 0 | 133 | 0 |
| `lhfuncs.3sc` | 62 | 123 | 0 |
| `lights.3sc` | 0 | 19 | 0 |
| `load.3sc` | 1 | 35 | 0 |
| `setText.3sc` | 45 | 187 | 0 |
| `statues.3sc` | 0 | 44 | 14 |

`setText.3sc`'s 45 hotspots are the per-statue/room labels and clickable
hotspot markers for the Acropolis tour (e.g. `_H26` = "Coloring the
Sculptures", `_L17` = "Athena Parthenos"). `load.3sc`'s single hotspot
(`_dot`, no text/anchor) comes from a bare `2D._dot.VISIBLE=0;` visibility
toggle — grouping still succeeds with all-default fields, demonstrating the
"missing keys are handled gracefully" requirement.

## .32d / .3wm

`.32d` remains framed-only (see below) but `.3wm` was fully cracked in tasks
P2-A1/P2-A2: it is a **decoded, production geometry format**
(`threedvt.decode_3wm`), not just byte-framed. `quarry/tour3d.build_acropolis`
still only reads `.x`/`.3cl`/`.3lt`/`.3sc` for the Acropolis-only spike, but
the `.3wm` decoder below is generalized and exercised against real files from
all 7 tours (see `strata_akc_dump/tour_fixtures.py`, containers
`04257/05285/05916/05917/05918/05919/05920`).

### `.3wm` — "3DX3 World Mesh" **[C] — fully decoded (inline float32 polygon soup)**

`.3wm` holds the building geometry (walls/floors/stairs) for a single
floor/level/stair of a tour; a tour has several `.3wm` files. Unlike `.3cl`
(16-bit quantized point cloud), `.3wm` vertices are **raw IEEE-754 float32
XYZ in world units — there is no dequantization**. The header bbox is the
*global tour* bounding box (identical across every floor of one tour, used
for whole-scene culling/placement), not a per-file quant range.

```text
offset  size          field
0       u32           version (== 3 for every tour file)
4       6 * float32   world bbox: minX,minY,minZ, maxX,maxY,maxZ (whole-tour
                       cull box, NOT a per-file dequant range)
28      u32           total_count  (record/group count; not needed to parse)
32      u32           n?           small (2 or 3); role unconfirmed [I]
36      u16           nfaces_s1    polygon count of section 1
38      ...           <section-1 polygon soup>
```

**Polygon soup — the geometry [C].** Each polygon record is:

```text
u16               nverts        (3 or 4 in practice)
nverts * 3 * f32  XYZ           inline vertex positions, raw float world units
```

i.e. `2 + nverts*12` bytes, tightly packed (2-byte aligned, not 4-byte).
Polygons are planar convex quads/tris (verified: 119/120 of `Floor5`'s quads
and 807/807 of `abu`'s recovered quads sit within 0.05 units of their own
plane) — each fan-triangulates trivially as `(0, k, k+1)`. Vertices are
per-polygon (not shared/indexed in the source file).

**Two on-disk variants of the same soup:**

- **EXACT** (`mode="exact"`, 17/28 corpus files — all Azuchi floors/stairs,
  most Colosseum/bea levels, `2ndFloor`/`stair1-4` of Rome): `nfaces_s1` at
  offset 36 is `>= 2` and exactly bounds the section-1 polygon list. The
  whole mesh decodes byte-exactly under that count.
- **SEGMENTED** (`mode="scan"`, 11/28 files — `abu.3wm`, `acr.3wm`, `per.3wm`,
  `stadium3.3wm`, `1stFloor.3wm`, `3rdFloor.3wm`, `level3.3wm`,
  `Floor2/4.3wm`, `Stair2/3/4/5/6/7.3wm`): `nfaces_s1 == 1`. The same float
  soup exists but is split into many runs, each preceded by a variable-length
  attribute table (observed to start with incrementing `u16` ids like
  `4a 00 4c 00 4e 00 51 00 ...` but continuing into dense bitpacked bytes with
  no fixed stride — a per-run polygon-count/material table, contents not
  fully decoded). A single header count does not bound the soup, so
  `decode_3wm` falls back to a **bbox-clipped greedy scan**: walk the file
  matching `[u16 nv in {3,4}][nv*3 f32]` records and keep only polygons whose
  every vertex lies inside the header world bbox (+2% margin). This recovers
  the bulk of the mesh (807/807 of `abu`'s recovered quads verified planar)
  but is heuristic — a small fraction of table bytes can coincidentally
  masquerade as tiny in-bbox polygons. **Walking the attribute tables exactly
  was attempted (timeboxed) in P2-A2 and did not resolve** — the tables are
  not a simple fixed-stride or incrementing-id record; they remain an open
  item for a future task.

**Section 2 — a non-render list (walkmap/edges) [C] framing / [I] meaning.**
After the section-1 soup comes a fixed-stride list: `u32 count` then records
of 6 float32 whose last two components are always `1.0, 0.0`. OCX
load-diagnostic strings adjacent to the loader (`WALKMAP.LOAD(`,
`LIGHTS.LOAD(`, `SCENE.DRAW`) suggest this is a walkmap/collision or edge
list, not render geometry. `decode_3wm` does not emit it.

**No embedded textures / no zlib [C].** Candidate `BM` / `78 9c` byte
sequences inside `.3wm` all fail BMP-header / zlib-stream validation —
coincidental bytes in the attribute-table data, not real images. Texturing
(if any) comes from the tour's `.x` file, as with `.3cl`.

**Production decoder.** `threedvt.decode_3wm(data: bytes) -> tuple[ir3d.Mesh,
str]` implements the grammar above: it tries the EXACT header-bounded decode
first, falling back to the SEGMENTED bbox-clipped scan when `nfaces_s1 < 2`
or the header count doesn't cleanly tile the section. Returns
`(mesh, mode)` where `mode` is `"exact"` or `"scan"`. `mesh.vertices` holds
every polygon's corners concatenated (per-polygon, not deduplicated);
`mesh.faces` holds fan-triangulated `(i, j, k)` index triples into
`vertices`; `mesh.colors`/`normals`/`uvs` are always empty (none of these
exist in `.3wm`). Raises `ValueError` on a too-short buffer, a version other
than 3, or a non-finite decoded vertex. See `tests/test_threedvt_3wm.py` for
per-file invariants (index-in-range, finite vertices, header-bbox
containment) verified against real files spanning all 7 tour containers.

### `.32d` — "3DX3 2-D Layer" **[I] — no reader exists**

There is **no `.32d` reader anywhere in this codebase** (`strata_akc_dump/`
has no `.32d` parsing code, and `quarry/tour3d.py` never opens a `.32d`
file). The Acropolis container has exactly 2 `.32d` files, `begin.32d` and
`lh.32d`; `lh.32d` contains an embedded Windows build-path string
`...\3DVT\Acropolis\working\3DVTicon.bmp` (confirming the "3DVT" = "3-D
Virtual Tour" expansion and hinting at an icon-strip association), but
neither file's binary structure has been parsed. Everything else known about
`.32d` comes from `ACTX3DX3.OCX` ground truth (`3dvt-ocx-reference.md`) plus
one orchestration log string, not from decoding real bytes:

- The OCX's file-dialog filter string names it explicitly: `"3DX3 2DLayer
  (*.32d)|*.32d|All Files (*.*)|*.*||"` — so it is a first-class 3DX3 asset
  family member, on par with `.3cl`/`.3cm`/`.3sc`.
- The composite scene-loader log literal (source of the `.3lt` orchestration
  note above) reads `... .3wm) WALKMAP.LOAD( .3lt) LIGHTS.LOAD( .32d)
  2D.LOAD(...` — i.e. `.32d` is loaded by a `2D.LOAD(...)` call that fires
  *after* `.3wm` (world mesh) and `.3lt` (lights) in the per-tour load
  sequence.
- Combined with the OCX's `"3DX3 IconStrip (*.bmp)|*.bmp"` filter string
  (a sibling dialog entry) and the weak DSL markers `TEXT`/`icon`/`2D` found
  in `.3sc` (e.g. `2D._H26.icon=6`), the working hypothesis **[I]** is that
  `.32d` holds 2-D overlay/icon-strip layer definitions — screen-space icons
  and/or annotation layers composited over the 3-D viewport, referenced by
  the `2D._<id>.*` hotspot keys already decoded from `.3sc` (`## .3sc DSL`
  above). This is a naming/orchestration-order inference, **not** a decoded
  byte layout — no magic, header, or record grammar for `.32d` has been
  determined.
- No byte-level framing, magic number, or record structure is documented
  because none has been reverse-engineered. This is intentionally left
  unresolved rather than guessed at with fabricated offsets.

Both `.3wm` full-body geometry and `.32d` are natural next steps if the
Acropolis-only scope of this spike is ever extended (e.g. to render tour
building interiors beyond what `acr.x` covers, or to reproduce the original
2-D hotspot icon overlay visually).
