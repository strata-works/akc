"""Reader for DirectX Retained-Mode .x files and RM template token streams.

Reference: the public DirectX .x file format plus ground-truth template
field layouts mined from ACTX3DX3.OCX (see
docs/formats/3dvt-ocx-reference.md) and verified against the real binary
token stream in Encarta's `/acr.x` (see docs/formats/3dvt-format.md, "## .x
usage"). Binary bodies are a stream of 16-bit little-endian tokens. Only the
subset actually exercised by the Encarta tours is implemented; unrecognized
record templates are skipped by walking their brace block.

Key finding from the real `acr.x` bytes (differs from the naive "bare DWORD"
reading of the public spec): every RM data-object's field list is optimized
by the exporter into whole TOKEN_INTEGER_LIST / TOKEN_FLOAT_LIST blocks
rather than individual TOKEN_INTEGER / TOKEN_FLOAT_LIST-per-field tokens.
Concretely:

- `Header`: one INTEGER_LIST of 3 values (major, minor, flags).
- `Material`: a template NAME is always followed by an *instance* NAME
  (`Material A_foo { ... }`), then one FLOAT_LIST of 11 floats (4 diffuse +
  1 power + 3 specular + 3 emissive), optionally followed by a nested
  `TextureFilename { STRING; }` child.
- `Mesh`: template NAME + instance NAME, then one INTEGER_LIST of 1 value
  (nVertices), one FLOAT_LIST of 3*nVertices floats, then a *single*
  INTEGER_LIST containing the whole face table packed as
  `[nFaces, (count, idx*count)*nFaces]` — not nFaces separate reads.
- `MeshNormals` / `MeshTextureCoords`: same shape as `Mesh` (count list,
  float list, [face list for normals]).
- `MeshMaterialList`: one INTEGER_LIST of `[nMaterials, nFaceIndexes,
  faceIndexes...]`, followed by `nMaterials` material *references* —
  `OBRACE NAME(existing top-level Material's instance name) CBRACE` — not
  inline `Material { ... }` blocks. All materials in `acr.x` are declared
  once at file scope before any `Mesh`, and every `MeshMaterialList` in this
  file references them by name only.
- No `Frame`/`FrameTransformMatrix` nesting, `MeshVertexColors`,
  `ProgressiveMesh`, or `MeshFaceWraps` appear in `acr.x`; meshes are
  top-level siblings of the file-scope `Material` list.
"""
from __future__ import annotations

import struct

from .ir3d import Material, Mesh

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

    def eof(self) -> bool:
        return self.p >= len(self.b)

    def tok(self) -> int:
        v = struct.unpack_from("<H", self.b, self.p)[0]
        self.p += 2
        return v

    def dword(self) -> int:
        v = struct.unpack_from("<I", self.b, self.p)[0]
        self.p += 4
        return v

    def floats(self, n: int) -> list[float]:
        if self.float_size == 64:
            vals = struct.unpack_from("<%dd" % n, self.b, self.p)
            self.p += 8 * n
        else:
            vals = struct.unpack_from("<%df" % n, self.b, self.p)
            self.p += 4 * n
        return list(vals)

    def name(self) -> str:
        # TOKEN_NAME's own token id already consumed by caller; [len][bytes] follow.
        n = self.dword()
        s = self.b[self.p:self.p + n].decode("latin1")
        self.p += n
        return s

    def string(self) -> str:
        # TOKEN_STRING's own token id already consumed; [len][bytes][terminator token].
        n = self.dword()
        s = self.b[self.p:self.p + n].decode("latin1")
        self.p += n
        self.tok()  # separator/terminator token (e.g. SEMICOLON), discarded
        return s

    def integer_list(self) -> list[int]:
        n = self.dword()
        vals = struct.unpack_from("<%dI" % n, self.b, self.p)
        self.p += 4 * n
        return list(vals)

    def float_list(self) -> list[float]:
        n = self.dword()
        return self.floats(n)

    def expect_integer_list(self) -> list[int]:
        """Consume a TOKEN_INTEGER_LIST token + its payload, returning the ints."""
        t = self.tok()
        if t != TOK_INTEGER_LIST:
            raise ValueError(f"expected INTEGER_LIST at offset {self.p}, got token {t}")
        return self.integer_list()

    def expect_integer_list_after(self, expected_count: int) -> list[int]:
        """Like `expect_integer_list`, asserting the list has `expected_count` values."""
        vals = self.expect_integer_list()
        if len(vals) != expected_count:
            raise ValueError(f"expected INTEGER_LIST of {expected_count} values, got {len(vals)}")
        return vals

    def expect_float_list(self) -> list[float]:
        """Consume a TOKEN_FLOAT_LIST token + its payload, returning the floats."""
        t = self.tok()
        if t != TOK_FLOAT_LIST:
            raise ValueError(f"expected FLOAT_LIST at offset {self.p}, got token {t}")
        return self.float_list()


