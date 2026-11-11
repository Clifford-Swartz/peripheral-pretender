# Click boards on Renode

Renode is becoming the main engine, so every Click model pp-qemu has needs a
Renode model that shows the same thing. This is the recipe, worked on the
OLED C and Rotary R Clicks (`tests/renode/test_renode_clicks.py`), and the
list of what is left.

## How a Click is on Renode

- **The table.** `CLICK_MODELS` in `tools/pp_renode/platform.py` is pp-qemu's
  `mikrobus_clicks[]` (`hw/misc/mikrobus.c`) again: the C# model, the bus
  (`i2c`, `spi`, `uart`, `gpio`), which constructor parameter is which socket pin,
  the Click's pull resistors, other parameters. Copy the entry's facts from
  the QEMU table: it cites the Click's schematic for each resistor.
- **The wiring.** `click_entries()` turns the table into platform lines and
  monitor commands. A Click in a socket gets its pads from `socket_pads()`
  (the board's `mikrobus`, `socket_pins`, or an adapter's pin map). A
  Click's circuit wired to pads with no socket (a product board) is given
  as `{"id": ..., "pads": {mikroBUS pin: pad}, "bus": "SERCOM1"}`. Both
  forms give the same model the same pads.
- **Buses.** An I2C device implements `IPP_I2CDevice` and registers at its
  address; an SPI device implements `IPP_SpiDevice` and registers with a
  chip select number of its own (`PP_Sercom`, and the other SPI hosts as
  they gain the interface). Every SPI device on the host gets every
  character: a device with a chip select watches its own CS pad and takes
  nothing while it is high; a device without one (a 74HC595 chain) shifts
  everything, as on the wire.
- **A UART.** A module on a socket's TX and RX (a GNSS, Bluetooth or LoRa
  module) derives from `PP_UartDevice` and registers on the UART with no
  address, `ext1_gnss: Miscellaneous.PP_QuectelL86 @ sercom3`; the entry's
  bus is `uart` and the socket's UART is the board's
  `mikrobus_buses["uart"]`. See "UART Clicks" below.
