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
  drive overrides. Leave out a pull on a pin the model drives itself: a pad
  has one driver from off the chip, so the model drives the resistor's
  level while its device lets go, given as a parameter (`releasedLevel` of
  PP_ClickButton, `pull` of PP_ClickDcmotor and PP_ClickThumbstick, where
  pp-qemu's device sends -1 and the resistor sets the pin).
- **Off any bus.** A Click whose device is on neither I2C nor SPI
  (`"bus": "gpio"`: a button, a buzzer, a potentiometer, the DC Motor
  Click) is registered on the system bus with no address:
  `ext1_buzz: Miscellaneous.PP_ClickBuzzer @ sysbus`. Renode's system bus
  takes any peripheral that way; it gives the model a monitor path
  (`sysbus.ext1_buzz`) and the machine's reset, and nothing else: it has no
  address and no access reaches it. Nothing had to be added to the PORT or
  to PP_PadDevice for it. Its pins are pads, as an SPI Click's.
- **Analog pins.** A pad carries millivolts from off the chip beside its
  level: `IPP_AnalogPads` (PP_RegBlock.cs), which PP_Port implements with
  `DriveMv(pad, mv)` (-1 lets go), `PadMv(pad)` and `WatchMv`. An ADC or AC
  that knows its inputs' pads (`ainPads`: PP_Adc, PP_AdcU2204, PP_Ac,
  PP_AcU2205) reads an AIN as VDDANA or 0 while the MCU drives the pad
  (silicon), else the millivolts on the pad, else the bench's `Ain`. That
  is pp-qemu's `MIKROBUS_AN` line, which sets the `ain` of the ADCs behind
  the socket's AN pad; here the pad carries it, so no list of channels per
  socket is needed, and the AC's inputs on that pad are read the same way
  (by the code: no firmware here compares a Click's voltage). A model's
  analog output is `PP_PadDevice.DriveMv(pad, mv)` (the POT Click's AN),
  its analog input `AnalogMv(pad)`; the bench does the same from the
  monitor (`sysbus.port DriveMv 40 1650`: 1.65 V on PB08). The pad's level
  as a digital input is not changed by it, and it stays across a reset.
  A Click's terminals are pins too, past the mikroBUS ones: the ADC
  Click's `ch0`..`ch3` and the DAC Click's `vout` are given to the model
  only where a circuit wires them to pads (`"pads": {"vout": "PA03"}`);
  in a socket they are the bench's (`In0`..`In3`, `Vout`).
- **An input no resistor holds** (a RESET# with nothing on the Click)
  reads high on pp-qemu while nothing drives it, where an undriven pad
  reads 0 here: `InputDrivenLow(pad, changed)` is low only while the MCU
  drives the pad low (PP_ClickLcdmini's RESET#).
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
   `tests/renode/test_renode_clicks_spi.py` has the pattern: a scenario is
   the Click's pp-qemu test (`tests/web/test_pp_web.py`) written once
   against `Twin`, which runs it on either engine (`set`, `get`, `pad`,
   `press`, `said`), with the expectations both must meet and the readings
   that must be equal. Wait for what the firmware prints, not for a time;
   read two properties that change together twice (a note that ends
   between the buzzer's frequency and its duty is not a wrong duty).
   What the demo leaves out of the data sheet (the MCP4921's gain and
   shutdown, the MCP3204's differential pairs, the MAX7219's decoding) is
   checked with no firmware: the machine paused, the chip select driven
   on its pad (`sysbus.port Drive <pad> 0`) and characters clocked into
   the model (`<path> SpiTransfer <byte>`), against the data sheet's
   numbers (`test_what_the_data_sheets_say_and_no_demo_uses`).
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

- The Buzz Click's duty reads 500 per mille in every period on pp-qemu
  and 499 to 501 on Renode (23 of 296 readings of a sounding note were off
  by one: an edge seen up to a microsecond off in periods of 1 to 2 ms);
  its frequency reads the same on both, to the hertz.
  TCC0 is in NPWM with CC = (PER + 1) / 2, which the data sheet makes 50 %
  exactly: pp-qemu's reading is the right one. The pad device takes the
  time of an edge when it is told of it (PP_PadDevice.NowNs()), not the
  instant the timer that made the edge was set for.
- pp-qemu's 8x8 tests run on the AVR64EA48 Nano, which has no SPI on
  Renode: the MAX7219 got an MC00 demo instead (see Status).
- The LCD mini's picture is the same on both engines dot for dot, second
  by second (296 x 82 pixels); the DC motor settles at the same speeds
  (2999 rpm forward at full drive, -1499 backward at half).

## I2C Clicks

Worked on the twelve of `tests/renode/test_renode_clicks_i2c.py`, which
runs each Click's pp-qemu test (`test_session_<click>` in
`tests/web/test_pp_web.py`) on Renode through the same side of the server,
on the bare chip with the Click wired, and on pp-qemu, and compares.

- **The model** derives from `PP_PadDevice` and implements
  `IPP_I2CDevice`, also without pins: the base class has virtual time
  (`NowNs()`, `PadTimer`) for a clock, a conversion, a write cycle, a fan.
  Mark the entry `"pads": True`.
- **More than one address** (pp-qemu: `match_and_add`): the model
  implements `IPP_I2CMultiAddress` (`models/PP_I2CAlias.cs`) and the entry
  lists the other addresses as `"also"`; the platform puts a `PP_I2CAlias`
  at each, which passes START on with its address. The device may NACK one
  (an SSD1306 answers only the address SA0 selects). Only fixed addresses:
  one that firmware programs (the PCA9685's ALLCALLADR) is not registered.
- **An open-drain output with a pull-up on the Click** (INT, ALERT#, MFP)
  is the model's to release high: constructor parameter `pullUp`, set in
  the entry's `"params"`, and no `"pulls"` entry for that pin. The
  platform's pull and the model's drive are the same outside drive on the
  pad, so a platform pull there would be lost at the first release.
- **An input the Click leaves floating** reads low through `Input()`. Where
  pp-qemu reads its undriven line as high (the MCP23017's RESET#, no
  resistor on the Expand 2), watch the MCU's drive instead
  (`IPP_Port.Watch()` and `PadDriven()`), as PP_Mcp23017 does.
- **A bench property's error** is a `RecoverableException`: the monitor
  says it and goes on, as QMP does. An `ArgumentException` from a setter
  ends Renode's monitor connection.
- **Strings** (`"x y z"`, an address typed on the page) reach the model
  quoted (`RenodeSession.set_click()`); a getter's text is compared with
  pp-qemu's, so keep its format.
- **A file with two models** (PP_Ssd1306.cs: the SPI and the I2C front
  end): the second class in `CLICK_FILES`, and what the file needs besides
  PP_PadDevice in `CLICK_DEPS`, or a session that includes the sources
  (`PP_RENODE_MODELS=source`) does not compile.

Found on the way:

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

Done: `thermo8`, `oledc`, `rotaryg/r/b/y`, `7seg`, `ledringr` (PP_Hc595),
`relay` (resistors only).

Done on a UART: `gnss` (PP_QuectelL86), `rn4871` (PP_Rn4871, in
PP_Rnbd451.cs with the RNBD451), `lr2` (PP_Rn2903).
Done, SPI and GPIO (`tests/renode/test_renode_clicks_spi.py`, each against
pp-qemu on the MC00 with the Click on EXT1): `buttong/r/y`
(PP_ClickButton), `buzz` (PP_ClickBuzzer), `pot` (PP_ClickPot), `dcmotor`
(PP_ClickDcmotor), `8x8g/r/y/b` (PP_Max7219), `adc` (PP_Mcp3204),
`thumbstick` (PP_ClickThumbstick, in PP_Mcp3204.cs), `dac` (PP_Mcp4921),
`lcdmini` (PP_ClickLcdmini: the MCP23S17, the MCP4161 and the ST7066U; its
MCP23x17 core is a class inside it, to share with the MCP23017 of
`expand2`).

| Click | QEMU device | Bus | Needs |
|---|---|---|---|
| `oledw` | SSD1306 | spi | done (`test_renode_clicks_i2c.py`): PP_Ssd1306 |
| `oledb` | SSD1306 | i2c | done (`test_renode_clicks_i2c.py`): PP_Ssd1306I2c, 0x3C/0x3D by SA0 |
| `accel` | ADXL345 | i2c | done (`test_renode_clicks_i2c.py`): PP_Adxl345 |
| `rtc6` | MCP79411 | i2c | done (`test_renode_clicks_i2c.py`): PP_Mcp7941x, 0x6F and 0x57 |
| `servo` | click-servo (PCA9685) | i2c | done (`test_renode_clicks_i2c.py`): PP_ClickServo, with the LTC2497 at 0x14 |
| `eeprom3` | AT24CM02 | i2c | done (`test_renode_clicks_i2c.py`): PP_At24cm02, 0x50-0x53 |
| `color2` | ISL29125 | i2c | done (`test_renode_clicks_i2c.py`): PP_Isl29125 |
| `weather` | BME280 | i2c | done (`test_renode_clicks_i2c.py`): PP_Bme280 |
| `fan` | EMC2301 | i2c | done (`test_renode_clicks_i2c.py`): PP_Emc2301 and its fan |
| `expand2` | MCP23017 | i2c | done (`test_renode_clicks_i2c.py`): PP_Mcp23017 (its core, `PP_Mcp23017.Mcp23x17`, is the MCP23S17's too) |
| `ambient2` | OPT3001 | i2c | done (`test_renode_clicks_i2c.py`): PP_Opt3001 |
| `thermok` | MCP9600 | i2c | done (`test_renode_clicks_i2c.py`): PP_Mcp9600 |

Left of the SPI and GPIO part:

- **The 8x8 Clicks on the AVR64EA48 Nano** (`firmware/avr-hello`'s
  `matrix.elf` and `scroll.elf`, the image pp-qemu's 8x8 tests run): the
  AVR on Renode (PP_Avr8x.cs) has no SPI0 and its port is not an
  `IPP_Port`, so no Click sits on it yet. The MAX7219 is tested on the
  MC00 with `firmware/hello`'s `matrix` (APP=matrix, the same demo).
- **Analog pins past the four models above**: PP_Adc5x (SAM D5x/E5x) and
  the SDADC take the bench's `Ain` only (no `ainPads`); PP_SamPio (the
  SAM E70/V71's pads) is not an `IPP_AnalogPads`; the chip's own DAC
  does not put VOUT on its pad as an analog level (the U2247 ADC reads it
  on AIN0 by a rule of its own); the analog co-simulation is not on this
  path.
- **The bench's side of these Clicks** (the buzzer's sound, the motor, the
  8x8 and LCD pictures, the knobs) is the web workspace on Renode, below.

Not designed yet:

- **The web workspace on Renode**: the bench's wires and loose parts, the
  Click panels (the OLED's picture, the LED ring), and the analog
  co-simulation all drive a pp-qemu session today.