def parse_rm_body(body: bytes, float_size: int = 32) -> list[Mesh]:
    """Parse a headerless RM token stream into a flat list of meshes.

    Reused by the `.3cl` chunk-payload reader (Task 5), which embeds the
    same RM template records without the outer `xof ...` file header.
    """
    r = _Reader(body, float_size)
    meshes: list[Mesh] = []
    materials_by_name: dict[str, Material] = {}
    while not r.eof():
        t = r.tok()
        if t == TOK_NAME:
            ident = r.name()
            _parse_top_level_record(r, ident, meshes, materials_by_name)
        elif t == TOK_TEMPLATE:
            _skip_braced(r)  # template definitions carry no geometry
        # else: stray standalone token between records — ignore
    return meshes


def _parse_top_level_record(
    r: _Reader,
    ident: str,
    meshes: list[Mesh],
    materials_by_name: dict[str, Material],
) -> None:
    # Data objects are optionally named: TOKEN_NAME(template) [TOKEN_NAME
    # (instance)] [TOKEN_GUID] TOKEN_OBRACE ... TOKEN_CBRACE.
    t = r.tok()
    instance_name = ""
    if t == TOK_NAME:
        instance_name = r.name()
        t = r.tok()
    if t == TOK_GUID:
        r.p += 16
        t = r.tok()
    if t != TOK_OBRACE:
        # Unexpected shape (e.g. a bare reference); nothing to skip safely.
        return
    if ident == "Mesh" or ident == "MeshObject":
        meshes.append(_parse_mesh(r, instance_name, materials_by_name))
    elif ident == "Material":
        mat = _parse_material_body(r, instance_name)
        materials_by_name[mat.name] = mat
    else:
        _skip_to_cbrace(r)


def _skip_braced(r: _Reader) -> None:
    """Consume a standalone OBRACE..CBRACE block (e.g. a top-level TEMPLATE definition)."""
    t = r.tok()
    if t != TOK_OBRACE:
        return
    _skip_to_cbrace(r)


def _skip_to_cbrace(r: _Reader, depth: int = 1) -> None:
    """Consume record contents up to (and including) the closing CBRACE(s).

    Caller has already consumed `depth` opening TOKEN_OBRACE(s) (default 1).
    Used both to skip unrecognized record bodies and to fast-forward past
    the remainder of a partially-parsed record (e.g. an optional trailing
    face-normal-index table this reader doesn't need).
    """
    while not r.eof() and depth > 0:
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
            r.string()
        elif t == TOK_GUID:
            r.p += 16
        elif t == TOK_OBRACE:
            depth += 1
        elif t == TOK_CBRACE:
            depth -= 1


def _parse_mesh(r: _Reader, name: str, materials_by_name: dict[str, Material]) -> Mesh:
    m = Mesh(name=name)
    (nverts,) = r.expect_integer_list_after(1)
    verts = r.expect_float_list()
    if len(verts) != 3 * nverts:
        raise ValueError(f"Mesh {name!r}: expected {3 * nverts} vertex floats, got {len(verts)}")
    m.vertices = [tuple(verts[i:i + 3]) for i in range(0, len(verts), 3)]
    face_ints = r.expect_integer_list()
    m.faces = _unpack_face_table(face_ints)
    _parse_mesh_children(r, m, materials_by_name)
    return m


def _unpack_face_table(vals: list[int]) -> list[list[int]]:
    """Decode a packed `[nFaces, (count, idx*count)*nFaces]` INTEGER_LIST."""
    faces: list[list[int]] = []
    if not vals:
        return faces
    n_faces = vals[0]
    p = 1
    for _ in range(n_faces):
        cnt = vals[p]
        p += 1
        faces.append(list(vals[p:p + cnt]))
        p += cnt
    return faces


