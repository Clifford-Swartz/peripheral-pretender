/* Independent holdout for the observed C0 NVM nominal profile, from RAM.
 * Only DF row 0 and the last main row; all are erased before/after use.
 * Cell/payload-dependent program-pulse variation elsewhere is not modeled. */
#include "check.h"
#define N NVMCTRL_REGS
#define MAIN_ROW (FLASH_ADDR+FLASH_SIZE-256U)
#define DF_ROW DATAFLASH_ADDR
static unsigned main_array;
__attribute__((section(".ramfunc"),noinline,long_call))
static uint32_t timed(unsigned cmd, unsigned *busy)
{
    uint32_t start=SysTick->VAL;
    N->NVMCTRL_CTRLA=0xA500U|cmd;
    *busy=!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk);
    while(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk) && ((start-SysTick->VAL)&0xFFFFFFU)<4800000U){}
    return (start-SysTick->VAL)&0xFFFFFFU;
}
static uint32_t command(unsigned cmd, unsigned *busy)
{
    uint32_t address=N->NVMCTRL_ADDR*2U;
    if(!((cmd==2U||cmd==4U)?(main_array&&address>=MAIN_ROW&&address<MAIN_ROW+64U):
         (cmd==0x1AU||cmd==0x1CU)?(!main_array&&address<64U):cmd==0x44U)) {
        console_puts("refused NVM command FAIL\r\n");failures++;test_exit();
    }
    uint32_t cycles=timed(cmd,busy);
    if(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk)) {
        console_puts("NVM timeout FAIL\r\n");failures++;test_exit();
    }
    return cycles;
}
int main(void)
{
    sys_initialize();console_puts("PP nvmprofile: " BOARD_BANNER "\r\n");
    uint32_t did=DSU_REGS->DSU_DID;
    put_checked("did",did,0x11060202U,8);console_puts("\r\n");
    if(did!=0x11060202U)test_exit();
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    N->NVMCTRL_CTRLB=(N->NVMCTRL_CTRLB&~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(1)|NVMCTRL_CTRLB_MANW_Msk;
    for(main_array=0;main_array<2;main_array++)for(unsigned mode=0;mode<(main_array?1U:3U);mode++)for(unsigned rep=0;rep<8;rep++) {
        unsigned eb,wb,ignore,bad=0;
        uint32_t address=main_array?MAIN_ROW:DF_ROW;
        N->NVMCTRL_ADDR=main_array?MAIN_ROW/2U:0;
        uint32_t er=command(main_array?2:0x1A,&eb);(void)command(0x44,&ignore);
        uint32_t words[3]={0xFFFFFFFFU,0xFFFFFFFFU,0xFFFFFFFFU};
        if(!mode) {
            words[0]=0x69A50000U|(rep*0x111U);words[1]=0x12345678U^rep;words[2]=0xDEAD0000U|rep;
            for(unsigned w=0;w<3;w++)*(volatile uint32_t*)(address+4U*w)=words[w];
        } else if(mode==1) *(volatile uint32_t*)address=0xFFFFFFFFU;
        uint32_t wp=command(main_array?4:0x1C,&wb);
        for(unsigned w=0;w<16;w++)bad+=*(volatile uint32_t*)(address+4U*w)!=(w<3?words[w]:0xFFFFFFFFU);
        console_puts("holdout");put_field("main",main_array,1);put_field("mode",mode,1);put_field("rep",rep,1);
        put_dec_range("er-cyc",er,CPU_CLOCK_HZ/1000000U*(main_array?490:470),CPU_CLOCK_HZ/1000000U*(main_array?510:485));
        put_dec_range("wp-cyc",wp,CPU_CLOCK_HZ/1000000U*(main_array?215:mode?15:210),CPU_CLOCK_HZ/1000000U*(main_array?230:mode?25:225));
        put_checked("erase-busy",eb,1,1);put_checked("write-busy",wb,1,1);
        put_checked("status",N->NVMCTRL_STATUS&0x1CU,0,2);put_checked("data-errors",bad,0,2);console_puts("\r\n");
    }
    unsigned busy;
    for(main_array=0;main_array<2;main_array++) {N->NVMCTRL_ADDR=main_array?MAIN_ROW/2U:0;(void)command(main_array?2:0x1A,&busy);}
    test_exit();
}
