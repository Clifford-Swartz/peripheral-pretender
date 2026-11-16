#include "board.h"
#include <util/delay.h>

/* Specification: scale 7 samples by a gain of 3; expected result is 21. */
volatile uint8_t samples = 7;
volatile uint8_t gain = 3;
volatile uint8_t observed = 0;
volatile uint8_t expected = 21;

__attribute__((noinline)) uint8_t scale_samples(uint8_t value, uint8_t factor)
{
    return value + factor;
}

__attribute__((noinline)) void diagnostic_marker(void)
{
    __asm__ __volatile__("nop");
}

int main(void)
{
    console_init();
    observed = scale_samples(samples, gain);
    diagnostic_marker();
    for (;;) {
        console_puts("PP HW AI observed=0x");
        console_hex2(observed);
        console_puts(" expected=0x");
        console_hex2(expected);
        console_puts(observed == expected ? " PASS\r\nPP:EXIT 0\r\n" : " FAIL\r\nPP:EXIT 1\r\n");
        console_flush();
        _delay_ms(250);
    }
}
