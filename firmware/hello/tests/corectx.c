/* Exact Cortex-M0+ SCS privilege and recoverable HardFault MPU contexts. */
#include "check.h"
static void observe_fault(void);
#define PP_MPU_FAULT_HOOK observe_fault()
#define PP_MPU_TEST_EMBEDDED 1
#include "mpu.c"
#ifndef PP_CORE_PLAN_PRESENT
#error corectx requires a generated reviewed descriptor plan
#endif
static volatile unsigned int handler_write,handler_writes,handler_ctrl;
static void observe_fault(void)
{
    handler_ctrl=MPU->CTRL;
    if(handler_write){area[8]=0xA5A55A5AU;handler_writes++;}
}
static void full_map(void)
{
    mpu_off();region(0,PP_CORE_FLASH_BASE,RASR(AP_FULL,0,0,PP_CORE_FLASH_LOG2));
    region(1,PP_CORE_DRAM_BASE,RASR(AP_FULL,0,0,PP_CORE_DRAM_LOG2));
}
static void scs_privileged(void)
{
    full_map();region(2,SCS_BASE,RASR(AP_NONE,1,0,12));mpu_on(0);
    unsigned int before=faults,cpuid=load((volatile uint32_t *)&SCB->CPUID),ctrl=MPU->CTRL;
    MPU->RNR=3;unsigned int rnr=MPU->RNR;mpu_off();
    console_puts("corectx_scs_priv");put_checked("faults",faults-before,0,1);
    put_checked("cpuid",cpuid,PP_CORE_CPUID,8);put_checked("ctrl",ctrl,1,1);
    put_checked("rnr",rnr,3,1);end_line();
}
static void scs_unprivileged(unsigned int enabled)
{
    full_map();if(enabled)mpu_on(0);
    unsigned int before=faults;__set_CONTROL(CONTROL_nPRIV_Msk);__ISB();
    (void)load((volatile uint32_t *)&SCB->CPUID);__asm volatile("svc #0" ::: "memory");
    unsigned int privileged=__get_CONTROL();mpu_off();
    console_puts("corectx_scs_unpriv");put_field("enabled",enabled,1);
    put_checked("faults",faults-before,1,1);put_checked("back",privileged,0,1);end_line();
}
static void handler_context(void)
{
    mpu_off();area[8]=0;handler_writes=0;
    region(0,(uint32_t)area,RASR(AP_RO,0,0,9));mpu_on(MPU_CTRL_PRIVDEFENA_Msk);
    unsigned int before=faults;handler_write=1;store(&area[0],0x1234);
    unsigned int first=faults-before,inside=handler_ctrl;handler_write=0;
    before=faults;store(&area[8],0x1357);unsigned int second=faults-before;
    mpu_off();
    console_puts("corectx_hfnmi_off");put_checked("first",first,1,1);
    put_checked("inside",inside,5,1);put_checked("handler_writes",handler_writes,1,1);
    put_checked("thread_fault",second,1,1);put_checked("retained",area[8],0xA5A55A5AU,8);end_line();
    region(0,(uint32_t)area,RASR(AP_RO,0,0,9));
    mpu_on(MPU_CTRL_PRIVDEFENA_Msk|MPU_CTRL_HFNMIENA_Msk);
    before=faults;store(&area[0],0x5678);unsigned int active=faults-before;inside=handler_ctrl;mpu_off();
    console_puts("corectx_hfnmi_on");put_checked("faults",active,1,1);put_checked("inside",inside,7,1);end_line();
}
int main(void)
{
    sys_initialize();console_puts("PP corectx: " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID || __get_CONTROL() || __get_PRIMASK() || MPU->CTRL){
        console_puts("corectx: identity/inactive privileged precondition FAIL\r\n");failures++;test_exit();}
    console_puts(PP_DEVICE_PLAN_LINE "\r\n" PP_CORE_PLAN_LINE "\r\n");
    uint32_t old_rnr=MPU->RNR,old_rbar[8],old_rasr[8],old_tick=SysTick->CTRL&7U,old_load=SysTick->LOAD;
    SysTick->CTRL=0;
    for(unsigned int n=0;n<8;n++){MPU->RNR=n;old_rbar[n]=MPU->RBAR;old_rasr[n]=MPU->RASR;}
    scs_privileged();scs_unprivileged(0);scs_unprivileged(1);handler_context();
    MPU->CTRL=0;for(unsigned int n=0;n<8;n++){MPU->RNR=n;MPU->RBAR=old_rbar[n];MPU->RASR=old_rasr[n];}MPU->RNR=old_rnr;
    SysTick->LOAD=old_load;SysTick->VAL=0;SysTick->CTRL=old_tick;
    console_puts("corectx_cleanup");put_checked("ctrl",MPU->CTRL,0,1);put_checked("rnr",MPU->RNR,old_rnr,1);
    put_checked("privileged",__get_CONTROL(),0,1);put_checked("faults",faults,5,1);end_line();
    console_puts("corectx: SCS privilege and bounded HardFault context controls checked\r\n");test_exit();
}
