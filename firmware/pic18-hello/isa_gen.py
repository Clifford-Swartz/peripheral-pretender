# Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
"""Write isa.s, the PIC18 instruction test image (pic-as, XC8 v2.50).

The image runs the instruction set of the PIC18F27/47/57Q43 data sheet
(DS40002147H, chapter 44) over chosen operands and appends what each case
leaves behind (WREG, STATUS, the file register, PROD, FSRs, a skip/branch
marker) to a result buffer at data address 0x1000 through FSR2 (POSTINC2).
It ends with FSR2 (the end of the results) at 0x05FE/0x05FF and loops at
the label done.

Run it on the twin and in the MPLAB X simulator and compare the buffers
(tests/test_pic18.py, golden/isa-sim.bin):

    py firmware/pic18-hello/isa_gen.py      # rewrites isa.s
"""

from __future__ import annotations

from pathlib import Path

HERE = Path(__file__).resolve().parent

# Access RAM offsets (data 0x0500 + n with a = 0)
R, S, MARK, ZERO, ONES, T0, T1 = 0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06

PAIRS = [(0x00, 0x00), (0x01, 0x01), (0x0F, 0x01), (0x7F, 0x01),
         (0x80, 0x80), (0xFF, 0x01), (0x55, 0xAA), (0x3C, 0xC4),
         (0x80, 0x7F), (0x10, 0x20), (0x99, 0x01), (0xA5, 0x5A)]
SINGLES = [0x00, 0x01, 0x0F, 0x7F, 0x80, 0xFE, 0xFF, 0x96]


class Gen:
    def __init__(self):
        self.lines: list[str] = []
        self.label = 0
        self.recent: list[str] = []
        self.bytes: list[str] = []      # what each result byte is

    def emit(self, *lines: str):
        for ln in lines:
            self.lines.append(f"    {ln}" if not ln.endswith(":") else ln)
            if "POSTINC2" in ln:
                self.bytes.append(f"{'; '.join(self.recent[-4:])} -> {ln}")
            elif f"0x{T1:02X}" not in ln and f"0x{0x500 + T1:03X}" not in ln:
                self.recent.append(ln)

    def new_label(self) -> str:
        self.label += 1
        return f"L{self.label}"

    def rec_w(self):
        self.emit("movwf POSTINC2, a")

    def rec_status(self):
        # N, OV, Z, DC, C: the simulator reads TO and PD as 0 after a
        # power-on reset, the data sheet says 1 (7.7.7)
        self.emit(f"movff STATUS, 0x{0x500 + T1:03X}",
                  f"bcf 0x{T1:02X}, 6, a", f"bcf 0x{T1:02X}, 5, a",
                  f"movff 0x{0x500 + T1:03X}, POSTINC2")

    def rec_f(self, f: int):
        self.emit(f"movff 0x{0x500 + f:03X}, POSTINC2")

    def set_c(self, c: int):
        self.emit("bsf STATUS, 0, a" if c else "bcf STATUS, 0, a")

    def set_f(self, f: int, v: int):
        self.emit(f"movlw 0x{v:02X}", f"movwf 0x{f:02X}, a")


