# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Write the PIC32 MIPS instruction test image's assembly (insn.S): every
instruction class the M4K core translates (MIPS32 Release 2 and MIPS16e),
on pseudo-random and boundary operands, touching nothing but the CPU,
RAM and flash.

The image is for a lockstep comparison, not a self-check: tools/pp_renode
lockstep runs it on pp-qemu and on Renode (the tlib MIPS core) one
instruction at a time over GDB and compares the registers (r0-r31, Status,
LO, HI, BadVAddr, Cause, PC) after every step, then runs it at full speed
and compares RAM (playbooks/renode-cores.md, "Testing"). pp-qemu, whose
M4K runs the PIC32MX470 Curiosity, is the reference.

  insn.S  ALU (R, immediate, shifts and rotates, SLT), multiply and divide
          (HI/LO, MADD/MSUB, MUL), CLZ/CLO, EXT/INS, SEB/SEH/WSBH,
          MOVN/MOVZ, loads and stores of every width (LWL/LWR/SWL/SWR,
          LL/SC), branches both ways with their delay slots (likely ones
          too), jumps and calls (J/JAL/JR/JALR, .hb), exceptions
          (overflow, traps, SYSCALL, BREAK, address errors, Reserved
          Instruction, Coprocessor Unusable) through an exception handler
          that skips the instruction, CP0 reads and writes (Status IE and
          IPL, IntCtl, SRSCtl, SRSMap, EPC, HWREna, EBase reads, Config,
          PRId), DI/EI/EHB, RDHWR, RDPGPR/WRPGPR, and MIPS16e (ALU,
          extended immediates, loads and stores, branches, SAVE/RESTORE,
          SEB/ZEB, JALX both ways)

  py firmware/mips-insn/gen_insn.py [outdir]
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

SEED = 0x5EED
CASES = 1600
BUF = 256                       # bytes of RAM the loads and stores use

# registers the generator plays with: v0-v1, a0-a3, t0-t9, s0-s6
REGS = [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 24, 25]
BASE = 23                       # s7: the buffer
M16_REGS = [2, 3, 4, 5, 6, 7, 16, 17]

ALU_R = ["addu", "subu", "and", "or", "xor", "nor", "slt", "sltu", "sllv", "srlv", "srav", "rotrv"]
ALU_I = ["addiu", "andi", "ori", "xori", "slti", "sltiu"]
SHIFT = ["sll", "srl", "sra", "rotr"]
MULDIV = ["mult", "multu", "div", "divu", "madd", "maddu", "msub", "msubu"]
BR2 = ["beq", "bne", "beql", "bnel"]
BR1 = ["blez", "bgtz", "bltz", "bgez", "blezl", "bgtzl", "bltzl", "bgezl"]
BRAL = ["bltzal", "bgezal", "bltzall", "bgezall"]
TRAP_R = ["teq", "tne", "tge", "tgeu", "tlt", "tltu"]
TRAP_I = ["teqi", "tnei", "tgei", "tgeiu", "tlti", "tltiu"]


