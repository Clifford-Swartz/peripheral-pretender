/* Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
 * Repro for docs/research/twin-vs-instruments.md finding 1: CLKCTRL.MCLKCTRLB written
 * without the CCP unlock. Silicon ignores the write (CLK_PER stays 20 MHz / 6); the twin accepts it. */
#include <avr/io.h>
#include <avr/xmega.h>
#include <stdint.h>

#define CLK_PER_HZ 20000000UL
#define BAUD_RATE 115200UL
#define USART_BAUD_VALUE ((4UL * CLK_PER_HZ + BAUD_RATE / 2UL) / BAUD_RATE)
#define TIMER_TICK_HZ 200UL

static void uart_putc(char c)
{
    while ((USART1.STATUS & USART_DREIF_bm) == 0U) {
    }
    USART1.TXDATAL = (uint8_t)c;
}

static void uart_puts(const char *text)
{
    while (*text != '\0') {
        uart_putc(*text++);
    }
}

static void print_hello(uint32_t number)
{
    char digits[10];
    uint8_t count = 0;

    do {
        digits[count++] = (char)('0' + number % 10UL);
        number /= 10UL;
    } while (number != 0UL);

    uart_puts("hello ");
    while (count != 0U) {
        uart_putc(digits[--count]);
    }
    uart_puts("\r\n");
}

int main(void)
{
    uint32_t number = 0;
    uint8_t ticks = 0;

    /* Requires factory FUSE.OSCCFG.OSCHFFRQ = 0 (20 MHz OSCHF). */
    _PROTECTED_WRITE(CLKCTRL.MCLKCTRLA, CLKCTRL_CLKSEL_OSCHF_gc);
    CLKCTRL.MCLKCTRLB = 0x00; /* planted bug: not CCP-protected */

    /* DS50003494A, p. 27: LED0 = PB3, active-low. */
    PORTB.OUTCLR = PIN3_bm;
    PORTB.DIRSET = PIN3_bm;

    /* Kit VCOM: USART1 TX on PC0, RX on PC1 (Table 4-3, p. 27). */
    PORTMUX.USARTROUTEA = PORTMUX_USART1_DEFAULT_gc;
    PORTC.OUTSET = PIN0_bm;
    PORTC.DIRSET = PIN0_bm;
    PORTC.DIRCLR = PIN1_bm;
    USART1.BAUD = (uint16_t)USART_BAUD_VALUE;
    USART1.CTRLC = USART_CMODE_ASYNCHRONOUS_gc | USART_PMODE_DISABLED_gc
                 | USART_SBMODE_1BIT_gc | USART_CHSIZE_8BIT_gc;
    USART1.CTRLB = USART_TXEN_bm | USART_RXMODE_NORMAL_gc;

    print_hello(number++);

    /* 5 ms periodic tick; even the longest hello line takes less than 5 ms. */
    TCB0.CTRLB = TCB_CNTMODE_INT_gc;
    TCB0.CCMP = (uint16_t)(CLK_PER_HZ / 2UL / TIMER_TICK_HZ - 1UL);
    TCB0.INTFLAGS = TCB_CAPT_bm;
    TCB0.CTRLA = TCB_CLKSEL_DIV2_gc | TCB_ENABLE_bm;

    for (;;) {
        while ((TCB0.INTFLAGS & TCB_CAPT_bm) == 0U) {
        }
        TCB0.INTFLAGS = TCB_CAPT_bm;
        ++ticks;
        if (ticks == 100U || ticks == 200U) {
            PORTB.OUTTGL = PIN3_bm;
        }
        if (ticks == 200U) {
            ticks = 0;
            print_hello(number++);
        }
    }
}
