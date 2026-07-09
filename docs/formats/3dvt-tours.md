# Encarta 3-D Virtual Tours — catalogue of all 7 decoded tours (task P2-D)

`CONTENT/WORLD/7015/` holds **7 sibling `.EIT` containers**, each a
completely different Encarta 3-D Virtual Tour ("3DX3"). This note catalogues
all 7 — subject identity, source container, and the per-tour output summary
from `quarry.tour3d.build_all` — now that `quarry/validate_tour3d.py` is
tour-agnostic and every tour's emitted `<tour>.{gltf,bin,scene.json,
hotspots.json}` deliverable passes `check_invariants` with zero violations
(task P2-D). See [`3dvt-format.md`](3dvt-format.md) for the byte-level format
notes (`.x`/`.3cl`/`.3lt`/`.3sc`/`.3wm`) and
[`3dvt-3wm-re.md`](3dvt-3wm-re.md) for the `.3wm` world-mesh reverse
engineering.

## The 7 tours

| Tour code | EIT container | Real-world subject | Confidence |
|---|---|---|---|
| `acr` | `04257.EIT` | Acropolis (Athens — Parthenon, caryatids, Nike, Athena Parthenos) | confirmed |
| `rom` | `05285.EIT` | Rome | confirmed |
| `bea` | `05916.EIT` | *unidentified* | **guess** — no confirmed subject; 9 `.3wm` levels suggest a multi-storey structure, but no decoded string/asset name pins it down |
| `per` | `05917.EIT` | Persepolis | **guess**, derived from the tour code (`per`) and the `.3lt`/geometry naming convention matching the other confirmed codes |
| `col` | `05918.EIT` | Colosseum | **guess**, derived from the tour code (`col`) + geometry shape (circular/tiered, 11 `.3wm` levels consistent with amphitheater tiers) |
| `abu` | `05919.EIT` | Abu Simbel | **guess**, derived from the tour code (`abu`) |
| `azuchi` | `05920.EIT` | Azuchi Castle (Japan) | confirmed (full name spelled out in the tour code and `Azuchi.3lt` filename) |

Only `acr`, `rom`, and `azuchi` have corroborating evidence beyond the short
tour code itself (`acr`/`rom` match named tours documented elsewhere in the
design docs; `azuchi` is spelled out in full, not abbreviated). `bea`, `per`,
`col`, `abu` are inferred short-code guesses per the phase-2 plan's table —
flagged here explicitly as **guesses**, not verified identifications. `bea`
in particular has no confirmed subject at all.

## Per-tour output summary

Generated via `tour3d.build_all(out_root)` against the real corpus
(`~/Downloads/encarta/CONTENT/WORLD/7015/`). Column names are the actual
keys returned in each tour's summary dict:

| tour | tri_meshes | wm_meshes (exact/scan) | point_clouds | vertices | points | lights | hotspots | skipped |
|---|---:|:---:|---:|---:|---:|---:|---:|---|
| `acr` | 1,543 | 1 (0/1) | 6 | 56,762 | 498,125 | 71 | 108 | `wordcld.3cl` |
| `rom` | 3,696 | 7 (5/2) | 0 | 109,632 | 0 | 105 | 0 | `lhfuncs.3sc`, `setText.3sc` |
| `bea` | 2,330 | 9 (7/2) | 0 | 150,013 | 0 | 228 | 76 | (none) |
| `per` | 1,346 | 2 (0/2) | 0 | 143,514 | 0 | 80 | 85 | (none) |
| `col` | 2,853 | 10 (6/4) | 0 | 149,679 | 0 | 299 | 72 | `STAIR5.3WM` |
| `abu` | 532 | 1 (0/1) | 0 | 49,600 | 0 | 128 | 94 | (none) |
| `azuchi` | 7,328 | 13 (5/8) | 0 | 179,253 | 0 | 203 | 92 | (none) |

- `tri_meshes` — triangle meshes from `.x` (base geometry) plus `.3wm`
  (world-mesh floors/levels/stairs), all emitted as indexed TRIANGLES glTF
  primitives.
- `wm_meshes` — the subset of `tri_meshes` decoded from `.3wm` specifically;
  `exact`/`scan` are the two `.3wm` decode modes (see `3dvt-3wm-re.md`) —
  "exact" is a header-bounded byte-exact decode, "scan" is the bbox-clipped
  heuristic fallback for the segmented on-disk variant. Every tour exercises
  at least one `.3wm` file; both modes appear across the corpus.
- `point_clouds` — `.3cl` quantized point clouds (statues). Only `acr` has
  any (`.3cl` files simply don't exist in the other 6 containers).
- `vertices` / `points` — total vertex count across triangle meshes /
  point clouds respectively.
- `lights` — `.3lt` point-light count (varies widely per tour's authored
  scene — this is not a correctness signal, see the validator note below).
- `hotspots` — `.3sc`-derived clickable/labeled hotspots. `rom` has zero
  because both of its `.3sc` files containing hotspot data
  (`lhfuncs.3sc`, `setText.3sc`) use an `ANCHORPOINT` value with a `:`
  separator (`29.952488:1.926795`) instead of the expected `,`, which
  `strata_akc_dump.threedvt.parse_3sc` cannot parse; `tour3d._assemble_tour`
  catches this per-file and skips it (logged, non-fatal) rather than failing
  the whole tour. This is a real data-format gap, not a P2-D validator issue
  — flagged as a follow-up in the P2-C report.
- `skipped` — inner filenames that failed to decode and were dropped
  (per-file try/except, logged, non-fatal to the rest of the tour):
  `wordcld.3cl` (acr, pre-existing `.3cl` v2 framing mismatch),
  `STAIR5.3WM` (col, genuinely truncated/degenerate file), `lhfuncs.3sc` +
  `setText.3sc` (rom, the `ANCHORPOINT` `:`-vs-`,` quirk above).

## Validation (task P2-D)

`quarry/validate_tour3d.check_invariants(out_dir)` was generalized from an
Acropolis-only validator (hardcoded `acropolis.gltf`/`.bin`/etc. filenames)
to a tour-agnostic one: it auto-discovers the tour's basename from the
single `.gltf` file present in `out_dir`, so the same function validates any
of the 7 tours' isolated output subdirectories without modification.

The "lights must be non-empty" hard-fail rule from the Acropolis-only
version was relaxed to a structural check (if `lights` is present, each
entry must have `name`/`position`/`color`; an empty or short list is not a
defect) — light count is a property of each tour's authored `.3lt` scene,
not a correctness signal, and ranges from 71 (`acr`) to 299 (`col`) across
the corpus with no reason to expect a floor.

All hard invariants (bufferView bounds, POSITION accessor min/max, POINTS
primitives having `COLOR_0` and no `indices`, triangle primitives having
non-empty `indices`, hotspot anchors being 4-tuples, scene node transforms
being 16 floats) are unchanged and unrelaxed. Confirmed against every one of
the 7 tours' real generated output:

```
acr -> OK (no violations)
rom -> OK (no violations)
bea -> OK (no violations)
per -> OK (no violations)
col -> OK (no violations)
abu -> OK (no violations)
azuchi -> OK (no violations)
```

See `quarry/tests/test_tour3d_all_invariants.py` for the automated
regression test (builds all 7 tours via `tour3d.build_all` into a temp
directory and asserts `check_invariants == []` for each).
