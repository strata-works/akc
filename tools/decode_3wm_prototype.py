#!/usr/bin/env python3
"""decode_3wm_prototype.py -- prototype decoder for Encarta 3DVT ``.3wm`` world-mesh.

Cracked empirically in task P2-A1 (see ``docs/formats/3dvt-3wm-re.md``).  A ``.3wm``
file (as extracted from the EIT/LZX container) holds the building geometry for a
single floor / level / stair of a tour.  Unlike ``.3cl`` (16-bit quantized point
cloud), ``.3wm`` vertices are stored as **raw IEEE-754 float32 XYZ**, and -- for
the majority of files -- FACES ARE RECOVERABLE as an inline polygon soup.

Header (28 bytes, all little-endian)::

    off 0   u32     version         (== 3 for every tour file)
    off 4   6x f32  world bbox       minX,minY,minZ, maxX,maxY,maxZ
                    (this is the *global tour* bbox -- SAME across every floor of
                     one tour -- NOT a per-file dequant range.  Vertices are stored
                     directly in float world units, so there is NO dequantization.)

Then two section-count dwords and the section-1 polygon soup::

    off 28  u32     total_count      (records across all sections; not used to parse)
    off 32  u32     nsections?       (2 or 3 -- small; role unconfirmed [I])
    off 36  u16     nfaces_s1        (number of polygons in section 1)
    off 38  <polygon soup>

Section-1 polygon soup -- ``nfaces_s1`` polygons, each::

    u16     nv                       (vertices in this polygon; 3 or 4 in practice)
    nv x (3x f32)  XYZ               (inline vertex positions, world units)

i.e. record size = ``2 + nv*12`` bytes, tightly packed (2-byte aligned).  Polygons
are convex planar (verified: 119/120 quads of Floor5 are planar to < 0.05 units);
they triangulate trivially as a fan.  This is the RENDERABLE building mesh.

After section 1 comes section 2: fixed-stride records of **6 float32** whose last
two components are always ``1.0, 0.0`` (``[x y z 1.0 0.0]`` + 1 more).  This is a
line/edge or WALKMAP list (the OCX diagnostic strings near the loader are
"WALKMAP.LOAD(" / "SCENE.DRAW"), NOT render triangles -- so this prototype does not
emit it as faces.  See docs.

TWO SUB-VARIANTS
================
1. **contiguous soup** (all Rome floors, all Azuchi floors, most Colosseum/bea
   levels + all stairs): section 1 (bounded by ``nfaces_s1``) carries the whole
   mesh contiguously -- FULLY DECODED here into a triangle mesh (``mode="header"``).
2. **segmented soup** (abu.3wm, acr.3wm, per.3wm, stadium3.3wm, 1stFloor.3wm,
   3rdFloor.3wm ... -- files whose ``nfaces_s1`` == 1): the geometry is the *same*
   inline float polygon soup, but it is split into many runs interleaved with
   per-group **attribute tables** (incrementing u16 ids, ``4a 00 4c 00 4e 00`` ...),
   so a single header count does not bound it.  For these we fall back to a
   **bbox-clipped greedy scan** (``mode="scan"``): walk the file matching
   ``[u16 nv in {3,4}][nv*3 f32]`` records and keep only polygons whose every
   vertex lies inside the header world bbox.  This recovers the bulk of the mesh
   (verified: 807/807 = 100% of abu's recovered quads are planar), but a small
   fraction of table bytes can masquerade as tiny in-bbox polygons, so ``mode ==
   "scan"`` results are flagged heuristic (``connectivity_resolved = False``).
   Cleanly walking the per-group attribute tables to bound each run exactly is the
   recommended P2-A2 upgrade.

NOTE on "embedded textures": prior framing flagged ``BM`` / ``78 9c`` (zlib) bytes
in some ``.3wm``.  Verified FALSE POSITIVES -- none parse as a valid BMP header or
zlib stream; they are coincidental bytes inside the quantized body.  ``.3wm`` files
carry NO embedded textures; texturing (if any) comes from the tour's ``.x`` file.

CLI::
    python tools/decode_3wm_prototype.py <file.3wm> [--obj out.obj]
prints vertex count, face count (0 if points-only fallback), dequantized world
bbox (== vertex bbox), and embedded-texture count (always 0).
"""
from __future__ import annotations

import argparse
import math
import struct
import sys
from dataclasses import dataclass, field


def _finite(f: float, lim: float) -> bool:
    return not (math.isnan(f) or math.isinf(f)) and abs(f) <= lim


@dataclass
class WorldMesh:
    version: int
    world_bbox: tuple  # (minx,miny,minz,maxx,maxy,maxz) -- global tour bbox from header
    polygons: list = field(default_factory=list)  # list[list[(x,y,z)]] recovered polys
    connectivity_resolved: bool = True
    mode: str = "header"  # "header" (exact section-1 count) or "scan" (bbox-clipped greedy)
    texture_count: int = 0  # .3wm embeds no textures; always 0

    @property
    def vertices(self) -> list:
        out = []
        for poly in self.polygons:
            out.extend(poly)
        return out

    @property
    def faces(self) -> list:
        """Triangulate each polygon as a fan; indices into ``self.vertices``."""
        tris = []
        base = 0
        for poly in self.polygons:
            n = len(poly)
            for k in range(1, n - 1):
                tris.append((base, base + k, base + k + 1))
            base += n
        return tris

    def vertex_bbox(self):
        vs = self.vertices
        if not vs:
            return None
        xs = [v[0] for v in vs]
        ys = [v[1] for v in vs]
        zs = [v[2] for v in vs]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def _parse_header_soup(data: bytes, nfaces: int, lim: float):
    """Parse the section-1 contiguous polygon soup bounded by ``nfaces``."""
    polys = []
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
        if not all(_finite(f, lim) for f in flat):
            ok = False
            break
        polys.append([flat[i:i + 3] for i in range(0, len(flat), 3)])
        off += 2 + nv * 12
    return polys, ok


