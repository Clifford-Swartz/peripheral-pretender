/* C0 data-flash timing experiment: row, payload and main-cache controls. */
#include "check.h"
#define N NVMCTRL_REGS
#define FIRST DATAFLASH_ADDR
#define LAST (DATAFLASH_ADDR+DATAFLASH_SIZE-0x100U)
#ifndef NVM_REPEATS
#define NVM_REPEATS 5U
#endif
static uint32_t row;

__attribute__((section(".ramfunc"),noinline,long_call))
static uint32_t timed(unsigned cmd,unsigned *busy)
{
    uint32_t start=SysTick->VAL;
    N->NVMCTRL_CTRLA=0xA500U|cmd;
    *busy=!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk);
    while(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk) && ((start-SysTick->VAL)&0xFFFFFFU)<4800000U){}
    return (start-SysTick->VAL)&0xFFFFFFU;
}
static uint32_t command(unsigned cmd,unsigned *busy)
{
    uint32_t address=N->NVMCTRL_ADDR*2U,offset=row-DATAFLASH_ADDR;
    if((row!=FIRST&&row!=LAST) || !((cmd==0x1AU||cmd==0x1CU)?(address>=offset&&address<offset+64U):cmd==0x44U)) {
        console_puts("refused NVM command FAIL\r\n");failures++;test_exit();
    }
    uint32_t cycles=timed(cmd,busy);
    if(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk)) {
        console_puts("NVM timeout FAIL\r\n");failures++;test_exit();
    }
    return cycles;
}
static uint32_t data(unsigned pattern,unsigned word,unsigned rep)
{
    if(pattern==0)return 0x11111111U*(word+1U);
    if(pattern==1)return 0xA5000000U|(word<<8)|rep;
    if(pattern==2)return 0xFFFFFFFFU;
    return 0;
}
int main(void)
{
    sys_initialize();console_puts("PP nvmtiming: " BOARD_BANNER "\r\n");
    uint32_t did=DSU_REGS->DSU_DID;
    put_checked("did",did,0x11060202U,8);console_puts("\r\n");
    if(did!=0x11060202U)test_exit();
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    unsigned bad=0;
    static const unsigned lengths[3]={1,3,16};
    for(unsigned cache=0;cache<2;cache++) {
        N->NVMCTRL_CTRLB=(N->NVMCTRL_CTRLB&~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(cache)|NVMCTRL_CTRLB_MANW_Msk;
        put_field("cache-setting",cache,1);put_field("ctrlb",N->NVMCTRL_CTRLB,8);console_puts("\r\n");
        for(unsigned r=0;r<2;r++)for(unsigned l=0;l<3;l++)for(unsigned p=0;p<4;p++) {
            row=r?LAST:FIRST;
            for(unsigned rep=0;rep<=NVM_REPEATS;rep++) {
                unsigned eb=0,wb=0,ignore;
                N->NVMCTRL_ADDR=(row-DATAFLASH_ADDR)/2U;
                uint32_t er=command(0x1A,&eb);(void)command(0x44,&ignore);
                for(unsigned w=0;w<lengths[l];w++)*(volatile uint32_t*)(row+4U*w)=data(p,w,rep);
                uint32_t wp=command(0x1C,&wb);
                for(unsigned w=0;w<16;w++)bad+=*(volatile uint32_t*)(row+4U*w)!=(w<lengths[l]?data(p,w,rep):0xFFFFFFFFU);
                bad+=er>(CPU_CLOCK_HZ/1000000U)*10500U || wp>(CPU_CLOCK_HZ/1000000U)*2500U;
                bad+=(N->NVMCTRL_STATUS&0x1CU)!=0;
                if(!rep)continue;
                console_puts("measure");put_field("row",row,8);put_field("words",lengths[l],2);
                put_field("pattern",p,1);put_field("cache",cache,1);put_field("rep",rep,2);
                console_puts(" er-cyc=");console_put_dec(er);console_puts(" wp-cyc=");console_put_dec(wp);
                put_field("er-busy",eb,1);put_field("wp-busy",wb,1);console_puts("\r\n");
            }
        }
    }
    unsigned busy;row=FIRST;N->NVMCTRL_ADDR=0;(void)command(0x1A,&busy);
    row=LAST;N->NVMCTRL_ADDR=(LAST-DATAFLASH_ADDR)/2U;(void)command(0x1A,&busy);
    put_checked("data-status-and-spec-max-errors",bad,0,4);console_puts("\r\n");test_exit();
}
