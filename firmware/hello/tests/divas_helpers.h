/* C0 DIVAS observation: bus aliases, access widths, BUSY and protection.
 * No flash, security, lock or power-state writes. */
#include "check.h"
#define A DIVAS_REGS
#define I DIVAS_IOBUS_REGS
static volatile unsigned faults,expected_fault;
extern const char divas_store[],divas_store_done[],divas_ctrl_store[],divas_ctrl_store_done[];
void hardfault_c(uint32_t *frame);
void hardfault_c(uint32_t *frame)
{
    if(expected_fault && frame[6]==(uint32_t)divas_store) frame[6]=(uint32_t)divas_store_done;
    else if(expected_fault && frame[6]==(uint32_t)divas_ctrl_store) frame[6]=(uint32_t)divas_ctrl_store_done;
    else {
        console_puts("unexpected HardFault");put_field("pc",frame[6],8);console_puts(" FAIL\r\n");failures++;test_exit();
    }
    faults++;
}
__attribute__((naked)) void HardFault_Handler(void)
{__asm volatile("mrs r0,msp\n b hardfault_c\n");}
__attribute__((section(".ramfunc"),naked,noinline,long_call))
static void trace(uint32_t *out __attribute__((unused)),divas_registers_t *d __attribute__((unused)),uint32_t dividend __attribute__((unused)),uint32_t divisor __attribute__((unused)))
{
    __asm volatile("str r2,[r1,#8]\n str r3,[r1,#12]\n"
        "ldrb r2,[r1,#4]\n str r2,[r0,#0]\n"
        "ldrb r2,[r1,#4]\n str r2,[r0,#4]\n"
        "ldrb r2,[r1,#4]\n str r2,[r0,#8]\n"
        "ldrb r2,[r1,#4]\n str r2,[r0,#12]\n"
        "ldrb r2,[r1,#4]\n str r2,[r0,#16]\n"
        "ldrb r2,[r1,#4]\n str r2,[r0,#20]\n"
        "ldrb r2,[r1,#4]\n str r2,[r0,#24]\n"
        "ldrb r2,[r1,#4]\n str r2,[r0,#28]\n"
        "ldr r2,[r1,#16]\n str r2,[r0,#32]\n bx lr\n");
}
__attribute__((section(".ramfunc"),naked,noinline,long_call))
static void clobber(divas_registers_t *d __attribute__((unused)),unsigned offset __attribute__((unused)),uint32_t value __attribute__((unused)))
{
    __asm volatile(".syntax unified\n movs r3,#0\n mvns r3,r3\n str r3,[r0,#8]\n movs r3,#3\n str r3,[r0,#12]\n"
        ".global divas_store\n divas_store: str r2,[r0,r1]\n"
        ".global divas_store_done\n divas_store_done: bx lr\n");
}
__attribute__((section(".ramfunc"),naked,noinline,long_call))
static void clobber_ctrl(divas_registers_t *d __attribute__((unused)))
{
    __asm volatile(".syntax unified\n movs r3,#0\n mvns r3,r3\n str r3,[r0,#8]\n movs r3,#3\n str r3,[r0,#12]\n movs r3,#0\n"
        ".global divas_ctrl_store\n divas_ctrl_store: strb r3,[r0]\n"
        ".global divas_ctrl_store_done\n divas_ctrl_store_done: bx lr\n");
}
static void wait_ready(divas_registers_t *d)
{
    unsigned limit=10000;
    while((d->DIVAS_STATUS&DIVAS_STATUS_BUSY_Msk)&&--limit){}
    if(!limit){console_puts("DIVAS deadline FAIL\r\n");failures++;test_exit();}
}
static void store16(volatile void *address,uint16_t value)
{__asm volatile("strh %1,[%0]"::"l"(address),"l"(value):"memory");}