def _parse_mesh_children(r: _Reader, m: Mesh, materials_by_name: dict[str, Material]) -> None:
    while not r.eof():
        t = r.tok()
        if t == TOK_CBRACE:
            return
        if t != TOK_NAME:
            continue
        ident = r.name()
        t2 = r.tok()
        child_name = ""
        if t2 == TOK_NAME:
            child_name = r.name()
            t2 = r.tok()
        if t2 == TOK_GUID:
            r.p += 16
            t2 = r.tok()
        if t2 != TOK_OBRACE:
            continue
        if ident == "MeshNormals":
            (nn,) = r.expect_integer_list_after(1)
            f = r.expect_float_list()
            m.normals = [tuple(f[i:i + 3]) for i in range(0, len(f), 3)]
            # Optional trailing face-normal-index table; skip to CBRACE.
            _skip_to_cbrace(r)
        elif ident == "MeshTextureCoords":
            (nc,) = r.expect_integer_list_after(1)
            f = r.expect_float_list()
            m.uvs = [tuple(f[i:i + 2]) for i in range(0, len(f), 2)]
            _skip_to_cbrace(r)
        elif ident == "MeshMaterialList":
            _parse_material_list(r, m, materials_by_name)
        elif ident == "Material":
            # Some exporters embed materials inline rather than referencing
            # a file-scope declaration; support both.
            mat = _parse_material_body(r, child_name)
            m.materials.append(mat)
        else:
            _skip_to_cbrace(r)


def _parse_material_list(r: _Reader, m: Mesh, materials_by_name: dict[str, Material]) -> None:
    header = r.expect_integer_list()
    n_materials = header[0] if header else 0
    n_face_indexes = header[1] if len(header) > 1 else 0
    m.face_material = list(header[2:2 + n_face_indexes])
    for _ in range(n_materials):
        t = r.tok()
        if t == TOK_OBRACE:
            # Material reference by name: OBRACE NAME CBRACE.
            t2 = r.tok()
            if t2 == TOK_NAME:
                ref_name = r.name()
                mat = materials_by_name.get(ref_name, Material(name=ref_name))
                m.materials.append(mat)
                _skip_to_cbrace(r)  # consume trailing CBRACE
            elif t2 == TOK_OBRACE:
                _skip_to_cbrace(r, depth=2)  # unexpected nesting; resync
        elif t == TOK_NAME:
            ident = r.name()
            t2 = r.tok()
            inst = ""
            if t2 == TOK_NAME:
                inst = r.name()
                t2 = r.tok()
            if t2 == TOK_GUID:
                r.p += 16
                t2 = r.tok()
            if ident == "Material" and t2 == TOK_OBRACE:
                mat = _parse_material_body(r, inst)
                materials_by_name.setdefault(mat.name, mat)
                m.materials.append(mat)
            elif t2 == TOK_OBRACE:
                # Unrecognized inline sub-record; resync to its CBRACE.
                _skip_to_cbrace(r)
            # else: t2 was neither OBRACE nor consumable here — nothing
            # left to balance (mirrors _parse_top_level_record's handling
            # of an unexpected non-OBRACE shape).
    _skip_to_cbrace(r)  # close MeshMaterialList


def _parse_material_body(r: _Reader, name: str) -> Material:
    """Parse a `Material { FLOAT_LIST[11]; [TextureFilename {...}] }` body.

    Caller has already consumed the opening TOKEN_OBRACE. The 11 floats are
    faceColor(4) + power(1) + specularColor(3) + emissiveColor(3), matching
    the ColorRGBA/FLOAT/ColorRGB/ColorRGB template layout documented in
    docs/formats/3dvt-ocx-reference.md.
    """
    mat = Material(name=name)
    depth = 1
    while not r.eof() and depth > 0:
        t = r.tok()
        if t == TOK_FLOAT_LIST:
            vals = r.float_list()
            if len(vals) >= 4:
                mat.diffuse = tuple(vals[0:4])
        elif t == TOK_NAME:
            ident = r.name()
            t2 = r.tok()
            if t2 == TOK_GUID:
                r.p += 16
                t2 = r.tok()
            if t2 == TOK_OBRACE:
                if ident == "TextureFilename":
                    t3 = r.tok()
                    if t3 == TOK_STRING:
                        mat.texture = r.string()
                    _skip_to_cbrace(r)
                else:
                    _skip_to_cbrace(r)
        elif t == TOK_STRING:
            r.string()
        elif t == TOK_INTEGER:
            r.dword()
        elif t == TOK_INTEGER_LIST:
            r.integer_list()
        elif t == TOK_GUID:
            r.p += 16
        elif t == TOK_OBRACE:
            depth += 1
        elif t == TOK_CBRACE:
            depth -= 1
    return mat


def parse_x(data: bytes) -> list[Mesh]:
    if data[:4] != b"xof ":
        raise ValueError("not a DirectX .x file")
    fmt = data[8:12]
    fsz = 64 if data[12:16] == b"0064" else 32
    if fmt != b"bin ":
        raise NotImplementedError(f"only binary .x supported, got {fmt!r}")
    return parse_rm_body(data[16:], float_size=fsz)