- **Pads.** A model with GPIO pins derives from `PP_PadDevice`
  (`models/PP_PadDevice.cs`): `Input(pad, changed)` for a pin the device
  reads (the pad's level, whoever drives it), `Drive(pad, level)` for a pin
  it drives (0, 1, or -1 to let go), `PadTimer` for virtual-time delays.
  The platform runs `<path> Connect` once it is loaded; mark the entry
  `"pads": True`.
- **Pull resistors** on the Click are `"pulls"`: the platform drives the pad
  from outside (`sysbus.port Drive <pad> <level>`), which the MCU's own
  drive overrides. Leave out a pull on a pin the model drives itself.
- **Reset.** Renode resets a registered device with the machine. Keep the
  pins' levels across `Reset()` (the pads tell the device again), and keep
  what the bench set (a knob's position, a temperature).
- **The bench's controls and readings** are C# properties
  (`Position`, `Pressed`, `Temperature`, `Outputs`, `Frame`, `FrameGen`):
  `RenodeSession.set_click()` sets them; a test reads them over the monitor.

## Porting one

1. Read the QEMU model (`TYPE_...` in the table entry) and its header
   comment, which says what the data sheet gives and what is not modelled.
   Port it as it is: same registers, same simplifications, same comments
   about what is not checked against a physical part.
2. Write `models/PP_<Device>.cs`. Name the class after the device, not the
   Click, when other Clicks or a product board can use it (PP_Ssd1351,
   PP_Hc595); a Click that is more than one device gets a class of its own
   on top (PP_ClickRotary).
3. Add the `CLICK_MODELS` entry. If the class is not in a file of its own
   name, add it to `CLICK_FILES`.
4. Test against pp-qemu with firmware that uses the Click (the Click's
   example under `firmware/hello` or `examples/`): the same readings and
   controls at the same steps, on the dev board with the Click in a socket
   and on the bare chip with the Click wired to pads. Where the two engines
   differ, find out which one the data sheet agrees with.
5. `py -m tools.pp_renode.assembly` compiles every model into the DLL; a
   compile error shows there.

## UART Clicks

pp-qemu models a module on a UART as a chardev between the SERCOM and the
module (`TYPE_CHARDEV_...`, `CLICK_UART` in `mikrobus_clicks[]`), with a
`uart_pin` handler for its socket pins. On Renode it is a device on the
UART, as the I2C and SPI ones are on their buses
(`tests/renode/test_renode_uart_clicks.py`):

- **The two sides** (`PP_RegBlock.cs`). The module is an `IPP_UartDevice`:
  `UartReceive(character)` is QEMU's `chr_write`, `UartAcceptInput()` its
  `chr_accept_input`. The UART is an `IPP_UartHost`: `UartCanReceive()` is
  QEMU's `qemu_chr_be_can_write`, `UartSend(character)` its
  `qemu_chr_be_write`. `PP_Sercom` is a host in its USART modes (so is
  `PP_Pic32cSercom`, which derives from it); the other UART models are
  hosts once they implement the two methods and call the two others.
- **MCU to module.** The module gets each character as its frame starts,
  where the terminal gets it too (`CharReceived`): a console on the same
  UART still sees everything, as with pp-qemu's `mikrobus_uart_share()`.
- **Module to MCU.** A character takes one frame on the line at the baud
  rate the UART is set to (BAUD, the GCLK channel, the frame format;
  no time when the UART has no clock) and is then in the receive buffer.
  One character is on the line at a time; the UART tells the module when
  the next can go (the line free, room in the buffer), so nothing overruns
  while firmware does not read, as with a chardev. A character whose frame
  ends with the receiver off or full is lost. The rate is the MCU's, not
  the module's: a module set to another rate still gets through, as on
  pp-qemu.
- **`PP_UartDevice`** is the module's base: `Put(text)` queues text for the
  MCU (QEMU's `out` buffer, with its size), `Flush()` sends what the UART
  takes now, and the UART's `UartAcceptInput()` sends the rest. It is a
  `PP_PadDevice`: RESET and the other socket pins are `Input()` and
  `Drive()`, the entry has `"pads": True`. A QEMU model's own pacing timer
  (the L86's 10 bits a character) is not ported: the line paces.
- **One module on a UART.** Two UART Clicks on sockets that share a UART
  do not load (pp-qemu: "ext1 and ext2 share one UART").
- **Reset.** The board's reset leaves the module running (`Reset()` does
  nothing), as the MCU's reset leaves a QEMU chardev; the module's own
  RESET pin is what restarts it.
- **Text from the bench.** `RenodeSession.set_click()` quotes a text value
  and escapes CR, LF, the quote and the backslash for the monitor's one
  line; a text property's setter calls `PP_UartDevice.Unescape()`.
- **Commands to run with a Click** are the entry's `"setup"` (the GNSS's
  date and time are the machine's clock: `machine RealTimeClockMode
  HostTimeUTC`, pp-qemu's default `-rtc`).

Not on Renode yet: the web workspace's toggles, text inputs and monitors
for these Clicks (the phone, the network, "On the air"): the server sends
them over QMP only. Sliders (the GNSS's position) do work.

## Found on the way

- The rotary/OLED example prints `angle 0, 12, 36, 0` on Renode and
  `angle 0, 12, 24, 36, 0` on pp-qemu for the same three detents. The end
  state is the same and no encoder edge is lost: the firmware redraws once
  across two detents on Renode. The engines' virtual time per instruction
  differs; which is nearer silicon is not known.
- The UART Clicks' firmware prints the same text on both engines. What
  differs is when a reply's characters arrive: on pp-qemu the RN4871 and
  RN2903 chardevs hand a reply over as fast as firmware reads it, on Renode
  it comes a frame apart at the UART's baud rate (the frame time of
  DS60001632 30.6.2.3), as on the wire. The L86 is paced on both, by its own
  baud rate on pp-qemu and by the UART's on Renode: the same while the two
  agree.
- `CLICK_MODELS`' file map had taken the name of the SoC models' map
  (`MODEL_FILES`), so 28 boards (SAM D5x/E5x, SAM L and R34, PIC32CM
  LE/LS/GC/SG, PIC32CK, PIC32CX SG, PIC32CZ, the BZ modules) listed model
  files that do not exist. Tried on the SAM E54 Xplained Pro: it did not
  load in a Renode of its own (the tests' shared Renode has the whole
  assembly and did not show it). The Clicks' map is `CLICK_FILES` now.

## Status

Done: `thermo8`, `oledc`, `rotaryg/r/b/y`, `7seg`, `ledringr` (PP_Hc595),
`relay` (resistors only).

Done on a UART: `gnss` (PP_QuectelL86), `rn4871` (PP_Rn4871, in
PP_Rnbd451.cs with the RNBD451), `lr2` (PP_Rn2903).

| Click | QEMU device | Bus | Needs |
|---|---|---|---|
| `buttong/r/y` | click-button | gpio | a model off any bus (see below) |
| `buzz` | click-buzzer | gpio | the same; the tone is the bench's audio |
| `pot` | click-pot | gpio | an analog output on AN (the ADC's input) |
| `dcmotor` | click-dcmotor | gpio | the bench's motor model |
| `8x8g/r/y/b` | MAX7219 | spi | PP_Max7219, its 8x8 picture |
| `thumbstick` | click-thumbstick (MCP3204) | spi | PP_Mcp3204 first |
| `adc` | MCP3204 | spi | PP_Mcp3204, its four inputs |
| `dac` | MCP4921 | spi | PP_Mcp4921, VOUT to the bench |
| `oledw` | SSD1306 | spi | PP_Ssd1306 (PP_Ssd1351 is the pattern) |
| `oledb` | SSD1306 | i2c | the same model on I2C |
| `lcdmini` | click-lcdmini (MCP23S17 + HD44780) | spi | both |
| `accel` | ADXL345 | i2c | |
| `rtc6` | MCP79411 | i2c | virtual time for the clock |
| `servo` | click-servo (PCA9685) | i2c | |
| `eeprom3` | AT24CM02 | i2c | |
| `color2` | ISL29125 | i2c | |
| `weather` | BME280 | i2c | |
| `fan` | EMC2301 | i2c | the tachometer's timing |
| `expand2` | MCP23017 | i2c | its 16 pins to the bench |
| `ambient2` | OPT3001 | i2c | |
| `thermok` | MCP9600 | i2c | |

Not designed yet:

- **A device on no bus** (a button, a buzzer, a potentiometer): a
  `PP_PadDevice` has to be registered somewhere to have a monitor path.
- **Analog pins** (AN as a voltage: `pot`, `adc`'s inputs, `dac`'s output):
  pp-qemu passes millivolts on the AN line; the Renode ADC and AC models
  need the same input.
- **The web workspace on Renode**: the bench's wires and loose parts, the
  Click panels (the OLED's picture, the LED ring), and the analog
  co-simulation all drive a pp-qemu session today.
