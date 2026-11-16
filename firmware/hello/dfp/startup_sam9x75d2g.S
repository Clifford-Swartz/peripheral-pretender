/*
 * GCC startup file for ATSAM9X75D2G
 *
 * Copyright (c) 2026 Microchip Technology Inc. and its subsidiaries.
 *
 * SPDX-License-Identifier: Apache-2.0
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *   https://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 *
 */

/* GCC/GAS startup code for sam9x75d2g (ARM926EJ-S).
 *
 * Assumptions
 * -----------
 *   - The image runs from a single RAM region selected by the linker
 *     script (see arm926_sram.ld).  The 8-entry ARM exception vector
 *     table is linked at the base of that region, so the reset fetch
 *     must be steered there (e.g. SAM9X AXI-matrix SRAM remap).  The
 *     _on_reset hook, which runs with all per-mode stacks already set
 *     up, is the right place to perform that remap if it is needed.
 *   - Interrupts are dispatched through the Atmel AIC at 0xFFFFF000.
 *     The default irq_handler reads the vector from IVR (+0x10) and
 *     signals end-of-interrupt by writing to EOICR (+0x38).
 *   - All six processor modes (SVC/IRQ/FIQ/SYS/ABT/UND) receive their
 *     own stack carved out of the single stack region defined by the
 *     linker script.  The symbol `_stack` supplied by the linker is
 *     the highest address of that region; stack tops for each mode
 *     are derived by descending through it.
 *   - _on_reset, _data_init and _on_bootstrap are weak hooks that
 *     default to no-ops.  Applications can override any of them from
 *     C to insert board-specific setup code.
 */

/*
 * <<< Use Configuration Wizard in Context Menu >>>
 *
 * <h> Stack sizes
 *
 *   ARM9 keeps one banked stack pointer per processor mode.  Each
 *   macro below can be overridden on the command line (-D), from the
 *   IDE project settings, or from the Configuration Wizard.
 *
 *   <o> C (Supervisor) stack size (bytes) <0x100-0x100000:8>
 *   <i> Main application stack used by Supervisor-mode code.
 *   <i> Increase if main() or nested ISRs recurse deeply or allocate
 *   <i> large on-stack buffers.  Ignored if MIN_STACK_SIZE is defined.
 *   <d> 0x800
 */
/* #define C_STACK_SIZE 0x800 */
/*
 *   <o> Total stack region size (bytes) <0x200-0x100000:8>
 *   <i> If defined, C_STACK_SIZE is derived as
 *   <i> MIN_STACK_SIZE minus the five smaller per-mode stacks.
 *   <i> Leave undefined to size C_STACK_SIZE independently.
 */
/* #define MIN_STACK_SIZE 0x1000 */
/*
 *   <o> Bulk size for IRQ/FIQ/SYS stacks (bytes) <0x20-0x1000:8>
 *   <i> Applied to IRQ_STACK_SIZE, FIQ_STACK_SIZE and SYS_STACK_SIZE
 *   <i> when they are not overridden individually.
 *   <d> 0x60
 */
#ifndef INTERRUPT_STACK_SIZE
#  define INTERRUPT_STACK_SIZE 0x60
#endif
/*
 *   <o> Bulk size for ABT/UND stacks (bytes) <0x20-0x1000:8>
 *   <i> Applied to ABT_STACK_SIZE and UND_STACK_SIZE when they are
 *   <i> not overridden individually.  These stacks are only used on
 *   <i> fault conditions and can stay small.
 *   <d> 0x40
 */
#ifndef EXCEPTION_STACK_SIZE
#  define EXCEPTION_STACK_SIZE 0x40
#endif
/*
 *   <o> IRQ mode stack size (bytes) <0x20-0x1000:8>
 *   <i> Active while handling maskable IRQ exceptions.  Sized to fit
 *   <i> the deepest chained IRQ handler plus saved context.
 *   <d> 0x60
 */
#ifndef IRQ_STACK_SIZE
#  define IRQ_STACK_SIZE INTERRUPT_STACK_SIZE
#endif
/*
 *   <o> FIQ mode stack size (bytes) <0x20-0x1000:8>
 *   <i> Active while handling fast-interrupt (FIQ) exceptions.
 *   <d> 0x60
 */
#ifndef FIQ_STACK_SIZE
#  define FIQ_STACK_SIZE INTERRUPT_STACK_SIZE
#endif
/*
 *   <o> System/User mode stack size (bytes) <0x20-0x1000:8>
 *   <i> Used by code executing in System mode (for example an RTOS
 *   <i> that runs threads in SYS/USR mode).
 *   <d> 0x60
 */
