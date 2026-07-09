# ACTX3DX3.OCX `.3cl` loader — reverse-engineering findings (sub-task 5a)

**Binary:** `~/Downloads/encarta/AREF/COMPNTS/ACTX3DX3.OCX` (32-bit x86 PE, coff-i386,
ImageBase `0x10000000`, links `DDRAW.dll` + Direct3D Retained Mode).
**Tool:** `tools/ocx_disasm.py` (pefile + capstone; string xref, function disasm,
prologue walk-back, jump-table decode).
**Cross-referenced against:** real inner files `nike.3cl`, `floral.3cl`,
`carytid.3cl`, `cartidm.3cl`, `brzath.3cl`, `chariot.3cl` from tour `7015`.

Legend: **[C]** = confirmed by tracing disassembly / verified against file bytes.
**[I]** = inferred / hypothesis not fully proven.

---

## TL;DR (the crux answer)

**The `.3cl` files, as extracted from the EIT/LZX container, are NOT DirectX `.x`
(DXFILE) binary files, and are NOT parsed by the DXFILE engine that dominates the
`.3cl`/mesh string neighbourhood of the OCX.** They are a **custom little-endian
binary format** `[u32 version][u32 count][count × 16-byte records][u32 trailer]`,
where the record fields are dominated by **16-bit quantized integers**, not floats.

The OCX *does* contain a complete DirectX binary-`.x` parser and a D3DRM template
graph-walker (fully mapped below), but that machinery loads `.x`-template mesh data
that carries the standard `xof 0302bin 0032` magic — **which none of the `.3cl`
files contain** (`b'xof'` / `b'bin '` are absent from every `.3cl`). So the DXFILE
parser is a *sibling* code path, not the `.3cl` cloud loader. The `.3cl`-specific
loader was not located via string xrefs because the only `.3cl` string occurrences
in the OCX are file-dialog filters ("Save Cloud (*.3cl)|*.3cl|…"), not code that
reads the format.

**Geometry-encoding hypothesis (INFERRED, evidence-backed):** vertices are stored
as **16-bit quantized (fixed-point) coordinates** inside the 16-byte records — NOT
as float32 arrays and NOT reconstructed via the DXFILE `FLOAT_LIST` path. A global
scale/offset (likely the bounding-box extents in the header/trailer region) would
dequantize them. This must be confirmed in 5b by locating the custom loader (see
"Recommended next step").

---

## 1. What I confirmed in the disassembly

### 1.1 There is a full DirectX binary-`.x` (DXFILE) parser  **[C]**

Reached from the diagnostics `"Load: File version not >= 302"` (`0x10116cd0`) and
`"Load: File not bin"` (`0x10116cf0`), both pushed inside the loader gate at
`0x1005d900`–`0x1005d935`:

- `call 0x1005d780` → reads a header field via `atoi` (`0x100c30e7`, confirmed: skips
  ws via ctype `&8`, handles `-` `0x2d`) and returns the file version.
- `cmp eax, 0x12e` (**302**) → requires DXFILE format version ≥ 3.2.
- `call 0x1005d720` → `is_binary`: checks header bytes `[this+0xa0..0xa2] == 'b','i','n'`.
- Only if **both** pass does it `call 0x1005db40` (the parse driver).

The file-open path (`0x1005d850`–`0x1005d8fe`) reads the whole file into a malloc'd
buffer `[this+0x20]`, records size in `[this+0x1c]`, and copies the **first 16 bytes**
into a header struct at `[this+0x98]` — i.e. it expects the standard 16-byte ASCII
magic **`xof 0302bin 0032`** (`0x9c`='0302'→version, `0xa0`='bin '→binary flag).

### 1.2 The DXFILE token reader + its jump table  **[C]**

`sub_1005ae60` is the token reader. Parse cursor `[this+0x18]` starts at **0x10**
(skips the 16-byte magic); base buffer `[this+0x20]`; end `[this+0x1c]`.

```
ebx = [this+0x18] + [this+0x20]     ; cursor
edx = word[ebx]                     ; read u16 token
edx--; cmp edx,6; ja default
jmp dword [edx*4 + 0x1005b0d0]      ; 7-entry jump table
```

**Jump table @ `0x1005b0d0` (index = token−1), decoded [C]:**

