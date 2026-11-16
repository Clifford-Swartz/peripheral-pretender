; The AVRxt CPU registers in the data space, written by stores that are not
; OUT (ST, STS): SREG and SP take the value and read it back
; (DS40002324, CPU: SP and SREG at 0x3D-0x3F; AVR Instruction Set Manual
; DS40002198, ST/STS: any data-space address). tests/renode/
; test_renode_avr.py runs it on Renode and reads the registers at "done".
; pp-qemu 11.1.2 reads these registers as 0 after such a store (QEMU's
; memory re-entrancy guard on the CPU's region), so this one is not a
; lockstep image.
; Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
    .section .text
    .global _start
_start:
    ldi r16, 0x15
    sts 0x003F, r16         ; SREG = 0x15 (H, N, C), trapped and replayed
    lds r17, 0x003F         ; r17 = 0x15
    ldi r30, 0x3D
    ldi r31, 0x00
    ldi r16, 0x00
    st Z+, r16              ; SPL = 0x00: SP = 0x7F00
    ldi r16, 0x6F
    st Z, r16               ; SPH = 0x6F: SP = 0x6F00
    lds r18, 0x003D         ; r18 = 0x00
    lds r19, 0x003E         ; r19 = 0x6F
    in r20, 0x3F            ; r20 = 0x15
    push r17                ; to 0x6F00, SP = 0x6EFF
    lds r21, 0x6F00         ; r21 = 0x15
    in r22, 0x3D            ; r22 = 0xFF
    .global done
done:
    rjmp done
