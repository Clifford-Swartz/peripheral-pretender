# Click boards on Renode

Renode is becoming the main engine, so every Click model pp-qemu has needs a
Renode model that shows the same thing. All 38 Clicks of pp-qemu's
`mikrobus_clicks[]` have one (Status, below). This is the recipe for the
next one, the designs it stands on (I2C, SPI, a UART, a device on no bus,
analog pads), and what is not done.

## How a Click is on Renode

- **The table.** `CLICK_MODELS` in `tools/pp_renode/platform.py` is pp-qemu's
  `mikrobus_clicks[]` (`hw/misc/mikrobus.c`) again: the C# model, the bus
  (`i2c`, `spi`, `uart`, `gpio`), which constructor parameter is which
  socket pin, the Click's pull resistors, other parameters. Copy the
  entry's facts from the QEMU table: it cites the Click's schematic for
  each resistor. `test_every_click_of_pp_qemu_is_on_renode`
  (`tests/renode/test_renode_clicks.py`) reads the QEMU table and fails for
  a Click that is there and not here, or on another kind of bus.
- **The wiring.** `click_entries()` turns the table into platform lines and
  monitor commands, for every kind of bus. A Click in a socket gets its
  pads from `socket_pads()` (the board's `mikrobus`, `socket_pins`, or an
  adapter's pin map) and its bus from the board's `mikrobus_buses`. A
  Click's circuit wired to pads with no socket (a product board, a part on
  the bench) is given as `{"id": ..., "pads": {mikroBUS pin: pad}, "bus":
  "SERCOM1"}`; where its pads fit several SERCOMs (`"sercom1 sercom3"`) it
  is on each, as pp-qemu taps each, and the firmware's PMUX says which one
  talks. Both forms give the same model the same pads
  (`test_every_click_is_wired_in_a_socket_and_to_pads`).
