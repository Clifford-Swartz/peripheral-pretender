# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Write the PIC18 instruction-class images (pic-as source) for the lockstep
comparison of pp-qemu and Renode's tlib PIC18 core: every instruction class
the core translates, on pseudo-random operands and flags, touching nothing
but the CPU, its core registers, the GPRs and program memory.

The images are for tools/pp_renode lockstep (playbooks/renode-cores.md,
"Testing"), not self-checks: both engines run them one instruction at a
time over GDB and the PC, WREG, STATUS, BSR, the core registers in data
memory and the access RAM are compared after every step; then at full speed
with the GPRs compared at the end. pp-qemu, whose PIC18 core matches the
MPLAB X simulator on firmware/pic18-hello/isa.s, is the reference.
firmware/pic18-hello/isa.s covers the arithmetic on chosen operands; these
add what it leaves out (DS40002147H chapters 9 and 44):

  insn.S   XINST off. Every byte-, bit- and literal-oriented instruction on
           an access RAM, a banked (BSR) or an indirect operand (INDF,
           POSTINC, POSTDEC, PREINC, PLUSW of FSR0-2, FSRs pointing into
           the GPRs or at core registers) or a core register (WREG, STATUS
           with a status-affecting result, PROD, TABLAT, TBLPTR, PCLATH;
           read-only use of BSR, the FSRs, STKPTR, TOS, PCL); skips over
           one-, two- and three-word instructions; the conditional branches
           both ways; MOVFF and MOVFFL; LFSR, ADDFSR, SUBFSR; CALL, RCALL,
           RETURN and RETLW, CALL/RETURN FAST, CALLW, computed jumps through
           PCL; PUSH, POP and TOS writes; TBLRD in its four modes; TBLWT
           (not modelled: TBLPTR moves); DAW, MULLW, MULWF; CLRWDT, NOP.
  xinst.S  XINST on (-misa=xinst): ADDFSR/SUBFSR, ADDULNK/SUBULNK, PUSHL,
           MOVSF, MOVSFL, MOVSS and the indexed literal offset addressing
           of every byte- and bit-oriented instruction ([k] is FSR2 + k).

The data memory the images use: the GPRs 0x500-0x7FF of the PIC18F57Q43
(DS40002147H 9.4); the FSRs keep to 0x600-0x6FF (PLUSW reaches 0x580-0x77F)
and are loaded again every few cases.

  py firmware/pic18-insn/gen_insn.py [outdir]
