//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Solomon Systech SSD1306 128x64 monochrome OLED driver (the OLED W and
// OLED B Clicks' MI9639BO panel) for Renode: a port of pp-qemu's
// hw/display/ssd1306.c, which follows the SSD1306 data sheet rev 1.1.
//
// PP_Ssd1306 is the controller on a SERCOM's SPI bus, 4-wire SPI (BS[2:0]
// = 000): bytes are commands while D/C# is low and display data while it
// is high; CS# low selects. The 128 x 64 GDDRAM is 8 pages of 128 columns,
// a byte a column, its LSB the top row of the page. Modelled as there: the
// three addressing modes (20h: horizontal, vertical, page; 21h/22h windows
// in the first two, B0h-B7h and 00h-1Fh in page mode), start line
// (40h-7Fh), segment re-map (A0h/A1h), MUX ratio (A8h), COM scan direction
// (C0h/C8h), display offset (D3h), COM pins layout (DAh, sequential or
// alternative), entire display on (A4h/A5h), normal/inverse (A6h/A7h),
// display on/off (AEh/AFh) and the charge pump (8Dh): the panel lights
// only with the display on and the pump enabled (14h), as on a Click
// without an external VCC. Every other command takes its parameters and is
// otherwise ignored: contrast, timing and VCOMH do not change the picture.
// Not modelled: scrolling (26h-2Fh, A3h), COM left/right re-map (DAh bit
// 5), reading RAM (not possible over SPI). RES# low returns the registers
// to their reset values; the RAM keeps its contents.
//
// The panel: @width x @height pixels; column x shows segment @segLeft - x,
// and row y common pin @comRow0 - y / 2 (even rows) or @comRow1 - (y - 1)
// / 2 (odd rows). The defaults are the OLED W Click's MI9639BO-W (96 x 39:
// SEG95..0, COM19..0 and COM50..32 interleaved, from its data sheet's
// drawing); with MikroElektronika's initialisation (A0h, C8h, DAh 12h, MUX
// 40) row y shows RAM line y + 1 and column x RAM column 95 - x. The
// picture is white on black (@color, RGB565). Not checked against a
// physical display.
//
// PP_Ssd1306I2c is the same controller on a SERCOM's I2C bus (BS[2:0] =
// 010; the OLED B Click): it answers at 0x3C, or 0x3D with its SA0 pin
// high (@dcPin, which the Click wires to D/C#: read at each START, as
// MikroElektronika's driver moves between the two; the platform puts a
// PP_I2CAlias at 0x3D). Each transfer starts with a control byte: bit 6
// (D/C#) says whether the bytes after it are data or commands, bit 7 (Co)
// set means only the next byte, then another control byte. Reading the
// status byte returns 0.
//
// Pads (PP_PadDevice): @csPin (CS#, selected while low; SPI), @dcPin (D/C#
// on SPI, SA0 on I2C), @resetPin (RES#); -1 leaves a pin unconnected:
// always selected, D/C# low, not in reset. "Frame" is pp-qemu's "frame":
// base64 of width x height RGB565 pixels, 2 bytes each, high byte first,
// rows top to bottom; "FrameGen" moves when the picture may have changed.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The controller, whichever bus its bytes come on
    public sealed class PP_Ssd1306Core
    {
        public PP_Ssd1306Core(int width, int height, int segLeft, int comRow0, int comRow1,
            uint color)
        {
            if(width < 1 || height < 1 || width > segLeft + 1 || segLeft >= Cols ||
               comRow0 >= Rows || comRow1 >= Rows || comRow0 < 0 || comRow1 < 0 ||
               (height + 1) / 2 > comRow0 + 1 || height / 2 > comRow1 + 1)
            {
                throw new ArgumentException("the panel must lie within SEG0-127 and COM0-63");
            }
            Width = width;
            Height = height;
            this.segLeft = segLeft;
            this.comRow0 = comRow0;
            this.comRow1 = comRow1;
            this.color = (ushort)color;
            Reset();
        }

        public int Width { get; }
        public int Height { get; }
        public uint FrameGen { get; private set; }
        public bool Dc { get; set; }

        public string Frame
        {
            get
            {
                var fb = new byte[Width * Height * 2];
                var lit = displayOn && pump && !inReset;
                for(var y = 0; y < Height; y++)
                {
                    var pin = (y & 1) != 0 ? comRow1 - (y - 1) / 2 : comRow0 - y / 2;
                    var line = Line(pin);
                    for(var x = 0; x < Width; x++)
                    {
                        var seg = segLeft - x;
                        var c = remap ? Cols - 1 - seg : seg;
                        var on = false;
                        if(lit && line >= 0)
                        {
                            on = allOn || ((ram[(line / 8) * Cols + c] >> (line % 8)) & 1) != 0;
                            on ^= inverse && !allOn;
                        }
                        if(!on) continue;
                        fb[(y * Width + x) * 2] = (byte)(color >> 8);
                        fb[(y * Width + x) * 2 + 1] = (byte)color;
                    }
                }
                return Convert.ToBase64String(fb);
            }
        }

        // Power-on: RAM undefined (cleared here); RES# keeps its pad's level
        public void Reset()
        {
            RegistersReset();
            Array.Clear(ram, 0, ram.Length);
        }

        public void SetReset(bool level)
        {
            var low = !level;
            if(low && !inReset) RegistersReset();
            inReset = low;
            Changed();
        }

        // A byte from the bus: data while D/C# is high, else a command
        public void Transfer(byte val)
        {
            if(inReset) return;
            if(Dc) Data(val);
            else Command(val);
        }

        private void Changed() => FrameGen++;

        // Parameters each command takes
        private static int Nargs(byte c)
        {
            switch(c)
            {
                case 0x20: case 0x81: case 0x8D: case 0xA8: case 0xD3: case 0xD5:
                case 0xD9: case 0xDA: case 0xDB:
                    return 1;
                case 0x21: case 0x22: case 0xA3:
                    return 2;
                case 0x29: case 0x2A:
                    return 5;
                case 0x26: case 0x27:
                    return 6;
                default:
                    return 0;
            }
        }

        private void RegistersReset()
        {
            cmd = 0;
            nargs = 0;
            argc = 0;
            mode = 2;
            colStart = 0;
            colEnd = Cols - 1;
            pageStart = 0;
            pageEnd = Pages - 1;
            col = 0;
            page = 0;
            remap = false;
            comReverse = false;
            comAlt = true;              // DAh reset value 12h
            startLine = 0;
            offset = 0;
            mux = Rows - 1;
            allOn = false;
            inverse = false;
            displayOn = false;
            pump = false;
            Changed();
        }

        private void Execute()
        {
            switch(cmd)
            {
                case 0x20:
                    mode = args[0] & 3;
                    if(mode == 3) mode = 2;         // invalid: page
                    break;
                case 0x21:
                    colStart = args[0] & 0x7F;
                    colEnd = args[1] & 0x7F;
                    col = colStart;
                    break;
                case 0x22:
                    pageStart = args[0] & 7;
                    pageEnd = args[1] & 7;
                    page = pageStart;
                    break;
                case 0x8D:
                    pump = (args[0] & 0x04) != 0;
                    Changed();
                    break;
                case 0xA8:
                    if((args[0] & 0x3F) >= 15)
                    {
                        mux = args[0] & 0x3F;
                        Changed();
                    }
                    break;
                case 0xD3:
                    offset = args[0] & 0x3F;
                    Changed();
                    break;
                case 0xDA:
                    comAlt = (args[0] & 0x10) != 0;     // bit 5, left/right: not modelled
                    Changed();
                    break;
                default:
                    break;              // scrolling; contrast, timing, VCOMH: no effect
            }
        }

        // A command without parameters, or the first byte of one with them
        private void Command(byte v)
        {
            if(argc < nargs)
            {
                args[argc++] = v;
                if(argc == nargs) Execute();
                return;
            }
            cmd = v;
            argc = 0;
            nargs = Nargs(v);
            if(nargs != 0) return;
            if(v <= 0x0F)                           // page mode: column low nibble
            {
                col = (col & 0xF0) | v;
            }
            else if(v <= 0x1F)
            {
                col = (col & 0x0F) | (v & 7) << 4;
            }
            else if(v >= 0x40 && v <= 0x7F)
            {
                startLine = v & 0x3F;
            }
            else if(v >= 0xB0 && v <= 0xB7)
            {
                page = v & 7;
            }
            else
            {
                switch(v)
                {
                    case 0xA0: case 0xA1:
                        remap = (v & 1) != 0;
                        break;
                    case 0xA4: case 0xA5:
                        allOn = (v & 1) != 0;
                        break;
                    case 0xA6: case 0xA7:
                        inverse = (v & 1) != 0;
                        break;
                    case 0xAE: case 0xAF:
                        displayOn = (v & 1) != 0;
                        break;
                    case 0xC0: case 0xC8:
                        comReverse = (v & 8) != 0;
                        break;
                    default:
                        break;                      // 2Eh/2Fh: scrolling, not modelled
                }
            }
            Changed();
        }

        private void Data(byte v)
        {
            ram[page * Cols + col] = v;
            Changed();
            switch(mode)
            {
                case 0:                             // horizontal: column, then page
                    if(col++ >= colEnd)
                    {
                        col = colStart;
                        if(page++ >= pageEnd) page = pageStart;
                    }
                    break;
                case 1:                             // vertical: page, then column
                    if(page++ >= pageEnd)
                    {
                        page = pageStart;
                        if(col++ >= colEnd) col = colStart;
                    }
                    break;
                default:                            // page: the column wraps in the page
                    col = (col + 1) % Cols;
                    break;
            }
        }

        // The RAM line a common pin shows (-1: none): the pin's place in the
        // scan (DAh layout), the scan direction and offset, the MUX ratio,
        // the start line (data sheet tables 10-1 and 10-2)
        private int Line(int pin)
        {
            var rows = mux + 1;
            int q, r;
            if(comAlt) q = pin < 32 ? 2 * pin : 2 * (pin - 32) + 1;
            else q = pin;
            if(comReverse) r = rows - 1 - ((q - offset + Rows) % Rows);
            else r = (q + offset) % Rows;
            if(r < 0 || r >= rows) return -1;
            return (r + startLine) % Rows;
        }

        private const int Cols = 128, Pages = 8, Rows = 64;

        private readonly int segLeft, comRow0, comRow1;
        private readonly ushort color;
        private readonly byte[] ram = new byte[Pages * Cols];
        private readonly byte[] args = new byte[6];
        private byte cmd;
        private int nargs, argc;
        private int mode;                           // 0 horizontal, 1 vertical, 2 page
        private int colStart, colEnd, pageStart, pageEnd, col, page;
        private int startLine, offset, mux;         // mux: MUX ratio - 1
        private bool remap, comReverse, comAlt, allOn, inverse, displayOn, pump, inReset;
    }

    public class PP_Ssd1306 : PP_PadDevice, IPP_SpiDevice
    {
        public PP_Ssd1306(IMachine machine, int csPin = -1, int dcPin = -1, int resetPin = -1,
            int width = 96, int height = 39, int segLeft = 95, int comRow0 = 19,
            int comRow1 = 50, uint color = 0xFFFF, string port = "port") : base(machine, port)
        {
            this.csPin = csPin;
            this.dcPin = dcPin;
            this.resetPin = resetPin;
            core = new PP_Ssd1306Core(width, height, segLeft, comRow0, comRow1, color);
        }

        public int PanelWidth => core.Width;
        public int PanelHeight => core.Height;
        public uint FrameGen => core.FrameGen;
        public string Frame => core.Frame;

        public override void Reset() => core.Reset();

        protected override void OnConnect()
        {
            Input(csPin, level => selected = !level);
            Input(dcPin, level => core.Dc = level);
            Input(resetPin, level => core.SetReset(level));
        }

        public uint SpiTransfer(uint tx)
        {
            if(selected) core.Transfer((byte)tx);
            return 0;
        }

        private readonly int csPin, dcPin, resetPin;
        private readonly PP_Ssd1306Core core;
        private bool selected = true;
    }

    public class PP_Ssd1306I2c : PP_PadDevice, IPP_I2CMultiAddress
    {
        public PP_Ssd1306I2c(IMachine machine, int address = 0x3C, int dcPin = -1,
            int resetPin = -1, int width = 96, int height = 39, int segLeft = 95,
            int comRow0 = 19, int comRow1 = 50, uint color = 0xFFFF, string port = "port")
            : base(machine, port)
        {
            I2CAddress = address;
            this.dcPin = dcPin;
            this.resetPin = resetPin;
            core = new PP_Ssd1306Core(width, height, segLeft, comRow0, comRow1, color);
            control = true;
        }

        public int I2CAddress { get; }
        public int PanelWidth => core.Width;
        public int PanelHeight => core.Height;
        public uint FrameGen => core.FrameGen;
        public string Frame => core.Frame;

        // SA0 keeps its pad's level
        public override void Reset()
        {
            core.Reset();
            control = true;
            co = false;
        }

        protected override void OnConnect()
        {
            Input(dcPin, level => sa0 = level);
            Input(resetPin, level => core.SetReset(level));
        }

        public bool I2CStart(bool read) => I2CStartAt(I2CAddress, read);

        // The address SA0 selects, and no other
        public bool I2CStartAt(int address, bool read)
        {
            if(address != (I2CAddress | (sa0 ? 1 : 0))) return false;
            if(!read) control = true;
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(control)
            {
                co = (data & 0x80) != 0;
                core.Dc = (data & 0x40) != 0;
                control = false;
                return true;
            }
            core.Transfer(data);
            if(co) control = true;
            return true;
        }

        public byte I2CRecv() => 0;                 // status: display on/off not shown

        public void I2CNack() { }

        public void I2CStop() { }

        private readonly int dcPin, resetPin;
        private readonly PP_Ssd1306Core core;
        private bool sa0;
        private bool control;                       // the next byte is a control byte
        private bool co;                            // only one byte follows the control byte
    }
}
