/* Bounded ICM SHA known answers; all writable memory belongs to this probe.
 * No security, fuses, persistent locks or continuous monitoring writes. */
#include "check.h"
#include "pp_device_plan.h"
#include "pp_icm_plan.h"

#define I ICM_REGS
static const unsigned int algorithms[]={0,4,1},digest_bytes[]={20,28,32};
static volatile icm_descriptor_registers_t descriptors[4] __attribute__((aligned(64)));
static volatile icm_descriptor_registers_t secondary[4] __attribute__((aligned(64)));
static struct {
    volatile unsigned char before[128],area[128],after[128];
} hashes __attribute__((aligned(128)));
static volatile unsigned char ram[320] __attribute__((aligned(4)));
static volatile unsigned char gathered[64] __attribute__((aligned(4)));

static void initialize(void)
{
    I->ICM_CTRL=ICM_CTRL_SWRST_Msk;
    for(unsigned n=0;n<128;n++)hashes.before[n]=hashes.area[n]=hashes.after[n]=0xA5;
    for(unsigned n=0;n<4;n++){
        descriptors[n].ICM_RADDR=descriptors[n].ICM_RCFG=descriptors[n].ICM_RCTRL=descriptors[n].ICM_RNEXT=0;
        secondary[n].ICM_RADDR=secondary[n].ICM_RCFG=secondary[n].ICM_RCTRL=secondary[n].ICM_RNEXT=0;
    }
    I->ICM_DSCR=(uint32_t)(uintptr_t)descriptors;
    I->ICM_HASH=(uint32_t)(uintptr_t)hashes.area;
}

static unsigned int run(unsigned regions)
{
    __DSB();I->ICM_CTRL=ICM_CTRL_ENABLE_Msk;
    uint32_t seen=0,n;
    /* Accumulate status so a clear-on-read flag cannot be lost. A timeout
     * fails explicitly and resets the controller before owned buffers change. */
    for(n=0;n<20000U;n++){
        seen|=I->ICM_ISR;
        if((seen&((1U<<regions)-1U))==((1U<<regions)-1U))break;
        if(seen&0x01000FF0U)break;
    }
    I->ICM_CTRL=ICM_CTRL_DISABLE_Msk;__DSB();
    console_puts("icm-status");put_field("flags",seen,8);
    put_checked("complete",(seen&((1U<<regions)-1U))==((1U<<regions)-1U),1,1);
    put_checked("errors",seen&0x01000FF0U,0,8);end_line();
    if(n==20000U || (seen&0x01000FF0U)){I->ICM_CTRL=ICM_CTRL_SWRST_Msk;return 0;}
    return 1;
}

static unsigned int verify(unsigned region,unsigned vector,unsigned algorithm,unsigned regions)
{
    unsigned bad=0;
    for(unsigned n=0;n<digest_bytes[algorithm];n++)bad+=hashes.area[region*32+n]!=pp_icm_vectors[vector].digest[algorithm][n];
    for(unsigned n=0;n<128;n++)bad+=hashes.before[n]!=0xA5 || hashes.after[n]!=0xA5;
    for(unsigned n=regions*32;n<128;n++)bad+=hashes.area[n]!=0xA5;
    console_puts("icm-digest");put_field("region",region,1);put_field("vector",vector,1);put_field("algo",algorithms[algorithm],1);
    put_checked("errors",bad,0,3);end_line();
    return !bad;
}

static void descriptor(unsigned region,const volatile void *data,unsigned bytes,unsigned algorithm,unsigned last)
{
    descriptors[region].ICM_RADDR=(uint32_t)(uintptr_t)data;
    descriptors[region].ICM_RCFG=ICM_RCFG_ALGO(algorithms[algorithm])|(last?ICM_RCFG_EOM_Msk:0);
    descriptors[region].ICM_RCTRL=ICM_RCTRL_TRSIZE(bytes/64U-1U);
}

int main(void)
{
    sys_initialize();systick_start();console_puts("PP icmhash: " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID){
        console_puts("icmhash: exact device/revision mismatch FAIL\r\n");failures++;test_exit();return 0;
    }
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_ICM_PLAN_LINE "\r\n");
    uint32_t ahb=MCLK_REGS->MCLK_AHBMASK,apb=MCLK_REGS->MCLK_APBCMASK;
    MCLK_REGS->MCLK_AHBMASK|=MCLK_AHBMASK_ICM_Msk;MCLK_REGS->MCLK_APBCMASK|=MCLK_APBCMASK_ICM_Msk;
    if((I->ICM_SR&ICM_SR_ENABLE_Msk)||I->ICM_IMR||(PAC_REGS->PAC_STATUSC&(1U<<(ICM_INSTANCE_ID%32U)))){
        console_puts("icmhash: controller already owned/protected FAIL\r\n");failures++;goto cleanup;
    }
    unsigned cases=0;
    for(unsigned a=0;a<3;a++)for(unsigned v=0;v<PP_ICM_VECTOR_COUNT;v++)for(unsigned source=0;source<2;source++){
        initialize();unsigned bytes=pp_icm_vectors[v].bytes;
        for(unsigned n=0;n<bytes;n++)ram[n]=pp_icm_vectors[v].data[n];
        descriptor(0,source?(const volatile void*)ram:pp_icm_vectors[v].data,bytes,a,1);
        if(!run(1)||!verify(0,v,a,1))goto done;
        for(unsigned n=0;n<bytes;n++)if(ram[n]!=pp_icm_vectors[v].data[n]){failures++;goto done;}
        cases++;
    }
    /* Four main-list slots, varied algorithms, with EOM only on RID3. */
    for(unsigned turn=0;turn<3;turn++){
        initialize();for(unsigned r=0;r<4;r++)descriptor(r,pp_icm_vectors[r+1].data,pp_icm_vectors[r+1].bytes,(r+turn)%3,r==3);
        if(!run(4))goto done;
        for(unsigned r=0;r<4;r++)if(!verify(r,r+1,(r+turn)%3,4))goto done;
        cases++;
    }
    /* A 64-byte message plus padding in a separate secondary descriptor.
     * Secondary RCFG is deliberately different; it must not change the algo. */
    for(unsigned a=0;a<3;a++){
        initialize();for(unsigned n=0;n<64;n++)gathered[n]=pp_icm_vectors[5].data[n+64];
        descriptor(0,pp_icm_vectors[5].data,64,a,1);
        descriptors[0].ICM_RNEXT=(uint32_t)(uintptr_t)secondary;
        secondary[0].ICM_RADDR=(uint32_t)(uintptr_t)gathered;
        secondary[0].ICM_RCFG=ICM_RCFG_ALGO(algorithms[(a+1)%3]);secondary[0].ICM_RCTRL=0;
        if(!run(1)||!verify(0,5,a,1))goto done;
        cases++;
    }
done:
    console_puts("icm-cases");put_checked("count",cases,60,2);end_line();
    I->ICM_CTRL=ICM_CTRL_SWRST_Msk;
    console_puts("icm-reset");put_checked("status",I->ICM_SR,0,8);put_checked("mask",I->ICM_IMR,0,8);
    put_checked("flags",I->ICM_ISR,0,8);end_line();
    console_puts("icmhash: 54 SHA vectors, three four-region lists and three gather lists checked\r\n");
cleanup:
    MCLK_REGS->MCLK_APBCMASK=apb;MCLK_REGS->MCLK_AHBMASK=ahb;
    test_exit();return 0;
}
