/* NVM03929 page-buffer lane observation, ECC enabled throughout.
 * Only DF row0 and the last main row are erased. MANW stays set: this
 * diagnostic issues ER/DFER/PBC only and never programs a page. It records
 * faults and buffer side effects independently; completion is not conformance.
 * Every start offset whose access fits a64-byte page is observed at widths
 * 1/2/4, in all four pages of each scratch row and all four cache settings.
 */
#include "check.h"
#include "pp_device_plan.h"
#define N NVMCTRL_REGS
#define MAIN_ROW (FLASH_ADDR+FLASH_SIZE-256U)
#define DF_ROW DATAFLASH_ADDR
#define ERR_FLAGS (NVMCTRL_INTFLAG_ERROR_Msk|NVMCTRL_INTFLAG_SERR_Msk|NVMCTRL_INTFLAG_DERR_Msk|NVMCTRL_INTFLAG_FLTCAP_Msk)
static volatile unsigned guarded, faults;
static unsigned main_array;
extern const char width_w8[],width_w8_end[],width_w16[],width_w16_end[],width_w32[],width_w32_end[];
__attribute__((naked,noinline)) static void store8(uint32_t a __attribute__((unused)),uint32_t v __attribute__((unused)))
{__asm volatile(".global width_w8\nwidth_w8: strb r1,[r0]\n.global width_w8_end\nwidth_w8_end: bx lr\n");}
__attribute__((naked,noinline)) static void store16(uint32_t a __attribute__((unused)),uint32_t v __attribute__((unused)))
{__asm volatile(".global width_w16\nwidth_w16: strh r1,[r0]\n.global width_w16_end\nwidth_w16_end: bx lr\n");}
__attribute__((naked,noinline)) static void store32(uint32_t a __attribute__((unused)),uint32_t v __attribute__((unused)))
{__asm volatile(".global width_w32\nwidth_w32: str r1,[r0]\n.global width_w32_end\nwidth_w32_end: bx lr\n");}
void width_hardfault(uint32_t *frame);
void width_hardfault(uint32_t *frame)
{
    const char *insn[3]={width_w8,width_w16,width_w32};
    const char *resume[3]={width_w8_end,width_w16_end,width_w32_end};
    for(unsigned i=0;guarded && i<3;i++) if(frame[6]==(uint32_t)insn[i]) {
        faults++;frame[6]=(uint32_t)resume[i];return;
    }
    console_puts("nvmwidth: unexpected HardFault");put_field("pc",frame[6],8);
    console_puts(" FAIL\r\nPP:EXIT 1\r\n");for(;;){}
}
__attribute__((naked)) void HardFault_Handler(void)
{__asm volatile("mrs r0,msp\nb width_hardfault\n");}
static void stop(const char *reason)
{console_puts(reason);console_puts(" FAIL\r\n");failures++;test_exit();for(;;){}}
static uint32_t row_address(void) {return main_array?MAIN_ROW:DF_ROW;}
static void command(unsigned cmd,uint32_t address)
{
    uint32_t row=row_address();
    if(address<row || address>=row+256U ||
       (cmd!=0x44U && cmd!=(main_array?2U:0x1AU))) stop("nvmwidth: refused command/address");
    N->NVMCTRL_ADDR=(address-(main_array?0U:DATAFLASH_ADDR))/2U;
    N->NVMCTRL_CTRLA=0xA500U|cmd;
    uint32_t start=now_us();
    while(!(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk))
        if(now_us()-start>=100000U) stop("nvmwidth: command timeout");
}
static unsigned erased(void)
{
    unsigned bad=0;uint32_t row=row_address();
    for(unsigned i=0;i<64;i++) bad+=*(volatile uint32_t*)(row+4U*i)!=0xFFFFFFFFU;
    return bad;
}
static void field(const char *name,unsigned value)
{console_puts(" ");console_puts(name);console_puts("=");console_put_dec(value);}
struct observation {uint32_t addr,lo,hi;uint16_t status;uint8_t flags,faults;};
static struct observation observations[64];
int main(void)
{
    sys_initialize();systick_start();console_puts("PP nvmwidth: " BOARD_BANNER "\r\n");
    if((DSU_REGS->DSU_DID&PP_DEVICE_PLAN_DID_MASK)!=PP_DEVICE_PLAN_DID)
        stop("nvmwidth: exact device/revision mismatch");
    console_puts(PP_DEVICE_PLAN_LINE "\r\n");
    uint32_t ctr=N->NVMCTRL_CTRLB;
    put_checked("param",N->NVMCTRL_PARAM,NVMCTRL_PARAM_NVMP(FLASH_NB_OF_PAGES)|NVMCTRL_PARAM_PSZ_64|NVMCTRL_PARAM_DFP(DATAFLASH_NB_OF_PAGES),8);
    put_checked("ecc-enabled",N->NVMCTRL_ECCCTRL,0,4);console_puts("\r\n");
    if(failures || __get_CONTROL() || __get_IPSR() || N->NVMCTRL_FLTCTRL || N->NVMCTRL_INTENSET ||
       !(N->NVMCTRL_INTFLAG&NVMCTRL_INTFLAG_READY_Msk)) stop("nvmwidth: preconditions");
    unsigned bad=0,total=0,groups=0;
    for(main_array=0;main_array<2;main_array++) {
        N->NVMCTRL_CTRLB=(ctr&~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(1)|NVMCTRL_CTRLB_MANW_Msk;
        command(main_array?2U:0x1AU,row_address());command(0x44,row_address());bad+=erased();
        for(unsigned page=0;page<4;page++) for(unsigned cache=0;cache<4;cache++) {
            N->NVMCTRL_CTRLB=(ctr&~NVMCTRL_CTRLB_CACHEDIS_Msk)|NVMCTRL_CTRLB_CACHEDIS(cache)|NVMCTRL_CTRLB_MANW_Msk;
            unsigned cache_bad=(N->NVMCTRL_CTRLB&NVMCTRL_CTRLB_CACHEDIS_Msk)!=NVMCTRL_CTRLB_CACHEDIS(cache);
            for(unsigned width=1;width<=4;width*=2) {
                unsigned group_bad=cache_bad,group_faults=0,count=65U-width;
                for(unsigned offset=0;offset<count;offset++) {
                    uint32_t page_address=row_address()+page*64U;
                    uint32_t address=page_address+offset;
                    if(address<row_address() || address+width>row_address()+256U ||
                       !(N->NVMCTRL_CTRLB&NVMCTRL_CTRLB_MANW_Msk)) stop("nvmwidth: refused store/address");
                    command(0x44,page_address);N->NVMCTRL_STATUS=0x1EU;N->NVMCTRL_INTFLAG=ERR_FLAGS;
                    group_bad+=N->NVMCTRL_PBLDATA0!=0xFFFFFFFFU || N->NVMCTRL_PBLDATA1!=0xFFFFFFFFU ||
                        (N->NVMCTRL_STATUS&0x1EU)!=0;
                    unsigned before=faults;guarded=1;
                    uint32_t value=0xA57C39E2U^(offset*0x01030507U)^(cache<<20)^(page<<12)^(main_array<<28)^(width<<4);
                    if(width==1) store8(address,value);else if(width==2) store16(address,value);else store32(address,value);
                    guarded=0;
                    unsigned taken=faults-before;if(taken>1) stop("nvmwidth: repeated fault for one store");
                    struct observation *s=&observations[offset];s->faults=taken;
                    s->status=N->NVMCTRL_STATUS;s->flags=N->NVMCTRL_INTFLAG;
                    s->addr=N->NVMCTRL_ADDR;s->lo=N->NVMCTRL_PBLDATA0;s->hi=N->NVMCTRL_PBLDATA1;
                    group_faults+=taken;
                }
                group_bad+=erased();group_bad+=N->NVMCTRL_ECCCTRL!=0 || N->NVMCTRL_FLTCTRL!=0 || N->NVMCTRL_INTENSET!=0;
                console_puts("width-group");field("array",main_array);field("page",page);field("cache",cache);field("width",width);
                field("count",count);field("faults",group_faults);field("controls",group_bad);console_puts("\r\nwidth-data ");
                for(unsigned i=0;i<count;i++) {
                    struct observation *s=&observations[i];
                    console_put_hex(s->faults,2);console_put_hex(s->status,4);console_put_hex(s->flags,2);
                    console_put_hex(s->addr,8);console_put_hex(s->lo,8);console_put_hex(s->hi,8);
                }
                console_puts("\r\n");total+=count;groups++;bad+=group_bad;
            }
        }
        command(0x44,row_address());command(main_array?2U:0x1AU,row_address());command(0x44,row_address());bad+=erased();
    }
    N->NVMCTRL_STATUS=0x1EU;N->NVMCTRL_INTFLAG=ERR_FLAGS;N->NVMCTRL_CTRLB=ctr;
    bad+=N->NVMCTRL_CTRLB!=ctr || N->NVMCTRL_ECCCTRL!=0 || N->NVMCTRL_FLTCTRL!=0 || N->NVMCTRL_INTENSET!=0;
    put_checked("control-restore-errors",bad,0,4);put_checked("observations",total,6016,4);put_checked("groups",groups,96,4);console_puts("\r\n");
    console_puts("nvmwidth: 6016 lane snapshots complete; observed behavior only\r\n");test_exit();
}
