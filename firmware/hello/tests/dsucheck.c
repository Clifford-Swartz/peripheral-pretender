/* Exact-board DSU internal CRC and CPU mailbox subset; no CE/security writes.
 * Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE). */
#include "check.h"
#include "pp_device_plan.h"

#ifndef PP_DEVICE_PLAN_PRESENT
#error "Prepare dsucheck through the exact-board peripheral fixture"
#endif

#define D DSU_REGS
#define DONE DSU_STATUSA_DONE_Msk
#define ERRS (DSU_STATUSA_BERR_Msk | DSU_STATUSA_FAIL_Msk | DSU_STATUSA_PERR_Msk)
#define DIRTY (DSU_STATUSB_DCCD0_Msk | DSU_STATUSB_DCCD1_Msk)
#define PAC_DSU (1U << (DSU_INSTANCE_ID % 32U))
_Static_assert(DSU_INSTANCE_ID == 33, "Review exact DSU PAC bridge/id before running");

static volatile uint32_t scratch[256];
static const uint8_t kat[12] __attribute__((aligned(4))) = "123456789";
static const uint32_t flash_words[16] = {
    0x01234567,0x89ABCDEF,0xA5A55A5A,0xF0E1D2C3,
    0,0xFFFFFFFF,0x80000001,0x13579BDF,
    0x2468ACE0,0x55AA55AA,0xAA55AA55,0xC001C0DE,
    0x31415926,0x27182818,0xDEADBEEF,0x76543210
};

static uint32_t software_crc(const volatile void *data, uint32_t length, uint32_t crc)
{
    const volatile uint8_t *p = data;
    while (length--) {
        crc ^= *p++;
        for (unsigned int k=0; k<8; k++) crc=(crc>>1)^((0U-(crc&1U))&0xEDB88320U);
    }
    return crc;
}

static uint32_t hardware_crc(const volatile void *data, uint32_t length, uint32_t seed)
{
    D->DSU_STATUSA = DONE | ERRS;
    D->DSU_ADDR = (uint32_t)(uintptr_t)data;
    D->DSU_LENGTH = length;
    D->DSU_DATA = seed;
    D->DSU_CTRL = DSU_CTRL_CRC_Msk;
    uint32_t n;
    for (n=0; n<200000U && !(D->DSU_STATUSA & DONE); n++) {}
    if (n==200000U || (D->DSU_STATUSA & ERRS)) {
        console_puts("dsu_crc_completion");
        put_field("status",D->DSU_STATUSA,2);
        console_puts(" FAIL\r\n");failures++;
    }
    return D->DSU_DATA;
}

static void check_crc(void)
{
    static const uint32_t seeds[] = {0xFFFFFFFFU,0,0xA5C31E27U,0x12345678U};
    static const uint16_t lengths[] = {4,8,12,16,32,64,128,256,512};
    static const uint16_t offsets[] = {0,4,16,64};
    uint32_t x=0x35A2C19FU;
    for (unsigned int i=0;i<256;i++) {
        x^=x<<13;x^=x>>17;x^=x<<5;scratch[i]=x;
    }
    console_puts("dsu_crc_kat");
    put_checked("software",software_crc(kat,sizeof(kat),0xFFFFFFFFU),0x882AA7CBU,8);
    put_checked("hardware",hardware_crc(kat,sizeof(kat),0xFFFFFFFFU),0x882AA7CBU,8);
    end_line();
    for (unsigned int s=0;s<4;s++) {
        unsigned int before=failures,vectors=0;
        for (unsigned int o=0;o<4;o++) for (unsigned int n=0;n<9;n++) {
            const volatile uint8_t *p=(const volatile uint8_t *)scratch+offsets[o];
            uint32_t want=software_crc(p,lengths[n],seeds[s]);
            uint32_t got=hardware_crc(p,lengths[n],seeds[s]);
            if (got!=want) {
                console_puts("dsu_crc_vector");put_field("seed",s,1);put_field("offset",offsets[o],4);
                put_field("length",lengths[n],4);put_checked("value",got,want,8);end_line();
            }
            vectors++;
        }
        console_puts("dsu_crc_sram");put_field("seed",s,1);put_checked("vectors",vectors,36,2);
        put_checked("errors",failures-before,0,4);end_line();
    }
    console_puts("dsu_crc_flash_chain");
    uint32_t want=software_crc(flash_words,sizeof(flash_words),0xFFFFFFFFU);
    put_checked("whole",hardware_crc(flash_words,sizeof(flash_words),0xFFFFFFFFU),want,8);
    uint32_t crc=hardware_crc(flash_words,20,0xFFFFFFFFU);
    crc=hardware_crc((const uint8_t *)flash_words+20,sizeof(flash_words)-20,crc);
    put_checked("split",crc,want,8);
    put_checked("end_addr",D->DSU_ADDR,(uint32_t)(uintptr_t)flash_words+sizeof(flash_words),8);
    put_checked("remaining",D->DSU_LENGTH,0,8);end_line();
}

static volatile uint32_t *dcc(unsigned int channel, unsigned int external)
{
    return (volatile uint32_t *)((uintptr_t)D + (external ? 0x100U : 0U) + 0x10U + 4U*channel);
}

