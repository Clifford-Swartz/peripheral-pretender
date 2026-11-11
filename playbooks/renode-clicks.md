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

## Found on the way

- The rotary/OLED example prints `angle 0, 12, 36, 0` on Renode and
  `angle 0, 12, 24, 36, 0` on pp-qemu for the same three detents. The end
  state is the same and no encoder edge is lost: the firmware redraws once
  across two detents on Renode. The engines' virtual time per instruction
  differs; which is nearer silicon is not known.

## Status

Done: `thermo8`, `oledc`, `rotaryg/r/b/y`, `7seg`, `ledringr` (PP_Hc595),
`relay` (resistors only).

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
| `gnss` | Quectel L86 | uart | a device on a SERCOM's UART |
| `rn4871` | RN4871 | uart | the same |
| `lr2` | RN2903 | uart | the same |

Not designed yet:

- **A device on no bus** (a button, a buzzer, a potentiometer): a
  `PP_PadDevice` has to be registered somewhere to have a monitor path.
- **Analog pins** (AN as a voltage: `pot`, `adc`'s inputs, `dac`'s output):
  pp-qemu passes millivolts on the AN line; the Renode ADC and AC models
  need the same input.
- **UART Clicks**: a device on a SERCOM's UART, as the SPI and I2C ones are.
- **The analog co-simulation** drives a pp-qemu session only.

The web workspace runs a twin on Renode (`docs/design/renode-workspace.md`):
a Click in `CLICK_MODELS` shows on the page as it does on pp-qemu, in a
socket or wired to pads, and a workspace with a Click that is not there
yet runs on pp-qemu and says which Click. So a port needs nothing in
`tools/pp_web`: give the model the C# properties the catalog names
(`tools/pp_web/clicks.json`: a control's, button's or display's `property`,
`frame-gen` as `FrameGen`), and add the Click to a both-engines case in
`tests/web/test_engines.py`.
