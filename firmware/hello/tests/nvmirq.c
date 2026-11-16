/* Exact C0 READY/ERROR mask and NVIC-pending boundaries. DS60001632H26.6.4-6.
 * Only DF row0 and last-main-row ER/WP plus PBC. No security/lock/UserRow.
 * MANW=1, caches disabled, ECC/fault injection unchanged and off.
 * Busy path, handler and literal pools stay in SRAM; timeout stays there too.
 */
#include "check.h"
#include "pp_device_plan.h"
#define N NVMCTRL_REGS
#define MAIN_ROW (FLASH_ADDR+FLASH_SIZE-256U)
#define DF_ROW DATAFLASH_ADDR
#define RAM __attribute__((section(".ramfunc"),noinline,long_call))
#define LIMIT 4800000U
#define IRQBIT (1U<<NVMCTRL_IRQn)
#define ERR_FLAGS (NVMCTRL_INTFLAG_ERROR_Msk|NVMCTRL_INTFLAG_SERR_Msk|NVMCTRL_INTFLAG_DERR_Msk|NVMCTRL_INTFLAG_FLTCAP_Msk)
#define ELAPSED(start) (((start)-SysTick->VAL)&0xFFFFFFU)
enum {FLAGS,STATUS,ENSET,ENCLR,PENDING,HITS,FIELDS};
struct sample {uint32_t cells[7][FIELDS],events[2][3];unsigned early;};
static struct sample observed;
static uint32_t vectors[48] __attribute__((aligned(512)));
static volatile unsigned hits,events[2][3];
volatile unsigned nvmirq_timeout;
static unsigned main_array;
#define SNAPSHOT(v) do { \
    (v)[FLAGS]=N->NVMCTRL_INTFLAG;(v)[STATUS]=N->NVMCTRL_STATUS; \
    (v)[ENSET]=N->NVMCTRL_INTENSET;(v)[ENCLR]=N->NVMCTRL_INTENCLR; \
    (v)[PENDING]=!!(NVIC->ISPR[0]&IRQBIT);(v)[HITS]=hits; \
} while(0)
RAM void NVMCTRL_Handler(void)
{
    unsigned index=hits;
    if(index<2) {
        events[index][0]=N->NVMCTRL_INTFLAG;
        events[index][1]=N->NVMCTRL_INTENSET;
        events[index][2]=__get_IPSR();
    }
    N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_Msk;
    NVIC->ICPR[0]=IRQBIT;__DSB();__ISB();hits=index+1;
}
RAM static void plain(unsigned cmd)
{
    uint32_t start=SysTick->VAL;N->NVMCTRL_CTRLA=0xA500U|cmd;
    while(!(N->NVMCTRL_INTFLAG&1U))if(ELAPSED(start)>=LIMIT) {
        nvmirq_timeout=1;for(;;)__NOP();
    }
}
RAM static void exercise(unsigned primary,unsigned sequence,struct sample *s)
{
    uint32_t start=SysTick->VAL;N->NVMCTRL_CTRLA=0xA500U|primary;
    SNAPSHOT(s->cells[0]);
    if(sequence!=0 && sequence!=2)N->NVMCTRL_INTENSET=2;
    N->NVMCTRL_CTRLA=0xA544U;__DSB();__ISB();
    SNAPSHOT(s->cells[1]);
    if(sequence==2)N->NVMCTRL_INTENSET=2;
    if(sequence==3 || sequence==4) {N->NVMCTRL_INTFLAG=2;N->NVMCTRL_STATUS=4;}
    if(sequence>=5)N->NVMCTRL_INTENCLR=2;
    if(sequence==4 || sequence==6 || sequence==7)NVIC->ICPR[0]=IRQBIT;
    if(sequence==7)N->NVMCTRL_INTENSET=2;
    __DSB();__ISB();SNAPSHOT(s->cells[2]);
    unsigned expected=sequence!=0 && sequence!=4 && sequence!=6;
    __enable_irq();
    if(expected)while(!hits && ELAPSED(start)<LIMIT) {}
    uint32_t settle=SysTick->VAL;while(ELAPSED(settle)<256U) {}
    __disable_irq();s->early=hits;SNAPSHOT(s->cells[3]);
    while(!(N->NVMCTRL_INTFLAG&1U))if(ELAPSED(start)>=LIMIT) {
        nvmirq_timeout=2;for(;;)__NOP();
    }
    SNAPSHOT(s->cells[4]);
    N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_Msk;
    N->NVMCTRL_INTFLAG=2;N->NVMCTRL_STATUS=4;NVIC->ICPR[0]=IRQBIT;
    N->NVMCTRL_INTENSET=1;__DSB();__ISB();SNAPSHOT(s->cells[5]);
    start=SysTick->VAL;__enable_irq();
    while(hits<=s->early && ELAPSED(start)<LIMIT) {}
    settle=SysTick->VAL;while(ELAPSED(settle)<256U) {}
    __disable_irq();SNAPSHOT(s->cells[6]);
    for(unsigned i=0;i<2;i++)for(unsigned f=0;f<3;f++)s->events[i][f]=events[i][f];
    N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_Msk;NVIC->ICPR[0]=IRQBIT;
}
static void stop(const char *why)
{console_puts(why);console_puts(" FAIL\r\n");failures++;test_exit();}
static uint32_t row(void) {return main_array?MAIN_ROW:DF_ROW;}
static void address(void) {N->NVMCTRL_ADDR=(row()-(main_array?0U:DATAFLASH_ADDR))/2U;}
static void command(unsigned cmd)
{
    uint32_t addr=N->NVMCTRL_ADDR*2U;
    if(cmd!=0x44U && !(main_array?(cmd==2U || cmd==4U) && addr>=MAIN_ROW && addr<MAIN_ROW+64U:
                                 (cmd==0x1AU || cmd==0x1CU) && addr<64U))stop("nvmirq: refused command/address");
    plain(cmd);
}
static void clear_errors(void)
{N->NVMCTRL_STATUS=0x1CU;N->NVMCTRL_INTFLAG=ERR_FLAGS;}
static uint32_t payload(unsigned id,unsigned w) {return 0x6A35C917U^(w*0x01030507U)^(id<<8);}
static void fill(unsigned id)
{for(unsigned w=0;w<16;w++)*(volatile uint32_t*)(row()+4U*w)=payload(id,w);}
static unsigned data_errors(unsigned id,unsigned programmed)
{
    unsigned bad=0;
    for(unsigned w=0;w<64;w++)bad+=*(volatile uint32_t*)(row()+4U*w)!=
        (programmed && w<16?payload(id,w):0xFFFFFFFFU);
    return bad;
}
static unsigned state_errors(unsigned sequence,const struct sample *s)
{
    unsigned early=sequence!=0 && sequence!=4 && sequence!=6;
    unsigned error=sequence!=3 && sequence!=4,bad=0;
    unsigned before=sequence!=0 && sequence!=2?2U:0U;
    unsigned armed=sequence==1 || sequence==2 || sequence==3 || sequence==4 || sequence==7?2U:0U;
    for(unsigned stage=0;stage<7;stage++) {
        unsigned flags=stage==0?0U:stage==1?2U:stage<4?2U*error:stage==4?1U+2U*error:1U;
        unsigned status=stage==0 || stage>=5?0U:stage==1?4U:4U*error;
        unsigned enabled=stage==0 || stage==6?0U:stage==1?before:stage==2?armed:
                         stage==5?1U:sequence==4?2U:0U;
        unsigned pending=stage==1?!!before:stage==2?early:stage==5?1U:0U;
        unsigned count=stage<3?0U:early+(stage==6);
        bad+=s->cells[stage][FLAGS]!=flags || s->cells[stage][STATUS]!=status ||
             s->cells[stage][ENSET]!=enabled || s->cells[stage][ENCLR]!=enabled ||
             s->cells[stage][PENDING]!=pending || s->cells[stage][HITS]!=count;
    }
    for(unsigned index=0;index<2;index++) {
        unsigned flags=early?(index?1U:2U*error):(index?0U:1U);
        unsigned enabled=early?(index?1U:armed):(index?0U:1U);
        unsigned ipsr=early || index==0?22U:0U;
        bad+=s->events[index][0]!=flags || s->events[index][1]!=enabled || s->events[index][2]!=ipsr;
    }
    return bad;
}
static void decimal(const char *name,unsigned value)
{console_puts(" ");console_puts(name);console_puts("=");console_put_dec(value);}
int main(void)
{
    sys_initialize();console_puts("PP nvmirq: " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID)stop("nvmirq: exact identity mismatch");
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    uint32_t mask=__get_PRIMASK(),vtor=SCB->VTOR,enable=NVIC->ISER[0],priority=NVIC_GetPriority(NVMCTRL_IRQn);
    if(mask || __get_CONTROL() || __get_IPSR() || NVIC->ISPR[0] || N->NVMCTRL_INTENSET ||
       vtor>FLASH_ADDR+FLASH_SIZE-sizeof(vectors) || N->NVMCTRL_ECCCTRL || N->NVMCTRL_FLTCTRL ||
       !(N->NVMCTRL_INTFLAG&1U))stop("nvmirq: inactive core/NVM preconditions");
    __disable_irq();NVIC->ICER[0]=0xFFFFFFFFU;
    for(unsigned i=0;i<48;i++)vectors[i]=((const uint32_t*)vtor)[i];
    vectors[16+NVMCTRL_IRQn]=(uint32_t)NVMCTRL_Handler;SCB->VTOR=(uint32_t)vectors;__DSB();__ISB();
    NVIC_SetPriority(NVMCTRL_IRQn,0);NVIC->ISER[0]=IRQBIT;
    uint32_t ctr=N->NVMCTRL_CTRLB;
    N->NVMCTRL_CTRLB=(ctr&~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(1)|NVMCTRL_CTRLB_MANW_Msk;
    SysTick->CTRL=0;SysTick->LOAD=0xFFFFFFU;SysTick->VAL=0;
    SysTick->CTRL=SysTick_CTRL_CLKSOURCE_Msk|SysTick_CTRL_ENABLE_Msk;
    unsigned id=0,all_bad=0;
    for(main_array=0;main_array<2;main_array++) {
        for(unsigned op=0;op<2;op++)for(unsigned sequence=0;sequence<8;sequence++) {
            if(!(N->NVMCTRL_CTRLB&NVMCTRL_CTRLB_MANW_Msk))stop("nvmirq: manual-write guard");
            clear_errors();address();command(main_array?2U:0x1AU);command(0x44U);fill(id);address();
            if(!op) {command(main_array?4U:0x1CU);address();}
            unsigned primary=main_array?(op?4U:2U):(op?0x1CU:0x1AU);
            uint32_t at=N->NVMCTRL_ADDR*2U;
            if(!(main_array?((primary==2U || primary==4U) && at>=MAIN_ROW && at<MAIN_ROW+64U):
                             ((primary==0x1AU || primary==0x1CU) && at<64U)))stop("nvmirq: refused exercise command");
            clear_errors();hits=0;for(unsigned i=0;i<2;i++)for(unsigned f=0;f<3;f++)events[i][f]=0;
            N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_Msk;NVIC->ICPR[0]=IRQBIT;
            exercise(primary,sequence,&observed);
            unsigned expected=sequence!=0 && sequence!=4 && sequence!=6;
            unsigned bad=data_errors(id,op)+state_errors(sequence,&observed);
            bad+=observed.early!=expected || hits!=expected+1;
            bad+=!!(observed.cells[0][FLAGS]&1U) || !!(observed.cells[2][FLAGS]&1U) ||
                 !!(observed.cells[3][FLAGS]&1U) || !(observed.cells[4][FLAGS]&1U);
            for(unsigned i=0;i<hits && i<2;i++)bad+=observed.events[i][2]!=22U;
            clear_errors();address();command(0x44U);
            bad+=(N->NVMCTRL_STATUS&0x1EU)!=0 || N->NVMCTRL_INTFLAG!=1U || N->NVMCTRL_INTENSET ||
                N->NVMCTRL_PBLDATA0!=0xFFFFFFFFU || N->NVMCTRL_PBLDATA1!=0xFFFFFFFFU ||
                N->NVMCTRL_ECCCTRL || N->NVMCTRL_FLTCTRL || (NVIC->ISPR[0]&IRQBIT);
            console_puts("irq-group");decimal("id",id);decimal("array",main_array);decimal("op",op);
            decimal("sequence",sequence);decimal("early",observed.early);decimal("controls",bad);console_puts("\r\nirq-data ");
            for(unsigned s=0;s<7;s++)for(unsigned f=0;f<FIELDS;f++)console_put_hex(observed.cells[s][f],8);
            for(unsigned i=0;i<2;i++)for(unsigned f=0;f<3;f++)console_put_hex(observed.events[i][f],8);
            console_puts("\r\n");all_bad+=bad;id++;
        }
        clear_errors();address();command(main_array?2U:0x1AU);command(0x44U);all_bad+=data_errors(0,0);
    }
    clear_errors();N->NVMCTRL_CTRLB=ctr;N->NVMCTRL_INTENCLR=NVMCTRL_INTENCLR_Msk;
    NVIC->ICER[0]=0xFFFFFFFFU;NVIC->ICPR[0]=IRQBIT;SCB->VTOR=vtor;__DSB();__ISB();
    NVIC_SetPriority(NVMCTRL_IRQn,priority);NVIC->ISER[0]=enable;
    all_bad+=N->NVMCTRL_CTRLB!=ctr || N->NVMCTRL_ECCCTRL || N->NVMCTRL_FLTCTRL || N->NVMCTRL_INTENSET ||
        nvmirq_timeout || SCB->VTOR!=vtor || NVIC->ISER[0]!=enable || NVIC->ISPR[0]!=0;
    __set_PRIMASK(mask);
    put_checked("data-recovery-restore-errors",all_bad,0,4);put_checked("observations",id,32,4);console_puts("\r\n");
    console_puts("nvmirq: 32 READY/ERROR and pending-interrupt sequences complete\r\n");test_exit();
}
