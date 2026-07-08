# Encarta 3DVT `.3wm` ("world mesh") — reverse-engineering findings (task P2-A1)

**Format:** `.3wm` holds the main building geometry (walls/floors/stairs) for a
single floor/level/stair of 6 of the 7 tours (Rome, Persepolis, Colosseum, Abu
Simbel, Azuchi Castle, bea). One `.3wm` = one geometry piece; a tour has several.
**Extracted via** `strata_akc_dump.tour_fixtures.iter_tour_files` (EIT/LZX
containers `05285/05916/05917/05918/05919/05920` under
`~/Downloads/encarta/CONTENT/WORLD/7015/`, plus `04257` for the Acropolis `acr.3wm`).
**Prototype:** `tools/decode_3wm_prototype.py`.

Legend: **[C]** = confirmed against file bytes (parses byte-exactly / geometry is
planar and in-bbox). **[I]** = inferred / hypothesis.

---

## TL;DR (the crux answer)

`.3wm` geometry is an **inline float32 polygon soup**, NOT quantized like `.3cl`.
Each polygon is `[u16 nverts][nverts × (3 × float32 XYZ)]`, vertices stored directly
in **float world units** — there is **NO dequantization** (the header bbox is the
*global tour* bounding box, identical across every floor of a tour, used for
culling/placement, not as a per-file quant scale). **FACES ARE RECOVERABLE**:
polygons are convex, planar quads/tris that triangulate as a fan → a real triangle
mesh. **[C]**

There are two on-disk layouts of the same soup:
- **contiguous** (17/28 files): the whole mesh is section 1, bounded exactly by the
  `u16` face-count at offset 36. Fully, exactly decoded. **[C]**
- **segmented** (11/28 files, the `nfaces_s1==1` files incl. abu/acr/per/stadium3/
  1stFloor): the same soup is split into runs interleaved with per-group
  **attribute tables**, so one count doesn't bound it. Recovered by a bbox-clipped
  greedy scan (heuristic; 100% of recovered abu quads are planar). **[C] geometry /
  [I] exact run boundaries.** Bounding each run via the attribute-table walk is the
  P2-A2 upgrade.

**No embedded textures / no zlib.** Prior framing flagged `BM` and `78 9c` bytes;
all verified **false positives** (none parse as a valid BMP header or zlib stream) —
they are coincidental bytes inside the attribute/table data. Texturing comes from
the tour `.x`, as with `.3cl`. **[C]**

---

## 1. Record grammar

### 1.1 Header (28 bytes, little-endian)  **[C]**

```
off 0   u32     version           == 3 for every tour .3wm
off 4   6× f32  world bbox         minX,minY,minZ, maxX,maxY,maxZ
off 28  u32     total_count        record/group count (1254 per, 673 1stFloor, ...)
off 32  u32     n?                 small (2 or 3) — section/stream count [I]
off 36  u16     nfaces_s1          polygon count of section 1
off 38          <section-1 polygon soup begins>
```

The header bbox floats are real and sane (`abu` → min(-14.85,-0.87,-26.91)
max(15.45,7.5,10.0)). Crucially it is the **global tour bbox** — every Rome floor
reports the same X[-118,119] Y[-17,104] Z[-119,118], while each floor's *own*
vertices occupy a small sub-region at a distinct height (Floor5 Y≈7, Floor6 Y≈9,
Floor7 Y≈12 — physically stacked storeys). So the bbox is for whole-tour
placement/culling, **not** a per-file dequant range. **[C]**

### 1.2 Polygon soup — the geometry  **[C]**

```
repeat nfaces_s1 times (contiguous variant) / per run (segmented variant):
    u16                nverts        (3 or 4 in practice)
    nverts × 3 × f32   XYZ           inline vertex positions, float world units
```

Record size = `2 + nverts*12` bytes, tightly packed (2-byte aligned, not 4).
Verified: `Floor7.3wm` offset-36 count = 15, and 15 such records tile exactly to
offset 788. Polygons are planar convex quads/tris — **119/120** of `Floor5`'s quads
and **807/807** of `abu`'s scanned quads sit within 0.05 units of their own plane.
Triangulate each polygon as a fan (`0,k,k+1`). Vertices are per-polygon (not
indexed / not shared), so "vertex count" = sum of polygon corners. **[C]**

### 1.3 Section 2 — a NON-render list (walkmap/edges)  **[C] framing / [I] meaning**

After the section-1 soup comes a fixed-stride list: `u32 count` then records of
**6 × float32** whose **last two components are always `1.0, 0.0`**
(`[x y z ? 1.0 0.0]`). This is not render triangles — the OCX load-diagnostic
strings adjacent to the loader are `"WALKMAP.LOAD("`, `"LIGHTS.LOAD("`,
`"SCENE.DRAW"`, `".3wm)"` (at VA `0x10115ce0`+), so this is most likely the
**walkmap / collision or edge list**. The prototype does not emit it as geometry.
**[C] that it exists and its stride; [I] that it is the walkmap.**

### 1.4 Segmented variant — attribute tables between soup runs  **[C] structure / [I] fields**

