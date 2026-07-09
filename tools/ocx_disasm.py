#!/usr/bin/env python3
"""ocx_disasm.py — reusable pefile + capstone helper for 32-bit x86 PE analysis.

Built for reverse-engineering ACTX3DX3.OCX (the Encarta 3DX3 engine) but works on
any 32-bit x86 PE. Provides:

  * file-offset <-> VA mapping
  * string-VA cross-reference finder (scans .text for imm32 operands == VA)
  * function disassembly (walk from an address until `ret` / next prologue)
  * call/jmp target resolution
  * jump-table decoding (read u32 entries out of a data section)

Importable module + a small __main__ CLI.

Usage (CLI):
  python tools/ocx_disasm.py <ocx> xref 0x10114f69
  python tools/ocx_disasm.py <ocx> func 0x10012340
  python tools/ocx_disasm.py <ocx> table 0x100fc000 285
  python tools/ocx_disasm.py <ocx> strings 3cl MeshObject
"""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from typing import Iterator, Optional

import capstone
import pefile


@dataclass
class Section:
    name: str
    va: int          # virtual address of section start
    vsize: int       # virtual size
    raw_ptr: int     # file offset of raw data
    raw_size: int    # size of raw data
    data: bytes = field(repr=False)

    @property
    def va_end(self) -> int:
        return self.va + max(self.vsize, self.raw_size)

    def contains_va(self, va: int) -> bool:
        return self.va <= va < self.va_end


