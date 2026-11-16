/* C0 checked arithmetic/access subset; timing, clock/sleep/reset and
 * invalid IOBUS SQRNUM-while-busy side effects remain separate work. */
#include "divas_helpers.h"
static uint32_t random_state=0x3A9107C5U;
static uint32_t random_word(void)
{random_state=random_state*1664525U+1013904223U;return random_state;}
/* Independent bitwise oracle: never use the accelerator or C division. */
static void divide_reference(uint32_t a,uint32_t b,unsigned sign,uint32_t *q,uint32_t *r)
{
    if(!b){*q=0;*r=a;return;}
    unsigned an=sign&&(a>>31),bn=sign&&(b>>31);
    uint32_t aa=an?0U-a:a,bb=bn?0U-b:b,qq=0;uint64_t rr=0;
    for(int bit=31;bit>=0;bit--){rr=(rr<<1)|((aa>>bit)&1U);if(rr>=bb){rr-=bb;qq|=1U<<bit;}}
    *q=an!=bn?0U-qq:qq;*r=an?0U-(uint32_t)rr:(uint32_t)rr;
}
/* Binary search differs from the model's digit-at-a-time square root. */
static uint32_t sqrt_reference(uint32_t n)
{
    uint32_t lo=0,hi=65536;
    while(hi-lo>1){uint32_t mid=lo+(hi-lo)/2;if((uint64_t)mid*mid<=n)lo=mid;else hi=mid;}
    return lo;
}
static void vectors(unsigned bus)
{
    divas_registers_t *d=bus?I:A;unsigned bad=0;
    static const uint32_t aa[]={0,0,100,0xFFFFFFFFU,0x80000000U,0x80000000U,0xFFFFFF9CU,100};
    static const uint32_t bb[]={0,7,3,3,0xFFFFFFFFU,1,7,0xFFFFFFF9U};
    for(unsigned sign=0;sign<2;sign++)for(unsigned dlz=0;dlz<2;dlz++)for(unsigned j=0;j<96;j++) {
        uint32_t a=j<8?aa[j]:random_word(),b=j<8?bb[j]:random_word(),q,r;
        divide_reference(a,b,sign,&q,&r);
        d->DIVAS_CTRLA=sign|(dlz<<1);d->DIVAS_STATUS=DIVAS_STATUS_DBZ_Msk;
        d->DIVAS_DIVIDEND=a;d->DIVAS_DIVISOR=b;wait_ready(d);
        unsigned mismatch=d->DIVAS_RESULT!=q || d->DIVAS_REM!=r ||
            d->DIVAS_DIVIDEND!=a || d->DIVAS_DIVISOR!=b || d->DIVAS_SQRNUM!=b ||
            d->DIVAS_STATUS!=(b?0:DIVAS_STATUS_DBZ_Msk);
        if(mismatch&&!bad){console_puts("first-divergence");put_field("a",a,8);put_field("b",b,8);put_field("expected-q",q,8);put_field("actual-q",d->DIVAS_RESULT,8);put_field("expected-r",r,8);put_field("actual-r",d->DIVAS_REM,8);console_puts("\r\n");}
        bad+=mismatch;
    }
    console_puts("divide");put_field("io",bus,1);put_checked("vectors",384,384,4);put_checked("errors",bad,0,4);end_line();
    bad=0;
    static const uint32_t roots[]={0,1,2,3,4,80,81,82,0xFFFF0000U,0xFFFFFFFFU};
    for(unsigned sign=0;sign<2;sign++)for(unsigned j=0;j<96;j++) {
        uint32_t n=j<10?roots[j]:random_word(),q=sqrt_reference(n);
        d->DIVAS_CTRLA=sign;d->DIVAS_STATUS=DIVAS_STATUS_DBZ_Msk;d->DIVAS_SQRNUM=n;wait_ready(d);
        bad+=d->DIVAS_RESULT!=q || d->DIVAS_REM!=n-q*q || d->DIVAS_DIVISOR!=n || d->DIVAS_SQRNUM!=n;
    }
    console_puts("sqrt");put_field("io",bus,1);put_checked("vectors",192,192,4);put_checked("errors",bad,0,4);end_line();
}
static void accesses(unsigned bus)
{
    divas_registers_t *d=bus?I:A;unsigned bad=0;
    console_puts("control");put_field("io",bus,1);d->DIVAS_CTRLA=0xFF;put_checked("ctrl-mask",d->DIVAS_CTRLA,3,2);end_line();d->DIVAS_CTRLA=0;
    for(unsigned lane=0;lane<4;lane++) {
        d->DIVAS_DIVIDEND=0x12345678U;d->DIVAS_DIVISOR=0x1000U;wait_ready(d);
        uint32_t expected;
        if(lane==0){*(volatile uint8_t*)&d->DIVAS_DIVIDEND=0x81;expected=0x12345681U;}
        else if(lane==1){store16(&d->DIVAS_DIVIDEND,0x8001);expected=0x12348001U;}
        else if(lane==2){*((volatile uint8_t*)&d->DIVAS_DIVIDEND+3)=0xFE;expected=0xFE345678U;}
        else {store16((volatile uint8_t*)&d->DIVAS_DIVIDEND+2,0xBEEF);expected=0xBEEF5678U;}
        *(volatile uint8_t*)&d->DIVAS_DIVISOR=3;wait_ready(d);
        uint32_t q,r;divide_reference(expected,0x1003,0,&q,&r);
        bad+=d->DIVAS_DIVIDEND!=expected || d->DIVAS_DIVISOR!=0x1003 || d->DIVAS_SQRNUM!=0x1003 || d->DIVAS_RESULT!=q || d->DIVAS_REM!=r;
    }
    console_puts("lanes");put_field("io",bus,1);put_checked("errors",bad,0,2);end_line();
    d->DIVAS_DIVIDEND=0xA5A5U;d->DIVAS_DIVISOR=0;wait_ready(d);
    console_puts("dbz");put_field("io",bus,1);put_checked("set",d->DIVAS_STATUS,2,2);
    d->DIVAS_STATUS=0;put_checked("write0",d->DIVAS_STATUS,2,2);
    d->DIVAS_DIVISOR=7;wait_ready(d);put_checked("sticky",d->DIVAS_STATUS,2,2);
    d->DIVAS_STATUS=2;put_checked("write1",d->DIVAS_STATUS,0,2);end_line();
    uint32_t q=d->DIVAS_RESULT,r=d->DIVAS_REM;
    __asm volatile("str %1,[%0]"::"l"(&d->DIVAS_RESULT),"l"(0x87654321U):"memory");
    __asm volatile("str %1,[%0]"::"l"(&d->DIVAS_REM),"l"(0x87654321U):"memory");
    console_puts("readonly");put_field("io",bus,1);put_checked("result",d->DIVAS_RESULT,q,8);put_checked("rem",d->DIVAS_REM,r,8);end_line();
}
static void bus_behavior(unsigned bus)
{
    divas_registers_t *d=bus?I:A;uint32_t out[9];d->DIVAS_CTRLA=2;d->DIVAS_STATUS=2;
    trace(out,d,0xFFFFFFFFU,3);wait_ready(d);
    console_puts("busy-view");put_field("io",bus,1);put_checked("first-busy",out[0]&1U,bus,1);put_checked("result",d->DIVAS_RESULT,0x55555555U,8);end_line();
    for(unsigned which=0;which<5;which++) {
        /* The invalid IOBUS SQRNUM request has separate unresolved side effects. */
        if(bus&&which==2)continue;
        d->DIVAS_CTRLA=2;faults=0;expected_fault=1;
        if(which==3)clobber_ctrl(d);else clobber(d,which==0?8:which==1?12:which==2?24:16,7);
        expected_fault=0;wait_ready(d);
        console_puts("protected");put_field("io",bus,1);put_field("which",which,1);
        put_checked("faults",faults,bus||which==4?0:1,1);put_checked("ctrl",d->DIVAS_CTRLA,2,2);
        put_checked("dividend",d->DIVAS_DIVIDEND,0xFFFFFFFFU,8);put_checked("divisor",d->DIVAS_DIVISOR,3,8);put_checked("result",d->DIVAS_RESULT,0x55555555U,8);end_line();
    }
}
int main(void)
{
    sys_initialize();console_puts("PP divas: " BOARD_BANNER "\r\n");
    put_checked("did",DSU_REGS->DSU_DID,0x11060202U,8);end_line();if(DSU_REGS->DSU_DID!=0x11060202U)test_exit();
    console_puts("reset");put_checked("ctrl",A->DIVAS_CTRLA,0,2);put_checked("status",A->DIVAS_STATUS,0,2);
    put_checked("dividend",A->DIVAS_DIVIDEND,0,8);put_checked("divisor",A->DIVAS_DIVISOR,0,8);put_checked("result",A->DIVAS_RESULT,0,8);put_checked("rem",A->DIVAS_REM,0,8);put_checked("sqr",A->DIVAS_SQRNUM,0,8);end_line();
    for(unsigned bus=0;bus<2;bus++){vectors(bus);accesses(bus);bus_behavior(bus);}
    test_exit();
}
