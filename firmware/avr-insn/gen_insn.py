# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Write the AVR instruction test image (avr-as source): every AVRxt
instruction the core translates, on pseudo-random operands, touching
nothing but the CPU, SRAM and flash.

The image is for a lockstep comparison, not a self-check: tools/pp_renode
lockstep runs it on pp-qemu and on Renode (the tlib AVR core) one
instruction at a time over GDB and compares the registers, SREG, SP and
PC after every step (playbooks/renode-cores.md, "Testing"). pp-qemu, whose
AVR core runs the AVR64EA48 against silicon, is the reference.

  insn.S  ALU (two-register, immediate, single-register, MUL family,
          ADIW/SBIW, MOVW), SREG bits (BSET/BCLR, BST/BLD, OUT SREG),
          branches both ways on every SREG bit, skips (CPSE, SBRC, SBRS)
          over one- and two-word instructions, loads and stores in every
          addressing mode, PUSH/POP, LPM, RCALL/CALL/ICALL/RET,
          RJMP/JMP/IJMP, the CPU registers in the data space through
          LD/LDS/IN and Configuration Change Protection (CPU.CCP read
          back each instruction after a signature)

  py firmware/avr-insn/gen_insn.py [outdir]
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

SEED = 0x5EED
SRAM = 0x6800           # AVR64EA48 internal SRAM, data space
SRAM_SPAN = 0x400       # the pointers stay in here
CASES = 1200

ALU2 = ["add", "adc", "sub", "sbc", "and", "or", "eor", "cp", "cpc", "mov"]
IMM = ["subi", "sbci", "andi", "ori", "cpi", "ldi"]
ALU1 = ["com", "neg", "swap", "inc", "dec", "asr", "lsr", "ror"]
FMUL = ["mulsu", "fmul", "fmuls", "fmulsu"]
BRANCH = ["brbs", "brbc"]


