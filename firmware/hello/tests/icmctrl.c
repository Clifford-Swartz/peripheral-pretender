/* Exact-C0 finite ICM compare/writeback and IRQ experiment. Owned buffers only;
 * no security, fuses, persistent locks or continuous monitoring. */
#include "check.h"
#include "pp_device_plan.h"
#include "pp_icm_plan.h"

#define I ICM_REGS
#define ALL 0x01FFFFFFU
static const unsigned algorithms[]={0,4,1},widths[]={20,28,32},vectors[]={1,3,8};
static volatile icm_descriptor_registers_t desc[4] __attribute__((aligned(64)));
static struct {volatile uint8_t before[128],area[128],after[128];} hashes __attribute__((aligned(128)));
static uint8_t saved[128];
static volatile uint32_t irq_seen,irq_count;

void ICM_Handler(void)
{
    uint32_t status=I->ICM_ISR;
    I->ICM_IDR=ALL; /* Even a sticky/unexpected flag cannot cause an IRQ storm. */
    irq_seen|=status;irq_count++;
}

static void reset(void)
{
    NVIC_DisableIRQ(ICM_IRQn);I->ICM_IDR=ALL;I->ICM_CTRL=ICM_CTRL_SWRST_Msk;
    I->ICM_CFG=0; /* C0 SWRST does not provide a fresh CFG for the next case. */
    NVIC_ClearPendingIRQ(ICM_IRQn);irq_seen=irq_count=0;
    for(unsigned n=0;n<128;n++)hashes.before[n]=hashes.area[n]=hashes.after[n]=0xA5;
    for(unsigned r=0;r<4;r++)desc[r].ICM_RADDR=desc[r].ICM_RCFG=desc[r].ICM_RCTRL=desc[r].ICM_RNEXT=0;
    I->ICM_DSCR=(uint32_t)(uintptr_t)desc;I->ICM_HASH=(uint32_t)(uintptr_t)hashes.area;
}

static void region(unsigned rid,unsigned vector,unsigned algo,unsigned compare,unsigned last)
{
    desc[rid].ICM_RADDR=(uint32_t)(uintptr_t)pp_icm_vectors[vector].data;
    desc[rid].ICM_RCFG=ICM_RCFG_ALGO(algorithms[algo])|(compare?ICM_RCFG_CDWBN_Msk:0)|(last?ICM_RCFG_EOM_Msk:0);
    desc[rid].ICM_RCTRL=pp_icm_vectors[vector].bytes/64U-1U;
}

static void reference(unsigned rid,unsigned vector,unsigned algo,unsigned mismatch)
{
    for(unsigned n=0;n<widths[algo];n++)hashes.area[rid*32+n]=pp_icm_vectors[vector].digest[algo][n];
    if(mismatch)hashes.area[rid*32+widths[algo]-1U]^=0x81;
}

static void snapshot(void){for(unsigned n=0;n<128;n++)saved[n]=hashes.area[n];__DSB();}

static unsigned guards(unsigned regions)
{
    unsigned bad=0;
    for(unsigned n=0;n<128;n++)bad+=hashes.before[n]!=0xA5 || hashes.after[n]!=0xA5;
    for(unsigned n=regions*32;n<128;n++)bad+=hashes.area[n]!=0xA5;
    return bad;
}

static unsigned output(unsigned rid,unsigned vector,unsigned algo,unsigned compare)
{
    unsigned bad=0;
    if(compare){for(unsigned n=0;n<32;n++)bad+=hashes.area[rid*32+n]!=saved[rid*32+n];}
    else{for(unsigned n=0;n<widths[algo];n++)bad+=hashes.area[rid*32+n]!=pp_icm_vectors[vector].digest[algo][n];}
    return bad;
}

