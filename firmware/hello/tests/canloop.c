/* Exact-C0 CAN0/CAN1 internal loopback; no PORT mux or transceiver changes.
 * DS60001632H 33.6.2.8: TEST.LBCK + CCCR.MON holds CAN_TX recessive.
 * This checks internal message paths, not external CAN electrical behavior.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */
#include "check.h"

#if !defined(CAN0_REGS) || !defined(CAN1_REGS)
#error This fixture requires the two reviewed JH01 CAN controllers
#endif

/* Four 72-byte RX elements, one 72-byte TX element at +0x200, and
 * four eight-byte event elements at +0x300, separately for each core. */
static volatile uint32_t message_ram[2][256] __attribute__((aligned(32)));
static volatile uint32_t irq_seen[2], irq_count[2];
static unsigned int completed_frames;
static can_registers_t *const controllers[] = { CAN0_REGS, CAN1_REGS };
static const IRQn_Type irqs[] = { CAN0_IRQn, CAN1_IRQn };

static void interrupt(unsigned int n)
{
    uint32_t flags = controllers[n]->CAN_IR & controllers[n]->CAN_IE;
    irq_seen[n] |= flags;
    irq_count[n]++;
    controllers[n]->CAN_IR = flags;
}

void CAN0_Handler(void) { interrupt(0); }
void CAN1_Handler(void) { interrupt(1); }

static int wait_bits(const volatile uint32_t *reg, uint32_t mask, uint32_t value)
{
    clock_zero();
    do {
        if ((*reg & mask) == value) return 1;
    } while (now_us() < 20000U);
    return 0;
}

static uint32_t ram_address(volatile uint32_t *address)
{
    return (uint32_t)(uintptr_t)address & 0xFFFCU;
}

static uint8_t payload(unsigned int core, unsigned int frame, unsigned int byte)
{
    return (uint8_t)(0xA5U ^ (core * 0x39U) ^ (frame * 0x13U) ^ (byte * 0x27U));
}

