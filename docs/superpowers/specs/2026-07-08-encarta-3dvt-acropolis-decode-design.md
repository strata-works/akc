# Encarta 3-D Virtual Tour — Acropolis decode spike

**Date:** 2026-07-08
**Status:** Design approved; ready for implementation plan
**Scope:** First sub-project of the larger 3DVT restoration (see "Program context" below)

## Summary

Reverse-engineer and document **all** the proprietary 3-D Virtual Tour (3DVT)
formats used by the Encarta Acropolis tour, and emit a neutral, renderer-agnostic
intermediate representation (glTF + JSON) that is **geometrically complete** — the
full scene, not just the base mesh. **No reader/Flutter rendering is in scope for
this phase.** This spike de-risks and informs the later "materialize into corpus"
and "render in the reader" sub-projects.

## Program context (the larger restoration)

Restoring Encarta's interactive 3-D Virtual Tours as a reader experience, a sibling
to the already-restored MindMaze game. The full program decomposes into three
sub-projects, each getting its own spec → plan → implementation cycle:

- **A. Decode spike + spec (THIS DOCUMENT)** — RE the formats, emit an intermediate
  representation, prove it's correct offline.
- **B. Materialize** tour assets into the quarry corpus (alongside articles/MindMaze).
- **C. Render** an interactive tour in the reader (Flutter).

Only sub-project A is specified here.

## What we already know (from exploration)

The Acropolis tour lives at `~/Downloads/encarta/CONTENT/WORLD/7015/` as **7 EIT
containers** (`ITOLITLS` / Microsoft Reader LIT format, ~40 MB total). It is the
only tour present under `CONTENT/WORLD/`, so scope is naturally this one tour.
The existing `akc` LIT parser (`strata_akc_dump/lit.py`, `EitFile`) already extracts
the inner files. `04257.EIT` alone holds 118 inner files.

Inner format zoo (from `04257.EIT`):

| Format | Count | What it is |
|---|---|---|
| `.x`   | 1 (`acr.x`, 2 MB) | **Standard DirectX `.x` mesh** — magic `xof 0302bin 0032`, named materials (`A_parthenon_base_material`). The base Parthenon geometry. |
| `.3sc` | 6 | Quote-padded **plaintext scripts**. `setText.3sc` holds the hotspot DSL: `2D._H26.TEXT=^Coloring the Sculptures^; ...ANCHORPOINT=0.42,1.44,3.98,183.64; ...icon=6; ...MACRO.MOUSEUP=SCRIPT...`. Labels, 3D-anchored hotspots, click behaviours, load sequence, lights, statues list. |
| `.3cl` | 7 | Binary object meshes (`carytid`, `cartidm`, `chariot`, `nike`, `floral`, `brzath`, `wordcld`). `03 00 00 00` version header + `[size,id,type]` chunk records. Contain float geometry + **embedded BMP textures** (`BM` markers) + **zlib sections** (`78 9c`). |
| `.3lt` | 1 (`acr.3lt`, 1.1 MB) | Scene graph / lighting: named nodes (`_TORCH4`, `_TORCH5`) + float transforms. |
| `.3wm` | 1 (`acr.3wm`, 955 KB) | Geometry variant; contains zlib sections. |
| `.32d` | 2 (`begin`, `lh`) | 2-D overlay/UI defs; `lh.32d` references a build path `...\3DVT\Acropolis\working\3DVTicon.bmp` ("3DVT" = 3-D Virtual Tour). |
| jpg/bmp/gif/cur | 79 | Textures + cursors. |

**The engine binary exists and is the ground-truth reference.**
`AREF/COMPNTS/ACTX3DX3.OCX` (1.2 MB PE / ActiveX control, uses `DDRAW.dll` +
Direct3D) is the loader/renderer for these formats. Its strings confirm:

- `3DX3 Save Cloud (*.3cl)` → `.3cl` is the "3DX3 Cloud" saved-mesh format.
- It parses **standard DirectX Retained-Mode templates**: `MeshObject`,
  `MeshNormals`, `MeshTextureCoords`, `MeshMaterialList`, `MeshFace`,
  `MeshVertexColors`, `MeshFaceWraps`, `ProgressiveMesh`, each with a `Process*`
  function.
- `Error -- Vertex Table >= 65535 (Direct3Ds limit)` → 16-bit vertex indices.
- It parses the `.3sc` DSL (`ANCHORPOINT`, `MOUSEUP` present in its strings).

**Conclusion:** the "proprietary" `.3cl`/`.3lt` binaries are a thin **3DX3 chunk
wrapper around the same DirectX Retained-Mode mesh templates as the `.x` file**. The
tour is real-time 3-D (mesh + materials + scene graph + scripted hotspots), **not**
panoramic QuickTime-VR nodes — resolving a previously-open question. The OCX is the
reference for every ambiguous field.

## Definition of done

1. `docs/formats/3dvt-format.md` — byte-level spec of `.3cl`, `.3lt`, `.3wm`,
   `.32d`, `.3sc`, and the `.x` usage, including the 3DX3 chunk container, the
   RM-template dispatch, zlib sections, and embedded-texture layout.
