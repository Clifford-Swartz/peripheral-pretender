/* Exact-device NVM timing measurements from RAM; only two scratch rows. */
#include "check.h"
#define N NVMCTRL_REGS
#define MAIN_ROW (FLASH_ADDR+FLASH_SIZE-0x100U)
#define DATA_ROW (DATAFLASH_ADDR+DATAFLASH_SIZE-0x100U)
#ifndef NVM_SAMPLES
#define NVM_SAMPLES 16U
#endif
__attribute__((section(".ramfunc"),noinline,long_call))
static uint32_t timed(unsigned command,unsigned *was_busy)
{
    uint32_t start=SysTick->VAL;
    N->NVMCTRL_CTRLA=0xA500U|command;
    *was_busy=!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk);
    while(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk) && ((start-SysTick->VAL)&0xFFFFFFU)<4800000U){}
    return (start-SysTick->VAL)&0xFFFFFFU;
}
static uint32_t command(unsigned cmd,unsigned *busy)
{
    uint32_t address=N->NVMCTRL_ADDR*2U;
    if(!((cmd==2U||cmd==4U)?(address>=MAIN_ROW&&address<MAIN_ROW+0x100U):
         (cmd==0x1AU||cmd==0x1CU)?(address>=DATA_ROW-DATAFLASH_ADDR&&address<DATA_ROW-DATAFLASH_ADDR+0x100U):cmd==0x44U)) {
        console_puts("refused NVM command FAIL\r\n");failures++;test_exit();
    }
    uint32_t cycles=timed(cmd,busy);
    if(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk)) {
        console_puts("NVM deadline FAIL\r\n");failures++;test_exit();
    }
    return cycles;
}
int main(void)
{
    sys_initialize();
    console_puts("PP nvmbench: " BOARD_BANNER "\r\n");
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    N->NVMCTRL_CTRLB=(N->NVMCTRL_CTRLB&~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(1)|NVMCTRL_CTRLB_MANW_Msk;
    put_field("did",DSU_REGS->DSU_DID,8);put_field("ctrlb",N->NVMCTRL_CTRLB,8);put_field("main-row",MAIN_ROW,8);put_field("data-row",DATA_ROW,8);console_puts("\r\n");
    unsigned bad=0,not_busy=0;
    for(unsigned i=0;i<=NVM_SAMPLES;i++) {
        unsigned busy=0;uint32_t values[4];
        N->NVMCTRL_ADDR=(DATA_ROW-DATAFLASH_ADDR)/2U;values[0]=command(0x1A,&busy);not_busy+=!busy;
        (void)command(0x44,&busy);*(volatile uint32_t*)DATA_ROW=0xA5000000U|i;
        values[1]=command(0x1C,&busy);not_busy+=!busy;
        bad+=*(volatile uint32_t*)DATA_ROW!=(0xA5000000U|i);
        N->NVMCTRL_ADDR=MAIN_ROW/2U;values[2]=command(2,&busy);not_busy+=!busy;
        (void)command(0x44,&busy);*(volatile uint32_t*)MAIN_ROW=0x5A000000U|i;
        values[3]=command(4,&busy);not_busy+=!busy;
        bad+=*(volatile uint32_t*)MAIN_ROW!=(0x5A000000U|i);
        if(!i)continue; /* one warm-up, then retain each measurement */
        console_puts("sample");put_field("n",i,2);
        static const char *const names[]={"df-er-cyc","df-wp-cyc","main-er-cyc","main-wp-cyc"};
        for(unsigned j=0;j<4;j++) {
            console_puts(" ");console_puts(names[j]);console_puts("=");console_put_dec(values[j]);
            /* Datasheet Table 46-36 maximums, independent of fitted timing. */
            bad+=values[j]>(CPU_CLOCK_HZ/1000000U)*(j&1?2500U:10500U);
        }
        console_puts("\r\n");
    }
    unsigned busy;N->NVMCTRL_ADDR=(DATA_ROW-DATAFLASH_ADDR)/2U;(void)command(0x1A,&busy);
    N->NVMCTRL_ADDR=MAIN_ROW/2U;(void)command(2,&busy);
    put_checked("data-and-max-time-errors",bad,0,4);put_checked("commands-not-busy",not_busy,0,4);console_puts("\r\n");
    test_exit();
}