In `nfaces_s1==1` files the soup is broken into many runs (each a strip of coplanar
quads — e.g. `per.3wm` gives runs of ~18 quads that form curved stair walls), each
preceded by a small **attribute table** of incrementing `u16` ids
(`... 4a 00 .. 4c 00 .. 4e 00 .. 51 00 ..`, plausibly per-face material/section
handles). `total_count` (off 28) counts these groups. The exact per-run byte layout
of the table was not fully decoded within the timebox; the greedy scan sidesteps it.

---

## 2. Faces vs points — **FACES [C]**

Unlike `.3cl` (a genuine point cloud with no connectivity in the file), `.3wm`
stores explicit polygons with per-polygon vertex counts → a recoverable **triangle
mesh**. No delta-coding, no triangle strips, no separate index list: connectivity is
implicit in the per-polygon vertex grouping. Faces come out directly.

---

## 3. How the loader was approached  **[C]**

- **Static:** the only `.3wm` string in `ACTX3DX3.OCX` is the load-diagnostic label
  `".3wm)"` at `0x10115cf0`; its single xref (`push 0x10115cf0` at `0x10044e25`)
  sits inside a status/log **string-builder** (it assembles `SCENE.DRAW …
  WALKMAP.LOAD( … .3wm) …` messages), not the parser itself. As with `.3cl`, the
  real loader is reached by an OLE vtable dispatch with no imm xref. The diagnostic
  neighbourhood did, however, confirm the WALKMAP/SCENE semantics used above.
- **Empirical (decisive):** the float-soup grammar tiles byte-exactly under the
  offset-36 count, and yields planar, in-bbox, physically-stacked building geometry
  across tours — a strong convergent proof independent of the disasm.

---

## 4. Textures / zlib  **[C]**

No embedded textures and no zlib in any `.3wm`. Every `BM` occurrence fails BMP
header validation (bogus width/height/bpp/DIB-size) and every `78 9c` fails
`zlib.decompress` (`invalid block type`) — coincidental bytes in the high-entropy
attribute tables. The earlier framing note ("per/stair embed 5 BM each; abu 1 zlib")
is **retracted**. Materials/textures for `.3wm`, if any, are external (the tour `.x`).

---

## 5. Per-file prototype results

`mode=header` = exact section-1 decode; `mode=scan` = bbox-clipped greedy recovery
(heuristic). Face = triangles after fan-triangulation. All `texture_count = 0`.

| file | mode | verts | tris | conn |
|---|---|---:|---:|---|
| Floor1..7, Stair2..5 (Azuchi) | header | 60–551 | 30–275 | RESOLVED |
| level1/2/4/5, level3b, stadium2 (Colosseum/bea) | header | 35–126 | 17–60 | RESOLVED |
| stair1/3/4, 2ndFloor (mixed) | header | 68–551 | 34–275 | RESOLVED |
| 1stFloor (Rome) | scan | 5908 | ~2860 | HEURISTIC |
| abu.3wm | scan | 3624 | 1746 | HEURISTIC (807/807 quads planar) |
| per.3wm | scan | 12720 | 6140 | HEURISTIC |
| acr.3wm | scan | 15985 | ~7170 | HEURISTIC |
| stadium3.3wm | scan | 9477 | ~4480 | HEURISTIC |
| level3, 3rdFloor, Floor2/4, Stair6/7 | scan | varies | varies | HEURISTIC |

**17/28 fully resolved (exact), 11/28 recovered heuristically.** Total across the
sampled set: tens of thousands of building-plausible, planar polygons, all within
their tour's header bbox. Empty/degenerate file `STAIR5.3WM` (32 bytes) has no
geometry.

---

## 6. Recommended P2-A2 approach

1. **Keep the two-path decoder.** `mode=header` is production-ready (exact). For
   `mode=scan`, upgrade from the greedy scan to a **structured per-group walk**:
   parse the attribute table that precedes each soup run (the incrementing-`u16`
   block) to learn each run's polygon count, then read that run with the exact
   grammar of §1.2. This removes the residual table-false-positive polygons (a few
   percent) and makes the segmented variant exact too. `total_count` (off 28) is the
   group count to iterate.
2. **Port** into `strata_akc_dump/threedvt.py` as
   `decode_3wm(data) -> tuple[list[ir3d.Mesh], list[bytes]]` returning
   `Mesh(vertices, faces=fan-tris, ...)` and `[]` textures (none embedded).
   Fold coincident vertices (weld by position) to shrink the per-polygon vertex
   duplication before emitting glTF.
3. **Emit `.3wm` in local file coords**; place/scale using the tour scene (`.3sc`)
   / `.x` frame if a global transform is needed — do not use the header bbox as a
   transform (it is a cull box, not a placement matrix).
4. Optionally decode §1.3 as a walkmap layer (non-render) if navigation is wanted.

---

## Appendix: key addresses / facts

| what | value |
|---|---|
| `.3wm` diagnostic string | `".3wm)"` @ `0x10115cf0` |
| xref (log string-builder, not the loader) | `0x10044e25` |
| adjacent load-diagnostic strings | `SCENE.DRAW`/`WALKMAP.LOAD(`/`LIGHTS.LOAD(` @ `0x10115ce0`+ |
| header size / vertex format | 28 B header; polygons `[u16 nv][nv×3 f32]` @ off 38 |
| dequant | **none** (raw float world units) |
| faces | recoverable (implicit per-polygon), fan-triangulate |
| textures / zlib | none (BM/`78 9c` are false positives) |
