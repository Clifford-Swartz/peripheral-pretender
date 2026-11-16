/*
 * NVMCTRL U2207 check (PIC32CM JH00, SAM C2x): the read-while-write EEPROM
 * array against the data sheet. RWWEE Erase Row and RWWEE Write Page on
 * the page buffer, a main array row at the top of flash, a command without
 * its key. PP:EXIT <failures>.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "check.h"

#define N               NVMCTRL_REGS
#define KEY             0xA500U
#define READY           NVMCTRL_INTFLAG_READY_Msk
#define ERROR           NVMCTRL_INTFLAG_ERROR_Msk
#define PROGE           NVMCTRL_STATUS_PROGE_Msk
#define CMD_ER          0x02U
#define CMD_WP          0x04U
#define CMD_RWWEEER     0x1AU
#define CMD_RWWEEWP     0x1CU
#define RWW             0x00400000U
#define WORD(a)         (*(volatile uint32_t *)(a))
#define FF              0xFFFFFFFFU

static void check(const char *name, uint32_t value, uint32_t expected)
{
    put_checked(name, value, expected, 8);
    end_line();
}

static void wait_ready(void)
{
    while (!(N->NVMCTRL_INTFLAG & READY)) {
    }
}

static void nvm_cmd(uint32_t addr, uint32_t cmd)
{
    N->NVMCTRL_ADDR = addr / 2U;
    N->NVMCTRL_CTRLA = (uint16_t)(KEY | cmd);
    wait_ready();
}

/* 64 bytes of a pattern into the page buffer through writes to @addr */
static void load_page(uint32_t addr, uint32_t seed)
{
    for (uint32_t i = 0; i < 16U; i++) {
        WORD(addr + i * 4U) = seed + i;
    }
}

int main(void)
{
    uint32_t top = RWW + 0x100U;
    uint32_t flash = (N->NVMCTRL_PARAM & 0xFFFFU) * 64U - 0x100U;

    sys_initialize();
    console_puts("rwwee: NVMCTRL U2207\r\n");

    check("PARAM.PSZ", N->NVMCTRL_PARAM >> 16 & 7U, 3U);
    check("LOAD idle", N->NVMCTRL_STATUS & NVMCTRL_STATUS_LOAD_Msk, 0U);

    nvm_cmd(top, CMD_RWWEEER);
    check("erased", WORD(top), FF);
    load_page(top, 0x11220000U);
    check("LOAD set", N->NVMCTRL_STATUS & NVMCTRL_STATUS_LOAD_Msk,
          NVMCTRL_STATUS_LOAD_Msk);
    check("not yet written", WORD(top), FF);
    N->NVMCTRL_CTRLA = (uint16_t)(KEY | CMD_RWWEEWP);
    wait_ready();
    check("RWW word 0", WORD(top), 0x11220000U);
    check("RWW word 15", WORD(top + 60U), 0x1122000FU);
    check("LOAD cleared", N->NVMCTRL_STATUS & NVMCTRL_STATUS_LOAD_Msk, 0U);

    nvm_cmd(flash, CMD_ER);
    check("main erased", WORD(flash), FF);
    load_page(flash, 0x33440000U);
    N->NVMCTRL_CTRLA = (uint16_t)(KEY | CMD_WP);
    wait_ready();
    check("main word 3", WORD(flash + 12U), 0x33440003U);

    N->NVMCTRL_CTRLA = CMD_ER;              /* no key */
    wait_ready();
    check("no key: PROGE", N->NVMCTRL_STATUS & PROGE, PROGE);
    check("no key: ERROR", N->NVMCTRL_INTFLAG & ERROR, ERROR);
    check("main untouched", WORD(flash + 12U), 0x33440003U);
    test_exit();
}