static void check_dcc(void)
{
    uint32_t saved[2]={*dcc(0,0),*dcc(1,0)};
    for (unsigned int ch=0;ch<2;ch++) for (unsigned int route=0;route<4;route++) {
        unsigned int before=failures;
        uint32_t flag=DSU_STATUSB_DCCD0_Msk<<ch;
        for (unsigned int n=0;n<16;n++) {
            uint32_t value=(0xF0C35A96U*(n+1U)) ^ (ch ? 0xFFFFFFFFU : 0U);
            *dcc(ch,route&1U)=value;
            if ((D->DSU_STATUSB & DIRTY)!=flag) failures++;
            /* Repeated status reads must not consume the mailbox. */
            if ((D->DSU_STATUSB & DIRTY)!=flag) failures++;
            uint32_t got=*dcc(ch,(route>>1)&1U);
            if (got!=value || (D->DSU_STATUSB & DIRTY)!=0) failures++;
        }
        console_puts("dsu_dcc");put_field("channel",ch,1);put_field("route",route,1);
        put_checked("vectors",16,16,2);put_checked("errors",failures-before,0,4);end_line();
    }
    for (unsigned int ch=0;ch<2;ch++) {
        *dcc(ch,0)=saved[ch];
        (void)*dcc(ch,0);
    }
    console_puts("dsu_dcc_restore");put_checked("dirty",D->DSU_STATUSB & DIRTY,0,1);
    put_checked("data0",*dcc(0,0),saved[0],8);put_checked("data1",*dcc(1,0),saved[1],8);end_line();
}

static void protect_dsu(unsigned int on)
{
    PAC_REGS->PAC_WRCTRL = PAC_WRCTRL_PERID(DSU_INSTANCE_ID) |
        (on ? PAC_WRCTRL_KEY_SET : PAC_WRCTRL_KEY_CLR);
}

static void check_pac_rejection(void)
{
    uint32_t addr=D->DSU_ADDR,length=D->DSU_LENGTH,data=D->DSU_DATA;
    D->DSU_STATUSA=DONE | ERRS;
    protect_dsu(1);
    console_puts("dsu_pac_protected");
    put_checked("status",(PAC_REGS->PAC_STATUSB & PAC_DSU)!=0,1,1);
    D->DSU_ADDR=(uint32_t)(uintptr_t)scratch;
    D->DSU_LENGTH=4;
    D->DSU_DATA=0x13572468U;
    D->DSU_CTRL=DSU_CTRL_CRC_Msk;
    put_checked("addr",D->DSU_ADDR,addr,8);put_checked("length",D->DSU_LENGTH,length,8);
    put_checked("data",D->DSU_DATA,data,8);put_checked("done",D->DSU_STATUSA & DONE,0,1);
    put_checked("error",(PAC_REGS->PAC_INTFLAGB & PAC_DSU)!=0,1,1);end_line();
}

int main(void)
{
    sys_initialize();systick_start();
    console_puts("PP dsucheck: " BOARD_BANNER "\r\n");
    if ((D->DSU_DID & PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID) {
        console_puts("dsucheck: exact device/revision mismatch FAIL\r\n");failures++;test_exit();return 0;
    }
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    uint32_t status=D->DSU_STATUSA,statusb=D->DSU_STATUSB;
    uint32_t protected=PAC_REGS->PAC_STATUSB & PAC_DSU;
    uint32_t pacflag=PAC_REGS->PAC_INTFLAGB & PAC_DSU;
    if ((status & (ERRS | DSU_STATUSA_CRSTEXT_Msk)) || (statusb & DIRTY) || pacflag ||
        (PAC_REGS->PAC_INTENSET & PAC_INTENSET_ERR_Msk)) {
        console_puts("dsucheck: DSU error/reset/mailbox already owned FAIL\r\n");failures++;test_exit();return 0;
    }
    uint32_t addr=D->DSU_ADDR,length=D->DSU_LENGTH,data=D->DSU_DATA;
    console_puts("dsu_debug_default");
    put_checked("hpe",statusb & DSU_STATUSB_HPE_Msk,DSU_STATUSB_HPE_Msk,2);end_line();
    if (protected) protect_dsu(0);
    console_puts("dsu_pac_unprotected");put_checked("status",PAC_REGS->PAC_STATUSB & PAC_DSU,0,1);end_line();
    check_crc();check_pac_rejection();check_dcc();
    protect_dsu(0);
    D->DSU_ADDR=addr;D->DSU_LENGTH=length;D->DSU_DATA=data;
    /* The protection check clears DONE. Restore a previous DONE by a legal
     * owned CRC; W1C flags cannot be restored with a register write. */
    if (status & DONE) {
        (void)hardware_crc(kat,sizeof(kat),0xFFFFFFFFU);
        D->DSU_ADDR=addr;D->DSU_LENGTH=length;D->DSU_DATA=data;
    } else D->DSU_STATUSA=DONE;
    if (protected) protect_dsu(1);
    PAC_REGS->PAC_INTFLAGB=PAC_DSU;
    console_puts("dsu_restore");put_checked("addr",D->DSU_ADDR==addr,1,1);
    put_checked("length",D->DSU_LENGTH==length,1,1);put_checked("data",D->DSU_DATA==data,1,1);
    put_checked("statusa",D->DSU_STATUSA,status,2);
    put_checked("statusb",D->DSU_STATUSB,statusb,2);
    put_checked("pac",PAC_REGS->PAC_STATUSB & PAC_DSU,protected,1);
    put_checked("pacflag",PAC_REGS->PAC_INTFLAGB & PAC_DSU,pacflag,1);end_line();
    console_puts("dsucheck: CRC known answer, 144 SRAM vectors, flash chain and 128 mailbox vectors checked\r\n");
    test_exit();return 0;
}
