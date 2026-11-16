/* Exact C0 part: RAM-timed data-flash page/address scan. No main/user-row writes. */
#include "check.h"
#define N NVMCTRL_REGS
static uint32_t page;
__attribute__((section(".ramfunc"),noinline,long_call))
static uint32_t timed(unsigned cmd)
{
    uint32_t start=SysTick->VAL;
    N->NVMCTRL_CTRLA=0xA500U|cmd;
    while(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk) && ((start-SysTick->VAL)&0xFFFFFFU)<4800000U){}
    return (start-SysTick->VAL)&0xFFFFFFU;
}
static uint32_t command(unsigned cmd)
{
    uint32_t address=N->NVMCTRL_ADDR*2U;
    if(page<DATAFLASH_ADDR || page>DATAFLASH_ADDR+DATAFLASH_SIZE-64U ||
       !((cmd==0x1AU||cmd==0x1CU)?(address>=page-DATAFLASH_ADDR&&address<page-DATAFLASH_ADDR+64U):cmd==0x44U)) {
        console_puts("refused NVM command FAIL\r\n");failures++;test_exit();
    }
    uint32_t cycles=timed(cmd);
    if(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk)) {
        console_puts("NVM timeout FAIL\r\n");failures++;test_exit();
    }
    return cycles;
}
int main(void)
{
    sys_initialize();console_puts("PP nvmscan: " BOARD_BANNER "\r\n");
    uint32_t did=DSU_REGS->DSU_DID;
    put_checked("did",did,0x11060202U,8);console_puts("\r\n");
    if(did!=0x11060202U)test_exit();
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    N->NVMCTRL_CTRLB=(N->NVMCTRL_CTRLB&~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(1)|NVMCTRL_CTRLB_MANW_Msk;
    unsigned bad=0;
    for(unsigned r=0;r<DATAFLASH_SIZE/256U;r++)for(unsigned p=0;p<4;p++)for(unsigned blank=0;blank<2;blank++) {
        page=DATAFLASH_ADDR+256U*r+64U*p;
        for(unsigned rep=0;rep<3;rep++) {
            N->NVMCTRL_ADDR=(page-DATAFLASH_ADDR)/2U;
            uint32_t er=command(0x1A);(void)command(0x44);
            uint32_t data=blank?0xFFFFFFFFU:0x3C3C0000U|(r<<8)|(p<<4)|rep;
            *(volatile uint32_t*)page=data;
            uint32_t wp=command(0x1C);
            bad+=*(volatile uint32_t*)page!=data;
            bad+=(N->NVMCTRL_STATUS&0x1CU)!=0;
            bad+=er>CPU_CLOCK_HZ/1000000U*10500U || wp>CPU_CLOCK_HZ/1000000U*2500U;
            if(!rep)continue;
            console_puts("scan");put_field("page",page,8);put_field("blank",blank,1);put_field("rep",rep,1);
            console_puts(" er-cyc=");console_put_dec(er);console_puts(" wp-cyc=");console_put_dec(wp);console_puts("\r\n");
        }
    }
    for(unsigned r=0;r<DATAFLASH_SIZE/256U;r++) {
        page=DATAFLASH_ADDR+256U*r;N->NVMCTRL_ADDR=(page-DATAFLASH_ADDR)/2U;(void)command(0x1A);
    }
    put_checked("data-status-and-spec-max-errors",bad,0,4);console_puts("\r\n");test_exit();
}
