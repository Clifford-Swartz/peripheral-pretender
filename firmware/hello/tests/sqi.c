/*
 * SQI 04044 and the board's SST26VF032BA (PIC32CZ CA8x/CA9x Curiosity
 * Ultra: SQI1, SQICS0): DMA buffer descriptors, PIO commands and XIP reads
 * against the data sheets. PP:EXIT <failures>.
 *
 * Facts checked, and where they come from:
 * - SQI: DS60001749L chapter 36 (CFG.MODE 1 PIO, 2 DMA, 3 XIP; CON
 *   CMDINIT 1 transmit, 2 receive; CLKCON.STABLE after EN; INTSTAT
 *   PKTCOMPIF and BDDONEIF cleared by writing 1); buffer descriptor bits
 *   from the ATDF (SQI DESCRIPTOR group, PIC32CZ-CA91_DFP 1.4.23) with
 *   their meaning from DS60001244D Figure 46-5 (DIR 1: to memory; the
 *   hardware clears DESC_EN; CS_ASSERT deasserts the chip select).
 * - Flash: DS20005218E (SST26VF032B/032BA): JEDEC ID BF 26 42 (Table 5-4),
 *   configuration register 0x0A at power-up on the 032BA (Table 4-3: BPNV,
 *   IOC), BPR 5555 FFFFFFFF... at power-up (Table 5-6), EQIO and the SQI
 *   dummy cycles (Table 5-1), 8 KiB parameter blocks for 0xD8 at the bottom
 *   of the array (Figure 3-1).
 *
 * Pins: SQI1 CLK PC30, CS0 PG3, DATA0-3 PC31, PG0-PG2 (function H; the
 * DFP's PINMUX defines and the CA80/CA90 Curiosity Ultra user guide,
 * DS70005522, whose board the CA91 kit shares).
 *
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 */

#include "check.h"

#ifndef SQI1_REGS
#error "sqi.c is written for the PIC32CZ CA8x/CA9x Curiosity Ultra kits"
#endif

#define Q               SQI1_REGS
#define XIP1            0x90000000U

/* Descriptor control word, ATDF SQI DESCRIPTOR.BDCTRL */
#define BD_LEN(n)       ((uint32_t)(n) & 0x1FFU)
#define BD_CBD_INT      (1U << 16)
#define BD_PKT_INT      (1U << 17)
#define BD_LIFM         (1U << 18)
#define BD_LAST         (1U << 19)
#define BD_RX           (1U << 20)          /* DIR 1: to memory */
#define BD_QUAD         (2U << 22)
#define BD_DEASSERT     (1U << 30)          /* CS_ASSERT */
#define BD_EN           (1U << 31)          /* DESC_EN */

typedef struct {
    uint32_t ctrl;
    uint32_t stat;
    uint32_t addr;
    uint32_t next;
} bd_t;

static volatile bd_t bds[4];
static volatile uint8_t txbuf[4][16];
static volatile uint8_t rxbuf[32];
static unsigned nbd;
static bool sqi_lanes;                      /* the flash is in SQI */

static void check(const char *name, uint32_t value, uint32_t expected)
{
    put_checked(name, value, expected, 8);
    end_line();
}

static void pin(uint32_t pinmux)
{
    uint32_t pin = pinmux >> 16, mux = pinmux & 0xFU;
    volatile uint8_t *pmux = &PORT_REGS->GROUP[pin / 32U].PORT_PMUX[(pin % 32U) / 2U];

    PORT_REGS->GROUP[pin / 32U].PORT_PINCFG[pin % 32U] |= PORT_PINCFG_PMUXEN_Msk;
    *pmux = (pin & 1U) ? (uint8_t)((*pmux & 0x0FU) | (mux << 4))
                       : (uint8_t)((*pmux & 0xF0U) | mux);
}

