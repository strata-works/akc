"""Decoders for Encarta 3DX3 proprietary tour formats (.3cl/.3lt/.3wm).

This module implements the *container framing* only (Task 4): it walks a
proprietary 3DX3 file into a list of :class:`Chunk` whose ``[start, end)``
spans tile the entire file with no gaps or overlaps. It does NOT interpret
geometry (that is a later task) -- it proves where every byte belongs.

Three distinct on-disk families share a leading version DWORD (``03 00 00 00``
for all but one file; ``wordcld.3cl`` is an older ``02 00 00 00`` cloud) but
diverge immediately after it:

``.3cl`` -- "3DX3 Save Cloud" (point/cloud data)
    Layout: ``[u32 version=3][u32 count][count * 16-byte record][u32 trailer?]``
    The ``count`` DWORD at offset 4 is the exact number of fixed 16-byte
    records. ``8 + count*16`` lands on either EOF (``wordcld.3cl``) or a
    single trailing 4-byte DWORD (all other ``.3cl``). This model was
    validated to tile every ``.3cl`` in the tour corpus byte-for-byte.

``.3wm`` -- "3DX3 World Mesh" (per-room geometry)
    Layout: ``[u32 version=3][6 * float32 bbox][u32 subobject_count]`` then a
    geometry body. The body begins with a run of fixed-stride vertex records
    (``[u32 nVerts][u16 flag=1][u16 stride]`` + ``nVerts*stride`` float32),
    but transitions into a delta-coded face/index token stream whose
    byte-precise sub-framing is deferred to the geometry task. The header +
    walkable vertex prefix are emitted as ``record`` chunks; the remaining
    opaque geometry body is emitted as one ``record`` chunk.

``.3lt`` -- "3DX3 Lit scene" (whole-tour *lighting* scene: named light nodes)
    Layout: ``[u32 version=3][u32 node_count][node_count * light record]``.
    Each record's self-delimiting tail is
    ``[float32 x][float32 y][float32 z][float32 range][u8 R][u8 G][u8 B]
    [u8 A=0xff][name\\0]``. For container *framing* the header is emitted as a
    ``record`` chunk and the scene body as one opaque ``record`` chunk; the
    per-record placement/light data is decoded by :func:`decode_3lt` (see
    docs/formats/3dvt-format.md ``## .3lt scene graph``).

Chunk ``kind`` is one of ``{"record", "bmp", "zlib", "trailer"}``. The
corpus contains no genuine embedded zlib streams or BMP images (candidate
``78 9c`` / ``BM`` byte sequences in these files all fail header validation),
so ``bmp`` / ``zlib`` are supported by the walker but unused in practice.
"""
from __future__ import annotations

import math
import re
import struct
import zlib
from dataclasses import dataclass

from . import ir3d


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
    """Return index of next *valid* zlib header at/after start, else None.

    A byte pair passes only if it is a well-formed zlib header: low nibble of
    CMF is 8 (deflate), and ``(CMF*256 + FLG) % 31 == 0`` (the FCHECK rule).
    This rejects the many incidental ``0x78`` bytes in float/geometry data.
    """
    i = data.find(b"\x78", start)
    while i != -1 and i + 1 < len(data):
        cmf, flg = data[i], data[i + 1]
        if (cmf & 0x0F) == 8 and flg in (0x01, 0x9C, 0xDA) and (cmf * 256 + flg) % 31 == 0:
            return i
        i = data.find(b"\x78", i + 1)
    return None


def _zlib_end(data: bytes, start: int) -> int | None:
    """Decompress the zlib stream at ``start`` and return its exact end offset.

    Returns None if the candidate does not actually decompress to a
    non-trivial payload (guards against false zlib headers)."""
    try:
        dec = zlib.decompressobj()
        out = dec.decompress(data[start:])
        dec.flush()
    except zlib.error:
        return None
    if len(out) <= 64:
        return None
    return len(data) - len(dec.unused_data)