#ifndef SYS_STACK_SIZE
#  define SYS_STACK_SIZE INTERRUPT_STACK_SIZE
#endif
/*
 *   <o> Abort mode stack size (bytes) <0x20-0x1000:8>
 *   <i> Used on prefetch or data aborts.  Normally only touched on
 *   <i> programming errors.
 *   <d> 0x40
 */
#ifndef ABT_STACK_SIZE
#  define ABT_STACK_SIZE EXCEPTION_STACK_SIZE
#endif
/*
 *   <o> Undefined-instruction mode stack size (bytes) <0x20-0x1000:8>
 *   <i> Used when the CPU takes an undefined-instruction exception.
 *   <d> 0x40
 */
#ifndef UND_STACK_SIZE
#  define UND_STACK_SIZE EXCEPTION_STACK_SIZE
#endif
/*
 * </h>
 *
 * <h> Reset handler symbol
 *   <s.40> Symbol used as the reset handler
 *   <i> Override to rename the reset handler, for example when
 *   <i> layering a custom bootloader on top of the default startup.
 *   <i> Both the vector table entry and the function label honour
 *   <i> this macro.
 *   <d> Reset_Handler
 * </h>
 */
#ifndef __RESET_HANDLER_NAME
#  define __RESET_HANDLER_NAME Reset_Handler
#endif

/*
 * <<< end of configuration section >>>
 */

#define __OTHER_STACK_SIZE \
    (IRQ_STACK_SIZE + FIQ_STACK_SIZE + SYS_STACK_SIZE + ABT_STACK_SIZE + UND_STACK_SIZE)

#ifdef MIN_STACK_SIZE
#  ifdef C_STACK_SIZE
#    warning "both MIN_STACK_SIZE and C_STACK_SIZE are defined. MIN_STACK_SIZE will be ignored."
#  else
#    define C_STACK_SIZE (MIN_STACK_SIZE - __OTHER_STACK_SIZE)
#    if C_STACK_SIZE <= 0
#      error "MIN_STACK_SIZE insufficient to allocate default stack. increase MIN_STACK_SIZE or define C_STACK_SIZE."
#    endif
#  endif
#else
#  ifndef C_STACK_SIZE
#    define C_STACK_SIZE 0x800
#  endif
#endif

/* Per-mode stack top symbols derived from linker-provided `_stack`. */
#define _cstack   (_stack)
#define _sysstack (_cstack   - C_STACK_SIZE)
#define _undstack (_sysstack - SYS_STACK_SIZE)
#define _abtstack (_undstack - UND_STACK_SIZE)
#define _irqstack (_abtstack - ABT_STACK_SIZE)
#define _fiqstack (_irqstack - IRQ_STACK_SIZE)

        .cpu arm926ej-s
        .syntax unified
        .arm

/* Default exception handler: infinite loop, with a breakpoint when
 * building under a debugger. */
        .section    .text.Dummy_Handler, "ax", %progbits
        .global     Dummy_Handler
        .weak       Dummy_Handler
        .type       Dummy_Handler, %function
        .align 2
Dummy_Handler:
#if (defined(__DEBUG) || defined(__DEBUG_D))
        bkpt    #1
#endif
1:
        b       1b
        .size   Dummy_Handler, .-Dummy_Handler

/* Core exception entry points, all weakly aliased to Dummy_Handler so
 * that applications can override any subset from C. */
        .weak   undefined_instruction_irq_handler
        .weak   software_interrupt_irq_handler
        .weak   prefetch_abort_irq_handler
        .weak   data_abort_irq_handler
        .set    undefined_instruction_irq_handler, Dummy_Handler
        .set    software_interrupt_irq_handler,    Dummy_Handler
        .set    prefetch_abort_irq_handler,        Dummy_Handler
        .set    data_abort_irq_handler,            Dummy_Handler

/* FIQ and IRQ handlers.  IRQ dispatch reads the vector from AIC IVR
 * (0xFFFFF100 + 0x10) and signals end-of-interrupt by writing EOICR
 * (0xFFFFF100 + 0x38). */
        .section    .text.handlers, "ax", %progbits

        .type       fiq_handler, %function
        .global     fiq_handler
        .weak       fiq_handler
fiq_handler:
        b       fiq_handler
        .size   fiq_handler, .-fiq_handler

        .type       irq_handler, %function
        .global     irq_handler
        .weak       irq_handler
