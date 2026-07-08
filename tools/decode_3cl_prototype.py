#!/usr/bin/env python3
"""decode_3cl_prototype.py -- prototype decoder for Encarta 3DVT ``.3cl`` clouds.

Cracked in sub-task 5b. A ``.3cl`` file (as extracted from the EIT/LZX container)
is a **quantized, colored point cloud** -- NOT a triangle mesh. There are no faces
or vertex indices anywhere in the file; the on-disk framing leaves no room for them:

    offset 0 : u32 version   (2 or 3; all Acropolis tour files = 3)
    offset 4 : u32 count     (number of 16-byte point records)
    offset 8 : count x 16-byte records
    tail     : u32 trailer   (a small group/object count; not geometry)

    8 + count*16 + 4 == file length   (verified for every tour file)

Each 16-byte record is one point (confirmed against the OCX loader, see
``docs/formats/3dvt-3cl-loader-re.md`` -- the conversion loop at VA 0x100198ca and
the bbox loop at VA 0x1001f9c0):

    off 0  int16   X   (signed, quantized model units)
    off 2  int16   Y   (signed, always >= 1 -- the up/height axis)
    off 4  int16   Z   (signed, quantized model units)
    off 6  int16   0   (padding)
    off 8  float32     per-point angle in [0,360) -- normal azimuth / orientation
    off 12 uint16      RGB565 color
    off 14 uint16  0   (padding)

Dequantization: the loader ``fild``'s the three int16 axes straight to float with
NO scale in the geometry path (the ``fmul 524288.0`` at 0x10019927 is a *secondary*
fixed-point re-quantization for an internal integer buffer, not a display scale).
So the stored int16s ARE the model-space coordinates; any world placement/scale is
applied later from the sibling ``.3sc`` scene file, not from ``.3cl``. Coordinates
here are therefore reported in raw quantized units (scale = 1.0 [I] -- see docs).

CLI:
    python tools/decode_3cl_prototype.py <file.3cl> [--ply out.ply]
prints point count, face count (always 0), bbox, and average color.
"""
from __future__ import annotations

import argparse
import struct
import sys
from dataclasses import dataclass


@dataclass
class Cloud:
    version: int
    count: int
    trailer: int
    points: list  # list of (x, y, z, angle_deg, (r, g, b))

    @property
    def face_count(self) -> int:
        return 0  # .3cl encodes POINTS only -- no faces/indices exist in the file

    def bbox(self):
        xs = [p[0] for p in self.points]
        ys = [p[1] for p in self.points]
        zs = [p[2] for p in self.points]
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    def avg_color(self):
        n = len(self.points) or 1
        r = sum(p[4][0] for p in self.points) / n
        g = sum(p[4][1] for p in self.points) / n
        b = sum(p[4][2] for p in self.points) / n
        return (r, g, b)


def _rgb565(v: int):
    """Expand a 16-bit RGB565 value to 8-bit-per-channel (round-to-nearest)."""
    r = (v >> 11) & 0x1F
    g = (v >> 5) & 0x3F
    b = v & 0x1F
    return ((r * 255 + 15) // 31, (g * 255 + 31) // 63, (b * 255 + 15) // 31)


def decode_3cl(data: bytes) -> Cloud:
    if len(data) < 12:
        raise ValueError("too small to be a .3cl")
    version, count = struct.unpack_from("<II", data, 0)
    if version not in (2, 3):
        raise ValueError(f"unexpected .3cl version {version} (want 2 or 3)")
    body_end = 8 + count * 16
    if body_end + 4 > len(data):
        raise ValueError("declared count overruns file")
    trailer = struct.unpack_from("<I", data, body_end)[0]
    if body_end + 4 != len(data):
        # Not fatal, but every real tour file tiles exactly. Warn via ValueError-free note.
        pass
    pts = []
    off = 8
    for i in range(count):
        x, y, z, _pad = struct.unpack_from("<4h", data, off)
        angle = struct.unpack_from("<f", data, off + 8)[0]
        color16 = struct.unpack_from("<H", data, off + 12)[0]
        pts.append((x, y, z, angle, _rgb565(color16)))
        off += 16
    return Cloud(version=version, count=count, trailer=trailer, points=pts)


def write_ply(cloud: Cloud, path: str) -> None:
    with open(path, "w") as fh:
        fh.write("ply\nformat ascii 1.0\n")
        fh.write(f"element vertex {cloud.count}\n")
        fh.write("property float x\nproperty float y\nproperty float z\n")
        fh.write("property uchar red\nproperty uchar green\nproperty uchar blue\n")
        fh.write("end_header\n")
        for x, y, z, _a, (r, g, b) in cloud.points:
            fh.write(f"{x} {y} {z} {r} {g} {b}\n")


def main(argv):
    ap = argparse.ArgumentParser(description="Decode an Encarta 3DVT .3cl point cloud")
    ap.add_argument("path")
    ap.add_argument("--ply", help="write an ASCII PLY point cloud to this path")
    args = ap.parse_args(argv)

    data = open(args.path, "rb").read()
    cloud = decode_3cl(data)
    (minx, miny, minz), (maxx, maxy, maxz) = cloud.bbox()
    r, g, b = cloud.avg_color()
    print(f"file          : {args.path}")
    print(f"version       : {cloud.version}")
    print(f"point count   : {cloud.count}")
    print(f"face count    : {cloud.face_count}  (points-only cloud; no faces in file)")
    print(f"trailer       : {cloud.trailer}")
    print(f"bbox (quant)  : X[{minx},{maxx}] Y[{miny},{maxy}] Z[{minz},{maxz}]")
    print(f"avg color RGB : ({r:.0f},{g:.0f},{b:.0f})")
    if args.ply:
        write_ply(cloud, args.ply)
        print(f"wrote PLY     : {args.ply}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
