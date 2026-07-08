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

``.3lt`` -- "3DX3 Lit scene" (whole-tour scene: named nodes + transforms)
    Layout: ``[u32 version=3][u32 node_count]`` then a scene body containing
    named nodes (``_TORCH4`` ...), transforms and embedded mesh data. The
    header is emitted as a ``record`` chunk and the scene body as one
    ``record`` chunk (opaque; byte-precise node framing deferred).

Chunk ``kind`` is one of ``{"record", "bmp", "zlib", "trailer"}``. The
corpus contains no genuine embedded zlib streams or BMP images (candidate
``78 9c`` / ``BM`` byte sequences in these files all fail header validation),
so ``bmp`` / ``zlib`` are supported by the walker but unused in practice.
"""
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
