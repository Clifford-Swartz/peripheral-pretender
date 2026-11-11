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
| `oledw` | SSD1306 | spi | done (`test_renode_clicks_i2c.py`): PP_Ssd1306 |
| `oledb` | SSD1306 | i2c | done (`test_renode_clicks_i2c.py`): PP_Ssd1306I2c, 0x3C/0x3D by SA0 |
| `lcdmini` | click-lcdmini (MCP23S17 + HD44780) | spi | both |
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
- **The web workspace on Renode**: the bench's wires and loose parts, the
  Click panels (the OLED's picture, the LED ring), and the analog
  co-simulation all drive a pp-qemu session today.
