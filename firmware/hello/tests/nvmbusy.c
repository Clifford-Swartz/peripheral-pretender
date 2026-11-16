/* Exact-C0 NVM command-overlap observation. DS60001632H26.6.1 CMDEX.
 * Only DF row0 and the last main row are erased/programmed. Secondary
 * attempts are PBC (valid/missing key) or keyed reserved03; no lock,
 * security, user-row or fuse commands. MANW=1; both caches disabled.
 * Busy code, constants and timeout loop must all execute from SRAM.
 * A permanent device/bus stall is not qualified by this bounded probe.
 */
#include "check.h"
#include "pp_device_plan.h"
#define N NVMCTRL_REGS
#define MAIN_ROW (FLASH_ADDR+FLASH_SIZE-256U)
#define DF_ROW DATAFLASH_ADDR
#define RAM __attribute__((section(".ramfunc"),noinline,long_call))
#define DEADLINE 4800000U
#define ERR_FLAGS (NVMCTRL_INTFLAG_ERROR_Msk|NVMCTRL_INTFLAG_SERR_Msk|NVMCTRL_INTFLAG_DERR_Msk|NVMCTRL_INTFLAG_FLTCAP_Msk)
enum {FLAGS,STATUS,CTRLA,ADDR,PBL0,PBL1,FIELDS};
struct sample {uint32_t cells[5][FIELDS];unsigned injected;};
static struct sample observed;
static unsigned main_array;
volatile unsigned nvmbusy_timeout;
#define SNAPSHOT(v) do { \
    (v)[FLAGS]=N->NVMCTRL_INTFLAG;(v)[STATUS]=N->NVMCTRL_STATUS; \
    (v)[CTRLA]=N->NVMCTRL_CTRLA;(v)[ADDR]=N->NVMCTRL_ADDR; \
    (v)[PBL0]=N->NVMCTRL_PBLDATA0;(v)[PBL1]=N->NVMCTRL_PBLDATA1; \
} while(0)
RAM static void plain(unsigned cmd)
{
    uint32_t mask=__get_PRIMASK();__disable_irq();
    uint32_t start=SysTick->VAL;N->NVMCTRL_CTRLA=0xA500U|cmd;
    while(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk)) {
        if(((start-SysTick->VAL)&0xFFFFFFU)>=DEADLINE) {
            nvmbusy_timeout=1;for(;;)__NOP();
        }
    }
    __set_PRIMASK(mask);
}
RAM static void overlap(unsigned primary,unsigned secondary,unsigned enabled,unsigned clear,unsigned delay,struct sample *s)
{
    uint32_t mask=__get_PRIMASK();__disable_irq();
    uint32_t start=SysTick->VAL;N->NVMCTRL_CTRLA=0xA500U|primary;
    SNAPSHOT(s->cells[0]);
    while(((start-SysTick->VAL)&0xFFFFFFU)<delay) {}
    SNAPSHOT(s->cells[1]);
    s->injected=0;
    if(enabled && !(s->cells[1][FLAGS]&NVMCTRL_INTFLAG_READY_Msk)) {
        N->NVMCTRL_CTRLA=secondary;s->injected=1;
    }
    SNAPSHOT(s->cells[2]);
    if(clear) {N->NVMCTRL_STATUS=NVMCTRL_STATUS_PROGE_Msk;N->NVMCTRL_INTFLAG=NVMCTRL_INTFLAG_ERROR_Msk;}
    SNAPSHOT(s->cells[3]);
    while(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk)) {
        if(((start-SysTick->VAL)&0xFFFFFFU)>=DEADLINE) {
            nvmbusy_timeout=2;for(;;)__NOP();
        }
    }
    SNAPSHOT(s->cells[4]);__set_PRIMASK(mask);
}
static void stop(const char *why)
{console_puts(why);console_puts(" FAIL\r\n");failures++;test_exit();}
static uint32_t row(void) {return main_array?MAIN_ROW:DF_ROW;}
static void command(unsigned cmd)
{
    uint32_t addr=N->NVMCTRL_ADDR*2U;
    if(cmd!=0x44U && !(main_array?(cmd==2U || cmd==4U) && addr>=MAIN_ROW && addr<MAIN_ROW+64U:
                                 (cmd==0x1AU || cmd==0x1CU) && addr<64U)) stop("nvmbusy: refused command/address");
    plain(cmd);
}
static void address(void) {N->NVMCTRL_ADDR=(row()-(main_array?0U:DATAFLASH_ADDR))/2U;}
static void clear_errors(void) {N->NVMCTRL_STATUS=0x1CU;N->NVMCTRL_INTFLAG=ERR_FLAGS;}
static uint32_t payload(unsigned id,unsigned word) {return 0x59A6C317U^(word*0x01030507U)^(id<<8);}
static void fill(unsigned id)
{for(unsigned w=0;w<16;w++)*(volatile uint32_t*)(row()+4U*w)=payload(id,w);}
static unsigned data_errors(unsigned id,unsigned programmed)
{
    unsigned bad=0;
    for(unsigned w=0;w<64;w++)bad+=*(volatile uint32_t*)(row()+4U*w)!=
        (programmed && w<16?payload(id,w):0xFFFFFFFFU);
    return bad;
}
static void decimal(const char *name,unsigned value)
{console_puts(" ");console_puts(name);console_puts("=");console_put_dec(value);}
int main(void)
{
    sys_initialize();console_puts("PP nvmbusy: " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID)stop("nvmbusy: exact device/revision mismatch");
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    if(__get_CONTROL() || __get_IPSR() || N->NVMCTRL_ECCCTRL || N->NVMCTRL_FLTCTRL || N->NVMCTRL_INTENSET ||
       !(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk))stop("nvmbusy: preconditions");
    uint32_t ctr=N->NVMCTRL_CTRLB;
    N->NVMCTRL_CTRLB=(ctr&~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(1)|NVMCTRL_CTRLB_MANW_Msk;
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    unsigned id=0,all_bad=0;
    for(main_array=0;main_array<2;main_array++) {
        for(unsigned op=0;op<2;op++)for(unsigned second=0;second<4;second++)
        for(unsigned clear=0;clear<2;clear++)for(unsigned late=0;late<2;late++) {
            if(!(N->NVMCTRL_CTRLB&NVMCTRL_CTRLB_MANW_Msk))stop("nvmbusy: manual-write guard");
            clear_errors();address();command(main_array?2U:0x1AU);command(0x44U);
            fill(id);address();
            if(!op) {command(main_array?4U:0x1CU);address();}
            unsigned primary=main_array?(op?4U:2U):(op?0x1CU:0x1AU);
            unsigned secondary=second==1?0xA544U:second==2?0x0044U:0xA503U;
            /* The source allowlist is resolved before flash becomes busy. */
            uint32_t at=N->NVMCTRL_ADDR*2U;
            if(!(main_array?((primary==2U || primary==4U) && at>=MAIN_ROW && at<MAIN_ROW+64U):
                             ((primary==0x1AU || primary==0x1CU) && at<64U)) ||
               (secondary!=0xA544U && secondary!=0x0044U && secondary!=0xA503U))stop("nvmbusy: refused overlap command");
            clear_errors();overlap(primary,secondary,second!=0,clear,late?192U:0U,&observed);
            unsigned bad=!!(observed.cells[0][FLAGS]&NVMCTRL_INTFLAG_READY_Msk) ||
                         !!(observed.cells[1][FLAGS]&NVMCTRL_INTFLAG_READY_Msk) ||
                         !(observed.cells[4][FLAGS]&NVMCTRL_INTFLAG_READY_Msk) || observed.injected!=(second!=0);
            bad+=data_errors(id,op);
            clear_errors();address();command(0x44U);
            bad+=(N->NVMCTRL_STATUS&0x1EU)!=0 || N->NVMCTRL_INTFLAG!=NVMCTRL_INTFLAG_READY_Msk ||
                N->NVMCTRL_PBLDATA0!=0xFFFFFFFFU || N->NVMCTRL_PBLDATA1!=0xFFFFFFFFU ||
                N->NVMCTRL_ECCCTRL || N->NVMCTRL_FLTCTRL || N->NVMCTRL_INTENSET;
            console_puts("busy-group");decimal("id",id);decimal("array",main_array);decimal("op",op);decimal("second",second);
            decimal("clear",clear);decimal("delay",late?192U:0U);decimal("injected",observed.injected);decimal("controls",bad);
            console_puts("\r\nbusy-data ");
            for(unsigned stage=0;stage<5;stage++)for(unsigned field=0;field<FIELDS;field++)console_put_hex(observed.cells[stage][field],8);
            console_puts("\r\n");all_bad+=bad;id++;
        }
        clear_errors();address();command(main_array?2U:0x1AU);command(0x44U);all_bad+=data_errors(0,0);
    }
    clear_errors();N->NVMCTRL_CTRLB=ctr;
    all_bad+=N->NVMCTRL_CTRLB!=ctr || N->NVMCTRL_ECCCTRL || N->NVMCTRL_FLTCTRL || N->NVMCTRL_INTENSET || nvmbusy_timeout;
    put_checked("data-recovery-restore-errors",all_bad,0,4);put_checked("observations",id,64,4);console_puts("\r\n");
    console_puts("nvmbusy: 64 overlap observations complete; original data and recovery checked\r\n");test_exit();
}
