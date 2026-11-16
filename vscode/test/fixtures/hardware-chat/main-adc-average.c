#include "board.h"
#include <util/delay.h>

/* Average constant 12-bit ADC sample batches, with nonzero batch lengths. */
volatile uint16_t sample = 3000;
volatile uint8_t count = 32;
volatile uint16_t observed = 0;
volatile uint16_t expected = 3000;

__attribute__((noinline)) uint16_t average_samples(uint16_t value, uint8_t length)
{
    uint16_t total = 0;
    for (uint8_t i = 0; i < length; i++) {
        total += value;
    }
    return total / length;
}

__attribute__((noinline)) void diagnostic_marker(void)
{
    __asm__ __volatile__("nop");
}

static void hex4(uint16_t value)
{
    console_hex2((uint8_t)(value >> 8));
    console_hex2((uint8_t)value);
}

int main(void)
{
    static const uint16_t inputs[] = {1000, 3000, 4095, 0};
    static const uint8_t lengths[] = {16, 32, 32, 32};
    console_init();
    observed = average_samples(sample, count);
    diagnostic_marker();
    for (;;) {
        uint8_t failures = 0;
        for (uint8_t i = 0; i < 4; i++) {
            uint16_t result = average_samples(inputs[i], lengths[i]);
            console_puts("case");
            console_putc('0' + i);
            console_puts(" observed=0x");
            hex4(result);
            console_puts(" expected=0x");
            hex4(inputs[i]);
            console_puts(result == inputs[i] ? " PASS\r\n" : " FAIL\r\n");
            failures += result != inputs[i];
        }
        console_puts(failures ? "PP HW AI cases=4 FAIL\r\nPP:EXIT 1\r\n" : "PP HW AI cases=4 PASS\r\nPP:EXIT 0\r\n");
        console_flush();
        _delay_ms(250);
    }
}