static uint32_t run(unsigned regions)
{
    I->ICM_CTRL=ICM_CTRL_ENABLE_Msk;__DSB();
    uint32_t status=0,n;
    for(n=0;n<100000U;n++){
        status|=I->ICM_ISR;
        if((status&((1U<<regions)-1U))==((1U<<regions)-1U) || (status&0x01000F00U))break;
    }
    /* Capture immediate second-read behavior before issuing another command. */
    uint32_t second=I->ICM_ISR;
    I->ICM_CTRL=ICM_CTRL_DISABLE_Msk;__DSB();
    console_puts("icmctrl-status");put_field("flags",status,8);put_checked("second",second,0,8);
    put_checked("complete",(status&((1U<<regions)-1U))==((1U<<regions)-1U),1,1);
    put_checked("bus_urat",status&0x01000F00U,0,8);end_line();
    return status|second;
}

static void policies(void)
{
    for(unsigned a=0;a<3;a++)for(unsigned v=0;v<3;v++)for(unsigned mode=0;mode<5;mode++){
        reset();unsigned compare=mode!=0,mismatch=mode==2||mode==4;
        region(0,vectors[v],a,mode==1||mode==2,1);
        if(compare)reference(0,vectors[v],a,mismatch);
        I->ICM_CFG=mode>=3?ICM_CFG_WBDIS_Msk:0;snapshot();
        uint32_t flags=run(1);
        unsigned bad=output(0,vectors[v],a,compare)+guards(1);
        console_puts("icmctrl-policy");put_field("algo",algorithms[a],1);put_field("vector",vectors[v],1);put_field("mode",mode,1);
        put_checked("mismatch",(flags>>4)&15U,mismatch,1);put_checked("memory",bad,0,3);end_line();
    }
    for(unsigned turn=0;turn<3;turn++)for(unsigned target=0;target<4;target++){
        reset();for(unsigned r=0;r<4;r++){
            unsigned a=(r+turn)%3,compare=r==target||(r&1U);
            region(r,r+1,a,compare,r==3);if(compare)reference(r,r+1,a,r==target);
        }
        snapshot();uint32_t flags=run(4);unsigned bad=guards(4);
        for(unsigned r=0;r<4;r++)bad+=output(r,r+1,(r+turn)%3,r==target||(r&1U));
        console_puts("icmctrl-mixed");put_field("turn",turn,1);put_field("target",target,1);
        put_checked("mismatch",(flags>>4)&15U,1U<<target,1);put_checked("memory",bad,0,3);end_line();
    }
}

static void reset_observations(void)
{
    reset();I->ICM_CFG=ICM_CFG_WBDIS_Msk|ICM_CFG_DUALBUFF_Msk;I->ICM_IER=0x10010;
    console_puts("icmctrl-before-reset");put_field("cfg",I->ICM_CFG,8);put_field("desc",I->ICM_DSCR,8);
    put_field("hash",I->ICM_HASH,8);put_field("mask",I->ICM_IMR,8);console_puts("\r\n");
    I->ICM_CTRL=ICM_CTRL_SWRST_Msk;__DSB();delay_us(10);
    console_puts("icmctrl-after-reset");put_field("cfg",I->ICM_CFG,8);put_field("desc",I->ICM_DSCR,8);
    put_field("hash",I->ICM_HASH,8);put_field("mask",I->ICM_IMR,8);put_field("status",I->ICM_SR,8);
    put_field("flags",I->ICM_ISR,8);put_field("urat",I->ICM_UASR,8);console_puts("\r\n");
    reset();
}

static void descriptor_flags(void)
{
    for(unsigned a=0;a<3;a++)for(unsigned disable=0;disable<8;disable++)for(unsigned mismatch=0;mismatch<2;mismatch++){
        reset();region(0,8,a,1,1);reference(0,8,a,mismatch);
        desc[0].ICM_RCFG|=((disable&1U)?ICM_RCFG_RHIEN_Msk:0)|((disable&2U)?ICM_RCFG_DMIEN_Msk:0)|((disable&4U)?ICM_RCFG_ECIEN_Msk:0);
        snapshot();I->ICM_CTRL=ICM_CTRL_ENABLE_Msk;__DSB();delay_us(200);
        uint32_t first=I->ICM_ISR,second=I->ICM_ISR;
        I->ICM_CTRL=ICM_CTRL_DISABLE_Msk;
        uint32_t expected=((disable&1U)?0:1U)|((disable&2U)||!mismatch?0:0x10U)|((disable&4U)?0:0x10000U);
        console_puts("icmctrl-flags");put_field("algo",algorithms[a],1);put_field("disable",disable,1);put_field("mismatch",mismatch,1);
        put_checked("flags",first,expected,8);put_checked("second",second,0,8);
        put_checked("memory",output(0,8,a,1)+guards(1),0,3);end_line();
    }
}

