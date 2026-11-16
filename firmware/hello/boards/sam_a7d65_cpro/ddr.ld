/*
 * The hello image in the SAMA7D65 and SAMA7G54 Curiosity Pro's DDR
 * (DS60001851E, DS60001765D: the DDR chip select at 0x60000000; each kit
 * carries an 8 Gbit DDR3L, DS50004143A 3.2.4 and the SAMA7G54 kit's REV1
 * bill of materials),
 * where the boot chain loads an application. Stacks for startup.S.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

OUTPUT_FORMAT("elf32-littlearm")
OUTPUT_ARCH(arm)

MEMORY
{
    ddr (rwx) : ORIGIN = 0x60000000, LENGTH = 0x40000000
}

STACK_SIZE = DEFINED(STACK_SIZE) ? STACK_SIZE : 0x2000;

SECTIONS
{
    .vectors :
    {
        . = ALIGN(32);
        KEEP(*(.vectors .vectors.*))
    } > ddr

    .text :
    {
        . = ALIGN(4);
        *(.text.Reset_Handler)
        *(.text .text.*)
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
    } > ddr

    .ARM.exidx :
    {
        __exidx_start = .;
        *(.ARM.exidx* .gnu.linkonce.armexidx.*)
        __exidx_end = .;
    } > ddr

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
        . = . + 0x400;
        _excstack = .;
        . = . + 0x400;
        _irqstack = .;
        . = . + STACK_SIZE;
        . = ALIGN(8);
        _stack = .;
    } > ddr

    end = .;
    _end = .;
}