- **Pads.** A model with GPIO pins derives from `PP_PadDevice`
  (`models/PP_PadDevice.cs`): `Input(pad, changed)` for a pin the device
  reads (the pad's level, whoever drives it), `Drive(pad, level)` for a pin
  it drives (0, 1, or -1 to let go), `PadTimer` and `NowNs()` for virtual
  time (a delay, a clock, a conversion, a write cycle). The platform runs
  `<path> Connect` once it is loaded; mark the entry `"pads": True`.
- **Pull resistors** on the Click are `"pulls"`: the platform drives the pad
  from outside (`sysbus.port Drive <pad> <level>`), which the MCU's own
  drive overrides. Leave out a pull on a pin the model drives itself: a pad
  has one driver from off the chip, so a platform pull there would be lost
  at the model's first release. The model drives the resistor's level
  while its device lets go, given as a parameter: `pullUp` for an
  open-drain output (INT, ALERT#, MFP), `releasedLevel` of PP_ClickButton,
  `pull` of PP_ClickDcmotor and PP_ClickThumbstick (where pp-qemu's device
  sends -1 and the resistor sets the pin).
- **An input no resistor holds** (a RESET# with nothing on the Click) reads
  high on pp-qemu while nothing drives it, where an undriven pad reads 0
  through `Input()`: `InputDrivenLow(pad, changed)` is low only while the
  MCU drives the pad low (the RESET# of PP_Mcp23017 and PP_ClickLcdmini).
- **Reset.** Renode resets a registered device with the machine. Keep the
  pins' levels across `Reset()` (the pads tell the device again), and keep
  what the bench set (a knob's position, a temperature).
- **The bench's controls and readings** are C# properties, pp-qemu's
  property names in Pascal case (`position` is `Position`, `frame-gen` is
  `FrameGen`): `RenodeSession.set_click()` sets them, `get_prop()` and a
  test over the monitor read them. A getter's text is compared with
  pp-qemu's, so keep its format.
- **Values go to the monitor one way**, `monitor_text()` in
  `tools/pp_renode/session.py`: a boolean as `true` or `false`, a number as
  it is, text quoted, with the quote, the backslash, CR and LF escaped for
  the monitor's one line. A property that takes free text undoes the
  escapes with `PP_PadDevice.Unescape()`; one that takes numbers in text
  (`"x y z"`, a hex address) needs nothing.
- **A bad value from the bench** is a `RecoverableException`: the monitor
  says it and goes on, as QMP does. An `ArgumentException` from a setter
  ends Renode's monitor connection
  (`test_a_bad_bench_value_is_said_and_the_monitor_goes_on`).
- **Files.** A model class in a file not of its own name goes in
  `CLICK_FILES` (PP_Ssd1306I2c in PP_Ssd1306.cs). What the model's file
  needs before it, beyond what the entry says (PP_PadDevice for `"pads"`,
  PP_UartDevice on a UART, PP_I2CAlias for `"also"`), goes in `CLICK_DEPS`
  (PP_Mcp23x17 for the two MCP23x17 models), or a session that compiles
  the sources (`PP_RENODE_MODELS=source`) fails
  (`test_a_clicks_files_compile_in_the_order_listed`).

## Porting one

1. Read the QEMU model (`TYPE_...` in the table entry) and its header
   comment, which says what the data sheet gives and what is not modelled.
   Port it as it is: same registers, same simplifications, same comments
   about what is not checked against a physical part.
2. Write `models/PP_<Device>.cs`. Name the class after the device, not the
   Click, when other Clicks or a product board can use it (PP_Ssd1351,
   PP_Hc595); a Click that is more than one device gets a class of its own
   on top (PP_ClickRotary). A part two buses share is a class with no bus
   (PP_Mcp23x17 under PP_Mcp23017 and PP_ClickLcdmini; PP_Ssd1306Core).
3. Add the `CLICK_MODELS` entry, and `CLICK_FILES` and `CLICK_DEPS` where
   they apply.
4. Test against pp-qemu with firmware that uses the Click (the Click's
   example under `firmware/hello` or `examples/`): the same readings and
   controls at the same steps, on the dev board with the Click in a socket
   and on the bare chip with the Click wired to pads. Where the two engines
   differ, find out which one the data sheet agrees with.
   `tests/renode/test_renode_clicks_spi.py` has the pattern: a scenario is
   the Click's pp-qemu test (`test_session_<click>` in
   `tests/web/test_pp_web.py`) written once against `Twin`, which runs it
   on either engine (`set`, `get`, `pad`, `press`, `said`), with the
   expectations both must meet and the readings that must be equal. Wait
   for what the firmware prints, not for a time; read two properties that
   change together twice (a note that ends between the buzzer's frequency
   and its duty is not a wrong duty).
   What the demo leaves out of the data sheet (the MCP4921's gain and
   shutdown, the MCP3204's differential pairs, the MAX7219's decoding) is
   checked with no firmware: the machine paused, the chip select driven
   on its pad (`sysbus.port Drive <pad> 0`) and characters clocked into
   the model (`<path> SpiTransfer <byte>`), against the data sheet's
   numbers (`test_what_the_data_sheets_say_and_no_demo_uses`).
5. `py -m tools.pp_renode.assembly` compiles every model into the DLL; a
   compile error shows there.
6. The web workspace needs nothing in `tools/pp_web`: give the model the C#
   properties the catalog names (`tools/pp_web/clicks.json`: a control's,
   button's or display's `property`), and add the Click to a both-engines
   case in `tests/web/test_engines.py`.

## I2C Clicks

`tests/renode/test_renode_clicks_i2c.py` runs each Click's pp-qemu test on
Renode through the same side of the server, on the bare chip with the Click
wired, and on pp-qemu, and compares.

- **The device** implements `IPP_I2CDevice` and registers on the socket's
  I2C host (`PP_Sercom`) at the catalog's address:
  `ext1_rtc6: Miscellaneous.PP_Mcp7941x @ sercom2 0x6F`. It derives from
  `PP_PadDevice` also without pins, for the virtual time.
- **More than one address** (pp-qemu: `match_and_add`): the model
  implements `IPP_I2CMultiAddress` (`models/PP_I2CAlias.cs`) and the entry
  lists the other addresses as `"also"`; the platform puts a `PP_I2CAlias`
  at each, which passes START on with its address. The device may NACK one
  (an SSD1306 answers only the address SA0 selects). Only fixed addresses:
  one that firmware programs (the PCA9685's ALLCALLADR) is not registered.

## SPI Clicks

- **The device** implements `IPP_SpiDevice` and registers with a chip
  select number of its own (`PP_Sercom`, and the other SPI hosts as they
  gain the interface): `ext1_oledc: Miscellaneous.PP_Ssd1351 @ sercom1 0`.
  Every SPI device on the host gets every character: a device with a chip
  select watches its own CS pad and takes nothing while it is high; a
  device without one (a 74HC595 chain) shifts everything, as on the wire.
- **One device on two buses.** The SSD1306 is PP_Ssd1306 on SPI (`oledw`)
  and PP_Ssd1306I2c on I2C (`oledb`), both on PP_Ssd1306Core; the MCP23x17
  is PP_Mcp23017 on I2C (`expand2`) and the MCP23S17 inside PP_ClickLcdmini
  on SPI, both on PP_Mcp23x17.

## UART Clicks

pp-qemu models a module on a UART as a chardev between the SERCOM and the
module (`TYPE_CHARDEV_...`, `CLICK_UART` in `mikrobus_clicks[]`), with a
`uart_pin` handler for its socket pins. On Renode it is a device on the
UART, as the I2C and SPI ones are on their buses
(`tests/renode/test_renode_uart_clicks.py`):

- **The device** derives from `PP_UartDevice` and registers on the UART
  with no address, `ext1_gnss: Miscellaneous.PP_QuectelL86 @ sercom3`; the
  socket's UART is the board's `mikrobus_buses["uart"]`.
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
- **Commands to run with a Click** are the entry's `"setup"` (the GNSS's
  date and time are the machine's clock: `machine RealTimeClockMode
  HostTimeUTC`, pp-qemu's default `-rtc`).

## A device on no bus

A Click whose device is on neither I2C, SPI nor a UART (`"bus": "gpio"`: a
button, a buzzer, a potentiometer, the DC Motor Click) is registered on
the system bus with no address:
`ext1_buzz: Miscellaneous.PP_ClickBuzzer @ sysbus`. Renode's system bus
takes any peripheral that way; it gives the model a monitor path
(`sysbus.ext1_buzz`) and the machine's reset, and nothing else: it has no
address and no access reaches it. Nothing had to be added to the PORT or
to PP_PadDevice for it. Its pins are pads, as an SPI Click's. A Click
that is resistors only (`relay`: `"model": None`) gets its pulls and no
device.

## Analog pads

A pad carries millivolts from off the chip beside its level:
`IPP_AnalogPads` (PP_RegBlock.cs), which PP_Port implements with
`DriveMv(pad, mv)` (-1 lets go), `PadMv(pad)` and `WatchMv`.

- **Into the chip.** An ADC or AC that knows its inputs' pads (`ainPads`:
  PP_Adc, PP_AdcU2204, PP_Ac, PP_AcU2205) reads an AIN, in this order: from
  the circuit simulated alongside when one is on the pad (the two ADCs:
  `IPP_CircuitPads`, `docs/design/analog.md` section 7), else as VDDANA or
  0 while the MCU drives the pad (silicon), else the millivolts on the pad,
  else the bench's `Ain`. The millivolts are pp-qemu's `MIKROBUS_AN` line, which sets the
  `ain` of the ADCs behind the socket's AN pad; here the pad carries it, so
  no list of channels per socket is needed, and the AC's inputs on that pad
  are read the same way (by the code: no firmware here compares a Click's
  voltage).
- **A model's analog pins.** Its output is `PP_PadDevice.DriveMv(pad, mv)`
  (the POT Click's AN), its input `AnalogMv(pad)`; the bench does the same
  from the monitor (`sysbus.port DriveMv 40 1650`: 1.65 V on PB08). The
  pad's level as a digital input is not changed by it, and it stays across
  a reset.
- **A Click's terminals** are pins too, past the mikroBUS ones: the ADC
  Click's `ch0`..`ch3` and the DAC Click's `vout` are given to the model
  only where a circuit wires them to pads (`"pads": {"vout": "PA03"}`); in
  a socket they are the bench's (`In0`..`In3`, `Vout`).

## In the web workspace

The web workspace runs a twin on Renode (`docs/design/renode-workspace.md`):
a Click in `CLICK_MODELS` shows on the page as it does on pp-qemu, in a
socket or wired to pads, with its controls, buttons, toggles, text inputs,
sticks and monitors. A Click that is in the catalog and not in the table
would send the twin to pp-qemu, with the reason on the page; none is.

## Found on the way

- The rotary/OLED example prints `angle 0, 12, 36, 0` on Renode and
  `angle 0, 12, 24, 36, 0` on pp-qemu for the same three detents. The end
  state is the same and no encoder edge is lost: the firmware redraws once
  across two detents on Renode. The engines' virtual time per instruction
  differs; which is nearer silicon is not known.
- `CLICK_MODELS`' file map had taken the name of the SoC models' map
  (`MODEL_FILES`), so 28 boards (SAM D5x/E5x, SAM L and R34, PIC32CM
  LE/LS/GC/SG, PIC32CK, PIC32CX SG, PIC32CZ, the BZ modules) listed model
  files that do not exist and did not load in a Renode of their own (the
  tests' shared Renode has the whole assembly and did not show it). The
  Clicks' map is `CLICK_FILES` now, and
  `test_a_board_loads_in_a_renode_of_its_own` starts a Renode for a SAM
  E54, a PIC32CK, a PIC32CZ and a WBZ451 board.
- The UART Clicks' firmware prints the same text on both engines. What
  differs is when a reply's characters arrive: on pp-qemu the RN4871 and
  RN2903 chardevs hand a reply over as fast as firmware reads it, on Renode
  it comes a frame apart at the UART's baud rate (the frame time of
  DS60001632 30.6.2.3), as on the wire. The L86 is paced on both, by its own
  baud rate on pp-qemu and by the UART's on Renode: the same while the two
  agree.
- The Buzz Click's duty read 500 per mille in every period on pp-qemu
  and 499 to 501 on Renode (26 of 300 readings of a sounding note off by
  one). TCC0 is in NPWM with CC = (PER + 1) / 2, which the data sheet makes
  50 % exactly: pp-qemu's reading was the right one. The pad device took
  the time of an edge when it was told of it, the CPU's time, a few
  instructions past the instant the timer was set for. The co-simulation's
  fix of the timers (a timer served at its instant, its pad changes
  stamped with it: `IPP_PadStamp`) did not change the reading by itself
  (40 of 300 off by one after it); `PP_PadDevice.NowNs()` now takes that
  stamp while a timer's handler runs, and 300 of 300 read 500, which the
  buzzer's test requires on both engines.
- The LCD mini's picture is the same on both engines dot for dot, second
  by second (296 x 82 pixels); the DC motor settles at the same speeds
  (2999 rpm forward at full drive, -1499 backward at half).
- `PP_Sercom` sends STOP to a device that did not acknowledge START;
  pp-qemu's I2C bus does not. A model for which that matters ignores it
  (PP_ClickServo: a busy LTC2497 would start its conversion again).
- The EEPROM 3 example counts its ACK polls through the 5 ms write cycle:
  50 on pp-qemu, 49 on Renode. The models are the same; the engines' time
  per instruction is not. The AT24CM02 data sheet gives only the 10 ms
  maximum, so neither is the better one.
- A reading that eases toward its value (the BME280's IIR filter) goes
  through the same steps on both engines; which steps the firmware's print
  catches depends on when the bench moved the slider.
- pp-qemu's MCP9600 header says ALERT1 is on PWM and ALERT2 on INT; its
  Click table, the catalog and the example have ALERT1 on INT, and so has
  the Renode entry.

## Status

All 38 Clicks of `mikrobus_clicks[]` are in `CLICK_MODELS`. "Both engines":
the Click's firmware runs on Renode with the Click in a socket and wired to
the bare chip, and on pp-qemu, and what they show is compared.

| Click | pp-qemu device | Bus | Renode model | Tested |
|---|---|---|---|---|
| `thermo8` | MCP9808 | i2c | PP_Mcp9808 | `tests/test_pp_renode.py`, on Renode |
| `accel` | ADXL345 | i2c | PP_Adxl345 | both engines (`test_renode_clicks_i2c.py`) |
| `rtc6` | MCP79411 | i2c | PP_Mcp7941x, 0x6F and 0x57 | both engines (i2c) |
| `servo` | click-servo (PCA9685, LTC2497) | i2c | PP_ClickServo, 0x40 and 0x14 | both engines (i2c) |
| `eeprom3` | AT24CM02 | i2c | PP_At24cm02, 0x50-0x53 | both engines (i2c) |
| `color2` | ISL29125 | i2c | PP_Isl29125 | both engines (i2c) |
| `weather` | BME280 | i2c | PP_Bme280 | both engines (i2c) |
| `fan` | EMC2301 | i2c | PP_Emc2301 and its fan | both engines (i2c) |
| `expand2` | MCP23017 | i2c | PP_Mcp23017, on PP_Mcp23x17 | both engines (i2c) |
| `ambient2` | OPT3001 | i2c | PP_Opt3001 | both engines (i2c) |
| `thermok` | MCP9600 | i2c | PP_Mcp9600 | both engines (i2c) |
| `oledb` | SSD1306 on I2C | i2c | PP_Ssd1306I2c (PP_Ssd1306.cs), 0x3C/0x3D by SA0 | both engines (i2c) |
| `oledw` | SSD1306 | spi | PP_Ssd1306 | both engines (i2c) |
| `oledc` | SSD1351 | spi | PP_Ssd1351 | both engines (`test_renode_clicks.py`) |
| `rotaryg/r/b/y` | click-rotary (two 74HC595, EC12D) | spi | PP_ClickRotary | both engines, `rotaryr` (`test_renode_clicks.py`) |
| `7seg` | 74HC595 | spi | PP_Hc595 (PP_ClickRotary.cs) | both engines, with `buttong` (`test_renode_clicks_spi.py`) |
| `ledringr` | 74HC595 | spi | PP_Hc595 (PP_ClickRotary.cs) | its wiring only |
| `8x8g/r/y/b` | MAX7219 | spi | PP_Max7219 | both engines, `8x8g` on the MC00 (spi) |
| `thumbstick` | click-thumbstick (MCP3204) | spi | PP_ClickThumbstick (PP_Mcp3204.cs) | both engines (spi) |
| `adc` | MCP3204 | spi | PP_Mcp3204 | both engines (spi) |
| `dac` | MCP4921 | spi | PP_Mcp4921 | both engines (spi) |
| `lcdmini` | click-lcdmini (MCP23S17, MCP4161, ST7066U) | spi | PP_ClickLcdmini, on PP_Mcp23x17 | both engines (spi) |
| `buttong/r/y` | click-button | gpio | PP_ClickButton | both engines, `buttong` (spi) |
| `buzz` | click-buzzer | gpio | PP_ClickBuzzer | both engines (spi) |
| `pot` | click-pot | gpio | PP_ClickPot | both engines (spi) |
| `dcmotor` | click-dcmotor (DRV8833) | gpio | PP_ClickDcmotor | both engines (spi) |
| `relay` | none: resistors only | gpio | none: its pulls | its wiring only |
| `gnss` | Quectel L86 (chardev) | uart | PP_QuectelL86 | both engines (`test_renode_uart_clicks.py`) |
| `rn4871` | RN4871 (chardev) | uart | PP_Rn4871 (PP_Rnbd451.cs) | both engines (uart) |
| `lr2` | RN2903 (chardev) | uart | PP_Rn2903 | both engines (uart) |

## Not done

- **The 8x8 Clicks on the AVR64EA48 Nano** (`firmware/avr-hello`'s
  `matrix.elf` and `scroll.elf`, the image pp-qemu's 8x8 tests run): the
  AVR on Renode (PP_Avr8x.cs) has no SPI0 and its port is not an
  `IPP_Port`, so no Click sits on it. The MAX7219 is tested on the MC00
  with `firmware/hello`'s `matrix` (APP=matrix, the same demo).
- **Clicks off the PIC32CM.** Every Click test here runs on the PIC32CM
  MC00 (PP_Port, PP_Sercom). A UART Click needs an `IPP_UartHost`, which
  only `PP_Sercom` and what derives from it are, and the web workspace
  offers Clicks only where the pads are `PP_Port`'s (`features()` in
  `tools/pp_renode/session.py`): not on the AVR, PIC and classic SAM kits.
- **Analog pads past the four models above**: PP_Adc5x (SAM D5x/E5x) and
  the SDADC take the bench's `Ain` only (no `ainPads`); PP_SamPio (the
  SAM E70/V71's pads) is not an `IPP_AnalogPads`; the chip's own DAC does
  not put VOUT on its pad as an analog level (the U2247 ADC reads it on
  AIN0 by a rule of its own). The web workspace's bench solver still sets
  an ADC's `Ain` by channel, not the pad's millivolts.
- **A Click's own example for `ledringr` and `relay`**: they share models
  and wiring that other Clicks' tests run, and have no firmware here.
- **Addresses firmware programs** into an I2C device (the PCA9685's
  ALLCALLADR and SUBADR1-3) are not registered.
- **A UART Click wired to pads**: `click_entries()` takes one given its
  UART, but the web workspace wires SPI and I2C Clicks only ("a UART Click
  goes on a mikroBUS header"), on both engines.
- **A Click's analog pin in a circuit simulated alongside.** A circuit
  runs beside a Renode twin from the command line (`py -m tools.pp run
  --engine renode --circuit`); a Click's `DriveMv` is not a node of it, and
  the web workspace's bench still goes to pp-qemu for a circuit that
  changes in time (`docs/design/renode-workspace.md`).