def _scan_bounded_soup(data: bytes, bbox: tuple):
    """Bbox-clipped greedy scan for [u16 nv in {3,4}][nv*3 f32] polygon records.

    Used for the segmented variant, where per-group attribute tables interleave
    the soup runs so no single count bounds them.  Only polygons whose every
    vertex lies inside the header world bbox (+2% margin) are kept.
    """
    mnx, mny, mnz, mxx, mxy, mxz = bbox
    ex = (mxx - mnx) * 0.02 + 0.01
    ey = (mxy - mny) * 0.02 + 0.01
    ez = (mxz - mnz) * 0.02 + 0.01

    def inb(x, y, z):
        return (mnx - ex <= x <= mxx + ex and mny - ey <= y <= mxy + ey
                and mnz - ez <= z <= mxz + ez)

    polys = []
    o = 38
    n = len(data)
    while o + 2 <= n:
        nv = struct.unpack_from("<H", data, o)[0]
        if nv in (3, 4) and o + 2 + nv * 12 <= n:
            flat = struct.unpack_from("<%df" % (nv * 3), data, o + 2)
            vs = [flat[i:i + 3] for i in range(0, len(flat), 3)]
            if all(inb(*v) for v in vs):
                polys.append(vs)
                o += 2 + nv * 12
                continue
        o += 1
    return polys


def decode_3wm(data: bytes) -> WorldMesh:
    if len(data) < 38:
        raise ValueError("too small to be a .3wm")
    version = struct.unpack_from("<I", data, 0)[0]
    if version != 3:
        raise ValueError(f"unexpected .3wm version {version} (want 3)")
    bbox = struct.unpack_from("<6f", data, 4)
    lim = max(abs(x) for x in bbox) * 4 + 100

    nfaces_s1 = struct.unpack_from("<H", data, 36)[0]
    polys, ok = _parse_header_soup(data, nfaces_s1, lim)

    # A contiguous-soup file carries its whole mesh in section 1 (nfaces_s1 >= 2).
    # A segmented-soup file has nfaces_s1 == 1: fall back to the bbox-clipped scan.
    if ok and nfaces_s1 >= 2 and sum(len(p) for p in polys) >= 6:
        return WorldMesh(version=version, world_bbox=bbox, polygons=polys,
                         connectivity_resolved=True, mode="header", texture_count=0)

    scanned = _scan_bounded_soup(data, bbox)
    return WorldMesh(version=version, world_bbox=bbox, polygons=scanned,
                     connectivity_resolved=False, mode="scan", texture_count=0)


def write_obj(mesh: WorldMesh, path: str) -> None:
    with open(path, "w") as fh:
        fh.write("# Encarta 3DVT .3wm section-1 mesh (prototype decode)\n")
        for x, y, z in mesh.vertices:
            fh.write(f"v {x} {y} {z}\n")
        for a, b, c in mesh.faces:  # OBJ is 1-indexed
            fh.write(f"f {a + 1} {b + 1} {c + 1}\n")


def main(argv):
    ap = argparse.ArgumentParser(description="Decode an Encarta 3DVT .3wm world mesh")
    ap.add_argument("path")
    ap.add_argument("--obj", help="write a triangulated Wavefront OBJ to this path")
    args = ap.parse_args(argv)

    data = open(args.path, "rb").read()
    mesh = decode_3wm(data)
    verts = mesh.vertices
    faces = mesh.faces
    vb = mesh.vertex_bbox()

    print(f"file            : {args.path}")
    print(f"version         : {mesh.version}")
    print(f"vertex count    : {len(verts)}")
    print(f"face count      : {len(faces)}  (triangles; 0 => points-only fallback)")
    print(f"polygons        : {len(mesh.polygons)}  (decode mode: {mesh.mode})")
    print(f"connectivity    : {'RESOLVED (exact section-1 triangle mesh)' if mesh.connectivity_resolved else 'HEURISTIC (segmented-soup bbox-clipped scan; see docs)'}")
    hb = mesh.world_bbox
    print(f"world bbox (hdr): X[{hb[0]:.2f},{hb[3]:.2f}] Y[{hb[1]:.2f},{hb[4]:.2f}] Z[{hb[2]:.2f},{hb[5]:.2f}]")
    if vb:
        (mnx, mny, mnz), (mxx, mxy, mxz) = vb
        print(f"vertex bbox     : X[{mnx:.2f},{mxx:.2f}] Y[{mny:.2f},{mxy:.2f}] Z[{mnz:.2f},{mxz:.2f}]")
    print(f"embedded texs   : {mesh.texture_count}  (.3wm carries none; see docs)")
    if args.obj:
        write_obj(mesh, args.obj)
        print(f"wrote OBJ       : {args.obj}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
