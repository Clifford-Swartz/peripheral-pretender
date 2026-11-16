/* Exact-board startup, LED-pad readback and software-reset acceptance.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 * No NVM/fuse writes. The reserved keep_area carries only this test's cookie.
 */
#include "check.h"

#ifndef PP_BOARD_BOOT_LED_PIN
#error Review the board LED pin before enabling boardboot
#endif

#define MAGIC 0x50504254U
static volatile uint32_t boot_bss;
static volatile uint32_t boot_data = 0x12345678U;
struct retained { uint32_t magic, armed, failures, inverse; };

/* Kept visible to both debuggers, with distinct source/instruction stops. */
__attribute__((noinline)) void boardboot_checkpoint(uint32_t phase)
{
    boot_bss = phase;
    __asm volatile("nop");
}

static void led_check(void)
{
    LED0_GROUP->PORT_PINCFG[PP_BOARD_BOOT_LED_PIN] = PORT_PINCFG_INEN_Msk;
    for (unsigned int i = 0; i < 2; ++i) {
        LED0_ON();
        delay_ms(50);
        console_puts("led0: active-low on");
        put_checked("dir", !!(LED0_GROUP->PORT_DIR & LED0_MASK), 1, 1);
        put_checked("out", !!(LED0_GROUP->PORT_OUT & LED0_MASK), 0, 1);
        put_checked("in", !!(LED0_GROUP->PORT_IN & LED0_MASK), 0, 1);
        end_line();
        LED0_OFF();
        delay_ms(50);
        console_puts("led0: active-low off");
        put_checked("out", !!(LED0_GROUP->PORT_OUT & LED0_MASK), 1, 1);
        put_checked("in", !!(LED0_GROUP->PORT_IN & LED0_MASK), 1, 1);
        end_line();
    }
}

int main(void)
{
    const uint32_t cause = RSTC_REGS->RSTC_RCAUSE;
    volatile struct retained *k = keep_area();
    const unsigned int resumed = k->magic == MAGIC && k->armed == 1 && k->inverse == ~MAGIC;
    if (resumed) check_restore(k->failures);
    sys_initialize();
    systick_start();
    console_puts("PP boardboot: " BOARD_BANNER "\r\n");
    console_puts(resumed ? "boardboot: after system reset\r\n" : "boardboot: initial boot\r\n");
    console_puts("startup:");
    put_checked("bss", boot_bss, 0, 8);
    put_checked("data", boot_data, 0x12345678U, 8);
    put_checked("device", DSU_REGS->DSU_DID & ~DSU_DID_REVISION_Msk,
                CHIP_DSU_DID & ~DSU_DID_REVISION_Msk, 8);
    if (resumed) put_checked("rcause", cause, RSTC_RCAUSE_SYST_Msk, 2);
    end_line();
    report_steps();
    led_check();
    boardboot_checkpoint(resumed ? 2 : 1);
    if (!resumed) {
        boot_data = 0xDEADBEEFU;
        k->magic = MAGIC; k->armed = 1; k->failures = failures; k->inverse = ~MAGIC;
        console_puts("boardboot: request system reset\r\n");
        console_flush();
        NVIC_SystemReset();
    }
    k->magic = 0; k->armed = 0; k->inverse = 0;
    console_puts("boardboot: reset and LED readback complete\r\n");
    test_exit();
}