def _find_bmp(data: bytes, start: int) -> tuple[int, int] | None:
    """Return (offset, size) of the next *valid* embedded BMP at/after start.

    Validates the BITMAPFILEHEADER: reserved==0, DIB header size is a known
    value, and dataOffset < fileSize <= remaining bytes."""
    i = data.find(b"BM", start)
    while i != -1:
        if i + 18 <= len(data):
            size = struct.unpack_from("<I", data, i + 2)[0]
            reserved = struct.unpack_from("<I", data, i + 6)[0]
            dataoff = struct.unpack_from("<I", data, i + 10)[0]
            dibsize = struct.unpack_from("<I", data, i + 14)[0]
            if (reserved == 0 and dibsize in (12, 40, 108, 124)
                    and 26 <= dataoff < size <= len(data) - i):
                return i, size
        i = data.find(b"BM", i + 2)
    return None


# --- family-specific walkers -------------------------------------------------

def _walk_3cl(data: bytes) -> list[Chunk]:
    """``[u32 ver][u32 count][count*16 record][u32 trailer?]`` -- exact tiling."""
    chunks: list[Chunk] = []
    count = struct.unpack_from("<I", data, 4)[0]
    body_end = 8 + count * 16
    if body_end > len(data):
        # Model does not hold; fall back to a single opaque record.
        return [Chunk("record", 0, len(data), data)]
    # Header (version + count) as its own record boundary, then the record block.
    chunks.append(Chunk("record", 0, 8, data[0:8]))
    chunks.append(Chunk("record", 8, body_end, data[8:body_end]))
    if body_end < len(data):
        chunks.append(Chunk("trailer", body_end, len(data), data[body_end:]))
    return chunks


def _walk_3wm(data: bytes) -> list[Chunk]:
    """``[u32 ver][6 float bbox][u32 count]`` header, then geometry body.

    Walks the leading fixed-stride vertex records, then emits the remaining
    (delta-coded index/token) geometry body as one opaque ``record`` chunk.
    """
    n = len(data)
    chunks: list[Chunk] = []
    header_end = 32  # version(4) + 6*float32 bbox(24) + u32 count(4)
    if n < header_end:
        return [Chunk("record", 0, n, data)]
    chunks.append(Chunk("record", 0, header_end, data[0:header_end]))

    off = header_end
    while off + 8 <= n:
        nverts, flag, stride = struct.unpack_from("<IHH", data, off)
        if flag != 1 or stride == 0 or stride > 16 or nverts == 0 or nverts > 100000:
            break
        body = nverts * stride * 4
        rec_end = off + 8 + body
        if rec_end > n:
            break
        chunks.append(Chunk("record", off, rec_end, data[off:rec_end]))
        off = rec_end

    if off < n:
        # Opaque geometry body (face/index token stream); byte-precise
        # sub-framing deferred to the geometry-decode task.
        chunks.append(Chunk("record", off, n, data[off:n]))
    return chunks


def _walk_3lt(data: bytes) -> list[Chunk]:
    """``[u32 ver][u32 node_count]`` header, then opaque scene body."""
    n = len(data)
    chunks: list[Chunk] = []
    header_end = 8
    if n < header_end:
        return [Chunk("record", 0, n, data)]
    chunks.append(Chunk("record", 0, header_end, data[0:header_end]))
    if header_end < n:
        chunks.append(Chunk("record", header_end, n, data[header_end:n]))
    return chunks