def build() -> str:
    g = Gen()
    e = g.emit

    # Byte-oriented W,f operations, result in W and in f
    for op in ("addwf", "addwfc", "subwf", "subwfb", "subfwb", "andwf",
               "iorwf", "xorwf"):
        for a, b in PAIRS:
            for c in ((0, 1) if op in ("addwfc", "subwfb", "subfwb")
                      else (0,)):
                g.set_f(R, b)
                e(f"movlw 0x{a:02X}")
                g.set_c(c)
                e(f"{op} 0x{R:02X}, w, a")
                g.rec_w()
                g.rec_status()
                g.set_c(c)
                e(f"movlw 0x{a:02X}")
                e(f"{op} 0x{R:02X}, f, a")
                g.rec_f(R)
                g.rec_status()

    # Single-operand file operations, each with C clear and set
    for op in ("incf", "decf", "comf", "rlcf", "rrcf", "rlncf", "rrncf",
               "swapf", "movf"):
        for v in SINGLES:
            for c in (0, 1):
                g.set_f(R, v)
                g.set_c(c)
                e(f"{op} 0x{R:02X}, f, a")
                g.rec_f(R)
                g.rec_status()
                g.set_f(R, v)
                g.set_c(c)
                e("movlw 0xA5", f"{op} 0x{R:02X}, w, a")
                g.rec_w()
                g.rec_status()
    for op in ("negf", "clrf", "setf"):
        for v in SINGLES:
            g.set_f(R, v)
            g.set_c(1)
            e(f"{op} 0x{R:02X}, a")
            g.rec_f(R)
            g.rec_status()

    # Literal operations
    for op in ("addlw", "sublw", "andlw", "iorlw", "xorlw"):
        for a, b in PAIRS:
            e(f"movlw 0x{a:02X}")
            g.set_c(1)
            e(f"{op} 0x{b:02X}")
            g.rec_w()
            g.rec_status()
    for a, b in PAIRS + [(0xFF, 0xFF), (0x12, 0x34)]:
        e(f"movlw 0x{a:02X}", f"mullw 0x{b:02X}")
        e("movff PRODL, POSTINC2", "movff PRODH, POSTINC2")
        g.rec_status()
        g.set_f(R, b)
        e(f"movlw 0x{a:02X}", f"mulwf 0x{R:02X}, a")
        e("movff PRODL, POSTINC2", "movff PRODH, POSTINC2")

    # DAW after BCD additions
    for a, b in ((0x15, 0x27), (0x99, 0x01), (0x45, 0x55), (0x09, 0x09),
                 (0x50, 0x50), (0x99, 0x99), (0x38, 0x47), (0x00, 0x00)):
        g.set_f(R, b)
        e(f"movlw 0x{a:02X}", f"addwf 0x{R:02X}, w, a", "daw")
        g.rec_w()
        g.rec_status()
    for w, st in ((0xA5, 0x00), (0xCE, 0x00), (0x9A, 0x02), (0x12, 0x01),
                  (0x00, 0x03)):
        e(f"movlw 0x{st:02X}", "movwf STATUS, a", f"movlw 0x{w:02X}", "daw")
        g.rec_w()
        g.rec_status()

    # Bit operations
    for op in ("bsf", "bcf", "btg"):
        for b in (0, 3, 7):
            g.set_f(R, 0x5A)
            e(f"{op} 0x{R:02X}, {b}, a")
            g.rec_f(R)

    # Skips: MARK counts the instructions that were not skipped
    g.set_f(ZERO, 0x00)
    g.set_f(ONES, 0xFF)
    skips = []
    for v in (0x00, 0x01, 0xFF):
        for w in (0x00, 0x01, 0xFF):
            for op in ("cpfseq", "cpfsgt", "cpfslt"):
                skips.append((v, w, f"{op} 0x{R:02X}, a"))
    for v in (0x00, 0x01, 0xFF):
        skips.append((v, 0, f"tstfsz 0x{R:02X}, a"))
        for b in (0, 7):
            skips.append((v, 0, f"btfsc 0x{R:02X}, {b}, a"))
            skips.append((v, 0, f"btfss 0x{R:02X}, {b}, a"))
        for op in ("decfsz", "dcfsnz", "incfsz", "infsnz"):
            skips.append((v, 0, f"{op} 0x{R:02X}, f, a"))
    for v, w, ins in skips:
        g.set_f(R, v)
        e(f"movlw 0x{w:02X}", f"clrf 0x{MARK:02X}, a", ins,
          f"incf 0x{MARK:02X}, f, a")
        g.rec_f(MARK)
        g.rec_f(R)
    # Skipping a two-word and a three-word instruction
    for v in (0x00, 0x01):
        g.set_f(R, v)
        g.set_f(T0, 0x11)
        e(f"clrf 0x{MARK:02X}, a", f"tstfsz 0x{R:02X}, a",
          f"movff 0x{0x500 + ONES:03X}, 0x{0x500 + T0:03X}",
          f"incf 0x{MARK:02X}, f, a")
        g.rec_f(MARK)
        g.rec_f(T0)
        g.set_f(T0, 0x22)
        e(f"clrf 0x{MARK:02X}, a", f"tstfsz 0x{R:02X}, a",
          f"movffl 0x{0x500 + ONES:04X}, 0x{0x500 + T0:04X}",
          f"incf 0x{MARK:02X}, f, a")
        g.rec_f(MARK)
        g.rec_f(T0)

    # Conditional branches, taken and not taken
    for a, b in ((0x00, 0x00), (0x7F, 0x01), (0xFF, 0x01), (0x01, 0x01),
                 (0x80, 0x80), (0x10, 0x10)):
        for br in ("bz", "bnz", "bc", "bnc", "bov", "bnov", "bn", "bnn"):
            lab = g.new_label()
            e(f"clrf 0x{MARK:02X}, a", f"movlw 0x{a:02X}", f"addlw 0x{b:02X}",
              f"{br} {lab}", f"incf 0x{MARK:02X}, f, a")
            e(f"{lab}:")
            g.rec_f(MARK)
    lab = g.new_label()
    e(f"clrf 0x{MARK:02X}, a", f"bra {lab}", f"incf 0x{MARK:02X}, f, a")
    e(f"{lab}:")
    g.rec_f(MARK)

    # Calls and returns
    e("movlw 0x01", "call sub_inc", "rcall near_inc")
    g.rec_w()
    # Computed GOTOs set PCLATH first, as compiled code does
    e("clrf PCLATU, a", "movlw high(table_retlw)", "movwf PCLATH, a",
      "movlw 2", "call table_retlw")
    g.rec_w()
    e("movlw 5", "call table_retlw")
    g.rec_w()
    # CALL, FAST and RETURN, FAST keep WREG, STATUS and BSR (Q43: CSHAD)
    e("movlb 3", "movlw 0x77", "bsf STATUS, 0, a", "call sub_clobber, 1")
    g.rec_w()
    g.rec_status()
    e("movff BSR, POSTINC2")
    e("movlb 3", "movlw 0x66", "call sub_clobber_fast")
    g.rec_w()
    e("movff BSR, POSTINC2")
    # CALLW: PCLATU:PCLATH:W
    e("movlw high(callw_target)", "movwf PCLATH, a",
      "movlw low(highword(callw_target))", "movwf PCLATU, a",
      "movlw low(callw_target)", "callw")
    g.rec_w()
    # PUSH, the top of stack registers, POP, STKPTR
    e("movff STKPTR, POSTINC2", "push", "movff STKPTR, POSTINC2",
      "movlw low(push_target)", "movwf TOSL, a",
      "movlw high(push_target)", "movwf TOSH, a",
      "movlw low(highword(push_target))", "movwf TOSU, a",
      "return", "push_target:", "movff STKPTR, POSTINC2",
      "push", "pop", "movff STKPTR, POSTINC2")

    # Reading PCL latches PCH and PCU into PCLATH and PCLATU
    e("clrf PCLATH, a", "clrf PCLATU, a", "movf PCL, w, a")
    e("movff PCLATH, POSTINC2", "movff PCLATU, POSTINC2")
    # Computed GOTO through ADDWF PCL
    for i in range(4):
        e("clrf PCLATU, a", "movlw high(computed)", "movwf PCLATH, a",
          f"movlw {2 * i}", "call computed")
        g.rec_w()

    # STATUS as a destination (7.5)
    e("movlw 0x1F", "movwf STATUS, a", "clrf STATUS, a")
    g.rec_status()
    e("movlw 0x00", "movwf STATUS, a", "movlw 0x80", "addwf STATUS, f, a")
    g.rec_status()
    e("movlw 0x1F", "movwf STATUS, a", "bcf STATUS, 2, a")
    g.rec_status()
    e("movlw 0x00", "movwf STATUS, a", "comf STATUS, f, a")
    g.rec_status()
    e("movlw 0x05", "movwf STATUS, a", "swapf STATUS, f, a")
    g.rec_status()

    # Indirect addressing: a table at 0x0700 through FSR0
    e("lfsr 0, 0x0700")
    for i in range(8):
        e(f"movlw 0x{0x10 * i + i:02X}", "movwf POSTINC0, a")
    e("movff FSR0L, POSTINC2", "movff FSR0H, POSTINC2")
    e("lfsr 0, 0x0700", "movf POSTINC0, w, a")
    g.rec_w()
    e("movf PREINC0, w, a")
    g.rec_w()
    e("movf POSTDEC0, w, a")
    g.rec_w()
    e("movf INDF0, w, a")
    g.rec_w()
    e("movlw 3", "movf PLUSW0, w, a")
    g.rec_w()
    e("lfsr 0, 0x0704", "movlw 0xFE", "movf PLUSW0, w, a")
    g.rec_w()
    e("movff FSR0L, POSTINC2", "movff FSR0H, POSTINC2")
    e("lfsr 1, 0x0702", "incf POSTINC1, f, a", "incf INDF1, f, a")
    e("movff 0x0702, POSTINC2", "movff 0x0703, POSTINC2",
      "movff FSR1L, POSTINC2", "movff FSR1H, POSTINC2")
    e("lfsr 1, 0x06FF", "clrf POSTINC1, a")
    e("movff FSR1L, POSTINC2", "movff FSR1H, POSTINC2")
    e("lfsr 1, 0x0700", "addfsr 1, 0x3F")
    e("movff FSR1L, POSTINC2", "movff FSR1H, POSTINC2")
    e("subfsr 1, 0x20")
    e("movff FSR1L, POSTINC2", "movff FSR1H, POSTINC2")
    # MOVFF and MOVFFL, the BSR and banked operands
    e("movff 0x0703, 0x0505", f"movff 0x{0x500 + T0:03X}, POSTINC2")
    e("movffl 0x0704, 0x2000", "movffl 0x2000, POSTINC2")
    e("movlb 0x20", "movlw 0x3C", "movwf 0x01, b", "incf 0x01, f, b",
      "movffl 0x2001, POSTINC2", "movf 0x01, w, b")
    g.rec_w()
    e("movff BSR, POSTINC2", "movlb 0x3F", "movff BSR, POSTINC2", "movlb 0")

    # Table reads from program memory
    e("movlw low(tbl)", "movwf TBLPTRL, a", "movlw high(tbl)",
      "movwf TBLPTRH, a", "movlw low(highword(tbl))", "movwf TBLPTRU, a")
    for mode in ("tblrd*+", "tblrd*+", "tblrd*", "tblrd*-", "tblrd+*",
                 "tblrd+*", "tblrd*"):
        e(mode, "movff TABLAT, POSTINC2")
    e("movff TBLPTRL, POSTINC2")

    # Where the results end, then stop
    e("movff FSR2L, 0x5FE", "movff FSR2H, 0x5FF")
    e("done:", "bra done")
    # RCALL reaches 1K words: a subroutine near the code that calls it
    e("near_inc:", "addlw 2", "return")
    # Subroutines and tables on a page of their own: computed GOTOs add
    # to PCL only (9.1.4.1)
    e("ORG 0x8000")

    # Subroutines
    e("sub_inc:", "addlw 1", "return")
    e("table_retlw:", "rlncf WREG, w, a", "addwf PCL, f, a",
      "retlw 0x10", "retlw 0x11", "retlw 0x12", "retlw 0x13",
      "retlw 0x14", "retlw 0x15")
    e("sub_clobber:", "movlb 9", "movlw 0x99", "bcf STATUS, 0, a",
      "return 1")
    e("sub_clobber_fast:", "movlb 9", "movlw 0x99", "return 0")
    e("callw_target:", "movlw 0x42", "return")
    e("computed:", "addwf PCL, f, a", "retlw 0xA0", "retlw 0xA1",
      "retlw 0xA2", "retlw 0xA3")
    e("tbl:", "db 0x11, 0x22, 0x33, 0x44, 0x55, 0x66")

    head = [
        "; PIC18 instruction test image. GENERATED by isa_gen.py: do not edit.",
        "; Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).",
        "    PROCESSOR 18F57Q43",
        "#include <xc.inc>",
        "    CONFIG FEXTOSC = OFF, RSTOSC = HFINTOSC_64MHZ, MVECEN = ON",
        "    CONFIG WDTE = OFF, XINST = OFF, STVREN = ON, LVP = ON",
        "    PSECT isa,class=CODE,reloc=2,abs",
        "    ORG 0",
        "    lfsr 2, 0x1000",
        "    movlb 0",
    ]
    return "\n".join(head + g.lines) + "\n    END\n", g.bytes


if __name__ == "__main__":
    text, labels = build()
    (HERE / "isa.s").write_text(text, newline="\n")
    (HERE / "isa-bytes.txt").write_text(
        "".join(f"{i} {lab}\n" for i, lab in enumerate(labels)),
        newline="\n")
