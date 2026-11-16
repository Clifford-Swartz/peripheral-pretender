; dsPIC33C clock switch to FRCPLL: the OSCCON unlock sequences (data sheet
; 9.10), OSWEN clearing when the switch is done, COSC, and LOCK (OSCCON<5>)
; once the PLL runs. Waits are bounded: a flag says whether each ended.
; Run in the MPLAB X simulator for tests/golden/<device>/isa_pll.txt
; (harness/mdb_pic24.py).
;
; Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).

    .equ OSCCON, 0x0f84

    .bss
    .global _isa_results
    .align 2
_isa_results: .space 2 * 8

    .text
    .global _isa_count
_isa_count: .word 8

    .global _isa_test
_isa_test:
    push w13
    mov #_isa_results, w13

; 1. NOSC = 001 (FRCPLL), then OSWEN
    mov #OSCCON + 1, w2
    mov #0x78, w0
    mov #0x9a, w1
    mov #0x01, w3
    mov.b w0, [w2]
    mov.b w1, [w2]
    mov.b w3, [w2]
    mov #OSCCON, w2
    mov #0x46, w0
    mov #0x57, w1
    mov.b w0, [w2]
    mov.b w1, [w2]
    mov.b w3, [w2]

; 2. OSWEN clears when the switch is done
    mov #2000, w4
1:  btss OSCCON, #0
    bra 2f
    dec w4, w4
    bra nz, 1b
2:  cp0 w4
    mov SR, w0
    and #2, w0                      ; Z: 0 = it cleared
    mov w0, [w13++]

; 3. LOCK
    mov #2000, w4
3:  btsc OSCCON, #5
    bra 4f
    dec w4, w4
    bra nz, 3b
4:  cp0 w4
    mov SR, w0
    and #2, w0                      ; Z: 0 = LOCK came
    mov w0, [w13++]

; 4. OSCCON: COSC = NOSC = 001, LOCK
    mov OSCCON, w0
    mov #0x7720, w1
    and w0, w1, w0
    mov w0, [w13++]

    pop w13
    return