irq_handler:
        sub     lr, lr, #4
        stmfd   sp!, {lr}
        mrs     lr, SPSR
        stmfd   sp!, {r0, lr}       /* push IRQ context onto stack */

        ldr     lr, =0xFFFFF100     /* AIC base */
        ldr     r0, [r14, #16]      /* read IVR to latch current interrupt */
        str     lr, [r14, #16]      /* write anything to IVR to update priority */
        ldr     lr, [r14, #4]       /* read SMR to force IVR write completion */

        msr     CPSR_c, #0x13       /* switch to Supervisor mode and invoke handler */
        stmfd   sp!, {r1-r3, r4, r12, lr}
        and     r1, sp, #4          /* align stack to 8 bytes */
        sub     sp, sp, r1
        stmfd   sp!, {r1, lr}
        blx     r0
        ldmia   sp!, {r1, lr}
        add     sp, sp, r1          /* undo stack adjustment */

        ldmia   sp!, {r1-r3, r4, r12, lr}
        msr     CPSR_c, #0x12|0xC0  /* back to IRQ mode, disable IRQ/FIQ */
        ldr     lr, =0xFFFFF100     /* AIC base */
        str     lr, [r14, #0x38]    /* write EOICR to acknowledge */
        ldmia   sp!, {r0, lr}       /* restore SPSR and r0 */
        msr     SPSR_cxsf, lr
        ldmia   sp!, {pc}^
        .size   irq_handler, .-irq_handler

/* 8-entry ARM exception vector table.  Linked at the base of the
 * executing RAM region by the linker script. */
        .align      4
        .section    .vectors, "ax", %progbits
        .global     exception_table
exception_table:
        ldr     pc, =__RESET_HANDLER_NAME
        ldr     pc, =undefined_instruction_irq_handler
        ldr     pc, =software_interrupt_irq_handler
        ldr     pc, =prefetch_abort_irq_handler
        ldr     pc, =data_abort_irq_handler
        .word   0                            /* reserved */
        ldr     pc, =irq_handler
        ldr     pc, =fiq_handler

/* A relocatable vector table users may copy into RAM when enabling the
 * MMU-based vector relocation. */
        .section    .text.Reset_Handler, "ax", %progbits
        .global     __dummy_vectors
        .global     __RESET_HANDLER_NAME
        .weak       __RESET_HANDLER_NAME
__dummy_vectors:
        ldr     pc, =__RESET_HANDLER_NAME
        ldr     pc, =__RESET_HANDLER_NAME
        ldr     pc, =__RESET_HANDLER_NAME
        ldr     pc, =__RESET_HANDLER_NAME
        ldr     pc, =__RESET_HANDLER_NAME
        .word   0                            /* reserved */
        ldr     pc, =__RESET_HANDLER_NAME
        ldr     pc, =__RESET_HANDLER_NAME

/* Helper macro: switch to the requested ARM mode with interrupts
 * masked and load the stack pointer with the supplied initial value. */
        .macro init_sp mode initval
        mrs     r0, CPSR
        bic     r0, r0, #0x1F       /* clear mode bits */
        orr     r0, r0, #\mode      /* set target mode */
        msr     CPSR_c, r0
        ldr     sp, =\initval       /* load stack top */
        bic     sp, sp, #0x7        /* enforce 8-byte alignment */
        .endm

        .type       __RESET_HANDLER_NAME, %function
__RESET_HANDLER_NAME:
        init_sp 0x11, _fiqstack     /* FIQ mode */
        init_sp 0x12, _irqstack     /* IRQ mode */
        init_sp 0x17, _abtstack     /* Abort mode */
        init_sp 0x1B, _undstack     /* Undefined mode */
        init_sp 0x1F, _sysstack     /* System mode */
        init_sp 0x13, _cstack       /* Supervisor mode (C runtime stack) */

        /* Earliest user hook.  Runs with all per-mode stacks set up
         * but before data init or libc.  Suitable for clock setup,
         * AXI matrix / SRAM remap, cache invalidation. */
        blx     _on_reset

        /* C runtime data init: copy .data, zero .bss.  Weakly linked
         * no-op by default so images already loaded by a boot ROM can
         * skip it. */
        blx     _data_init

        blx     __libc_init_array

        /* Late user hook, called after libc __init_array but before
         * main().  Good place for peripheral / RTOS init. */
        blx     _on_bootstrap

        blx     main
#if (defined(__DEBUG) || defined(__DEBUG_D))
        bkpt    #0
#endif
1:
        b       1b
        .size   __RESET_HANDLER_NAME, .-__RESET_HANDLER_NAME

/* Default weak implementations of the optional user hooks.  Each just
 * returns so that a minimal project can link without providing any. */
        .type       __dummy_hook, %function
        .align 1
__dummy_hook:
        bx      lr
        .size   __dummy_hook, .-__dummy_hook

        .weak   _on_reset
        .weak   _on_bootstrap
        .weak   _data_init
        .set    _on_reset,      __dummy_hook
        .set    _on_bootstrap,  __dummy_hook
        .set    _data_init,     __dummy_hook
