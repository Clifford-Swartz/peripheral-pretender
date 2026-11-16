/*
 * The hello image in the SAM9X75D2G's DDR, where the boot chain loads an
 * application (MPLAB Harmony's ddram.ld links its code there too).
 *
 * The pack's gcc/gcc/sam9x75d2g_sram.ld (SAM9X7_DFP 1.14.258) puts its RAM at
 * 0x60000000, 512 MB, which is the SAMA7's DDR, and declares only a TLS
 * program header, so GNU ld puts .text in no PT_LOAD segment at all. This
 * script keeps the symbols the pack's startup_sam9x75d2g.S uses: the
 * .vectors and .text.Reset_Handler sections, _stack (the top of the mode
 * stacks it carves), and _sbss/_ebss for board.c's _data_init().
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

OUTPUT_FORMAT("elf32-littlearm")
OUTPUT_ARCH(arm)

MEMORY
{
    /* DS60001813E 11: the DDR chip select; 2 Gbits in a D2G */
    ddr (rwx) : ORIGIN = 0x20000000, LENGTH = 0x10000000
}

STACK_SIZE = DEFINED(STACK_SIZE) ? STACK_SIZE : 0x2000;

SECTIONS
{
    .vectors :
    {
        . = ALIGN(4);
        _sfixed = .;
        KEEP(*(.vectors .vectors.*))
    } > ddr

    .text :
    {
        . = ALIGN(4);
        *(.text.Reset_Handler)
        *(.text.handlers)
        *(.text .text.*)
        *(.glue_7t) *(.glue_7)
        *(.rodata .rodata*)
        . = ALIGN(4);
        KEEP(*(.init))
        . = ALIGN(4);
        __preinit_array_start = .;
        KEEP(*(.preinit_array))
        __preinit_array_end = .;
        . = ALIGN(4);
        __init_array_start = .;
        KEEP(*(SORT(.init_array.*)))
        KEEP(*(.init_array))
        __init_array_end = .;
        . = ALIGN(4);
        KEEP(*(.fini))
        . = ALIGN(4);
        __fini_array_start = .;
        KEEP(*(.fini_array))
        KEEP(*(SORT(.fini_array.*)))
        __fini_array_end = .;
        . = ALIGN(4);
        _efixed = .;
    } > ddr

    .ARM.exidx :
    {
        __exidx_start = .;
        *(.ARM.exidx* .gnu.linkonce.armexidx.*)
        __exidx_end = .;
    } > ddr

    /* Loaded in place: nothing to copy */
    .data :
    {
        . = ALIGN(4);
        *(.data .data.*)
        . = ALIGN(4);
    } > ddr

    .bss (NOLOAD) :
    {
        . = ALIGN(4);
        _sbss = .;
        *(.bss .bss.*)
        *(COMMON)
        . = ALIGN(4);
        _ebss = .;
    } > ddr

    .stack (NOLOAD) :
    {
        . = ALIGN(8);
        . = . + STACK_SIZE;
        . = ALIGN(8);
        _stack = .;
    } > ddr

    end = .;
    _end = .;
}
