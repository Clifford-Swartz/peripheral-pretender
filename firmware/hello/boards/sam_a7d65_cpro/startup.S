/*
 * Start-up for the hello image on a Cortex-A7 (SAMA7D65 and SAMA7G54
 * Curiosity Pro),
 * in the DDR where the boot chain loads an application.
 *
 * The packs' startup_sama7d65.S (SAMA7D65_DFP 1.13.139) and
 * startup_sama7g54.S (SAMA7G5_DFP 1.16.352) drive an AIC at 0xFC020000;
 * the SAMA7D6 and SAMA7G5 have the Cortex-A7's GIC. So the
 * board has its own: the vectors go to VBAR (ARM ARM, ARMv7-A B4.1.156), a
 * stack per mode, .bss cleared, then main. IRQ: board_irq() (board.c) reads
 * GICC_IAR and ends it, called in Supervisor mode with interrupts masked.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

    .syntax unified
    .arch armv7-a
    .arm

    .section .vectors, "ax", %progbits
    .global exception_table
exception_table:
    ldr     pc, =Reset_Handler
    ldr     pc, =hang                   /* undefined instruction */
    ldr     pc, =hang                   /* supervisor call */
    ldr     pc, =hang                   /* prefetch abort */
    ldr     pc, =hang                   /* data abort */
    .word   0
    ldr     pc, =irq_entry
    ldr     pc, =hang                   /* FIQ */
    .ltorg

    .section .text.Reset_Handler, "ax", %progbits
    .global Reset_Handler
    .type   Reset_Handler, %function
Reset_Handler:
    cpsid   if
    ldr     r0, =exception_table
    mcr     p15, 0, r0, c12, c0, 0      /* VBAR */
    mrc     p15, 0, r0, c1, c0, 0       /* SCTLR.V = 0: vectors at VBAR */
    bic     r0, r0, #(1 << 13)
    mcr     p15, 0, r0, c1, c0, 0
    isb
    cps     #0x12                       /* IRQ */
    ldr     sp, =_irqstack
    cps     #0x17                       /* abort */
    ldr     sp, =_excstack
    cps     #0x1B                       /* undefined */
    ldr     sp, =_excstack
    cps     #0x1F                       /* system */
    ldr     sp, =_stack
    cps     #0x13                       /* supervisor: C runs here */
    ldr     sp, =_stack
    ldr     r0, =_sbss
    ldr     r1, =_ebss
    mov     r2, #0
1:  cmp     r0, r1
    strlo   r2, [r0], #4
    blo     1b
    bl      __libc_init_array
    bl      main
hang:
    b       hang
    .size   Reset_Handler, . - Reset_Handler

    .text
    .type   irq_entry, %function
irq_entry:
    sub     lr, lr, #4
    srsdb   sp!, #0x13                  /* LR_irq, SPSR_irq to the SVC stack */
    cps     #0x13
    push    {r0-r3, r12}
    and     r1, sp, #4                  /* 8-byte alignment for the C call */
    sub     sp, sp, r1
    push    {r1, lr}
    bl      board_irq
    pop     {r1, lr}
    add     sp, sp, r1
    pop     {r0-r3, r12}
    rfeia   sp!
    .size   irq_entry, . - irq_entry
