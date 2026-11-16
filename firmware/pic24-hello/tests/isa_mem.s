; Instruction tests by hand: addressing modes, MOV.D, the stack, LNK/ULNK,
; PUSH.S/POP.S, table reads, PSV, REPEAT, computed branches and calls,
; RETLW, Z across ADDC/SUBB, CP0 with byte memory. Each case stores what it
; changed at [W13++]; tests/isa.c dumps it. Run in the MPLAB X simulator
; for tests/golden/isa_mem.txt (harness/mdb_pic24.py).
;
; Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).

    .equ SR, 0x0042
    .equ RCOUNT, 0x0036

    .section .nbss,bss,near
    .global _isa_f
    .align 2
_isa_f: .space 16
    .bss
    .align 2
buf:    .space 32
    .global _isa_results
    .align 2
_isa_results: .space 2 * 120

    .section .const,psv
    .align 2
ctab:   .word 0x1234, 0xabcd, 0x00ff, 0x8001

    .text
    .global _isa_count
_isa_count: .word 120
ptab:   .pword 0x123456, 0xfedcba, 0x00ff80

; fill buf with 0x1100 + 2*i
fill:
    mov #buf, w0
    mov #0x1100, w1
    repeat #15
    mov w1, [w0++]
    return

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

; 1. REPEAT and indirect post-increment (16 words of 0x1100)
    rcall fill
    mov buf+30, w2
    mov w2, [w13++]
    mov w0, [w13++]                 ; buf + 32
    mov RCOUNT, w2
    mov w2, [w13++]

; 2. Every source mode, word and byte
    mov #0x5a5a, w3
    mov #buf+4, w1
    mov [w1], w2
    mov w2, [w13++]
    mov [w1++], w2
    mov w1, [w13++]
    mov [w1--], w2
    mov w1, [w13++]
    mov [++w1], w2
    mov w2, [w13++]
    mov [--w1], w2
    mov w2, [w13++]
    mov.b [w1++], w3
    mov w3, [w13++]
    mov w1, [w13++]
    mov.b [--w1], w3
    mov w3, [w13++]
    mov #6, w4
    mov [w1+w4], w2
    mov w2, [w13++]
    mov.b [w1+w4], w3
    mov w3, [w13++]
    mov [w1+8], w2
    mov w2, [w13++]
    mov.b [w1+7], w3
    mov w3, [w13++]
    mov [w1-4], w2
    mov w2, [w13++]

; 3. Destination modes
    mov #buf, w1
    mov #0x7777, w2
    mov w2, [w1++]
    mov w2, [w1++]
    mov.b w2, [w1++]
    mov w1, [w13++]
    mov #buf, w1
    mov #2, w4
    mov #0x4321, w2
    mov w2, [w1+w4]
    mov.b w2, [w1+w4]
    mov buf+2, w2
    mov w2, [w13++]
    mov #0x9999, w2
    mov w2, [w1+10]
    mov buf+10, w3
    mov w3, [w13++]
    mov.b w2, [w1+13]
    mov buf+12, w3
    mov w3, [w13++]
    mov #buf+16, w1
    mov #0xcafe, w2
    mov w2, [--w1]
    mov w1, [w13++]
    mov buf+14, w3
    mov w3, [w13++]
    add w2, #1, [++w1]
    mov w1, [w13++]
    mov buf+16, w3
    mov w3, [w13++]
    add w2, w2, [w1--]
    mov w1, [w13++]
    mov buf+16, w3
    mov w3, [w13++]

; 4. MOV.D
    rcall fill
    mov #buf, w1
    mov.d [w1++], w4
    mov w4, [w13++]
    mov w5, [w13++]
    mov w1, [w13++]
    mov.d w4, w6
    mov w7, [w13++]
    mov #0x1111, w4
    mov #0x2222, w5
    mov.d w4, [w1++]
    mov w1, [w13++]
    mov buf+6, w2
    mov w2, [w13++]
    mov.d [--w1], w8
    mov w9, [w13++]

; 5. Stack: PUSH, POP, PUSH.D, POP.D, LNK, ULNK
    mov w15, w10
    mov #0xbeef, w2
    push w2
    push.d w4
    pop w3
    mov w3, [w13++]
    pop.d w6
    mov w6, [w13++]
    mov w7, [w13++]
    sub w15, w10, w3
    mov w3, [w13++]
    mov w14, w9
    lnk #6
    sub w15, w10, w3
    mov w3, [w13++]
    sub w14, w10, w3
    mov w3, [w13++]
    ulnk
    sub w15, w10, w3
    mov w3, [w13++]
    sub w14, w9, w3
    mov w3, [w13++]
    mov #0x5a5a, w2
    mov w2, buf
    push buf
    pop buf+2
    mov buf+2, w3
    mov w3, [w13++]

