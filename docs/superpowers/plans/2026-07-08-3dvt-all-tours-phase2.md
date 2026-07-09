# Phase 2 — Extract ALL 7 Encarta 3DVT tours

> Extends the Acropolis spike (`2026-07-08-encarta-3dvt-acropolis-decode.md`, complete) to the full goal: decode + emit all 7 virtual tours in `CONTENT/WORLD/7015/`. User decision (2026-07-08): **full `.3wm` RE, mesh-or-point-cloud-fallback**.

## The 7 tours (one EIT container each)
| Container | Tour code | Geometry present |
|---|---|---|
| 04257 | acropolis (`acr`) | acr.x + 7 `.3cl` point clouds + acr.3lt + acr.3wm — **DONE (Phase 1)** |
| 05285 | rome (`rom`) | rom.x + rom.3lt + 7 `.3wm` (floors) |
| 05916 | `bea` | bea.x + bea.3lt + 9 `.3wm` (levels) |
| 05917 | persepolis? (`per`) | per.x + per.3lt + per.3wm + stair*.3wm |
| 05918 | colosseum? (`col`) | col.x + col.3lt + 11 `.3wm` |
| 05919 | abu simbel? (`abu`) | abu.x + abu.3lt + abu.3wm |
| 05920 | azuchi castle (`azuchi`) | azuchi.x + Azuchi.3lt + 13 `.3wm` (floors) |

The 6 non-Acropolis tours store their main geometry as **`.3wm`** — the one undecoded format. `.x`/`.3lt`/`.3sc` already decode and generalize.

## What already works (reuse, don't rebuild)
- `strata_akc_dump/tour_fixtures.py` — inventory/extract inner files.
- `strata_akc_dump/dxrm.py` `parse_x` — DirectX `.x` triangle meshes (should parse every tour's `.x`; verify).
- `strata_akc_dump/threedvt.py` — `walk_container` framing, `decode_3cl` (point clouds), `decode_3lt` (lights), `parse_3sc` (hotspots).
- `strata_akc_dump/ir3d.py` — `Mesh(vertices,faces,normals,uvs,colors,materials,...)`, `Light`, `Node`, `Hotspot`.
- `tools/ocx_disasm.py` — pefile+capstone RE tool (used to crack `.3cl`).
- `quarry/quarry/tour3d.py` `build_acropolis` + `quarry/quarry/validate_tour3d.py`.

## `.3wm` known structure (from Task 4 + Phase-2 probe)
- `[u32 version=3][6× float32 world bounding box: minX,minY,minZ,maxX,maxY,maxZ][counts...]` then an encoded body.
- Body is quantized/encoded (no long float runs — like `.3cl`); Task 4 saw a self-describing vertex-record prefix in some files + a delta-coded index body. bbox almost certainly supplies the dequant scale/offset.
- Some `.3wm` embed `BM` textures (per/stair = 5 each) and/or a `zlib` (`78 9c`) stream (abu).
- The custom `.3wm` loader in `ACTX3DX3.OCX` is likely a sibling of the `.3cl` loader (found via OLE vtable `0x100fc590`, loader `0x10019570`, conv-loop `0x100198ca`).

## Tasks

### P2-A1: Reverse-engineer `.3wm` (research + prototype)  [opus]
Crack the `.3wm` geometry encoding. Method (mirror the `.3cl` 5a/5b effort): use `tools/ocx_disasm.py` to find the `.3wm` loader (sibling of the `.3cl` loader; scan the vtable near `0x100fc590` / methods near `0x10019570`), read the exact record grammar + dequantization (use the bbox as scale/offset). In parallel, empirically dequantize 16-bit coords into the bbox and confirm a bounded, building-plausible shape. Determine: (1) vertex encoding + dequant, (2) whether faces/indices are recoverable (triangle mesh) or only points, (3) embedded-texture (BM) + zlib handling. Deliverable: `tools/decode_3wm_prototype.py` (prints vert/face counts, bbox, texture count) + findings in `docs/formats/3dvt-3wm-re.md`. Commit early. Honesty: if connectivity resists, prototype the point-cloud fallback and say so.

### P2-A2: Productionize `decode_3wm`  [sonnet]
Port the prototype into `strata_akc_dump/threedvt.py`: `decode_3wm(data: bytes) -> tuple[list[ir3d.Mesh], list[bytes]]` (meshes + embedded texture blobs). A `.3wm` mesh has faces if connectivity was cracked, else `faces=[]` (point-cloud fallback) with `colors`/uvs as available. TDD with geometry invariants (verts finite, in bbox; indices in range if faces; textures are valid BM). Update `docs/formats/3dvt-format.md` `## .32d / .3wm` section.

### P2-B: Verify `.x` for all tours  [haiku/sonnet]
Confirm `dxrm.parse_x` cleanly parses rom.x/bea.x/per.x/col.x/abu.x/azuchi.x (same DirectX binary format). Add a small test iterating all 7 `.x` files asserting ≥1 mesh with in-range indices each. Fix any format variant if one fails.

### P2-C: Generalize the emitter to all 7 tours  [sonnet]
Refactor `quarry/quarry/tour3d.py`: `build_tour(container_path, out_dir) -> summary` and `build_all(out_root) -> dict[tour -> summary]`, keeping `build_acropolis` as a thin wrapper (call `build_tour` on the acr container). Each tour emits `output/3dvt/<tour>/<tour>.{gltf,bin,scene.json,hotspots.json}` from its own inner files: `.x` (triangles) + `.3wm` meshes (triangles or points) + `.3cl` if present (points) + `.3lt` lights + `.3sc` hotspots. Resolve the container→tour-name mapping by the base name of the `.x`/`.3lt` file (e.g. `/rom.x` → `rom`). Emit embedded `.3wm` textures as glTF images/materials if feasible (else document deferral). Update tests.

### P2-D: Validate all 7 tours  [sonnet]
Extend `validate_tour3d.check_invariants` to be tour-agnostic (don't hardcode Acropolis-specific counts / the non-empty-lights rule per tour). Add a test that runs `build_all` and asserts `check_invariants == []` for every tour. Produce all 7 tours' artifacts. Consolidate a short `docs/formats/3dvt-tours.md` cataloguing the 7 tours + per-tour output summary.

## Risks
- **`.3wm` connectivity** may be hard/delta-coded → point-cloud fallback per file (accepted by user). Timebox the connectivity crack in P2-A1.
- Texture material wiring in glTF adds complexity → deferrable (emit geometry first, textures as follow-up) without blocking.
- Some tours may use `.x`/`.3lt` variants that differ subtly → caught by P2-B and per-tour validation.