def _unpack_rgb565(v: int) -> tuple[int, int, int]:
    """Expand a 16-bit RGB565 value to 8-bit-per-channel (round-to-nearest)."""
    r = (v >> 11) & 0x1F
    g = (v >> 5) & 0x3F
    b = v & 0x1F
    return ((r * 255 + 15) // 31, (g * 255 + 31) // 63, (b * 255 + 15) // 31)


def decode_3cl(data: bytes) -> list[ir3d.Mesh]:
    """Decode an Encarta 3DVT ``.3cl`` file into a single-element point-cloud Mesh list.

    ``.3cl`` encodes a quantized, colored point cloud (see docs/formats/3dvt-format.md
    ``## .3cl geometry``) -- NOT a triangle mesh: ``faces`` is always empty. Framing:
    ``[u32 version(2|3)][u32 count][count * 16-byte record][u32 trailer]``. Each record
    is ``int16 X, int16 Y (up), int16 Z, int16 pad, float32 angle, uint16 RGB565, uint16 pad``.
    The float32 azimuth angle is intentionally dropped from the IR (unused downstream).
    """
    if len(data) < 8:
        raise ValueError(".3cl data too small for header")
    version, count = struct.unpack_from("<II", data, 0)
    if version not in (2, 3):
        raise ValueError(f"unexpected .3cl version {version} (want 2 or 3)")
    expected_len = 8 + count * 16 + 4
    if expected_len != len(data):
        raise ValueError(
            f".3cl framing mismatch: 8 + {count}*16 + 4 = {expected_len}, "
            f"but data is {len(data)} bytes"
        )
    vertices: list[tuple[float, float, float]] = []
    colors: list[tuple[int, int, int]] = []
    off = 8
    for _ in range(count):
        x, y, z = struct.unpack_from("<3h", data, off)
        color16 = struct.unpack_from("<H", data, off + 12)[0]
        vertices.append((float(x), float(y), float(z)))
        colors.append(_unpack_rgb565(color16))
        off += 16
    mesh = ir3d.Mesh(name="cloud", vertices=vertices, faces=[], colors=colors)
    return [mesh]


def _wm_finite(f: float, lim: float) -> bool:
    return not (math.isnan(f) or math.isinf(f)) and abs(f) <= lim


def _wm_parse_header_soup(data: bytes, nfaces: int, lim: float):
    """Parse the section-1 contiguous polygon soup bounded by ``nfaces``.

    Each polygon record is ``[u16 nverts][nverts * 3 * float32 XYZ]`` starting
    at offset 38. Returns ``(polygons, ok)`` where ``polygons`` is a
    ``list[list[(x, y, z)]]`` and ``ok`` is False if the soup did not tile
    cleanly (short read, absurd vertex count, or non-finite floats).
    """
    polys: list[list[tuple[float, float, float]]] = []
    off = 38
    ok = True
    for _ in range(nfaces):
        if off + 2 > len(data):
            ok = False
            break
        nv = struct.unpack_from("<H", data, off)[0]
        if not (1 <= nv <= 64) or off + 2 + nv * 12 > len(data):
            ok = False
            break
        flat = struct.unpack_from("<%df" % (nv * 3), data, off + 2)
        if not all(_wm_finite(f, lim) for f in flat):
            ok = False
            break
        polys.append([tuple(flat[i:i + 3]) for i in range(0, len(flat), 3)])
        off += 2 + nv * 12
    return polys, ok


def _wm_scan_bounded_soup(data: bytes, bbox: tuple):
    """Bbox-clipped greedy scan for ``[u16 nv in {3,4}][nv*3 f32]`` records.

    Used for the SEGMENTED variant, where per-group attribute tables
    interleave the soup runs so no single header count bounds them (the
    attribute tables are variable-length bitpacked blocks, not a simple
    fixed-stride or incrementing-id record -- walking them exactly resisted a
    timeboxed attempt in P2-A2; see docs/formats/3dvt-3wm-re.md). Only
    polygons whose every vertex lies inside the header world bbox (+2%
    margin) are kept. This is a heuristic: a small fraction of table bytes
    can coincidentally masquerade as tiny in-bbox polygons.
    """
    mnx, mny, mnz, mxx, mxy, mxz = bbox
    ex = (mxx - mnx) * 0.02 + 0.01
    ey = (mxy - mny) * 0.02 + 0.01
    ez = (mxz - mnz) * 0.02 + 0.01

    def inb(x, y, z):
        return (mnx - ex <= x <= mxx + ex and mny - ey <= y <= mxy + ey
                and mnz - ez <= z <= mxz + ez)

    polys: list[list[tuple[float, float, float]]] = []
    o = 38
    n = len(data)
    while o + 2 <= n:
        nv = struct.unpack_from("<H", data, o)[0]
        if nv in (3, 4) and o + 2 + nv * 12 <= n:
            flat = struct.unpack_from("<%df" % (nv * 3), data, o + 2)
            vs = [tuple(flat[i:i + 3]) for i in range(0, len(flat), 3)]
            if all(inb(*v) for v in vs):
                polys.append(vs)
                o += 2 + nv * 12
                continue
        o += 1
    return polys


def decode_3wm(data: bytes) -> tuple[ir3d.Mesh, str]:
    """Decode an Encarta 3DVT ``.3wm`` world-mesh into a triangle :class:`ir3d.Mesh`.

    ``.3wm`` stores an inline float32 polygon soup -- NOT quantized like
    ``.3cl`` -- for a single floor/level/stair of a tour (see
    docs/formats/3dvt-3wm-re.md, task P2-A1/A2). Header (little-endian)::

        off 0   u32     version           == 3
        off 4   6x f32  world bbox        minX,minY,minZ, maxX,maxY,maxZ
                                           (whole-tour cull box, NOT a
                                            per-file dequant range -- vertices
                                            are raw float world units)
        off 28  u32     total_count       record/group count (unused to parse)
        off 32  u32     n?                small (2 or 3); role unconfirmed
        off 36  u16     nfaces_s1         polygon count of section 1
        off 38          <polygon soup>

    Each polygon record is ``[u16 nverts][nverts * (3 * float32 XYZ)]``,
    tightly packed (2-byte aligned). Polygons are planar convex quads/tris;
    each is fan-triangulated (``(0, k, k+1)``) into ``faces``. Vertices are
    per-polygon (not shared/indexed in the source), so this decoder simply
    concatenates every polygon's corners into ``vertices`` and reindexes.

    Two on-disk variants of the same soup (see docs for full detail):

    - **EXACT** (``mode="exact"``, 17/28 corpus files): ``nfaces_s1`` at
      offset 36 is >= 2 and exactly bounds the section-1 polygon list --
      the whole mesh decodes byte-exactly.
    - **SEGMENTED** (``mode="scan"``, 11/28 files, e.g. ``abu.3wm``,
      ``per.3wm``, ``1stFloor.3wm``): ``nfaces_s1 == 1``; the same soup is
      split into many runs interleaved with per-group attribute tables (a
      timeboxed attempt to walk those tables exactly did not resolve within
      P2-A2's budget -- they are variable-length bitpacked blocks, not a
      simple fixed record), so recovery falls back to a bbox-clipped greedy
      scan across the whole body. This recovers the bulk of the mesh
      (verified: 807/807 of abu's recovered quads are planar) but is
      heuristic: a few table bytes can coincidentally masquerade as tiny
      in-bbox polygons.

    Returns ``(mesh, mode)`` where ``mode`` is ``"exact"`` or ``"scan"``.
    ``mesh.colors`` / ``mesh.normals`` / ``mesh.uvs`` are always empty (none
    of these are present in ``.3wm``).

    Raises ``ValueError`` if the header is too short, the version isn't 3, or
    any decoded vertex is non-finite.
    """
    if len(data) < 38:
        raise ValueError(".3wm data too small for header (need >= 38 bytes)")
    version = struct.unpack_from("<I", data, 0)[0]
    if version != 3:
        raise ValueError(f"unexpected .3wm version {version} (want 3)")
    bbox = struct.unpack_from("<6f", data, 4)
    lim = max(abs(x) for x in bbox) * 4 + 100

    nfaces_s1 = struct.unpack_from("<H", data, 36)[0]
    polys, ok = _wm_parse_header_soup(data, nfaces_s1, lim)

    # A contiguous-soup (EXACT) file carries its whole mesh in section 1
    # (nfaces_s1 >= 2). A segmented-soup file has nfaces_s1 == 1: fall back
    # to the bbox-clipped scan.
    if ok and nfaces_s1 >= 2 and sum(len(p) for p in polys) >= 6:
        mode = "exact"
    else:
        polys = _wm_scan_bounded_soup(data, bbox)
        mode = "scan"

    vertices: list[tuple[float, float, float]] = []
    faces: list[tuple[int, int, int]] = []
    base = 0
    for poly in polys:
        n = len(poly)
        vertices.extend(poly)
        for k in range(1, n - 1):
            faces.append((base, base + k, base + k + 1))
        base += n

    for v in vertices:
        if not all(math.isfinite(c) for c in v):
            raise ValueError(".3wm decode produced a non-finite vertex")

    mesh = ir3d.Mesh(name="world_mesh", vertices=vertices, faces=faces)
    return mesh, mode


# .3lt light-record name token: a printable identifier terminated by NUL, whose
# byte immediately before it is the alpha channel (0xff) of the record's RGBA
# color. Names are ``_TORCH*``, ``_SUN*``, ``sun_*``, ``fill_*``, ``Untitled_*`` etc.
_LT_NAME = re.compile(rb"[A-Za-z_][A-Za-z0-9_ ]{1,63}\x00")


def decode_3lt(data: bytes) -> tuple[list[ir3d.Node], list[ir3d.Light]]:
    """Decode an Encarta 3DVT ``.3lt`` (LIGHTS.LOAD) scene graph.

    ``.3lt`` is the whole-tour *lighting* scene emitted by the OCX's
    ``LIGHTS.LOAD(...3lt)`` path. Framing (see docs/formats/3dvt-format.md
    ``## .3lt scene graph``):

        [u32 version=3][u32 node_count][ node_count * light record ]

    Each light record is a serialized C++ object; its stable, self-delimiting
    tail is::

        ... [float32 x][float32 y][float32 z][float32 range]
            [u8 R][u8 G][u8 B][u8 A=0xff][char name ...][\\x00]

    i.e. four float32s (position + D3D-light Range) then a 4-byte RGBA color
    (alpha always ``0xff``) immediately preceding the NUL-terminated node name.
    The bytes *between* records are per-node embedded geometry / heap-serialized
    fields that are not needed for placement (Task 8 links meshes by name), so
    records are located by their name token: a printable identifier whose
    preceding byte is the ``0xff`` color-alpha. This yields exactly
    ``node_count`` records on every ``.3lt`` in the corpus.

    Returns ``(nodes, lights)``:
      * ``nodes`` -- one :class:`ir3d.Node` per record; ``name`` is the scene
        node name and ``transform`` is a column-major 4x4 with (x, y, z) placed
        in the translation column (rotation/scale identity: ``.3lt`` records
        store a light position + range, not an orientation basis). ``mesh`` is
        ``None`` (placement only).
      * ``lights`` -- one :class:`ir3d.Light` per record carrying ``position``
        (x, y, z), ``color`` (R, G, B 0-255), and ``kind`` ("point").
    """
    if len(data) < 8:
        raise ValueError(".3lt data too small for header")
    version, node_count = struct.unpack_from("<II", data, 0)
    if version not in (2, 3):
        raise ValueError(f"unexpected .3lt version {version} (want 2 or 3)")

    nodes: list[ir3d.Node] = []
    lights: list[ir3d.Light] = []
    for m in _LT_NAME.finditer(data):
        off = m.start()
        # A genuine record: name preceded by RGBA color whose alpha is 0xff,
        # which is preceded by four finite float32s (position + range).
        if off < 20 or data[off - 1] != 0xFF:
            continue
        try:
            x, y, z, rng = struct.unpack_from("<4f", data, off - 20)
        except struct.error:
            continue
        if not all(v == v and abs(v) < 1e9 for v in (x, y, z, rng)):
            continue  # NaN/Inf or absurd magnitude -> not a real record
        r, g, b = data[off - 4], data[off - 3], data[off - 2]
        name = m.group()[:-1].decode("latin-1")

        # Column-major 4x4 translation matrix (identity basis + position column).
        transform = [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            float(x), float(y), float(z), 1.0,
        ]
        nodes.append(ir3d.Node(name=name, transform=transform, mesh=None))
        lights.append(ir3d.Light(
            name=name,
            kind="point",
            position=(float(x), float(y), float(z)),
            color=(r, g, b),
        ))
    return nodes, lights


def walk_container(data: bytes) -> list[Chunk]:
    """Walk a 3DX3 proprietary file into byte-tiling :class:`Chunk` regions.

    The family is dispatched on the byte immediately after the shared
    ``03 00 00 00`` version DWORD, which unambiguously distinguishes the
    three layouts in the corpus:

    - ``.3cl``: offset-4 DWORD is a plausible 16-byte record count whose
      block ends at EOF or a 4-byte trailer.
    - ``.3wm``: offset-4..28 are six float32 bounding-box values (offset-4
      DWORD is a large IEEE-754 bit pattern, never a small count).
    - ``.3lt``: offset-4 DWORD is a small node count and offset-28 begins a
      named node (``_``-prefixed) shortly after.

    We classify by testing the ``.3cl`` record-count model first (it either
    tiles exactly or is rejected), then distinguish ``.3wm`` from ``.3lt`` by
    the magnitude of the offset-4 DWORD (bbox float bits are >= 0x30000000
    for the observed world extents, whereas ``.3lt`` node counts are < 4096).
    """
    n = len(data)
    if n == 0:
        return []
    version = struct.unpack_from("<I", data, 0)[0] if n >= 4 else 0
    if n < 8 or version not in (2, 3):
        # Unknown / truncated: single opaque record keeps coverage honest.
        return [Chunk("record", 0, n, data)]

    field = struct.unpack_from("<I", data, 4)[0]

    # .3cl: field is the 16-byte record count; 8 + count*16 must land at EOF
    # or leave exactly a 4-byte trailer.
    if field > 0:
        body_end = 8 + field * 16
        tail = n - body_end
        if 0 <= tail <= 4 and body_end >= 8:
            return _walk_3cl(data)

    # Otherwise the file is .3wm (bbox floats) or .3lt (small node count).
    # A small field (< 4096) with the file far larger than count*16 is .3lt;
    # a large field is the low DWORD of the bbox floats -> .3wm.
    if 0 < field < 4096:
        return _walk_3lt(data)
    return _walk_3wm(data)


# ---------------------------------------------------------------------------
# .3sc -- scene/interactivity DSL (Task 7)
# ---------------------------------------------------------------------------
#
# `.3sc` files are quote-padded (0x27 `'`) ASCII text carrying a line-oriented
# `KEY=value` DSL. Two assignment styles coexist in the corpus:
#
#   - Semicolon-terminated, possibly several per physical line (used for
#     hotspot/label properties in setText.3sc / lhfuncs.3sc):
#       2D._H26.TEXT=^Coloring the Sculptures^;2D._H26.ANCHORPOINT=0.42,...;
#   - Bare newline-terminated, one per physical line, with NO trailing `;`
#     (used for scene setup in statues.3sc / lights.3sc / load.3sc):
#       3d.n_00statue.cloudscaled=cartidm.3cl,0.88
#       LIGHTS._TORCH1.FLICKER=.1
#
# A regex that only recognizes `;` as the terminator will treat a bare
# newline-terminated line as having no closing delimiter and greedily
# consume everything (including several subsequent lines) up to the *next*
# semicolon anywhere in the file. `_ASSIGN` below terminates a value at
# whichever comes first: `;` or end-of-line (`\r`, `\n`, or EOF).
_ASSIGN = re.compile(r"([A-Za-z0-9_.]+)\s*=\s*(\^[^^]*\^|[^;\r\n]*)[;]?")

# statues.3sc: "KEY.CLOUDSCALED=<name>.3cl,<scale>" -- the model->world scale
# factor applied when placing a `.3cl` point cloud into the scene (see
# docs/formats/3dvt-format.md; feeds Task 8's `.3cl` placement work).
_CLOUDSCALED = re.compile(r"\.3cl,")


def _strip_padding(data: bytes) -> str:
    # .3sc files are padded with 0x27 (') bytes around ASCII content.
    text = data.decode("latin1")
    return text.replace("'", "")


def parse_3sc(data: bytes) -> dict:
    """Parse a `.3sc` KEY=value DSL blob into hotspots + raw assignments.

    Returns ``{"hotspots": list[ir3d.Hotspot], "raw_assignments":
    list[tuple[str, str]], "placements": list[dict]}``. ``placements``
    holds any ``CLOUDSCALED=<file>.3cl,<scale>`` entries found (statues.3sc)
    -- the model->world scale for a `.3cl` point cloud -- and is empty for
    files that don't carry any (which is most of them).
    """
    text = _strip_padding(data)
    assignments = [(k, v.strip("^")) for k, v in _ASSIGN.findall(text) if k]

    # Group by hotspot id: keys look like "2D._H26.TEXT", "2D._H26.ANCHORPOINT".
    groups: dict[str, dict] = {}
    for key, val in assignments:
        parts = key.split(".")
        if len(parts) >= 3 and parts[0].upper() == "2D" and parts[1].startswith("_"):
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

    # Bonus: CLOUDSCALED=<name>.3cl,<scale> placement entries (statues.3sc).
    placements = []
    for key, val in assignments:
        if key.upper().endswith(".CLOUDSCALED") and _CLOUDSCALED.search(val):
            cloud, _, scale = val.partition(",")
            try:
                scale_val = float(scale)
            except ValueError:
                continue
            placements.append({
                "node": key.rsplit(".", 1)[0],
                "cloud": cloud.strip(),
                "scale": scale_val,
            })

    return {"hotspots": hotspots, "raw_assignments": assignments, "placements": placements}
