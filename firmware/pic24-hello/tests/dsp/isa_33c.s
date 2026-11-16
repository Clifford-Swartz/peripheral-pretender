; dsPIC33C-only instruction tests by hand: BFEXT and BFINS in every form
; (PRM DS70000157G 4.7), the compare-and-branch CPBxx with offsets other
; than a skip, and the CPU registers the dsPIC adds to the data space
; (ACCx, DO, modulo and bit-reversed registers, YPAG, CORCON, SR<15:9>).
; Each case stores what it changed at [W13++]; tests/isa.c dumps it. Run in
; the MPLAB X simulator for tests/golden/<device>/isa_33c.txt
; (harness/mdb_pic24.py).
;
; Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).

    .equ SR, 0x0042
    .equ CORCON, 0x0044

    .bss
    .align 2
buf:    .space 16
    .global _isa_results
    .align 2
_isa_results: .space 2 * 64

    .text
    .global _isa_count
_isa_count: .word 64

    .global _isa_test
_isa_test:
    push w8
    push w9
    push w10
    push w11
    push w12
    push w13
    push w14
    mov #_isa_results, w13

; 1. BFEXT from a register, several fields
    mov #0xb6d3, w2
    bfext #0, #4, w2, w3
    mov w3, [w13++]
    bfext #4, #8, w2, w3
    mov w3, [w13++]
    bfext #15, #1, w2, w3
    mov w3, [w13++]
    bfext #0, #16, w2, w3
    mov w3, [w13++]
    mov #0xffff, w3
    bfext #3, #5, w2, w3            ; bits above the field cleared
    mov w3, [w13++]

; 2. BFEXT from memory: [Ws], [Ws++], [--Ws], f
    mov #buf, w4
    mov #0x1234, w0
    mov w0, [w4]
    mov #0x8765, w0
    mov w0, [w4+2]
    bfext #4, #8, [w4], w3
    mov w3, [w13++]
    bfext #8, #8, [w4++], w3
    mov w3, [w13++]
    mov w4, [w13++]
    bfext #0, #12, [w4--], w3
    mov w3, [w13++]
    mov w4, [w13++]
    bfext #12, #4, [++w4], w3
    mov w3, [w13++]
    bfext #2, #6, [--w4], w3
    mov w3, [w13++]
    mov w4, [w13++]
    bfext #6, #7, buf+2, w3
    mov w3, [w13++]

; 3. BFINS from a register into a register and into memory
    mov #0x00a5, w5
    mov #0xffff, w6
    bfins #4, #8, w5, w6
    mov w6, [w13++]
    mov #0x1234, w6
    bfins #0, #16, w5, w6
    mov w6, [w13++]
    mov #0x0000, w6
    bfins #13, #3, w5, w6           ; only the low 3 bits of w5
    mov w6, [w13++]
    mov #buf, w4
    bfins #8, #4, w5, [w4]
    mov [w4], w0
    mov w0, [w13++]
    bfins #0, #4, w5, [w4++]
    mov w4, [w13++]
    mov [w4-2], w0
    mov w0, [w13++]
    bfins #12, #4, w5, [--w4]
    mov [w4], w0
    mov w0, [w13++]
    bfins #1, #3, w5, buf+2
    mov buf+2, w0
    mov w0, [w13++]

; 4. BFINS a literal
    mov #0x0f0f, w6
    bfins #6, #5, #0x3c, w6
    mov w6, [w13++]
    mov #buf+4, w4
    clr w0
    mov w0, [w4]
    bfins #2, #8, #0xa7, [w4++]
    mov [w4-2], w0
    mov w0, [w13++]
    mov w4, [w13++]

; 5. Status bits do not change
    mov #0x000f, w0
    mov w0, SR
    bfext #0, #4, w2, w3
    bfins #0, #4, w5, w6
    mov SR, w0
    mov w0, [w13++]

; 6. CPBxx: taken and not, forward over two words, backwards
    clr w7
    mov #5, w0
    mov #5, w1
    cpbeq w0, w1, 1f                ; taken over two instructions
    inc w7, w7
    inc w7, w7
1:  cpbne w0, w1, 2f                ; not taken
    inc w7, w7
2:  mov w7, [w13++]
    clr w7
    mov #-3, w0
    mov #2, w1
    cpbgt w0, w1, 3f                ; signed: not taken
    inc w7, w7
3:  cpblt w0, w1, 4f                ; taken over a CALL (two words)
    call 9f
4:  mov w7, [w13++]
    clr w7
    mov #3, w8
5:  inc w7, w7
    dec w8, w8
    cpbne w8, w0, 5b                ; loops back until w8 = -3
    mov w7, [w13++]
    clr w7
    mov.b #0x80, w0
    mov.b #0x7f, w1
    cpblt.b w0, w1, 6f              ; byte compare: -128 < 127
    inc w7, w7
6:  mov w7, [w13++]

; 7. The dsPIC's CPU registers: write, read back
    mov #0x1234, w0
    mov w0, ACCAL
    mov #0x5678, w0
    mov w0, ACCAH
    mov #0x0081, w0
    mov w0, ACCAU
    mov ACCAL, w0
    mov w0, [w13++]
    mov ACCAH, w0
    mov w0, [w13++]
    mov ACCAU, w0                   ; upper byte: the sign of bit 39
    mov w0, [w13++]
    mov #0x007f, w0
    mov w0, ACCBU
    mov ACCBU, w0
    mov w0, [w13++]
    mov #0xffff, w0
    mov w0, XMODSRT
    mov w0, XMODEND
    mov w0, MODCON
    mov w0, YPAG
    mov XMODSRT, w0
    mov w0, [w13++]
    mov MODCON, w0
    mov w0, [w13++]
    mov YPAG, w0
    mov w0, [w13++]
    clr w0
    mov w0, XMODEND
    mov w0, MODCON
    mov XMODEND, w0                 ; bit 0 reads 1
    mov w0, [w13++]
    mov #0xffff, w0
    mov w0, DOSTARTL
    mov w0, DOSTARTH
    mov DOSTARTL, w0
    mov w0, [w13++]
    mov DOSTARTH, w0
    mov w0, [w13++]
    mov CORCON, w0
    mov w0, [w13++]
    mov #0x00f0, w0
    mov w0, CORCON
    mov CORCON, w0
    mov w0, [w13++]
    mov #0x0020, w0
    mov w0, CORCON
    mov #0xffff, w0                 ; SR<15:9> are status: no change
    mov w0, SR
    mov SR, w0
    mov w0, [w13++]
    clr SR

    pop w14
    pop w13
    pop w12
    pop w11
    pop w10
    pop w9
    pop w8
    return

9:  inc w7, w7
    return
