/*
 * PIC32CM MC00 Curiosity Nano R2 clock and UART bring-up.
 *
 * Adapted from the established MC00 clock sequence and the board's
 * csp_apps_pic32cm_mc00 clock sequence. UART and LED/button wiring follow
 * EV10N93A R2. This is project-authored test firmware, not a vendor example.
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "console.h"
#include "sys_init.h"

/* 65536 * (1 - 16 * 115200 / 48 MHz), truncated the way MCC does. */
#define SERCOM1_USART_INT_BAUD_VALUE 63019U

/* PORT_Initialize: PA23 output high (LED0 off), PA00/PA01 -> SERCOM1. */
static void port_initialize(void)
{
    LED0_GROUP->PORT_OUTSET = LED0_MASK;
    LED0_GROUP->PORT_DIRSET = LED0_MASK;
    VCOM_PORT_GROUP->PORT_PINCFG[VCOM_TX_PIN] = 1U;
    VCOM_PORT_GROUP->PORT_PINCFG[VCOM_RX_PIN] = 1U;
    VCOM_PORT_GROUP->PORT_PMUX[VCOM_PMUX_INDEX] =
        PORT_PMUX_PMUXE(VCOM_TX_MUX) | PORT_PMUX_PMUXO(VCOM_RX_MUX);
    SW0_GROUP->PORT_OUTSET = 1U << SW0_PIN;
    SW0_GROUP->PORT_PINCFG[SW0_PIN] = PORT_PINCFG_INEN_Msk |
                                     PORT_PINCFG_PULLEN_Msk;
}

/* CAL48M from bits 40:19 of the calibration row, then OSC48M at /1. */
static void oscctrl_initialize(void)
{
    uint32_t calib =
        (uint32_t)((*(const uint64_t *)OTP5_ADDR >> 19) & 0x3FFFFFU);

    OSCCTRL_REGS->OSCCTRL_CAL48M = calib;
    OSCCTRL_REGS->OSCCTRL_OSC48MDIV = OSCCTRL_OSC48MDIV_DIV(0U);
    while ((OSCCTRL_REGS->OSCCTRL_OSC48MSYNCBUSY &
            OSCCTRL_OSC48MSYNCBUSY_OSC48MDIV_Msk) != 0U) {
    }
    while ((OSCCTRL_REGS->OSCCTRL_STATUS &
            OSCCTRL_STATUS_OSC48MRDY_Msk) == 0U) {
    }
    OSCCTRL_REGS->OSCCTRL_OSC48MCTRL |= OSCCTRL_OSC48MCTRL_ONDEMAND_Msk;
}

static void osc32kctrl_initialize(void)
{
    OSC32KCTRL_REGS->OSC32KCTRL_OSC32K = 0U;
    OSC32KCTRL_REGS->OSC32KCTRL_RTCCTRL = OSC32KCTRL_RTCCTRL_RTCSEL(0U);
}

static void gclk0_initialize(void)
{
    GCLK_REGS->GCLK_GENCTRL[0] = GCLK_GENCTRL_DIV(1U) |
                                 GCLK_GENCTRL_SRC_OSC48M |
                                 GCLK_GENCTRL_GENEN_Msk;
    while ((GCLK_REGS->GCLK_SYNCBUSY & GCLK_SYNCBUSY_GENCTRL0_Msk) != 0U) {
    }
}

/* CLOCK_Initialize: 48 MHz CPU, GCLK0 to SERCOM1_CORE. */
static void clock_initialize(void)
{
    oscctrl_initialize();
    osc32kctrl_initialize();
    gclk0_initialize();

    GCLK_REGS->GCLK_PCHCTRL[SERCOM1_GCLK_ID_CORE] =
        GCLK_PCHCTRL_GEN_GCLK0 | GCLK_PCHCTRL_CHEN_Msk;
    while ((GCLK_REGS->GCLK_PCHCTRL[SERCOM1_GCLK_ID_CORE] &
            GCLK_PCHCTRL_CHEN_Msk) == 0U) {
    }

    MCLK_REGS->MCLK_APBCMASK = MCLK_APBCMASK_SERCOM1_Msk;
}