/* Descriptors are queued with bd() and run with run() */
static void bd(uint32_t ctrl, volatile void *buf)
{
    volatile bd_t *d = &bds[nbd];

    d->ctrl = ctrl | BD_EN | (sqi_lanes ? BD_QUAD : 0U);
    d->stat = 0;
    d->addr = (uint32_t)buf;
    d->next = (uint32_t)&bds[nbd + 1U];
    nbd++;
}

static void tx(const uint8_t *bytes, unsigned n, uint32_t flags)
{
    for (unsigned i = 0; i < n; i++) {
        txbuf[nbd][i] = bytes[i];
    }
    bd(BD_LEN(n) | flags, txbuf[nbd]);
}

static void run(void)
{
    volatile bd_t *last = &bds[nbd - 1U];

    last->ctrl |= BD_LAST | BD_LIFM | BD_PKT_INT | BD_DEASSERT;
    Q->SQI_CFG |= SQI_CFG_RXBUFRST_Msk;
    Q->SQI_BDBASEADD = (uint32_t)&bds[0];
    Q->SQI_BDCON = SQI_BDCON_START_Msk | SQI_BDCON_DMAEN_Msk;
    for (unsigned i = 0; i < 100000U &&
         !(Q->SQI_INTSTAT & SQI_INTSTAT_PKTCOMPIF_Msk); i++) {
    }
    Q->SQI_INTSTAT = SQI_INTSTAT_PKTCOMPIF_Msk | SQI_INTSTAT_BDDONEIF_Msk;
    Q->SQI_BDCON = 0;
    nbd = 0;
}

/* One instruction byte, chip select up after it */
static void cmd(uint8_t op)
{
    tx(&op, 1, 0);
    run();
}

/* @op, its @extra bytes (address, dummy), then @n bytes into rxbuf */
static void read_cmd(const uint8_t *op, unsigned nop, unsigned n)
{
    for (unsigned i = 0; i < sizeof(rxbuf); i++) {
        rxbuf[i] = 0xEE;
    }
    tx(op, nop, 0);
    bd(BD_LEN(n) | BD_RX, rxbuf);
    run();
}

static uint32_t rx24(void)
{
    return rxbuf[0] | (uint32_t)rxbuf[1] << 8 | (uint32_t)rxbuf[2] << 16;
}

static uint32_t rx32(unsigned at)
{
    return rxbuf[at] | (uint32_t)rxbuf[at + 1U] << 8 |
           (uint32_t)rxbuf[at + 2U] << 16 | (uint32_t)rxbuf[at + 3U] << 24;
}

static void program(uint32_t addr, uint32_t seed)
{
    uint8_t hdr[4] = { 0x02, (uint8_t)(addr >> 16), (uint8_t)(addr >> 8),
                       (uint8_t)addr };
    uint8_t data[16];

    for (unsigned i = 0; i < 16U; i++) {
        data[i] = (uint8_t)(seed + i);
    }
    cmd(0x06);                              /* WREN */
    tx(hdr, 4, 0);
    tx(data, 16, 0);
    run();
}

static void fast_read(uint32_t addr, unsigned n)
{
    /* SQI high-speed read: address, mode byte, two dummy (Table 5-1) */
    uint8_t op[7] = { 0x0B, (uint8_t)(addr >> 16), (uint8_t)(addr >> 8),
                      (uint8_t)addr, 0xFF, 0, 0 };

    read_cmd(op, 7, n);
}

