/* Exact reviewed ARMv6-M core fixture. Peripheral IRQs are software-pended
 * only; the named PTC/ICM modules remain unconfigured. */
#include "check.h"
static volatile unsigned int svc_count,svc_active;
#define PP_CORE_SVC_HOOK do {svc_count++;svc_active=__get_IPSR();} while(0)
#define PP_MPU_TEST_EMBEDDED 1
#include "mpu.c"
#ifndef PP_CORE_PLAN_PRESENT
#error core requires a generated reviewed descriptor plan
#endif
#define LIMIT 200000U
static volatile unsigned int low_count,high_count,low_active,high_active,low_pending,sequence_count,sequence[8],flow_mode,tick_count,tick_active,pend_count,pend_active;
static uint32_t vectors[48] __attribute__((aligned(512)));
static void record(unsigned int value){unsigned int n=sequence_count++;if(n<8)sequence[n]=value;}
static void spin(unsigned int n){for(volatile unsigned int k=0;k<n;k++)__NOP();}
static unsigned int wait_for(volatile unsigned int *value,unsigned int wanted)
{for(unsigned int n=0;n<LIMIT;n++)if(*value>=wanted)return 1;return 0;}
void PP_CORE_HIGH_HANDLER(void)
{NVIC_DisableIRQ(PP_CORE_HIGH_IRQ);high_count++;high_active=__get_IPSR();record(PP_CORE_HIGH_IRQ);}
void PP_CORE_LOW_HANDLER(void)
{
    NVIC_DisableIRQ(PP_CORE_LOW_IRQ);low_count++;low_active=__get_IPSR();low_pending=NVIC_GetPendingIRQ(PP_CORE_LOW_IRQ);record(PP_CORE_LOW_IRQ);
    if(flow_mode){NVIC_SetPendingIRQ(PP_CORE_HIGH_IRQ);__DSB();__ISB();
        if(flow_mode==1)for(unsigned int n=0;n<LIMIT && !high_count;n++)__NOP();
        else spin(1000);
        record(PP_CORE_LOW_IRQ+32U);
    }
}
void SysTick_Handler(void){SysTick->CTRL=0;tick_count++;tick_active=__get_IPSR();}
void PendSV_Handler(void){pend_count++;pend_active=__get_IPSR();}
static void irq_reset(void)
{
    __disable_irq();NVIC_DisableIRQ(PP_CORE_LOW_IRQ);NVIC_DisableIRQ(PP_CORE_HIGH_IRQ);
    NVIC_ClearPendingIRQ(PP_CORE_LOW_IRQ);NVIC_ClearPendingIRQ(PP_CORE_HIGH_IRQ);
    low_count=high_count=sequence_count=flow_mode=0;
}
static void irq_registers(void)
{
    unsigned int errors=0;NVIC->ICER[0]=0xFFFFFFFFU;
    for(unsigned int n=0;n<32;n++){
        uint32_t bit=1U<<n;
        for(unsigned int p=0;p<4;p++){NVIC_SetPriority((IRQn_Type)n,p);errors+=NVIC_GetPriority((IRQn_Type)n)!=p;}
        /* M0+ IPR registers are word-only (DUI0662B4.2.6). Inspect the
         * implemented byte lane after the four legal priority settings. */
        errors+=((NVIC->IPR[n/4]>>(8U*(n%4)))&255U)!=0xC0U;
        NVIC->ISER[0]=bit;errors+=NVIC->ISER[0]!=bit;NVIC->ICER[0]=0;errors+=NVIC->ISER[0]!=bit;
        NVIC->ICER[0]=bit;errors+=NVIC->ISER[0]!=0;
        NVIC->ISPR[0]=bit;errors+=NVIC->ISPR[0]!=bit;NVIC->ICPR[0]=0;errors+=NVIC->ISPR[0]!=bit;
        NVIC->ICPR[0]=bit;errors+=NVIC->ISPR[0]!=0;
    }
    console_puts("core_nvic_registers");put_checked("errors",errors,0,3);put_checked("enabled",NVIC->ISER[0],0,8);put_checked("pending",NVIC->ISPR[0],0,8);end_line();
}
static void irq_delivery(void)
{
    irq_reset();NVIC_SetPriority(PP_CORE_LOW_IRQ,3);NVIC_SetPriority(PP_CORE_HIGH_IRQ,1);
    NVIC_EnableIRQ(PP_CORE_LOW_IRQ);NVIC_SetPendingIRQ(PP_CORE_LOW_IRQ);spin(1000);
    unsigned int masked_count=low_count,pending=NVIC_GetPendingIRQ(PP_CORE_LOW_IRQ);
    __enable_irq();unsigned int done=wait_for(&low_count,1);__disable_irq();
    console_puts("core_irq_mask");put_checked("masked",masked_count,0,1);put_checked("pending",pending,1,1);put_checked("bounded",done,1,1);put_checked("count",low_count,1,1);put_checked("active",low_active,PP_CORE_LOW_IRQ+16U,2);put_checked("entry_pending",low_pending,0,1);put_checked("thread",__get_IPSR(),0,2);end_line();
    for(unsigned int reverse=0;reverse<2;reverse++){
        irq_reset();NVIC_SetPriority(PP_CORE_LOW_IRQ,reverse?0:3);NVIC_SetPriority(PP_CORE_HIGH_IRQ,reverse?3:0);
        NVIC_EnableIRQ(PP_CORE_LOW_IRQ);NVIC_EnableIRQ(PP_CORE_HIGH_IRQ);NVIC_SetPendingIRQ(PP_CORE_LOW_IRQ);NVIC_SetPendingIRQ(PP_CORE_HIGH_IRQ);
        __enable_irq();done=wait_for(&low_count,1)&wait_for(&high_count,1);__disable_irq();
        console_puts("core_irq_order");put_field("reverse",reverse,1);put_checked("bounded",done,1,1);put_checked("entries",sequence_count,2,1);put_checked("first",sequence[0],reverse?PP_CORE_LOW_IRQ:PP_CORE_HIGH_IRQ,2);put_checked("second",sequence[1],reverse?PP_CORE_HIGH_IRQ:PP_CORE_LOW_IRQ,2);end_line();
    }
    for(unsigned int nested=0;nested<2;nested++){
        irq_reset();flow_mode=nested?1:2;NVIC_SetPriority(PP_CORE_LOW_IRQ,3);NVIC_SetPriority(PP_CORE_HIGH_IRQ,nested?1:3);
        NVIC_EnableIRQ(PP_CORE_LOW_IRQ);NVIC_EnableIRQ(PP_CORE_HIGH_IRQ);NVIC_SetPendingIRQ(PP_CORE_LOW_IRQ);
        __enable_irq();done=wait_for(&low_count,1)&wait_for(&high_count,1);__disable_irq();
        console_puts("core_irq_nesting");put_field("nested",nested,1);put_checked("bounded",done,1,1);put_checked("entries",sequence_count,3,1);put_checked("first",sequence[0],PP_CORE_LOW_IRQ,2);
        put_checked("second",sequence[1],nested?PP_CORE_HIGH_IRQ:PP_CORE_LOW_IRQ+32U,2);put_checked("third",sequence[2],nested?PP_CORE_LOW_IRQ+32U:PP_CORE_HIGH_IRQ,2);put_checked("high_active",high_active,PP_CORE_HIGH_IRQ+16U,2);end_line();
    }
    irq_reset();__enable_irq();unsigned int previous=svc_count;__asm volatile("svc #0" ::: "memory");__disable_irq();
    console_puts("core_svc");put_checked("count",svc_count-previous,1,1);put_checked("active",svc_active,11,2);put_checked("privileged",__get_CONTROL()&CONTROL_nPRIV_Msk,0,1);end_line();
    SCB->ICSR=SCB_ICSR_PENDSVSET_Msk;unsigned int set=(SCB->ICSR&SCB_ICSR_PENDSVSET_Msk)!=0;SCB->ICSR=SCB_ICSR_PENDSVCLR_Msk;
    unsigned int clear=(SCB->ICSR&SCB_ICSR_PENDSVSET_Msk)==0;SCB->ICSR=SCB_ICSR_PENDSVSET_Msk;__enable_irq();done=wait_for(&pend_count,1);__disable_irq();
    console_puts("core_pendsv");put_checked("set",set,1,1);put_checked("clear",clear,1,1);put_checked("bounded",done,1,1);put_checked("count",pend_count,1,1);put_checked("active",pend_active,14,2);end_line();
}
static void timer_checks(void)
{
    SysTick->CTRL=0;SCB->ICSR=SCB_ICSR_PENDSTCLR_Msk;SysTick->LOAD=0xFFFFFFU;
    unsigned int load=SysTick->LOAD;SysTick->VAL=0xFFFFFFU;unsigned int val=SysTick->VAL;
    SysTick->LOAD=48000U;SysTick->VAL=0;SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    unsigned int wrapped=0;for(unsigned int n=0;n<LIMIT;n++)if(SysTick->CTRL&SysTick_CTRL_COUNTFLAG_Msk){wrapped=1;break;}
    SysTick->CTRL=0;unsigned int second=SysTick->CTRL&SysTick_CTRL_COUNTFLAG_Msk,current=SysTick->VAL;spin(1000);unsigned int stable=SysTick->VAL==current;
    console_puts("core_systick_count");put_checked("load",load,0xFFFFFFU,6);put_checked("val_clear",val,0,6);put_checked("wrap",wrapped,1,1);put_checked("read_clear",second,0,1);put_checked("stopped",stable,1,1);put_field("calib",SysTick->CALIB,8);end_line();
    SysTick->LOAD=0;SysTick->VAL=0;SysTick->CTRL=7;spin(1000);unsigned int zero_flags=SysTick->CTRL&SysTick_CTRL_COUNTFLAG_Msk,zero_pending=SCB->ICSR&SCB_ICSR_PENDSTSET_Msk;SysTick->CTRL=0;
    console_puts("core_systick_zero");put_checked("countflag",zero_flags,0,1);put_checked("pending",zero_pending,0,8);put_checked("current",SysTick->VAL,0,6);end_line();
    SCB->ICSR=SCB_ICSR_PENDSTCLR_Msk;SysTick->LOAD=48000;SysTick->VAL=0;SysTick->CTRL=7;wrapped=0;
    for(unsigned int n=0;n<LIMIT;n++)if(SysTick->CTRL&SysTick_CTRL_COUNTFLAG_Msk){wrapped=1;break;}
    SysTick->CTRL=0;unsigned int before=tick_count,pending=(SCB->ICSR&SCB_ICSR_PENDSTSET_Msk)!=0;SysTick->VAL=0;
    unsigned int flag_clear=(SysTick->CTRL&SysTick_CTRL_COUNTFLAG_Msk)==0,pending_after=(SCB->ICSR&SCB_ICSR_PENDSTSET_Msk)!=0;
    __enable_irq();unsigned int done=wait_for(&tick_count,1);__disable_irq();
    console_puts("core_systick_irq");put_checked("wrap",wrapped,1,1);put_checked("masked",before,0,1);put_checked("pending",pending,1,1);put_checked("val_clears_flag",flag_clear,1,1);put_checked("pending_kept",pending_after,1,1);put_checked("bounded",done,1,1);put_checked("count",tick_count,1,1);put_checked("active",tick_active,15,2);end_line();
}
int main(void)
{
    sys_initialize();console_puts("PP core: " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID){console_puts("core: device/revision mismatch FAIL\r\n");failures++;test_exit();}
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_CORE_PLAN_LINE "\r\n");
    uint32_t old_mask=__get_PRIMASK(),old_control=__get_CONTROL(),old_mpu=MPU->CTRL,old_rnr=MPU->RNR,old_vtor=SCB->VTOR;
    uint32_t old_tick=SysTick->CTRL&7U,old_load=SysTick->LOAD,old_enable=NVIC->ISER[0],old_prio[8],old_shpr[2],old_rbar[8],old_rasr[8];
    if(old_mask || old_control || (old_mpu&1U) || old_rnr>=8 || NVIC->ISPR[0] || (SCB->ICSR&(SCB_ICSR_PENDSTSET_Msk|SCB_ICSR_PENDSVSET_Msk)) || old_vtor>PP_CORE_FLASH_BASE+PP_CORE_FLASH_SIZE-sizeof(vectors)){
        console_puts("core: inactive privileged core preconditions failed FAIL\r\n");failures++;test_exit();}
    __disable_irq();SysTick->CTRL=0;
    for(unsigned int n=0;n<8;n++){old_prio[n]=NVIC->IPR[n];MPU->RNR=n;old_rbar[n]=MPU->RBAR;old_rasr[n]=MPU->RASR;}
    old_shpr[0]=SCB->SHPR[0];old_shpr[1]=SCB->SHPR[1];
    for(unsigned int n=0;n<48;n++)vectors[n]=((const uint32_t *)old_vtor)[n];
    SCB->VTOR=(uint32_t)vectors;__DSB();__ISB();
    console_puts("core_identity");put_checked("cpuid",SCB->CPUID,PP_CORE_CPUID,8);put_checked("mpu_type",MPU->TYPE,0x800,4);put_checked("vtor",SCB->VTOR,(uint32_t)vectors,8);end_line();
    irq_registers();irq_delivery();timer_checks();
    SCB->VTOR=old_vtor;__DSB();__ISB();
    /* MPU cases need normal privileged thread state; SysTick remains stopped. */
    __enable_irq();test_regs();test_faults();test_unprivileged();__disable_irq();
    console_puts("core_mpu_faults");put_checked("faults",faults,6,2);put_checked("privileged",__get_CONTROL(),0,1);end_line();
    MPU->CTRL=0;for(unsigned int n=0;n<8;n++){MPU->RNR=n;MPU->RBAR=old_rbar[n];MPU->RASR=old_rasr[n];}MPU->RNR=old_rnr;MPU->CTRL=old_mpu;__DSB();__ISB();
    NVIC->ICER[0]=0xFFFFFFFFU;NVIC->ICPR[0]=0xFFFFFFFFU;for(unsigned int n=0;n<8;n++)NVIC->IPR[n]=old_prio[n];SCB->SHPR[0]=old_shpr[0];SCB->SHPR[1]=old_shpr[1];NVIC->ISER[0]=old_enable;
    SCB->ICSR=SCB_ICSR_PENDSTCLR_Msk|SCB_ICSR_PENDSVCLR_Msk;SysTick->CTRL=0;SysTick->LOAD=old_load;SysTick->VAL=0;SysTick->CTRL=old_tick;
    unsigned int bad=MPU->CTRL!=old_mpu || MPU->RNR!=old_rnr || SCB->VTOR!=old_vtor || NVIC->ISER[0]!=old_enable || NVIC->ISPR[0]!=0;
    for(unsigned int n=0;n<8;n++)bad+=NVIC->IPR[n]!=old_prio[n];
    __set_PRIMASK(old_mask);console_puts("core_cleanup");put_checked("restore_errors",bad,0,2);end_line();
    console_puts("core: full-memory MPU, 32-line NVIC and SysTick controls checked\r\n");test_exit();
}