/* NVMCTRL_Initialize: two wait states for 48 MHz. */
static void nvmctrl_initialize(void)
{
    NVMCTRL_REGS->NVMCTRL_CTRLB = NVMCTRL_CTRLB_CACHEDIS_CACHE_DF_DIS_MAIN_EN |
                                  NVMCTRL_CTRLB_READMODE_NO_MISS_PENALTY |
                                  NVMCTRL_CTRLB_SLEEPPRM_WAKEONACCESS |
                                  NVMCTRL_CTRLB_RWS(2U) |
                                  NVMCTRL_CTRLB_MANW_Msk;
}

/* SERCOM1_USART_Initialize: 115200 8N1, TX on PAD0, RX on PAD1. */
static void sercom1_usart_initialize(void)
{
    sercom_usart_int_registers_t *usart = VCOM_USART;

    usart->SERCOM_CTRLA = SERCOM_USART_INT_CTRLA_MODE_USART_INT_CLK |
                          SERCOM_USART_INT_CTRLA_RXPO(1U) |
                          SERCOM_USART_INT_CTRLA_TXPO(0U) |
                          SERCOM_USART_INT_CTRLA_DORD_Msk |
                          SERCOM_USART_INT_CTRLA_IBON_Msk |
                          SERCOM_USART_INT_CTRLA_FORM(0U) |
                          SERCOM_USART_INT_CTRLA_SAMPR(0U);
    usart->SERCOM_BAUD =
        (uint16_t)SERCOM_USART_INT_BAUD_BAUD(SERCOM1_USART_INT_BAUD_VALUE);
    usart->SERCOM_CTRLB = SERCOM_USART_INT_CTRLB_CHSIZE_8_BIT |
                          SERCOM_USART_INT_CTRLB_SBMODE_1_BIT |
                          SERCOM_USART_INT_CTRLB_RXEN_Msk |
                          SERCOM_USART_INT_CTRLB_TXEN_Msk;
    while (usart->SERCOM_SYNCBUSY != 0U) {
    }

    usart->SERCOM_CTRLA |= SERCOM_USART_INT_CTRLA_ENABLE_Msk;
    while (usart->SERCOM_SYNCBUSY != 0U) {
    }
}

/* NVIC_Initialize: interrupts on, SERCOM1 (IRQ10) at priority 3. */
static void nvic_initialize(void)
{
    __DMB();
    __enable_irq();
    NVIC_SetPriority(SERCOM1_IRQn, 3);
    NVIC_EnableIRQ(SERCOM1_IRQn);
}

void sys_initialize(void)
{
    NVMCTRL_REGS->NVMCTRL_CTRLB = NVMCTRL_CTRLB_RWS(3U);
    port_initialize();
    clock_initialize();
    nvmctrl_initialize();
    /* EVSYS_Initialize() has nothing to do in this configuration. */
    sercom1_usart_initialize();
    nvic_initialize();
}

/*
 * One line per SYS_Initialize step, read back afterwards so that the
 * sequence itself stays identical to Harmony's. The expected values are
 * the ones the Harmony example generates.
 */
void report_steps(void)
{
    put_checked("PA.DIR", LED0_GROUP->PORT_DIR, LED0_MASK, 8);
    put_checked("PA.PMUX0", VCOM_PORT_GROUP->PORT_PMUX[0], 0x33U, 2);
    put_checked("GENCTRL0", GCLK_REGS->GCLK_GENCTRL[0], 0x00010106U, 8);
    put_checked("SERCOM1.CTRLA", VCOM_USART->SERCOM_CTRLA, 0x40100106U, 8);
    put_checked("BAUD", VCOM_USART->SERCOM_BAUD, 63019U, 4);
    put_checked("ISER", NVIC->ISER[0], 1U << 10, 8);
    console_puts("\r\n");
}