static void interrupts(void)
{
    static const uint32_t masks[]={0,1,0x10000,0x10,0x10011,8};
    for(unsigned test=0;test<6;test++){
        reset();unsigned mismatch=test==3||test==4;
        region(0,3,2,mismatch,1);if(mismatch)reference(0,3,2,1);snapshot();
        I->ICM_IER=masks[test];
        console_puts("icmctrl-mask");put_checked("enabled",I->ICM_IMR,masks[test],8);end_line();
        if(test!=4)NVIC_EnableIRQ(ICM_IRQn);
        I->ICM_CTRL=ICM_CTRL_ENABLE_Msk;__DSB();delay_us(200);
        if(test==4)NVIC_EnableIRQ(ICM_IRQn); /* Coalesce sources before entry. */
        if(test>0&&test<5){for(unsigned n=0;n<100000U&&!irq_count;n++){};}
        delay_us(20);NVIC_DisableIRQ(ICM_IRQn);
        uint32_t first=I->ICM_ISR,second=I->ICM_ISR,all=first|irq_seen;
        I->ICM_IDR=ALL;I->ICM_CTRL=ICM_CTRL_DISABLE_Msk;NVIC_ClearPendingIRQ(ICM_IRQn);
        unsigned bad=output(0,3,2,mismatch)+guards(1);
        console_puts("icmctrl-irq");put_field("test",test,1);put_field("seen",irq_seen,8);put_field("rest",first,8);put_checked("second",second,0,8);
        put_checked("count",irq_count,(test>0&&test<5)?1:0,2);
        if(test>0&&test<5)put_checked("wanted",irq_seen&masks[test],masks[test],8);
        put_checked("complete",all&1U,1,1);put_checked("mismatch",(all>>4)&15U,mismatch,1);
        put_checked("memory",bad,0,3);put_checked("mask_off",I->ICM_IMR,0,8);end_line();
    }
}

int main(void)
{
    sys_initialize();systick_start();console_puts("PP icmctrl: " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID){console_puts("icmctrl: exact device/revision mismatch FAIL\r\n");failures++;test_exit();return 0;}
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_ICM_PLAN_LINE "\r\n");
    uint32_t ahb=MCLK_REGS->MCLK_AHBMASK,apb=MCLK_REGS->MCLK_APBCMASK;
    MCLK_REGS->MCLK_AHBMASK|=MCLK_AHBMASK_ICM_Msk;MCLK_REGS->MCLK_APBCMASK|=MCLK_APBCMASK_ICM_Msk;
    if((I->ICM_SR&1U)||I->ICM_IMR||NVIC_GetEnableIRQ(ICM_IRQn)||NVIC_GetPendingIRQ(ICM_IRQn)||
        (PAC_REGS->PAC_STATUSC&(1U<<(ICM_INSTANCE_ID%32U)))){
        console_puts("icmctrl: controller/IRQ already owned/protected FAIL\r\n");failures++;goto cleanup;
    }
    reset_observations();policies();descriptor_flags();interrupts();reset();
    console_puts("icmctrl-reset");put_checked("status",I->ICM_SR,0,8);put_checked("mask",I->ICM_IMR,0,8);put_checked("flags",I->ICM_ISR,0,8);end_line();
    console_puts("icmctrl: 45 digest policies, 12 mixed lists, 48 flag and six IRQ controls checked\r\n");
cleanup:
    MCLK_REGS->MCLK_APBCMASK=apb;MCLK_REGS->MCLK_AHBMASK=ahb;test_exit();return 0;
}