class Gen:
    def __init__(self, seed: int):
        self.r = random.Random(seed)
        self.lines: list[str] = []
        self.n = 0

    def emit(self, *lines: str) -> None:
        self.lines.extend(l if l.endswith(":") or l.startswith(".") else "    " + l
                          for l in lines)

    def label(self) -> str:
        self.n += 1
        return f".L{self.n}"

    def reg(self, avoid=()) -> int:
        while True:
            v = self.r.choice(REGS)
            if v not in avoid:
                return v

    def value(self) -> int:
        return self.r.choice([0, 1, 2, 0x7FFFFFFF, 0x80000000, 0xFFFFFFFF, 0xFFFF,
                              0x8000, 0x7FFF, 0xFFFF8000, 31, 32,
                              self.r.getrandbits(32), self.r.getrandbits(32),
                              self.r.getrandbits(8), self.r.getrandbits(16)])

    def imm16(self) -> int:
        return self.r.choice([0, 1, -1, 0x7FFF, -0x8000, self.r.randint(-0x8000, 0x7FFF)])

    def li(self, reg: int, value: int) -> None:
        self.emit(f"li ${reg}, 0x{value & 0xFFFFFFFF:08X}")

    def setup(self, *regs: int) -> None:
        for reg in regs:
            self.li(reg, self.value())

    def filler(self) -> str:
        """An instruction for a delay slot (never one that faults)."""
        d, a, b = self.reg(), self.reg(), self.reg()
        return self.r.choice([f"addu ${d}, ${a}, ${b}", f"xori ${d}, ${a}, 0x{self.r.randint(0, 0xFFFF):X}",
                              f"sll ${d}, ${a}, {self.r.randint(0, 31)}", "nop",
                              f"lw ${d}, {4 * self.r.randint(0, BUF // 4 - 1)}(${BASE})"])

    # -- cases ----------------------------------------------------------
    def alu_r(self) -> None:
        a, b = self.reg(), self.reg()
        self.setup(a, b)
        self.emit(f"{self.r.choice(ALU_R)} ${self.reg()}, ${a}, ${b}")

    def alu_i(self) -> None:
        a = self.reg()
        self.setup(a)
        op = self.r.choice(ALU_I)
        imm = self.imm16() if op in ("addiu", "slti", "sltiu") else self.r.randint(0, 0xFFFF)
        self.emit(f"{op} ${self.reg()}, ${a}, {imm}")
        if self.r.random() < 0.2:
            self.emit(f"lui ${self.reg()}, 0x{self.r.randint(0, 0xFFFF):X}")

    def shift(self) -> None:
        a = self.reg()
        self.setup(a)
        self.emit(f"{self.r.choice(SHIFT)} ${self.reg()}, ${a}, {self.r.randint(0, 31)}")

    def overflow(self) -> None:
        a, b = self.reg(), self.reg()
        self.setup(a, b)
        op = self.r.choice(["add", "sub", "addi"])
        if op == "addi":
            self.emit(f"addi ${self.reg()}, ${a}, {self.imm16()}")
        else:
            self.emit(f"{op} ${self.reg()}, ${a}, ${b}")

    def muldiv(self) -> None:
        a, b = self.reg(), self.reg()
        self.setup(a, b)
        if self.r.random() < 0.5:
            self.emit(f"mthi ${a}", f"mtlo ${b}")
            self.setup(a, b)
        op = self.r.choice(MULDIV + ["mul"])
        if op == "mul":
            self.emit(f"mul ${self.reg()}, ${a}, ${b}")
        elif op in ("div", "divu"):
            # the assembler's div macro adds a divide-by-zero trap: no
            self.emit(f"{op} $0, ${a}, ${b}")
        else:
            self.emit(f"{op} ${a}, ${b}")
        self.emit(f"mfhi ${self.reg()}", f"mflo ${self.reg()}")

    def bits(self) -> None:
        a, d = self.reg(), self.reg()
        self.setup(a, d)
        op = self.r.choice(["clz", "clo", "ext", "ins", "seb", "seh", "wsbh"])
        if op in ("clz", "clo"):
            self.emit(f"{op} ${d}, ${a}")
        elif op == "ext":
            pos = self.r.randint(0, 31)
            size = self.r.randint(1, 32 - pos)
            self.emit(f"ext ${d}, ${a}, {pos}, {size}")
        elif op == "ins":
            pos = self.r.randint(0, 31)
            size = self.r.randint(1, 32 - pos)
            self.emit(f"ins ${d}, ${a}, {pos}, {size}")
        else:
            self.emit(f"{op} ${d}, ${a}")

    def cmove(self) -> None:
        a, b, d = self.reg(), self.reg(), self.reg()
        self.setup(a, d)
        self.li(b, self.r.choice([0, 0, 1, self.value()]))
        self.emit(f"{self.r.choice(['movn', 'movz'])} ${d}, ${a}, ${b}")

    def mem(self) -> None:
        op = self.r.choice(["lb", "lbu", "lh", "lhu", "lw", "sb", "sh", "sw",
                            "lwl", "lwr", "swl", "swr"])
        size = {"lb": 1, "lbu": 1, "sb": 1, "lh": 2, "lhu": 2, "sh": 2}.get(op, 4)
        if op in ("lwl", "lwr", "swl", "swr"):
            off = self.r.randint(0, BUF - 4)
        else:
            off = self.r.randint(0, BUF // size - 1) * size
        d = self.reg()
        if op.startswith("s"):
            self.setup(d)
        self.emit(f"{op} ${d}, {off}(${BASE})")

    def llsc(self) -> None:
        off = 4 * self.r.randint(0, BUF // 4 - 1)
        d, s = self.reg(), self.reg()
        self.emit(f"ll ${d}, {off}(${BASE})", f"addiu ${s}, ${d}, 1")
        if self.r.random() < 0.3:
            # a store to the same word between: SC still succeeds here
            self.emit(f"sw ${s}, {off}(${BASE})")
        if self.r.random() < 0.2:
            off += 4 * self.r.choice([-1, 1]) if 4 <= off < BUF - 4 else 0
        self.emit(f"sc ${s}, {off}(${BASE})")

    def misaligned(self) -> None:
        op = self.r.choice(["lw", "sw", "lh", "lhu", "sh"])
        off = self.r.choice([1, 2, 3]) if op in ("lw", "sw") else 1
        self.emit(f"{op} ${self.reg()}, {4 * self.r.randint(0, 8) + off}(${BASE})")

    def branch(self) -> None:
        end = self.label()
        op = self.r.choice(BR2 + BR1 + BRAL)
        a = self.reg()
        if op in BR2:
            b = a if self.r.random() < 0.3 else self.reg()
            self.setup(a, b)
            self.emit(f"{op} ${a}, ${b}, {end}")
        else:
            self.setup(a)
            self.emit(f"{op} ${a}, {end}")
        self.emit(self.filler(), self.filler(), f"{end}:")

    def jump(self) -> None:
        end = self.label()
        op = self.r.choice(["j", "jal", "jr", "jalr", "jr.hb", "jalr.hb", "b", "bal"])
        t = self.reg()
        if op in ("jr", "jalr", "jr.hb", "jalr.hb"):
            self.emit(f"la ${t}, {end}")
            target = f"${t}"
            if op.startswith("jalr"):
                target = f"${self.reg(avoid=(t,))}, ${t}"
            self.emit(f"{op} {target}")
        else:
            self.emit(f"{op} {end}")
        self.emit(self.filler(), self.filler(), f"{end}:")

    def trap(self) -> None:
        a, b = self.reg(), self.reg()
        self.setup(a, b)
        if self.r.random() < 0.5:
            self.emit(f"{self.r.choice(TRAP_R)} ${a}, ${b}")
        else:
            self.emit(f"{self.r.choice(TRAP_I)} ${a}, {self.imm16()}")

    def system(self) -> None:
        op = self.r.choice(["syscall", "break", "ri", "cpu1", "cpu2", "sync", "ehb", "ssnop",
                            "pref", "cache"])
        if op == "ri":
            # SPECIAL3 function 0x3F (RDHWR's neighbour): reserved on MIPS32R2
            self.emit(".word 0x7C00003F")
        elif op == "cpu1":
            # MFC1 (XC32's assembler refuses FPU opcodes for a PIC32MX)
            word = 0x44000000 | self.reg() << 16 | self.r.randint(0, 31) << 11
            self.emit(f".word 0x{word:08X}")
        elif op == "cpu2":
            # LWC1 $fN, 0(buf)
            word = 0xC4000000 | BASE << 21 | self.r.randint(0, 31) << 16
            self.emit(f".word 0x{word:08X}")
        elif op == "pref":
            self.emit(f"pref {self.r.randint(0, 7)}, 0(${BASE})")
        elif op == "cache":
            self.emit(f"cache 0x{self.r.choice([0x00, 0x08, 0x10, 0x14, 0x18]):X}, 0(${BASE})")
        else:
            self.emit(op)

    def cp0(self) -> None:
        d = self.reg()
        reads = ["$12, 0", "$12, 1", "$12, 2", "$12, 3", "$13, 0", "$14, 0", "$15, 0",
                 "$15, 1", "$16, 0", "$16, 1", "$16, 2", "$16, 3", "$7, 0", "$8, 0",
                 "$17, 0", "$23, 0", "$24, 0", "$30, 0", "$31, 0", "$4, 2", "$5, 0"]
        op = self.r.choice(["mfc0", "mfc0", "status", "intctl", "srsctl", "srsmap",
                            "epc", "hwrena", "die", "rdhwr", "pgpr", "desave", "config"])
        if op == "mfc0":
            if self.r.random() < 0.5:
                self.emit(f"mfc0 ${d}, {self.r.choice(reads)}")
            else:
                # any register and select but Count (time): the M4K's,
                # other cores' (0 or all ones) and PW* (Reserved Instruction)
                reg, sel = 9, 0
                while (reg, sel) == (9, 0):
                    reg, sel = self.r.randint(0, 31), self.r.randint(0, 7)
                self.emit(f"mfc0 ${d}, ${reg}, {sel}")
        elif op == "status":
            # IE and IPL (no interrupt is ever requested here), CU0
            self.li(d, 0x10000000 | (self.r.randint(0, 7) << 10) | self.r.randint(0, 1))
            self.emit("mfc0 $1, $12, 0", "ins $1, $" + str(d) + ", 0, 1",
                      "ext $" + str(d) + ", $" + str(d) + ", 10, 3", "ins $1, $" + str(d) + ", 10, 3",
                      "mtc0 $1, $12, 0", "ehb", f"mfc0 ${self.reg()}, $12, 0")
        elif op == "intctl":
            self.li(d, self.value())
            self.emit(f"mtc0 ${d}, $12, 1", "ehb", f"mfc0 ${self.reg()}, $12, 1")
        elif op == "srsctl":
            # PSS only: ESS != 0 would run the exception handler in a
            # shadow set without a stack
            self.li(d, (self.r.randint(0, 1) << 6) | (self.value() & ~0xF000))
            self.emit(f"mtc0 ${d}, $12, 2", "ehb", f"mfc0 ${self.reg()}, $12, 2")
        elif op == "srsmap":
            self.li(d, self.value())
            self.emit(f"mtc0 ${d}, $12, 3", "ehb", f"mfc0 ${self.reg()}, $12, 3")
        elif op == "epc":
            self.li(d, self.value())
            self.emit(f"mtc0 ${d}, $14, 0", f"mfc0 ${self.reg()}, $14, 0")
        elif op == "hwrena":
            self.li(d, self.value())
            self.emit(f"mtc0 ${d}, $7, 0", f"mfc0 ${self.reg()}, $7, 0")
        elif op == "desave":
            self.li(d, self.value())
            self.emit(f"mtc0 ${d}, $31, 0", f"mfc0 ${self.reg()}, $31, 0")
        elif op == "config":
            # K0 is the only writable field of Config
            self.li(d, self.value())
            self.emit(f"mtc0 ${d}, $16, 0", f"mfc0 ${self.reg()}, $16, 0",
                      f"mtc0 ${d}, $16, 2", f"mtc0 ${d}, $16, 3")
        elif op == "die":
            self.emit(self.r.choice([f"di ${d}", f"ei ${d}", "di", "ei"]), "ehb")
        elif op == "rdhwr":
            # CPUNum, SYNCI_Step, CCRes; an unimplemented one faults (RI)
            self.emit(f"rdhwr ${d}, ${self.r.choice([0, 1, 3, 4, 5, 29])}")
        else:
            # the previous shadow set (SRSCtl.PSS): set 0 or 1 (ESS stays 0:
            # the exception handler runs in set 0)
            s = self.reg()
            self.li(s, self.r.randint(0, 1) << 6)
            self.emit(f"mtc0 ${s}, $12, 2", "ehb")
            self.setup(d)
            r = self.r.choice(REGS)
            self.emit(f"wrpgpr ${r}, ${d}", f"rdpgpr ${self.reg()}, ${r}")

    def mips16(self) -> None:
        """A MIPS16e routine, entered with JALX and left with JR $ra."""
        name = f"m16_{self.n}"
        self.n += 1
        self.m16_routines.append(self.mips16_body(name))
        for reg in (4, 5, 6, 7, 16, 17):
            self.li(reg, self.value())
        self.emit(f"jalx {name}", "nop")

    def mips16_body(self, name: str) -> list[str]:
        r = self.r
        out = [".align 2", ".set mips16", f".ent {name}", f"{name}:"]
        def x() -> int:
            return r.choice(M16_REGS)
        frame = 8 * r.randint(2, 4)     # at least ra, s0, s1 and a word
        out.append(f"    save $ra, $16, $17, {frame}")
        for _ in range(r.randint(6, 16)):
            k = r.randint(0, 13)
            if k == 0:
                out.append(f"    addiu ${x()}, {r.randint(-128, 127)}")
            elif k == 1:
                out.append(f"    addiu ${x()}, ${x()}, {r.randint(-0x4000, 0x3FFF)}")
            elif k == 2:
                out.append(f"    {r.choice(['addu', 'subu'])} ${x()}, ${x()}, ${x()}")
            elif k == 3:
                out.append(f"    {r.choice(['and', 'or', 'xor', 'not', 'neg'])} ${x()}, ${x()}")
            elif k == 4:
                out.append(f"    {r.choice(['sll', 'srl', 'sra'])} ${x()}, ${x()}, {r.randint(1, 8)}")
            elif k == 5:
                out.append(f"    {r.choice(['sllv', 'srlv', 'srav'])} ${x()}, ${x()}")
            elif k == 6:
                out.append(f"    {r.choice(['slt', 'sltu', 'cmp'])} ${x()}, ${x()}")
                out.append(f"    move ${x()}, $24")
            elif k == 7:
                out.append(f"    {r.choice(['slti', 'sltiu', 'cmpi'])} ${x()}, {r.randint(0, 255)}")
            elif k == 8:
                out.append(f"    li ${x()}, {r.randint(0, 0xFFFF)}")
            elif k == 9:
                op = r.choice(["mult", "multu", "div", "divu"])
                a, b = x(), x()
                out.append(f"    {op} $0, ${a}, ${b}" if op.startswith("div") else f"    {op} ${a}, ${b}")
                out.append(f"    mfhi ${x()}")
                out.append(f"    mflo ${x()}")
            elif k == 10:
                out.append(f"    {r.choice(['seb', 'seh', 'zeb', 'zeh'])} ${x()}")
            elif k == 11:
                # the frame: loads anywhere below the saved registers' top,
                # stores into its first word (SAVE puts ra, s1, s0 on top)
                op = r.choice(["lw", "lh", "lhu", "lb", "lbu", "sw", "sh", "sb"])
                size = {"lw": 4, "sw": 4, "lh": 2, "lhu": 2, "sh": 2}.get(op, 1)
                top = 4 if op.startswith("s") else frame
                out.append("    addiu $16, $sp, 0")
                out.append(f"    {op} ${x()}, {size * r.randint(0, top // size - 1)}($16)")
            elif k == 12:
                end = f"{name}_{len(out)}"
                op = r.choice(["beqz", "bnez", "bteqz", "btnez", "b"])
                if op in ("beqz", "bnez"):
                    out.append(f"    {op} ${x()}, {end}")
                elif op == "b":
                    out.append(f"    b {end}")
                else:
                    out.append(f"    cmpi ${x()}, {r.randint(0, 3)}")
                    out.append(f"    {op} {end}")
                out.append(f"    addiu ${x()}, 1")
                out.append(f"{end}:")
            else:
                out.append(f"    lw ${x()}, {4 * r.randint(0, 3)}($sp)")
                out.append(f"    sw ${x()}, 0($sp)")
        out.append(f"    restore $ra, $16, $17, {frame}")
        out.append("    jr $ra")
        out.append("    nop")
        out.append(f".end {name}")
        out.append(".set nomips16")
        return out

    def program(self, cases: int) -> str:
        self.m16_routines: list[list[str]] = []
        kinds = [(self.alu_r, 10), (self.alu_i, 8), (self.shift, 6), (self.overflow, 3),
                 (self.muldiv, 6), (self.bits, 6), (self.cmove, 3), (self.mem, 10),
                 (self.llsc, 2), (self.misaligned, 2), (self.branch, 10), (self.jump, 5),
                 (self.trap, 3), (self.system, 3), (self.cp0, 6), (self.mips16, 2)]
        funcs = [k for k, w in kinds for _ in range(w)]
        for _ in range(cases):
            self.r.choice(funcs)()
        head = [
            "/* GENERATED by firmware/mips-insn/gen_insn.py: do not edit */",
            ".set noreorder", ".set noat", ".set nomips16",
            ".text", ".globl insn_test", ".ent insn_test", "insn_test:",
            "    addiu $sp, $sp, -48",
            "    sw $ra, 44($sp)", "    sw $16, 0($sp)", "    sw $17, 4($sp)", "    sw $18, 8($sp)",
            "    sw $19, 12($sp)", "    sw $20, 16($sp)", "    sw $21, 20($sp)", "    sw $22, 24($sp)",
            "    sw $23, 28($sp)", "    sw $30, 32($sp)",
            f"    la ${BASE}, buf",
        ]
        tail = [
            "    lw $ra, 44($sp)", "    lw $16, 0($sp)", "    lw $17, 4($sp)", "    lw $18, 8($sp)",
            "    lw $19, 12($sp)", "    lw $20, 16($sp)", "    lw $21, 20($sp)", "    lw $22, 24($sp)",
            "    lw $23, 28($sp)", "    lw $30, 32($sp)",
            "    jr $ra", "    addiu $sp, $sp, 48",
            ".end insn_test",
        ]
        m16 = [l for routine in self.m16_routines for l in routine]
        data = [".data", ".align 4", ".globl buf", "buf:"]
        data += [f"    .word 0x{self.r.getrandbits(32):08X}" for _ in range(BUF // 4)]
        return "\n".join(head + self.lines + tail + m16 + data) + "\n"


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    out.mkdir(parents=True, exist_ok=True)
    (out / "insn.S").write_text(Gen(SEED).program(CASES), newline="\n")


if __name__ == "__main__":
    main()
