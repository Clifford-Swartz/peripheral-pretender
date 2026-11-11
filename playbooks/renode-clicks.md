# Click boards on Renode

Renode is becoming the main engine, so every Click model pp-qemu has needs a
Renode model that shows the same thing. This is the recipe, worked on the
OLED C and Rotary R Clicks (`tests/renode/test_renode_clicks.py`), and the
list of what is left.

## How a Click is on Renode

- **The table.** `CLICK_MODELS` in `tools/pp_renode/platform.py` is pp-qemu's
  `mikrobus_clicks[]` (`hw/misc/mikrobus.c`) again: the C# model, the bus
  (`i2c`, `spi`, `gpio`), which constructor parameter is which socket pin,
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

## Found on the way

- The rotary/OLED example prints `angle 0, 12, 36, 0` on Renode and
  `angle 0, 12, 24, 36, 0` on pp-qemu for the same three detents. The end
  state is the same and no encoder edge is lost: the firmware redraws once
  across two detents on Renode. The engines' virtual time per instruction
  differs; which is nearer silicon is not known.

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

## Status

Done: `thermo8`, `oledc`, `rotaryg/r/b/y`, `7seg`, `ledringr` (PP_Hc595),
`relay` (resistors only).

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
| `oledw` | SSD1306 | spi | PP_Ssd1306 (PP_Ssd1351 is the pattern) |
| `oledb` | SSD1306 | i2c | the same model on I2C |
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
| `gnss` | Quectel L86 | uart | a device on a SERCOM's UART |
| `rn4871` | RN4871 | uart | the same |
| `lr2` | RN2903 | uart | the same |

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

- **UART Clicks**: a device on a SERCOM's UART, as the SPI and I2C ones are.
- **The web workspace on Renode**: the bench's wires and loose parts, the
  Click panels (the OLED's picture, the LED ring), and the analog
  co-simulation all drive a pp-qemu session today.