class PEImage:
    """Loads a PE and provides offset/VA mapping + capstone disassembly."""

    def __init__(self, path: str):
        self.path = path
        self.pe = pefile.PE(path)
        self.image_base = self.pe.OPTIONAL_HEADER.ImageBase
        self.sections: list[Section] = []
        with open(path, "rb") as fh:
            self._raw = fh.read()
        for s in self.pe.sections:
            name = s.Name.rstrip(b"\x00").decode("latin-1")
            va = self.image_base + s.VirtualAddress
            raw = self._raw[s.PointerToRawData : s.PointerToRawData + s.SizeOfRawData]
            self.sections.append(
                Section(name, va, s.Misc_VirtualSize, s.PointerToRawData,
                        s.SizeOfRawData, raw)
            )
        self.md = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_32)
        self.md.detail = True

    # --- section lookup -------------------------------------------------
    def section_of_va(self, va: int) -> Optional[Section]:
        for s in self.sections:
            if s.contains_va(va):
                return s
        return None

    def section_by_name(self, name: str) -> Optional[Section]:
        for s in self.sections:
            if s.name == name:
                return s
        return None

    # --- VA <-> data ----------------------------------------------------
    def read(self, va: int, n: int) -> bytes:
        s = self.section_of_va(va)
        if s is None:
            raise ValueError(f"VA {va:#x} not in any section")
        off = va - s.va
        return s.data[off : off + n]

    def read_u32(self, va: int) -> int:
        return int.from_bytes(self.read(va, 4), "little")

    def read_u16(self, va: int) -> int:
        return int.from_bytes(self.read(va, 2), "little")

    def read_cstr(self, va: int, maxlen: int = 256) -> bytes:
        b = self.read(va, maxlen)
        end = b.find(b"\x00")
        return b[:end] if end >= 0 else b

    def find_string_vas(self, needle: bytes) -> list[int]:
        """Find VAs of a byte string in .rdata/.data (ascii, nul-agnostic)."""
        hits = []
        for s in self.sections:
            if s.name not in (".rdata", ".data"):
                continue
            start = 0
            while True:
                i = s.data.find(needle, start)
                if i < 0:
                    break
                hits.append(s.va + i)
                start = i + 1
        return hits

    # --- disassembly ----------------------------------------------------
    def disasm_range(self, va: int, size: int) -> Iterator[capstone.CsInsn]:
        code = self.read(va, size)
        yield from self.md.disasm(code, va)

    def xref_imm(self, target_va: int, section: str = ".text") -> list[dict]:
        """Find instructions whose imm32 or a memory-disp operand == target_va.

        Catches `push imm32`, `mov reg, imm32`, `cmp reg, imm32`, and memory
        references `[target_va]`.  Returns list of {va, mnemonic, op_str}.
        """
        sec = self.section_by_name(section)
        if sec is None:
            raise ValueError(f"no section {section}")
        hits = []
        for insn in self.md.disasm(sec.data, sec.va):
            matched = False
            for op in insn.operands:
                if op.type == capstone.x86.X86_OP_IMM and op.imm == target_va:
                    matched = True
                elif op.type == capstone.x86.X86_OP_MEM and op.mem.disp == target_va \
                        and op.mem.base == 0 and op.mem.index == 0:
                    matched = True
            if matched:
                hits.append({"va": insn.address, "mnemonic": insn.mnemonic,
                             "op_str": insn.op_str})
        return hits

    def find_prologue_before(self, va: int, window: int = 0x800) -> Optional[int]:
        """Walk backward from `va` to the nearest `push ebp; mov ebp, esp`.

        Linear-disassembles a window ending at va and returns the address of the
        last `push ebp` immediately followed by `mov ebp, esp`.
        """
        start = max(self.section_by_name(".text").va, va - window)
        insns = list(self.disasm_range(start, va - start + 16))
        best = None
        for i in range(len(insns) - 1):
            a, b = insns[i], insns[i + 1]
            if a.mnemonic == "push" and a.op_str == "ebp" and \
               b.mnemonic == "mov" and b.op_str in ("ebp, esp", "ebp,esp"):
                if a.address <= va:
                    best = a.address
        return best

    def disasm_func(self, va: int, max_insns: int = 4000) -> list[capstone.CsInsn]:
        """Disassemble from va until a terminating ret (heuristic).

        Stops after a `ret`/`retn` that is not followed by a jump target we've
        already seen (i.e. once we pass the last ret before padding/next func).
        Simpler heuristic: stop at first `ret` at depth 0 that is followed by
        int3 padding or a fresh prologue. We collect until then + a bit.
        """
        sec = self.section_of_va(va)
        out: list[capstone.CsInsn] = []
        code = sec.data[va - sec.va :]
        for insn in self.md.disasm(code, va):
            out.append(insn)
            if insn.mnemonic in ("ret", "retn", "retf"):
                # peek next byte(s): int3 (0xcc) padding or nop suggests func end
                nxt = insn.address + insn.size
                try:
                    peek = self.read(nxt, 1)
                except ValueError:
                    break
                if peek and peek[0] in (0xCC, 0x90):
                    break
                # Otherwise this ret may be a mid-function early return; keep going
                # but bail once we clearly overrun.
            if len(out) >= max_insns:
                break
        # Trim trailing insns after the final ret before padding.
        return out

    def read_table(self, va: int, count: int) -> list[int]:
        """Read `count` little-endian u32 entries starting at va."""
        return [self.read_u32(va + 4 * i) for i in range(count)]


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------
def _fmt_insn(insn) -> str:
    return f"  {insn.address:#010x}: {insn.mnemonic:<8} {insn.op_str}"


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__)
        return 1
    path, cmd, *rest = argv[1:]
    img = PEImage(path)

    if cmd == "xref":
        va = int(rest[0], 0)
        for h in img.xref_imm(va):
            print(f"{h['va']:#010x}: {h['mnemonic']} {h['op_str']}")
    elif cmd == "func":
        va = int(rest[0], 0)
        for insn in img.disasm_func(va):
            print(_fmt_insn(insn))
    elif cmd == "prologue":
        va = int(rest[0], 0)
        p = img.find_prologue_before(va)
        print(f"{p:#010x}" if p else "not found")
    elif cmd == "table":
        va = int(rest[0], 0)
        count = int(rest[1], 0)
        for i, e in enumerate(img.read_table(va, count)):
            print(f"[{i:3}] {e:#010x}")
    elif cmd == "strings":
        for name in rest:
            for va in img.find_string_vas(name.encode()):
                print(f"{va:#010x}: {img.read_cstr(va)!r}")
    elif cmd == "read":
        va = int(rest[0], 0)
        n = int(rest[1], 0) if len(rest) > 1 else 64
        print(img.read(va, n).hex())
    else:
        print(f"unknown cmd {cmd}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