int main(void)
{
    static const uint8_t jedec[1] = { 0x9F };
    static const uint8_t qjid[2] = { 0xAF, 0x00 };
    static const uint8_t rdcr[2] = { 0x35, 0x00 };
    static const uint8_t rbpr[2] = { 0x72, 0x00 };
    static const uint8_t be0[4] = { 0xD8, 0x00, 0x00, 0x00 };
    uint32_t v;

    sys_initialize();
    console_puts("sqi: SQI1 and the SST26VF032BA\r\n");

    pin(PINMUX_PC30H_SQI1_CLK);
    pin(PINMUX_PG03H_SQI1_CS0);
    pin(PINMUX_PC31H_SQI1_DATA0);
    pin(PINMUX_PG00H_SQI1_DATA1);
    pin(PINMUX_PG01H_SQI1_DATA2);
    pin(PINMUX_PG02H_SQI1_DATA3);

    Q->SQI_CTRLA = SQI_CTRLA_SWRST_Msk;
    while (Q->SQI_SYNCBUSY & SQI_SYNCBUSY_SWRST_Msk) {
    }
    Q->SQI_CFG = SQI_CFG_MODE(2U) | SQI_CFG_BURSTEN_Msk | SQI_CFG_DATAEN(2U) |
                 SQI_CFG_CSEN(1U);
    Q->SQI_CLKCON = SQI_CLKCON_EN_Msk;
    while (!(Q->SQI_CLKCON & SQI_CLKCON_STABLE_Msk)) {
    }
    Q->SQI_CLKCON |= SQI_CLKCON_CLKDIV(2U);
    Q->SQI_CFG |= SQI_CFG_SQIEN_Msk;
    Q->SQI_INTEN = SQI_INTEN_PKTCOMPIE_Msk | SQI_INTEN_BDDONEIE_Msk;
    Q->SQI_INTSIGEN = SQI_INTSIGEN_PKTCOMPISE_Msk | SQI_INTSIGEN_BDDONEISE_Msk;
    Q->SQI_INTFLAG = SQI_INTFLAG_SQI_Msk;

    check("INTSTAT idle: TXEMPTY|RXEMPTY|CONEMPTY",
          Q->SQI_INTSTAT & (SQI_INTSTAT_TXEMPTYIF_Msk |
                            SQI_INTSTAT_RXEMPTYIF_Msk |
                            SQI_INTSTAT_CONEMPTYIF_Msk),
          SQI_INTSTAT_TXEMPTYIF_Msk | SQI_INTSTAT_RXEMPTYIF_Msk |
          SQI_INTSTAT_CONEMPTYIF_Msk);

    /* SPI after power-up: RSTEN, RST, then the JEDEC ID */
    cmd(0x66);
    cmd(0x99);
    read_cmd(jedec, 1, 3);
    check("JEDEC-ID (SPI)", rx24(), 0x4226BFU);
    check("descriptor handed back (DESC_EN 0)", bds[0].ctrl >> 31, 0U);

    /* The packet-complete interrupt path, before it is cleared */
    tx(jedec, 1, 0);
    bd(BD_LEN(3) | BD_RX | BD_CBD_INT, rxbuf);
    bds[1].ctrl |= BD_LAST | BD_LIFM | BD_PKT_INT | BD_DEASSERT;
    Q->SQI_BDBASEADD = (uint32_t)&bds[0];
    Q->SQI_INTFLAG = SQI_INTFLAG_SQI_Msk;
    Q->SQI_BDCON = SQI_BDCON_START_Msk | SQI_BDCON_DMAEN_Msk;
    for (unsigned i = 0; i < 100000U &&
         !(Q->SQI_INTSTAT & SQI_INTSTAT_PKTCOMPIF_Msk); i++) {
    }
    check("PKTCOMPIF|BDDONEIF",
          Q->SQI_INTSTAT & (SQI_INTSTAT_PKTCOMPIF_Msk | SQI_INTSTAT_BDDONEIF_Msk),
          SQI_INTSTAT_PKTCOMPIF_Msk | SQI_INTSTAT_BDDONEIF_Msk);
    check("INTFLAG.SQI", Q->SQI_INTFLAG & SQI_INTFLAG_SQI_Msk, 1U);
    Q->SQI_INTSTAT = SQI_INTSTAT_PKTCOMPIF_Msk | SQI_INTSTAT_BDDONEIF_Msk;
    check("PKTCOMPIF cleared by 1",
          Q->SQI_INTSTAT & SQI_INTSTAT_PKTCOMPIF_Msk, 0U);
    Q->SQI_INTFLAG = SQI_INTFLAG_SQI_Msk;
    Q->SQI_BDCON = 0;
    nbd = 0;

    /* SQI protocol: EQIO, then Quad J-ID and the SQI register reads */
    cmd(0x38);
    sqi_lanes = true;
    read_cmd(qjid, 2, 3);
    check("Quad J-ID (SQI)", rx24(), 0x4226BFU);
    read_cmd(rdcr, 2, 1);
    check("RDCR (032BA: BPNV, IOC)", rxbuf[0], 0x0AU);
    read_cmd(rbpr, 2, 10);
    check("RBPR[79:64] at power-up", (uint32_t)rxbuf[0] << 8 | rxbuf[1],
          0x5555U);
    check("RBPR[63:32]", rx32(2), 0xFFFFFFFFU);

    /* Write-locked: a program changes nothing until ULBPR */
    program(0x2000U, 0x10U);
    fast_read(0x2000U, 4);
    check("locked: 0x2000 still erased", rx32(0), 0xFFFFFFFFU);
    cmd(0x06);
    cmd(0x98);                              /* ULBPR */
    read_cmd(rbpr, 2, 10);
    check("RBPR after ULBPR", rx32(0) | rx32(4) | rxbuf[8] | rxbuf[9], 0U);

    /* Program two 8 KiB parameter blocks, erase the first with 0xD8 */
    program(0x1000U, 0x40U);
    program(0x2000U, 0x80U);
    fast_read(0x1000U, 16);
    check("0x1000 programmed", rx32(0), 0x43424140U);
    check("0x100C programmed", rx32(12), 0x4F4E4D4CU);
    cmd(0x06);
    tx(be0, 4, 0);
    run();
    fast_read(0x1000U, 4);
    check("block 0 erased (8 KiB)", rx32(0), 0xFFFFFFFFU);
    fast_read(0x2000U, 4);
    check("block 1 kept", rx32(0), 0x83828180U);

    /* XIP: 0x0B, three address bytes, one mode byte, two dummy bytes */
    Q->SQI_XCON1 = SQI_XCON1_READOPCODE(0x0BU) | SQI_XCON1_ADDRBYTES(3U) |
                   SQI_XCON1_DUMMYBYTES(2U) | SQI_XCON1_TYPECMD(2U) |
                   SQI_XCON1_TYPEADDR(2U) | SQI_XCON1_TYPEMODE(2U) |
                   SQI_XCON1_TYPEDUMMY(2U) | SQI_XCON1_TYPEDATA(2U);
    Q->SQI_XCON2 = SQI_XCON2_MODEBYTES(1U) | SQI_XCON2_MODECODE(0xFFU);
    Q->SQI_CFG = (Q->SQI_CFG & ~SQI_CFG_MODE_Msk) | SQI_CFG_MODE(3U);
    v = *(volatile uint32_t *)(XIP1 + 0x2004U);
    check("XIP word at 0x2004", v, 0x87868584U);
    check("XIP byte at 0x200F", *(volatile uint8_t *)(XIP1 + 0x200FU),
          0x8FU);

    /* PIO: Quad J-ID through CON, TXDATA and RXDATA */
    Q->SQI_CFG = (Q->SQI_CFG & ~SQI_CFG_MODE_Msk) | SQI_CFG_MODE(1U);
    Q->SQI_CON = SQI_CON_TXRXCOUNT(2U) | SQI_CON_CMDINIT(1U) |
                 SQI_CON_LANEMODE(2U);
    *(volatile uint8_t *)&Q->SQI_TXDATA = 0xAF;
    *(volatile uint8_t *)&Q->SQI_TXDATA = 0x00;
    Q->SQI_CON = SQI_CON_TXRXCOUNT(3U) | SQI_CON_CMDINIT(2U) |
                 SQI_CON_LANEMODE(2U) | SQI_CON_DASSERT_Msk;
    check("PIO: Quad J-ID", Q->SQI_RXDATA & 0xFFFFFFU, 0x4226BFU);
    check("PIO: control buffer empty",
          Q->SQI_INTSTAT & SQI_INTSTAT_CONEMPTYIF_Msk,
          SQI_INTSTAT_CONEMPTYIF_Msk);
    test_exit();
}