"""

from __future__ import annotations

import random
import sys
from pathlib import Path

SEED = 0x18C0DE
CASES = 1400
XCASES = 500

# Core registers by access-bank offset (cpu.h): safe to write at random
WRITABLE = {"WREG": 0xE8, "STATUS": 0xD8, "PRODL": 0xF3, "PRODH": 0xF4,
            "TABLAT": 0xF5, "TBLPTRL": 0xF6, "PCLATH": 0xFA}
# read at random but never written (banking, pointers, the stack, the PC)
READONLY = {"BSR": 0xE0, "FSR0L": 0xE9, "FSR0H": 0xEA, "FSR1L": 0xE1,
            "FSR1H": 0xE2, "FSR2L": 0xD9, "FSR2H": 0xDA, "STKPTR": 0xFC,
            "TOSL": 0xFD, "TOSH": 0xFE, "TOSU": 0xFF, "PCL": 0xF9,
            "PCLATU": 0xFB, "TBLPTRH": 0xF7, "TBLPTRU": 0xF8}
INDIRECT = ["INDF{n}", "POSTINC{n}", "POSTDEC{n}", "PREINC{n}", "PLUSW{n}"]

FDA = ["addwf", "addwfc", "subwf", "subwfb", "subfwb", "incf", "decf",
       "andwf", "iorwf", "xorwf", "comf", "movf", "rlcf", "rrcf", "rlncf",
       "rrncf", "swapf"]
FDA_SKIP = ["decfsz", "dcfsnz", "incfsz", "infsnz"]
FA = ["clrf", "setf", "movwf", "negf", "mulwf"]
FA_SKIP = ["cpfseq", "cpfsgt", "cpfslt", "tstfsz"]
BIT = ["bcf", "bsf", "btg"]
BIT_SKIP = ["btfsc", "btfss"]
LIT = ["movlw", "addlw", "sublw", "andlw", "iorlw", "xorlw", "mullw"]
BRANCH = ["bz", "bnz", "bc", "bnc", "bov", "bnov", "bn", "bnn"]
# no operand read at all: f is only written (the d = 0 form of these reads)
WRITE_ONLY = {"clrf", "setf", "movwf"}


class Gen:
    def __init__(self, seed: int, xinst: bool):
        self.r = random.Random(seed)
        self.xinst = xinst
        self.lines: list[str] = []
        self.n = 0

    def emit(self, *lines: str) -> None:
        self.lines.extend(l if l.endswith(":") else "    " + l for l in lines)

    def label(self) -> str:
        self.n += 1
        return f"L{self.n}"

    def byte(self) -> int:
        # boundary values half of the time
        if self.r.random() < 0.5:
            return self.r.choice([0x00, 0x01, 0x0F, 0x10, 0x7F, 0x80, 0x81, 0xF0, 0xFE, 0xFF, 0x99, 0x09])
        return self.r.randrange(256)

    def flags(self) -> None:
        self.emit(f"movlw 0x{self.r.randrange(32):02X}", "movwf STATUS, a",
                  f"movlw 0x{self.byte():02X}")

    def fsrs(self) -> None:
        for n in range(3):
            self.emit(f"lfsr {n}, 0x{self.r.randrange(0x600, 0x700):03X}")

    # -- operands ---------------------------------------------------------
    def operand(self, write: bool) -> tuple[str, bool]:
        """An f operand and whether it is a core register: access RAM,
        banked RAM, an indirect operand, a core register."""
        k = self.r.random()
        if k < 0.3 and not self.xinst:
            return f"0x{self.r.randrange(0x60):02X}, a", False
        if k < 0.3:
            return f"[0x{self.r.randrange(0x60):02X}]", False      # FSR2 + k
        if k < 0.5:
            return f"0x{self.r.randrange(0x100):02X}, b", False
        if k < 0.75:
            ind = self.r.choice(INDIRECT).format(n=self.r.randrange(3 if not self.xinst else 2))
            return f"{ind}, a", True
        if write or self.r.random() < 0.5:
            return f"{self.r.choice(list(WRITABLE))}, a", True
        return f"{self.r.choice(list(READONLY))}, a", True

    def filler(self) -> None:
        """One instruction of one, two or three words, safe to run or skip."""
        k = self.r.randrange(5)
        if k == 0:
            self.emit(f"movlw 0x{self.byte():02X}")
        elif k == 1:
            self.emit(f"addlw 0x{self.byte():02X}")
        elif k == 2:
            self.emit(f"movff 0x{self.r.randrange(0x500, 0x560):03X}, 0x{self.r.randrange(0x700, 0x7FF):03X}")
        elif k == 3:
            self.emit(f"movffl 0x{self.r.randrange(0x600, 0x700):04X}, 0x{self.r.randrange(0x700, 0x800):04X}")
        else:
            self.emit("nop")

    # -- cases ------------------------------------------------------------
    def case(self) -> None:
        self.flags()
        k = self.r.randrange(100)
        if k < 30:
            op = self.r.choice(FDA)
            f, _ = self.operand(write=True)
            d = self.r.choice(["w", "f"])
            self.emit(self._fd(op, f, d))
        elif k < 38:
            op = self.r.choice(FDA_SKIP)
            f, _ = self.operand(write=True)
            self.emit(self._fd(op, f, self.r.choice(["w", "f"])))
            self.filler()
        elif k < 48:
            op = self.r.choice(FA)
            f, _ = self.operand(write=True)
            self.emit(f"{op} {f}")
        elif k < 54:
            op = self.r.choice(FA_SKIP)
            f, _ = self.operand(write=False)
            self.emit(f"{op} {f}")
            self.filler()
        elif k < 62:
            op = self.r.choice(BIT)
            f, _ = self.operand(write=True)
            self.emit(self._fb(op, f, self.r.randrange(8)))
        elif k < 68:
            op = self.r.choice(BIT_SKIP)
            f, _ = self.operand(write=False)
            self.emit(self._fb(op, f, self.r.randrange(8)))
            self.filler()
        elif k < 74:
            op = self.r.choice(LIT)
            self.emit(f"{op} 0x{self.byte():02X}")
            if self.r.random() < 0.3:
                self.emit("daw")
        elif k < 80:
            lbl = self.label()
            self.emit(f"{self.r.choice(BRANCH)} {lbl}")
            self.filler()
            self.emit(f"{lbl}:")
        elif k < 84:
            src = self.r.choice([f"0x{self.r.randrange(0x500, 0x800):03X}", "WREG", "STATUS", "PRODL",
                                 "FSR1L", "STKPTR", "TOSL", "PCLATH", "TBLPTRL"])
            dst = self.r.choice([f"0x{self.r.randrange(0x500, 0x800):03X}", "WREG", "STATUS", "PRODH",
                                 "TABLAT", "PCLATH"])
            if self.r.random() < 0.5:
                self.emit(f"movff {src}, {dst}")
            else:
                self.emit(f"movffl {src}, {dst}")
        elif k < 87:
            n = self.r.randrange(3 if not self.xinst else 2)
            self.emit(f"{self.r.choice(['addfsr', 'subfsr'])} {n}, 0x{self.r.randrange(0x40):02X}")
        elif k < 93:
            self.control()
        elif k < 96:
            self.table()
        elif k < 98:
            self.stack()
        else:
            self.emit(self.r.choice(["clrwdt", "nop", "movf PCL, w, a"]))
        if self.r.random() < 0.15:
            self.fsrs()
            if self.r.random() < 0.2 and not self.xinst:
                # an FSR at a core register: WREG, STATUS, PROD ... read
                # through INDF (pointing at an indirect operand reads 0)
                self.emit(f"lfsr 0, 0x{0x400 + self.r.choice([0xD8, 0xE8, 0xF3, 0xF5, 0xEF, 0xE7]):03X}",
                          "movf INDF0, w, a", "lfsr 0, 0x640")
            self.emit("movlb 0x" + format(self.r.randrange(5, 8), "X"))

    def _fd(self, op: str, f: str, d: str) -> str:
        if f.startswith("["):
            return f"{op} {f}, {d}"
        reg, ab = f.rsplit(", ", 1)
        return f"{op} {reg}, {d}, {ab}"

    def _fb(self, op: str, f: str, b: int) -> str:
        if f.startswith("["):
            return f"{op} {f}, {b}"
        reg, ab = f.rsplit(", ", 1)
        return f"{op} {reg}, {b}, {ab}"

    def control(self) -> None:
        k = self.r.randrange(6)
        if k == 0:
            # RCALL reaches 1K words: a subroutine of its own
            sub, past = self.label(), self.label()
            self.emit(f"rcall {sub}", f"bra {past}", f"{sub}:", "decf WREG, f, a", "return 0", f"{past}:")
        elif k == 1:
            self.emit("call sub_ret, 0")
        elif k == 2:
            # FAST: WREG, STATUS, BSR into the call shadow and back
            self.emit("call sub_fast, 1")
        elif k == 3:
            self.emit("movlw high(computed)", "movwf PCLATH, a",
                      f"movlw 0x{self.r.randrange(4) * 2:02X}", "call computed, 0")
        elif k == 4:
            self.emit("movlw high(sub_callw)", "movwf PCLATH, a", "movlw low(sub_callw)", "callw")
        else:
            self.emit(f"movlw 0x{self.byte():02X}", "call sub_retlw, 0")

    def table(self) -> None:
        mode = self.r.choice(["*", "*+", "*-", "+*"])
        self.emit("movlw low(tbl + 2)", "movwf TBLPTRL, a", "movlw high(tbl + 2)", "movwf TBLPTRH, a",
                  "clrf TBLPTRU, a")
        if self.r.random() < 0.2:
            self.emit(f"movlw 0x{self.byte():02X}", "movwf TABLAT, a", f"tblwt{mode}")
        else:
            self.emit(f"tblrd{mode}", f"tblrd{mode}")

    def stack(self) -> None:
        self.emit("push", f"movlw 0x{self.byte():02X}", "movwf TOSL, a", "movf TOSH, w, a",
                  "movf TOSU, w, a", "movf STKPTR, w, a", "pop")

    def xcase(self) -> None:
        """An extended instruction (XINST on)"""
        self.flags()
        k = self.r.randrange(6)
        if k == 0:
            self.emit(f"pushl 0x{self.byte():02X}")
        elif k == 1:
            self.emit(f"movsf [0x{self.r.randrange(0x80):02X}], 0x{self.r.randrange(0x700, 0x800):03X}")
        elif k == 2:
            self.emit(f"movsfl [0x{self.r.randrange(0x80):02X}], 0x{self.r.randrange(0x700, 0x800):04X}")
        elif k == 3:
            self.emit(f"movss [0x{self.r.randrange(0x80):02X}], [0x{self.r.randrange(0x80):02X}]")
        elif k == 4:
            self.emit(f"call sub_addulnk{self.r.randrange(4)}, 0")
        else:
            self.emit(f"call sub_subulnk{self.r.randrange(4)}, 0")
        if self.r.random() < 0.2:
            self.emit(f"lfsr 2, 0x{self.r.randrange(0x600, 0x700):03X}")

    # -- the image --------------------------------------------------------
    def image(self, device: str) -> str:
        cfg = "XINST = ON" if self.xinst else "XINST = OFF"
        head = ["; PIC18 instruction-class image. GENERATED by gen_insn.py: do not edit.",
                "; Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).",
                f"    PROCESSOR {device}",
                "#include <xc.inc>",
                "    CONFIG FEXTOSC = OFF, RSTOSC = HFINTOSC_64MHZ, MVECEN = ON",
                f"    CONFIG WDTE = OFF, {cfg}, STVREN = ON, LVP = ON",
                "    PSECT insn,class=CODE,reloc=2,abs",
                "    ORG 0"]
        # the table TBLRD reads, in the first 64 KB (TBLPTRU 0)
        self.emit("bra start", "tbl:", "db 0x11, 0x22, 0x33, 0x44, 0x55, 0x66, 0x77, 0x88", "start:")
        self.emit("movlb 5")
        for i in range(0x60):
            self.emit(f"movlw 0x{self.byte():02X}", f"movwf 0x{i:02X}, b")
        self.emit("movlb 6")
        for i in range(0, 0x100, 3):
            self.emit(f"movlw 0x{self.byte():02X}", f"movwf 0x{i:02X}, b")
        self.fsrs()
        for _ in range(CASES if not self.xinst else XCASES):
            if self.xinst and self.r.random() < 0.5:
                self.xcase()
            else:
                self.case()
        self.emit("done:", "bra done")
        # subroutines, at 0x8000: computed's table in one 256-byte page
        self.emit("ORG 0x8000")
        self.emit("computed:", "addwf PCL, f, a", "retlw 0xA0", "retlw 0xA1", "retlw 0xA2", "retlw 0xA3",
                  "sub_ret:", "incf WREG, f, a", "return 0",
                  "sub_fast:", "movlw 0x5A", "movwf STATUS, a", "movlb 7", "return 1",
                  "sub_callw:", "comf WREG, f, a", "return",
                  "sub_retlw:", "retlw 0x42")
        if self.xinst:
            for i in range(4):
                self.emit(f"sub_addulnk{i}:", f"addulnk 0x{i * 3 + 1:02X}")
                self.emit(f"sub_subulnk{i}:", f"subulnk 0x{i * 5 + 2:02X}")
        self.emit("END")
        return "\n".join(head + self.lines) + "\n"


def main() -> None:
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "build"
    out.mkdir(parents=True, exist_ok=True)
    (out / "insn.S").write_text(Gen(SEED, False).image("18F57Q43"), newline="\n")
    (out / "xinst.S").write_text(Gen(SEED + 1, True).image("18F57Q43"), newline="\n")


if __name__ == "__main__":
    main()