| token | value | handler VA   | DXFILE meaning | stored to |
|-------|-------|--------------|----------------|-----------|
| 1 | NAME        | `0x1005aea1` | `[u16=1][u32 len][len bytes]`        | `[this+0x70]` (object name) |
| 2 | STRING      | `0x1005aeec` | `[u16=2][u32 len][bytes][opt 0x14]`  | `[this+0x74]` |
| 3 | INTEGER     | `0x1005af64` | `[u16=3][u32 value]`                 | `[this+0x78]` |
| 4 | (default)   | `0x1005b0bb` | fallthrough / CLOSE_BRACE handled elsewhere | — |
| 5 | GUID        | `0x1005af82` | `[u16=5][u32][u16][u16][2×u16][u32]` | `[this+0x84..0x8c]` |
| 6 | INTEGER_LIST| `0x1005afe3` | `[u16=6][u32 count][count×u32]`       | `[this+0x90]` (malloc'd int array) |
| 7 | FLOAT_LIST  | `0x1005b052` | `[u16=7][u32 count][count×f32]`       | `[this+0x94]` (malloc'd float array) |

Tokens 6 and 7 both: read `count` u32 at cursor+2, `malloc(count*4)` (via
`sub_100dbb18` / `[0x100fb334]`), then loop copying `count` dwords. **Token 7's
array is the vertex/normal/UV float data; token 6's array is the face-index data** —
in a *genuine* DXFILE. `[this+0x70]` (the NAME) is what the graph-walker dispatches on.

### 1.3 The D3DRM template graph-walker + dispatch  **[C]**

`sub_1005b0f0` is a **string-keyed dispatcher** over the current object's name
(`[this+0x70]`). It is a `strcmp` chain (`sub_100c2bcf` = strcmp), not a numeric jump
table, matching the DirectX Retained-Mode `.x` template vocabulary and calling a
dedicated handler per template:

| template name | handler VA |
|---|---|
| `Frame` | `0x1005b5e0` |
| `FrameTransformMatrix` | `0x1005b500` |
| `Mesh` | `0x1005c800` |
| `MeshNormals` | `0x1005c620` |
| `MeshMaterialList` | `0x1005c480` |
| `Material` | `0x1005bf10` |
| `MeshTextureCoords` | `0x1005bdb0` |
| `TextureFilename` | `0x1005bc60` |
| `Animation` / `AnimationKey` / `AnimationOptions` / `AnimationSet` | `0x1005b860/…960/…ab0/…ac0` |
| `ProgressiveMesh` | `0x1005bb70` |
| `Boolean` / `Boolean2d` | `0x1005b3d0 / 0x1005b470` |
| `MeshFace` / `MeshFaceWraps` | `0x1005b480 / 0x1005b490` |

The `Mesh` handler `0x1005c800` contains all the `ProcessMesh*` diagnostics
(`ProcessMesh`, `ProcessMeshNormals`, `…MaterialList`, `…TextureCoords`,
`…FaceVerticesCount != …NormalsFaceNormalsCount`) and the
`"Vertex Table >= 65535 (Direct3Ds limit)"` cap — i.e. this is where a DXFILE-loaded
`Mesh` template is turned into a Direct3D RM `MeshObject`.

### 1.4 The parse driver  **[C]**

`sub_1005db40`: `[this+0x18]=0x10`; loop `while [this+4]==0 && [this+0x18] < [this+0x1c]:
read token (sub_1005ae60); if token==NAME → dispatch (sub_1005b0f0)`. Standard DXFILE
object-graph walk. Special-cases a top-level `Material` block.

---

## 2. Why this parser does NOT load the `.3cl` files  **[C]**

Verified against real bytes:

1. **No magic.** `b'xof'` and `b'bin '` are **absent** from every `.3cl`
   (`data.find(b'xof') == -1`). The `is_binary` check (`[this+0xa0]=='bin'`) and the
   version-≥302 check would both **fail**, so control never reaches `sub_1005db40`
   for these files.
2. **The header is numeric, not ASCII.** `.3cl` bytes 0–7 are `03 00 00 00`
   (`version=3`, a small integer) and `<u32 count>`, not the ASCII `xof 0302…`.
   The DXFILE `atoi` on `'0302'` yields 302; on the raw `.3cl` header it does not.
3. **The body does not parse as DXFILE tokens** at offset 0, 8, or 16, at any
   alignment: the longest clean run of valid tokens is 2. The `FLOAT_LIST`/`INT_LIST`
   grammar (which is unambiguous once you hit token 6/7 with a count) never tiles the
   file.

The `.3cl` string only appears in the OCX as GUI dialog filter strings
(`0x10114f70` "3DX3 Save Cloud (*.3cl)|…", plus `0x10114f75/f7a`), never in code that
reads the format. The version-2/3 custom "cloud" loader therefore lives on a code
path not anchored by any of the strings we have (likely an OLE `IPersistStream`/
`LoadFromStream` method — `LoadFromStream`@`0x101134d7` exists but has no direct
imm xref, consistent with a vtable dispatch). Locating it is 5b's job.

---

## 3. The actual `.3cl` custom format (measured)  **[C] framing / [I] semantics**

### 3.1 Framing — confirmed, tiles every file byte-exactly  **[C]**

```
offset 0 : u32 version        (2 or 3; all tour files = 3; wordcld.3cl = 2 elsewhere)
offset 4 : u32 count          (number of 16-byte records)
offset 8 : count × 16 bytes   (the record stream)
offset 8+count*16 : u32 trailer   (a small integer; e.g. nike=0x51, carytid=0x11c)
```

Verified: `8 + count*16 + 4 == file length` for nike/floral/carytid/etc. The trailer
is a small count (plausibly a group/object count).

### 3.2 Record layout & field statistics  **[C] measured / [I] meaning**

Per-record 16 bytes, previously modelled as `[u16 id][u16 type][12-byte payload]`.
**Caution:** treating this as fixed 16-byte records with independent fields decodes
to nonsense (the value `0xFFC00000` and constants like `0x9CF3`, `0x630C` straddle
the 16-byte grid, and payload-as-float32 gives NaNs). The 16-byte tiling is
arithmetically exact but is **not** the semantic record boundary — the real stream is
variable-width, mislabelled as fixed records by the earlier probe.

Measured facts on the u16 value distribution (body of `carytid.3cl`):
- 48,491 distinct u16 values; `0` is by far the most common (178,865).
- A tight high cluster around **23210/23242/23243/23275** (thousands of hits each)
  co-occurring with wrap-around values **65519–65522** (= signed −13…−17).
- A low cluster of small magnitudes **21–32**.

This two-band, near-constant-plus-jitter pattern is the signature of **16-bit
quantized (fixed-point) coordinates**: one axis pinned near a constant plane
(~23243) while another oscillates around 0 (the ±small and the 6552x=−small values).
`nike.3cl` shows the same shape with a dominant recurring `25356` (0x630C).

### 3.3 Not floats, not DXFILE float-lists  **[C]**

No interpretation of the payload as IEEE-754 float32 (at any of the 4 byte
alignments) produces a coherent, bounded coordinate stream — confirming Task-4's
"payloads are small ints, no float arrays" and ruling out the DXFILE `FLOAT_LIST`
mechanism (§1.2) for this format.

---

## 4. Geometry-encoding conclusion

**CONFIRMED [C]:**
- `.3cl` is a proprietary binary cloud format with a `[ver][count][16B records][trailer]`
  frame; it is **not** a DirectX `.x`/DXFILE binary and is not read by the OCX's
  DXFILE parser (`sub_1005ae60`) or D3DRM template walker (`sub_1005b0f0`).
- The OCX's mesh geometry machinery (Mesh/MeshFace/MeshNormals/MeshTextureCoords →
  D3DRM `MeshObject`, capped at 65535 vertices) operates on **DXFILE-loaded**
  templates, i.e. on the `.x`-style content, not on `.3cl` clouds directly.
- The `.3cl` payload is integer, not float.

**INFERRED [I] (evidence-backed hypothesis for 5b):**
- Vertices are **16-bit quantized coordinates** packed in the record stream, to be
  dequantized by a global scale + offset (the file likely stores a bounding box /
  extents; candidate locations are the trailer and the low-order header words).
- The `type`/`id` u16 fields are most likely **structural opcodes and/or delta-coded
  indices** for a variable-width stream (a point/particle "cloud"), not a fixed
  per-record type — hence the max-`type` value scaling loosely with record count
  rather than with a fixed ~285-entry enum.
- Given the file name ("Save **Cloud**") and the point-cloud framing, geometry may be
  a **quantized point/splat cloud** rather than an indexed triangle mesh; face
  connectivity may be absent or implicit. This would explain why the mesh-template
  machinery (which needs explicit MeshFace lists) is a separate path.

---

## 5. What I could NOT determine

- The exact `.3cl` custom-loader function address (no string anchor; needs a
  data-driven / vtable trace — see below). Everything about the *custom* record
  semantics in §3.2–§4 is therefore measured-from-bytes + inferred, not traced.
- The precise quantization scale/offset and which record fields are X/Y/Z vs index
  vs opcode.
- Whether `.3cl` encodes faces at all, or only points.

---

## 6. Recommended next step for 5b

1. **Find the custom loader by data, not strings.** The `.3cl`/`.3cp` dialog filters
   sit near a class-factory / `IPersistStream` table. Trace the OCX's OLE load path:
   dump the control's vtable and follow `IPersistStreamInit::Load` /
   `LoadFromStream`(`0x101134d7`) — the version-2/3 branch that reads `[buf+0]` and
   compares to 2/3 then reads `[buf+4]` as a count and loops with stride 16 is the
   target. `ocx_disasm.py` can scan `.text` for `cmp reg, 2` / `cmp reg, 3` sites
   near a `count*16` stride loop.
2. **Or brute-force the quantization empirically:** take a `.3cl` with a known real-
   world scale (e.g. the caryatid), extract all 16-bit words, hypothesize signed
   fixed-point at various fractional bits, and look for a scale/offset that yields a
   bounded, statue-shaped point cloud; validate the bbox against the tour scene.
3. Cross-check any recovered points against the paired `.3sc`/`.32d` scene files for
   placement, and against the DXFILE `.x` templates (if any are referenced by name)
   for material/texture linkage.

---

## Appendix: key addresses

| what | VA |
|---|---|
| DXFILE loader gate (version/bin check + diagnostics) | `~0x1005d850`–`0x1005d935` |
| `atoi` (header version parse) | `0x100c30e7` |
| `is_binary` (`'bin'` check) | `0x1005d720` |
| version getter | `0x1005d780` |
| DXFILE parse driver | `0x1005db40` |
| **DXFILE token reader** | `0x1005ae60` |
| **token jump table (7 entries)** | `0x1005b0d0` |
| D3DRM template dispatcher (strcmp chain) | `0x1005b0f0` |
| `strcmp` | `0x100c2bcf` |
| `Mesh` handler (→ D3DRM MeshObject, ProcessMesh) | `0x1005c800` |
| `MeshNormals` / `MeshMaterialList` / `MeshTextureCoords` | `0x1005c620 / 0x1005c480 / 0x1005bdb0` |
| malloc helpers | `0x100dbb18`, `[0x100fb334]` |

---

## 5b addendum — custom cloud loader located; record semantics confirmed

Found by **data-flow static analysis** (not string xref): scanned `.text` for
backward-branch loops whose body does `fild` (int→float) together with a
`movsx word` read and a 16-byte stride. Only three loops matched; two are the
geometry code for the cloud record buffer.

### The point-record conversion loop — `0x100198ca`  **[C]**

Inside a `thiscall` method beginning at **`0x10019570`** (SEH prologue; reached
via the vtable at `0x100fc590`, offset `+0x188`, i.e. an OLE load path — no
direct `call imm` xref, matching 5a's `IPersistStream` prediction). The loop
reads a **16-byte source record** (`add edi, 0x10`) and writes a **20-byte
in-memory vertex** (`add esi, 0x14`):

```
movsx eax, word [edi-4] ; fild ; fstp [dst+0]   ; X int16 -> float
movsx edx, word [edi-2] ; fild ; fstp [dst+4]   ; Y int16 -> float
movsx ecx, word [edi+0] ; fild ; fstp [dst+8]   ; Z int16 -> float
mov   ecx, [edi+4]      ; mov  [dst+0xc], ecx    ; dword @rec+8 copied verbatim (angle f32)
mov   word [dst+0x10], 0
mov   cx,  word [edi+8] ; mov  word [dst+0x12], cx ; word @rec+12 copied verbatim (RGB565)
```

So a `.3cl` record maps `off0=X, off2=Y, off4=Z (int16), off8=float32 angle,
off12=uint16 RGB565`, with off6/off14 zero padding. **The X/Y/Z are `fild`'d
with NO scale** — the stored int16s are the model coordinates (dequant = identity).

A *second* pass in the same function (`0x10019921+`) re-reads the just-converted
X and Z floats, `fmul`s them by the constant at `[0x100fc264]` (= **`524288.0`**
= 2^19), and `_ftol`s (`0x100c2ba8`) them into a separate integer buffer — a
secondary internal fixed-point re-quantization, **not** the display scale.

### The bounding-box loop — `0x1001f9c0`  **[C]**

Independent confirmation. Reads `count` from `[this+0x190]`, record array from
`[this+0x18c]`, seeds min/max from `word [rec+2]`, then loops `add ecx, 0x10`
(16-byte stride) reading a `word` coordinate and `fild`/`fcomp`-ing it — proving
both the 16-byte record stride and the signed-int16 coordinate interpretation.

The record array pointer and count live at object offsets **`+0x18c`** (ptr) and
**`+0x190`** (count); the class vtable is `0x100fc590` and its constructor is at
`0x1001ab80+`.

### Points-vs-mesh — POINTS  **[C]**

No `.3cl` code path builds a face/index list from this buffer; the buffer is
consumed only as a per-point stream (convert loop + bbox loop + a per-point
color-unpack at `0x10019a00`, which `shr`/`and`s the `+0x12` word into 5-bit
channels — RGB565). The DXFILE Mesh/MeshFace machinery (§1–§4) is a separate
`.x` path and never touches the `.3cl` cloud buffer. `.3cl` is a colored,
per-point-oriented **point cloud**, not a triangle mesh.