class Gen:
    def __init__(self, seed: int):
        self.r = random.Random(seed)
        self.lines: list[str] = []
        self.n = 0

    def emit(self, *lines: str) -> None:
        self.lines.extend("    " + l if not l.endswith(":") else l for l in lines)

    def label(self) -> str:
        self.n += 1
        return f".L{self.n}"

    def reg(self, lo: int = 0, hi: int = 31, avoid=()) -> int:
        while True:
            v = self.r.randint(lo, hi)
            if v not in avoid:
                return v

    def byte(self) -> int:
        return self.r.choice([0x00, 0x01, 0x7F, 0x80, 0xFF, self.r.randint(0, 255)])

    def sreg(self) -> None:
        """A random SREG (I clear: no interrupt is ever pending here)."""
        t = self.reg(16, 31)
        self.emit(f"ldi r{t}, 0x{self.byte() & 0x7F:02X}", f"out 0x3F, r{t}")

    def pointer(self, name: str, lo_reg: int, avoid_data: int | None = None) -> None:
        a = SRAM + 0x10 + self.r.randint(0, SRAM_SPAN - 0x80)
        self.emit(f"ldi r{lo_reg}, lo8(0x{a:04X})", f"ldi r{lo_reg + 1}, hi8(0x{a:04X})")

    def one_word(self) -> str:
        """An instruction a skip may skip: one word."""
        d = self.reg(16, 31)
        return self.r.choice([f"inc r{d}", f"ldi r{d}, 0x{self.byte():02X}",
                              f"com r{self.reg()}", f"mov r{self.reg()}, r{self.reg()}"])

    def two_word(self) -> str:
        a = SRAM + self.r.randint(0, SRAM_SPAN - 1)
        return self.r.choice([f"lds r{self.reg()}, 0x{a:04X}",
                              f"sts 0x{a:04X}, r{self.reg()}"])

    # -- cases ----------------------------------------------------------
    def alu2(self) -> None:
        self.sreg()
        self.emit(f"{self.r.choice(ALU2)} r{self.reg()}, r{self.reg()}")

    def imm(self) -> None:
        self.sreg()
        self.emit(f"{self.r.choice(IMM)} r{self.reg(16, 31)}, 0x{self.byte():02X}")

    def alu1(self) -> None:
        self.sreg()
        self.emit(f"{self.r.choice(ALU1)} r{self.reg()}")

    def mul(self) -> None:
        self.sreg()
        op = self.r.choice(["mul", "muls"] + FMUL)
        if op == "mul":
            self.emit(f"mul r{self.reg()}, r{self.reg()}")
        elif op == "muls":
            self.emit(f"muls r{self.reg(16, 31)}, r{self.reg(16, 31)}")
        else:
            self.emit(f"{op} r{self.reg(16, 23)}, r{self.reg(16, 23)}")

    def word(self) -> None:
        self.sreg()
        op = self.r.choice(["adiw", "sbiw", "movw"])
        if op == "movw":
            self.emit(f"movw r{2 * self.reg(0, 15)}, r{2 * self.reg(0, 15)}")
        else:
            self.emit(f"{op} r{self.r.choice([24, 26, 28, 30])}, {self.r.randint(0, 63)}")

    def bits(self) -> None:
        self.sreg()
        op = self.r.choice(["bset", "bclr", "bst", "bld"])
        if op in ("bset", "bclr"):
            s = self.r.randint(0, 6)            # not I: see sreg()
            self.emit(f"{op} {s}")
        else:
            self.emit(f"{op} r{self.reg()}, {self.r.randint(0, 7)}")

    def branch(self) -> None:
        self.sreg()
        end = self.label()
        self.emit(f"{self.r.choice(BRANCH)} {self.r.randint(0, 7)}, {end}",
                  self.one_word(), f"{end}:")

    def skip(self) -> None:
        self.sreg()
        op = self.r.choice(["cpse", "sbrc", "sbrs"])
        if op == "cpse":
            a = self.reg()
            b = a if self.r.random() < 0.4 else self.reg()
            self.emit(f"cpse r{a}, r{b}")
        else:
            self.emit(f"{op} r{self.reg()}, {self.r.randint(0, 7)}")
        nxt = self.two_word() if self.r.random() < 0.4 else self.one_word()
        # a skip over a skip: the skipped one does not skip
        if self.r.random() < 0.15:
            nxt = f"sbrs r{self.reg()}, {self.r.randint(0, 7)}"
        self.emit(nxt, self.one_word())

    def mem(self) -> None:
        p = self.r.choice(["X", "Y", "Z"])
        lo = {"X": 26, "Y": 28, "Z": 30}[p]
        self.pointer(p, lo)
        d = self.reg(avoid=(lo, lo + 1))
        mode = self.r.choice(["", "+", "-", "q"] if p != "X" else ["", "+", "-"])
        st = self.r.random() < 0.5
        if mode == "q":
            q = self.r.randint(0, 63)
            self.emit(f"std {p}+{q}, r{d}" if st else f"ldd r{d}, {p}+{q}")
        else:
            ref = {"": p, "+": f"{p}+", "-": f"-{p}"}[mode]
            self.emit(f"st {ref}, r{d}" if st else f"ld r{d}, {ref}")

    def direct(self) -> None:
        a = SRAM + self.r.randint(0, SRAM_SPAN - 1)
        if self.r.random() < 0.5:
            self.emit(f"sts 0x{a:04X}, r{self.reg()}")
        else:
            self.emit(f"lds r{self.reg()}, 0x{a:04X}")

    def stack(self) -> None:
        a, b = self.reg(), self.reg()
        self.emit(f"push r{a}", f"push r{b}", self.one_word(), f"pop r{a}", f"pop r{b}")

    def lpm(self) -> None:
        off = self.r.randint(0, 31)
        self.emit(f"ldi r30, lo8(table + {off})", f"ldi r31, hi8(table + {off})")
        d = self.reg(0, 29)
        self.emit(self.r.choice(["lpm", f"lpm r{d}, Z", f"lpm r{d}, Z+"]))

    def call(self) -> None:
        """A call to a subroutine placed right here (RCALL's reach), or
        to the one at the start (CALL, ICALL)."""
        op = self.r.choice(["rcall", "call", "icall"])
        if op == "icall":
            self.emit("ldi r30, pm_lo8(sub)", "ldi r31, pm_hi8(sub)", "icall")
        elif op == "call":
            self.emit("call sub")
        else:
            over, sub = self.label(), self.label()
            self.emit(f"rjmp {over}", f"{sub}:", "inc r20", "eor r21, r20", "ret",
                      f"{over}:", f"rcall {sub}")

    def jump(self) -> None:
        end = self.label()
        op = self.r.choice(["rjmp", "jmp", "ijmp"])
        if op == "ijmp":
            self.emit(f"ldi r30, pm_lo8({end})", f"ldi r31, pm_hi8({end})", "ijmp")
        else:
            self.emit(f"{op} {end}")
        self.emit(self.one_word(), f"{end}:")

    def cpu_regs(self) -> None:
        """SREG and SP through the data space. Reads only: a store there
        (ST, STS) traps and runs again as a TB of its own, after which
        pp-qemu 11.1.2 reads these registers as 0 (QEMU's re-entrancy guard
        stays engaged on the CPU's region, "Blocked re-entrant IO on
        MemoryRegion: avr-cpu-reg2"): cpuregs.S checks stores on Renode
        against the data sheet instead."""
        t = self.reg(16, 25)
        v = self.byte() & 0x7F
        choice = self.r.choice(["ld", "lds", "in"])
        if choice == "st":
            self.emit("ldi r30, 0x3F", "ldi r31, 0", f"ldi r{t}, 0x{v:02X}", f"st Z, r{t}")
        elif choice == "sts":
            self.emit(f"ldi r{t}, 0x{v:02X}", f"sts 0x003F, r{t}")
        elif choice == "ld":
            self.emit("ldi r30, 0x3D", "ldi r31, 0", f"ld r{t}, Z+", f"ld r{t}, Z+", f"ld r{t}, Z")
        elif choice == "lds":
            self.emit(f"lds r{t}, 0x003E", f"lds r{t}, 0x003D")
        else:
            self.emit(f"in r{t}, 0x3D", f"in r{t}, 0x3E", f"in r{t}, 0x3F")

    def ccp(self) -> None:
        """A signature on CPU.CCP, then CPU.CCP read back: the window is
        open for four instructions (DS40002324 7.4.6.1)."""
        sig = self.r.choice([0xD8, 0x9D, 0x12])
        self.emit(f"ldi r16, 0x{sig:02X}", "out 0x34, r16")
        for _ in range(6):
            self.emit(f"in r{self.reg(17, 25)}, 0x34")

    def generate(self, cases: int) -> str:
        kinds = [(self.alu2, 6), (self.imm, 4), (self.alu1, 4), (self.mul, 3),
                 (self.word, 3), (self.bits, 3), (self.branch, 4), (self.skip, 5),
                 (self.mem, 6), (self.direct, 2), (self.stack, 2), (self.lpm, 2),
                 (self.call, 2), (self.jump, 2), (self.cpu_regs, 2), (self.ccp, 1)]
        funcs = [f for f, w in kinds for _ in range(w)]
        for i in range(32):
            if i >= 16:
                self.emit(f"ldi r{i}, 0x{self.byte():02X}")
        for i in range(16):
            self.emit(f"mov r{i}, r{self.reg(16, 31)}")
        for _ in range(cases):
            self.r.choice(funcs)()
        return "\n".join(self.lines)


HEAD = """\
; Generated by firmware/avr-insn/gen_insn.py. Do not edit.
; Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
    .section .text
    .global _start
_start:
    rjmp main

; near the start, so RCALL reaches it from the whole image
sub:
    inc r20
    eor r21, r20
    ret

table:
{table}

main:
"""

TAIL = """\
    .global done
done:
    rjmp done
"""


def source(seed: int = SEED, cases: int = CASES) -> str:
    g = Gen(seed)
    table = "\n".join("    .byte " + ", ".join(f"0x{g.r.randint(0, 255):02X}" for _ in range(8))
                      for _ in range(6))
    body = g.generate(cases)
    return HEAD.format(table=table) + body + "\n" + TAIL


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "build"
    out.mkdir(parents=True, exist_ok=True)
    (out / "insn.S").write_text(source(), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