static void test_controller(unsigned int n)
{
    unsigned int configuration_failures = failures;
    can_registers_t *can = controllers[n];
    volatile uint32_t *ram = message_ram[n];
    const uint32_t causes = CAN_IR_RF0N_Msk | CAN_IR_TC_Msk;
    const uint32_t control = CAN_CCCR_MON_Msk | CAN_CCCR_TEST_Msk |
                             CAN_CCCR_FDOE_Msk | CAN_CCCR_BRSE_Msk;
    static const uint8_t lengths[] = {0, 8, 12, 64};
    static const uint8_t dlcs[] = {0, 8, 9, 15};
    uint32_t channel = n ? CAN1_GCLK_ID : CAN0_GCLK_ID;

    console_puts(n ? "CAN1 configuration:" : "CAN0 configuration:");
    MCLK_REGS->MCLK_AHBMASK |= n ? MCLK_AHBMASK_CAN1_Msk : MCLK_AHBMASK_CAN0_Msk;
    GCLK_REGS->GCLK_PCHCTRL[channel] = GCLK_PCHCTRL_GEN_GCLK0 | GCLK_PCHCTRL_CHEN_Msk;
    put_checked("clock", wait_bits(&GCLK_REGS->GCLK_PCHCTRL[channel], GCLK_PCHCTRL_CHEN_Msk, GCLK_PCHCTRL_CHEN_Msk), 1, 1);
    put_field("crel", can->CAN_CREL, 8);
    put_checked("endn", can->CAN_ENDN, 0x87654321U, 8);
    can->CAN_CCCR |= CAN_CCCR_INIT_Msk;
    int initialized = wait_bits(&can->CAN_CCCR, CAN_CCCR_INIT_Msk, CAN_CCCR_INIT_Msk);
    put_checked("init", initialized, 1, 1);
    if (!initialized) { end_line(); return; }
    can->CAN_CCCR |= CAN_CCCR_CCE_Msk;
    can->CAN_CCCR = CAN_CCCR_INIT_Msk | CAN_CCCR_CCE_Msk | control;
    can->CAN_TEST = CAN_TEST_LBCK_Msk;
    can->CAN_NBTP = CAN_NBTP_NBRP(2) | CAN_NBTP_NTSEG1(10) |
                   CAN_NBTP_NTSEG2(3) | CAN_NBTP_NSJW(3); /* 1 Mb/s */
    can->CAN_DBTP = CAN_DBTP_DBRP(0) | CAN_DBTP_DTSEG1(7) |
                   CAN_DBTP_DTSEG2(2) | CAN_DBTP_DSJW(2); /* 4 Mb/s */
    uint32_t nominal = can->CAN_NBTP, data_timing = can->CAN_DBTP;
    put_checked("nominal_config", nominal, CAN_NBTP_NBRP(2) | CAN_NBTP_NTSEG1(10) | CAN_NBTP_NTSEG2(3) | CAN_NBTP_NSJW(3), 8);
    put_checked("data_config", data_timing, CAN_DBTP_DTSEG1(7) | CAN_DBTP_DTSEG2(2) | CAN_DBTP_DSJW(2), 8);
    can->CAN_GFC = 0; /* Unmatched standard/extended frames -> FIFO0. */
    can->CAN_SIDFC = 0;
    can->CAN_XIDFC = 0;
    /* The DFP address macros accept aligned byte addresses, not words. */
    can->CAN_RXF0C = CAN_RXF0C_F0SA(ram_address(ram)) | CAN_RXF0C_F0S(4);
    can->CAN_RXF1C = 0;
    can->CAN_RXESC = CAN_RXESC_F0DS(7); /* 64-byte data field. */
    can->CAN_TXBC = CAN_TXBC_TBSA(ram_address(ram + 128)) | CAN_TXBC_NDTB(1);
    can->CAN_TXESC = CAN_TXESC_TBDS(7);
    can->CAN_TXEFC = CAN_TXEFC_EFSA(ram_address(ram + 192)) | CAN_TXEFC_EFS(4);
    put_checked("rx_address", can->CAN_RXF0C & 0xFFFCU, ram_address(ram), 4);
    put_checked("tx_address", can->CAN_TXBC & 0xFFFCU, ram_address(ram + 128), 4);
    put_checked("event_address", can->CAN_TXEFC & 0xFFFCU, ram_address(ram + 192), 4);
    if (failures != configuration_failures) { end_line(); goto stop; }
    can->CAN_IR = 0x3FFFFFFFU;
    can->CAN_TXBTIE = 1;
    can->CAN_IE = causes;
    can->CAN_ILS = 0;
    can->CAN_ILE = CAN_ILE_EINT0_Msk;
    NVIC_ClearPendingIRQ(irqs[n]);
    NVIC_EnableIRQ(irqs[n]);
    can->CAN_CCCR &= ~(CAN_CCCR_INIT_Msk | CAN_CCCR_CCE_Msk);
    int running = wait_bits(&can->CAN_CCCR, CAN_CCCR_INIT_Msk, 0);
    put_checked("running", running, 1, 1);
    put_checked("internal", can->CAN_CCCR & control, control, 3);
    /* Protected bit-timing writes while running must not change config. */
    can->CAN_NBTP = 0;
    can->CAN_DBTP = 0;
    put_checked("nominal_protected", can->CAN_NBTP, nominal, 8);
    put_checked("data_protected", can->CAN_DBTP, data_timing, 8);
    end_line();
    if (!running) goto stop;

    for (unsigned int f = 0; f < 4; f++) {
        unsigned int failures_before = failures;
        unsigned int extended = f & 1U;
        uint32_t id = extended ? 0x1234000U + n * 0x100U + f : 0x120U + n * 0x10U + f;
        uint32_t header = extended ? CAN_TXBE_0_XTD_Msk | id : id << 18;
        uint32_t format = CAN_TXBE_1_DLC(dlcs[f]) |
                          (f >= 2 ? CAN_TXBE_1_FDF_Msk : 0U) |
                          (f == 3 ? CAN_TXBE_1_BRS_Msk : 0U);
        uint32_t marker = n * 16U + f;
        volatile uint32_t *tx = ram + 128;
        tx[0] = header;
        tx[1] = format | CAN_TXBE_1_EFC_Msk | CAN_TXBE_1_MM(marker);
        for (unsigned int word = 0; word < 16; word++) {
            uint32_t value = 0;
            for (unsigned int byte = 0; byte < 4; byte++)
                value |= (uint32_t)payload(n, f, word * 4U + byte) << (byte * 8U);
            tx[2 + word] = value;
        }
        irq_seen[n] = irq_count[n] = 0;
        __DMB();
        can->CAN_TXBAR = 1;
        int sent = wait_bits(&can->CAN_TXBTO, 1, 1);
        int received = wait_bits(&can->CAN_RXF0S, CAN_RXF0S_F0FL_Msk, 1);
        console_puts(n ? "CAN1 frame:" : "CAN0 frame:");
        put_field("case", f, 1);
        put_checked("sent", sent, 1, 1);
        put_checked("received", received, 1, 1);
        put_checked("pending", can->CAN_TXBRP, 0, 8);
        if (sent && received) {
            uint32_t get = (can->CAN_RXF0S & CAN_RXF0S_F0GI_Msk) >> CAN_RXF0S_F0GI_Pos;
            volatile uint32_t *rx = ram + get * 18U;
            __DMB();
            /* DS60001632H 33.8.2: standard IDs occupy only bits 28:18.
             * Retain raw R0 without treating its low 18 bits as identifier. */
            put_field("raw_r0", rx[0], 8);
            put_checked("id", extended ? rx[0] & CAN_RXBE_0_ID_Msk : (rx[0] >> 18) & 0x7FFU, id, 8);
            put_checked("extended", (rx[0] & CAN_RXBE_0_XTD_Msk) != 0U, extended, 1);
            put_checked("remote", (rx[0] & CAN_RXBE_0_RTR_Msk) != 0U, 0, 1);
            put_checked("format", rx[1] & 0x003F0000U, format, 8);
            put_checked("unmatched", (rx[1] & CAN_RXBE_1_ANMF_Msk) != 0, 1, 1);
            unsigned int errors = 0;
            for (unsigned int byte = 0; byte < lengths[f]; byte++)
                if ((uint8_t)(rx[2 + byte / 4] >> ((byte % 4) * 8)) != payload(n, f, byte)) errors++;
            put_checked("payload_errors", errors, 0, 2);
            can->CAN_RXF0A = CAN_RXF0A_F0AI(get);
            put_checked("acked", can->CAN_RXF0S & CAN_RXF0S_F0FL_Msk, 0, 1);
            put_checked("events", can->CAN_TXEFS & CAN_TXEFS_EFFL_Msk, 1, 1);
            uint32_t event_get = (can->CAN_TXEFS & CAN_TXEFS_EFGI_Msk) >> CAN_TXEFS_EFGI_Pos;
            volatile uint32_t *event = ram + 192 + event_get * 2U;
            put_checked("event_id", event[0] & 0x5FFFFFFFU, header, 8);
            put_checked("marker", event[1] >> 24, marker, 2);
            can->CAN_TXEFA = CAN_TXEFA_EFAI(event_get);
            put_checked("event_acked", can->CAN_TXEFS & CAN_TXEFS_EFFL_Msk, 0, 1);
            put_checked("irq_flags", irq_seen[n] & causes, causes, 3);
            put_range("irq_count", irq_count[n], 1, 2, 1);
        }
        end_line();
        if (failures == failures_before) completed_frames++;
        if (!sent || !received) break;
    }
stop:
    NVIC_DisableIRQ(irqs[n]);
    can->CAN_IE = can->CAN_ILE = 0;
    can->CAN_CCCR |= CAN_CCCR_INIT_Msk;
    (void)wait_bits(&can->CAN_CCCR, CAN_CCCR_INIT_Msk, CAN_CCCR_INIT_Msk);
}

int main(void)
{
    sys_initialize();
    systick_start();
    console_puts("PP canloop: " BOARD_BANNER "\r\n");
    console_puts("canloop: exact C0 internal CAN0/CAN1 classic and FD frames\r\n");
    uint32_t did = DSU_REGS->DSU_DID;
    put_checked("did", did, 0x11060202U, 8);
    end_line();
    if (did == 0x11060202U) {
        test_controller(0);
        test_controller(1);
    }
    console_puts("canloop:");
    put_checked("completed_frames", completed_frames, 8, 1);
    end_line();
    if (completed_frames == 8) console_puts("canloop: all eight message paths checked\r\n");
    test_exit();
}