; 6. PUSH.S/POP.S
    mov #1, w0
    mov #2, w1
    mov #3, w2
    mov #4, w3
    mov #0x0105, w4
    mov w4, SR
    push.s
    mov #9, w0
    mov #9, w1
    mov #9, w2
    mov #9, w3
    mov #0x0002, w4
    mov w4, SR
    pop.s
    mov SR, w4
    mov w4, [w13++]
    add w0, w1, w4
    add w2, w4, w4
    add w3, w4, w4
    mov w4, [w13++]

; 7. Table reads and PSV
    mov #tblpage(ptab), w0
    mov w0, 0x54                    ; TBLPAG
    mov #tbloffset(ptab), w1
    tblrdl [w1], w2
    mov w2, [w13++]
    tblrdh [w1], w2
    mov w2, [w13++]
    tblrdl.b [w1++], w2
    mov w2, [w13++]
    tblrdl.b [w1--], w2
    mov w2, [w13++]
    tblrdh.b [w1++], w2
    mov w2, [w13++]
    tblrdh.b [w1], w2
    mov w2, [w13++]
    add w1, #1, w1
    tblrdl [w1++], w2
    mov w2, [w13++]
    tblrdh [w1], w2
    mov w2, [w13++]
    mov #psvpage(ctab), w0
    mov w0, 0x32                    ; DSRPAG
    mov #psvoffset(ctab), w1
    mov [w1++], w2
    mov w2, [w13++]
    mov [w1++], w2
    mov w2, [w13++]
    mov.b [w1++], w2
    mov w2, [w13++]
    mov.b [w1], w2
    mov w2, [w13++]
    sub w1, #3, w1
    mov.d [w1], w2
    mov w3, [w13++]

; 8. Computed branches and calls, RETLW
    mov #0, w5
    mov #3, w4
    bra w4
    inc w5, w5
    inc w5, w5
    inc w5, w5
    inc w5, w5                      ; BRA W4 lands here
    mov w5, [w13++]
    mov #handle(sub1), w4
    call w4
    mov w0, [w13++]
    rcall sub2
    mov w0, [w13++]
    mov #(sub1 - 4f - 2) / 2, w4
4:  rcall w4
    mov w0, [w13++]
    mov #handle(1f), w4
    goto w4
    mov #0xdead, w0
1:  mov w0, [w13++]
    call sub3
    mov w0, [w13++]

; 9. Multi-word arithmetic: Z only clears in ADDC/SUBB, carries chain
    mov #0x0000, w0
    mov #0x0001, w1
    mov #0x0000, w2
    mov #0xffff, w3
    add w0, w2, w4
    addc w1, w3, w5
    mov SR, w6
    mov w6, [w13++]
    mov w5, [w13++]
    sub w0, w2, w4
    subb w1, w1, w5
    mov SR, w6
    mov w6, [w13++]
    mov #1, w0
    sub w0, #1, w4
    subb w0, #1, w5
    mov SR, w6
    mov w6, [w13++]

; 10. REPEAT with a register count, and interrupt-free count back
    mov #buf, w1
    mov #3, w2
    clr w0
    repeat w2
    add w0, [w1++], w0
    mov w0, [w13++]
    mov w1, [w13++]

; 11. Bit operations on bytes of RAM, and BTSTS
    clr _isa_f
    bset.b _isa_f+1, #7
    bset _isa_f, #3
    btg _isa_f, #9
    mov _isa_f, w0
    mov w0, [w13++]
    mov #_isa_f, w1
    btsts.z [w1], #3
    mov SR, w2
    mov w2, [w13++]
    btsts.c [w1], #4
    mov SR, w2
    mov w2, [w13++]
    mov _isa_f, w0
    mov w0, [w13++]

; done: pad to 120 words
    mov #_isa_results + 240, w0
2:  cp w13, w0
    bra geu, 3f
    mov #0xeeee, w1
    mov w1, [w13++]
    bra 2b
3:
    pop w14
    pop w13
    pop w12
    pop w11
    pop w10
    pop w9
    pop w8
    return

sub1:
    mov #0x1001, w0
    return
sub2:
    retlw #0x202, w0
sub3:
    retlw.b #0x33, w0
