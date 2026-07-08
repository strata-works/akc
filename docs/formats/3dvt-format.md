# Encarta 3-D Virtual Tour Format Notes

Working notes on the on-disk formats used by Encarta's 3-D Virtual Tour
("3DX3") asset family, built up task-by-task as each reader is implemented.
See `docs/formats/3dvt-ocx-reference.md` for the ground-truth template names
and field layouts mined from `ACTX3DX3.OCX`; this document records how those
templates actually appear in real files, byte-for-byte, as verified by the
readers in `strata_akc_dump/`.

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
