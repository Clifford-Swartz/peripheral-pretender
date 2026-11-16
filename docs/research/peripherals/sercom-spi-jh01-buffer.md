# JH01 SPI receive-buffer and pending-IRQ checks

Sources: DS60001632H 31.6.2.7 and SPI CTRLA.IBON, INTFLAG and STATUS register
descriptions; exact PIC32CM5164JH01048 ATDF from DFP 1.3.221; dated C0 paired
captures. Same-pad loopback and route/VCOM limitations remain as described in
the board-qualification procedure. These checks do not qualify every SPI mode.

The test keeps NVIC delivery disabled for each probed instance. It observes
pending state, not handler execution. All results are buffered until VCOM is
restored, retaining the raw noise caused by SPI on the existing TX line.

## Buffer oracle

For 8-bit and 9-bit sizes, send three distinct characters without reading the
two-level receiver. The first two must remain in order; the third is lost.

| Mode | Before reads | After two valid reads | Error representation |
| --- | --- | --- | --- |
| IBON=0 | RXC, no BUFOVF/ERROR yet | BUFOVF, ERROR, RXC | One zero-valued in-band marker, then RXC clears |
| IBON=1 | BUFOVF, ERROR, RXC immediately | BUFOVF/ERROR remain, RXC clears | No extra marker |

BUFOVF and ERROR clear by their own W1C writes. Recreate overflow, then disable
RX with unread data. RXC and BUFOVF must clear; ERROR remains a separate latch.
After re-enable, a new 0xA5/0x1A5 reception must be fresh. Raw flags, status and
data at every phase are retained for all four cases on each of six instances.

## Reproduced model defects

The original model produced 16 buffer-check failures per instance while the
identical ELF passed silicon. Immediate mode behaved as delayed mode, and RX
disable left old queued words/markers to corrupt the next reception. The nine
pending-IRQ observations already passed on both targets.

The shared `PP_Sercom` correction implements IBON's immediate status/error path
without setting the delayed marker. A SPI RXEN 1-to-0 transition flushes queued
data and pending overflow state and clears BUFOVF. It leaves ERROR for its W1C
operation, matching the captured immediate-mode disable state. USART paths and
default delayed SPI behavior retain their existing rules.

The exact original model source, failing report/ELF, new assembly and successful
unchanged-ELF pair are retained. The MC00 legacy I2C/SPI application remains an
exact match to its physical golden capture on the corrected model. That is a
virtual regression, not new physical qualification for another board.

## Pending checks and remaining work

Each instance checks a masked baseline, DRE enabled/disabled, RXC assertion,
masking and re-enabling an already-set RXC, read-driven deassertion, TXC assertion
and W1C deassertion. NVIC pending is explicitly cleared only after the peripheral
source is deasserted or masked. The test preserves and restores the prior NVIC
enable state, peripheral registers and pad state.

Still open: actual ISR dispatch/identity and ERROR/SSL interrupt paths, DMA
requests and race cases, interleaved receive-pressure sequences, abort/reset
during a frame, SPI client/address/SS/preload/wake, external peers and bit/edge
timing, alternate muxes, broader clock/sleep/debug behavior and USART/I2C modes.