2. `acropolis.gltf` — merged, geometrically complete: `acr.x` (Parthenon) **plus**
   all 7 `.3cl` objects, each placed by the transforms in `acr.3lt`.
3. `acropolis.scene.json` — node transforms, lights, camera/load sequence.
4. `acropolis.hotspots.json` — labels, 3-D anchor points, icons, mouse macros
   (from the `.3sc` scripts).
5. Validation suite passing (see "Validation").

Explicitly **out of scope:** any reader/Flutter rendering; quarry corpus
materialization; decoding tours other than 7015 (none are present anyway).

## Approach: hybrid OCX-guided byte reverse-engineering

Use `ACTX3DX3.OCX` as ground truth — template names, `Process*` functions, RTTI,
and targeted disassembly where a field is ambiguous — to drive and confirm
black-box byte parsing of the data files. Every field is grounded in the actual
parser rather than guessed. This mirrors the proven MindMaze `ENCARTA.EXE` decode
method.

**Alternatives considered:**
- *Pure black-box byte RE* — faster to start, but no ground truth → misread-field
  risk; rejected.
- *Full disassembly-first* — most rigorous, too slow for a spike when the template
  names already reveal the model; rejected. (Targeted disassembly is still used for
  ambiguous fields under the chosen hybrid.)

## Architecture

Code location follows the existing repo split: **akc decodes bytes, quarry produces
artifacts.**

**akc — `strata_akc_dump/`**
- `dxrm.py` — a small, self-contained DirectX Retained-Mode template reader. Handles
  both `xof`-header `.x` files (text and binary variants) and the RM template
  payloads embedded inside `.3cl`/`.3lt`. Emits a neutral in-memory mesh IR
  (vertices, faces, normals, UVs, material list). **No `assimp` or other heavy
  native dependency** — the `.x` RM template set is small and documented.
- `threedvt.py` — the 3DX3 chunk-container parser: the `03 00 00 00` header +
  `[size, id, type]` record walk, zlib-section inflate, embedded-BMP extraction,
  and dispatch of chunk payloads to `dxrm.py`. Also contains the `.3sc` DSL
  tokenizer/parser and `.32d`/`.3wm` handling.

**quarry — `quarry/`**
- `tour3d.py` — consumes the akc decoders and emits `acropolis.gltf`,
  `acropolis.scene.json`, and `acropolis.hotspots.json`. Owns the IR→glTF mapping
  (RM templates → glTF meshes/materials/textures) and node placement.

## Data flow

```
7015/*.EIT
  → akc lit.py (EitFile)                inner files (.x, .3cl, .3lt, .3sc, ...)
  → akc threedvt.py / dxrm.py           decode → in-memory IR
        (meshes, nodes, materials, textures, hotspots)
  → quarry tour3d.py                    emit
  → acropolis.gltf + scene.json + hotspots.json
```

## Validation (invariants + headless render)

**Machine invariants (automated):**
- vertex/index counts consistent per mesh;
- all face indices `< vertex_count`;
- UVs within `[0, 1]` (or documented deviation);
- bounding boxes within a plausible scene extent;
- every material/texture reference resolves to an extracted asset;
- **byte coverage** — every input byte of each `.3cl`/`.3lt`/`.3wm` is accounted for
  by the parser (catches silently-skipped sections).

**Headless render (human eyeball):**
- render the emitted `acropolis.gltf` to PNG snapshots with an offline headless
  tool (no reader/Flutter);
- eyeball against reference Acropolis screenshots.

**Reference-imagery dependency & fallback:** eyeballing ideally uses a few original
Encarta Acropolis screenshots. These are *not* required to pass the spike — if
unavailable, we fall back to (a) geometric plausibility of the headless render and
(b) cross-checking that the embedded textures map onto the correct surfaces. Capturing
original screenshots is a nice-to-have, not a blocker.

## Primary risks & mitigations

1. **`.3cl` chunk → RM-template mapping is not 1:1** (e.g. `ProgressiveMesh` /
   `MeshVertexColors` variants need special handling). *Mitigation:* the OCX
   `Process*` functions are the exact reference; byte-coverage invariant flags any
   unmapped chunk.
2. **zlib sections may wrap non-mesh data.** *Mitigation:* inflate and classify each
   section; byte-coverage catches misses.
3. **Reference screenshots may be unavailable.** *Mitigation:* documented fallback
   above; not a blocker.
4. **`.x` binary-format edge cases** (binary vs text, float32 vs float64 headers).
   *Mitigation:* `dxrm.py` reads the `xof` header (`0302bin 0032`) and branches
   accordingly; `acr.x` is `bin 0032`.

## References

- Source data: `~/Downloads/encarta/CONTENT/WORLD/7015/*.EIT`
- Engine binary: `~/Downloads/encarta/AREF/COMPNTS/ACTX3DX3.OCX`
- Existing LIT extractor: `akc/strata_akc_dump/lit.py` (`EitFile`)
- Prior art (method): MindMaze `ENCARTA.EXE` reverse-engineering
