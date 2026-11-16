//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Solomon Systech SSD1351 128x128 RGB OLED driver on a SERCOM's SPI bus (the
// OLED C Click's PSP27801 panel) for Renode: a port of pp-qemu's
// hw/display/ssd1351.c, which follows the SSD1351 data sheet rev 1.3, 4-wire
// SPI: bytes are commands while D/C# is low and their parameters or display
// data while it is high (Table 9-1). Modelled as there: column and row
// windows (15h, 75h) and Write RAM (5Ch) into the 128 x 128 x 18-bit GDDRAM
// with horizontal or vertical increment, re-map and colour depth (A0h),
// display start line (A1h), display offset (A2h), display modes (A4h-A7h),
// sleep (AEh/AFh), MUX ratio (CAh) and the command lock (FDh). Every other
// command takes its documented number of parameters and is otherwise
// ignored. Not modelled: scrolling, 262k format 2, COM split off, reading
// RAM. RES# low returns every register to its reset value; the RAM keeps
// its contents.
//
// The panel: @width x @height visible pixels; column x shows segment
// @segLeft - x, row y common @comTop - y (the defaults are the PSP27801: 96
// x 96 on SEG111..16 and COM127..32). Nothing lights while the panel supply
// (@vccPin) is off, in sleep, or in reset.
//
// Pads (PP_PadDevice): @csPin (CS#, selected while low), @dcPin (D/C#),
// @resetPin (RES#), @vccPin (the panel supply's enable); -1 leaves a pin
// unconnected: always selected, D/C# low, not in reset, supply off.
// "Frame" is pp-qemu's "frame": base64 of width x height RGB565 pixels, 2
// bytes each, high byte first, rows top to bottom; "FrameGen" moves when
// the picture may have changed.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Ssd1351 : PP_PadDevice, IPP_SpiDevice
    {
        public PP_Ssd1351(IMachine machine, int csPin = -1, int dcPin = -1, int resetPin = -1,
            int vccPin = -1, int width = 96, int height = 96, int segLeft = 111, int comTop = 127,
            string port = "port") : base(machine, port)
        {
            if(width < 1 || height < 1 || width > segLeft + 1 || height > comTop + 1 ||
               segLeft >= Size || comTop >= Size)
            {
                throw new ArgumentException("the panel must lie within SEG0-127 and COM0-127");
            }
            this.csPin = csPin;
            this.dcPin = dcPin;
            this.resetPin = resetPin;
            this.vccPin = vccPin;
            this.width = width;
            this.height = height;
            this.segLeft = segLeft;
            this.comTop = comTop;
            Reset();
        }

        public int PanelWidth => width;
        public int PanelHeight => height;
        public uint FrameGen { get; private set; }

        public string Frame
        {
            get
            {
                var fb = new byte[width * height * 2];
                for(var y = 0; y < height; y++)
                {
                    var com = comTop - y;
                    var q = (uint)(com - offset) & 0x7F;
                    if(!vcc || inReset || !displayOn || com < 0 || q > mux) continue;
                    var line = (remap & RemapComReverse) != 0 ? mux - q : q;
                    var ramRow = (int)((startLine + line) & 0x7F);
                    for(var x = 0; x < width; x++)
                    {
                        var seg = segLeft - x;
                        if(seg < 0) continue;
                        var ramCol = (remap & RemapColumns) != 0 ? 127 - seg : seg;
                        var p = Pixel(ram[ramRow * Size + ramCol]);
                        fb[(y * width + x) * 2] = (byte)(p >> 8);
                        fb[(y * width + x) * 2 + 1] = (byte)p;
                    }
                }
                return Convert.ToBase64String(fb);
            }
        }

        // Power-on: RAM undefined (cleared here); the pins keep their pads' levels
        public override void Reset()
        {
            RegistersReset();
            Array.Clear(ram, 0, ram.Length);
        }

        protected override void OnConnect()
        {
            Input(csPin, level => selected = !level);
            Input(dcPin, level => dc = level);
            Input(resetPin, level =>
            {
                var low = !level;
                if(low && !inReset) RegistersReset();
                inReset = low;
                Changed();
            });
            Input(vccPin, level => { vcc = level; Changed(); });
        }

        public uint SpiTransfer(uint tx)
        {
            if(!selected || inReset) return 0;
            var val = (byte)tx;
            if(dc)
            {
                if(locked && cmd != 0xFD) return 0;
                if(argc < nargs)
                {
                    args[argc++] = val;
                    if(argc == nargs) Execute();
                }
                else if(writing)
                {
                    Data(val);
                }
                return 0;
            }
            // A command byte ends Write RAM
            writing = false;
            cmd = val;
            argc = 0;
            nargs = 0;
            if(locked && val != 0xFD) return 0;
            var n = Nargs(val);
            if(n < 0) return 0;                     // unknown command
            nargs = n;
            if(n == 0) Execute();
            return 0;
        }

        private void Changed() => FrameGen++;

        // Number of parameters of each command, -1 for unknown
        private static int Nargs(byte c)
        {
            switch(c)
            {
                case 0x15: case 0x75:
                    return 2;
                case 0xA0: case 0xA1: case 0xA2: case 0xAB: case 0xB1: case 0xB3:
                case 0xB5: case 0xB6: case 0xBB: case 0xBE: case 0xC7: case 0xCA:
                case 0xFD:
                    return 1;
                case 0xB2: case 0xB4: case 0xC1:
                    return 3;
                case 0x96:
                    return 5;
                case 0xB8:
                    return 63;
                case 0x5C: case 0x5D: case 0x9E: case 0x9F:
                case 0xA4: case 0xA5: case 0xA6: case 0xA7:
                case 0xAD: case 0xAE: case 0xAF: case 0xB0: case 0xB9: case 0xD1:
                case 0xE3:
                    return 0;
                default:
                    return -1;
            }
        }

        private static bool Protected(byte c) =>
            c == 0xA2 || c == 0xB1 || c == 0xB3 || c == 0xBB || c == 0xBE || c == 0xC1;

        private void RegistersReset()
        {
            cmd = 0;
            nargs = 0;
            argc = 0;
            writing = false;
            npix = 0;
            colStart = 0;
            colEnd = Size - 1;
            rowStart = 0;
            rowEnd = Size - 1;
            col = 0;
            row = 0;
            remap = RemapSplit;
            startLine = 0;
            offset = 0x60;
            mode = ModeNormal;
            mux = Size - 1;
            displayOn = false;
            locked = false;
            protectedCmds = true;
            Changed();
        }

        private void PutPixel(uint c, uint b, uint a)
        {
            if((remap & RemapSwap) != 0)
            {
                var t = a;
                a = c;
                c = t;
            }
            ram[row * Size + col] = c << 12 | b << 6 | a;
            Changed();
            if((remap & RemapVertical) != 0)
            {
                if(row++ >= rowEnd)
                {
                    row = rowStart;
                    if(col++ >= colEnd) col = colStart;
                }
            }
            else if(col++ >= colEnd)
            {
                col = colStart;
                if(row++ >= rowEnd) row = rowStart;
            }
        }

        private void Data(byte v)
        {
            var depth = remap >> 6;
            if(npix >= pix.Length) npix = 0;        // the depth changed mid-pixel
            pix[npix++] = v;
            if(depth < 2 && npix == 2)
            {
                var w = (uint)(pix[0] << 8 | pix[1]);
                uint c5 = w >> 11, a5 = w & 0x1F;
                // 5-bit A and C to the 6-bit RAM: the MSB fills the LSB
                PutPixel(c5 << 1 | c5 >> 4, (w >> 5) & 0x3F, a5 << 1 | a5 >> 4);
                npix = 0;
            }
            else if(depth >= 2 && npix == 3)
            {
                PutPixel((uint)pix[0] & 0x3F, (uint)pix[1] & 0x3F, (uint)pix[2] & 0x3F);
                npix = 0;
            }
        }

        private void Execute()
        {
            if(protectedCmds && Protected(cmd)) return;     // inaccessible until FDh B1h
            switch(cmd)
            {
                case 0x15:
                    colStart = args[0] & 0x7F;
                    colEnd = args[1] & 0x7F;
                    col = colStart;
                    break;
                case 0x75:
                    rowStart = args[0] & 0x7F;
                    rowEnd = args[1] & 0x7F;
                    row = rowStart;
                    break;
                case 0x5C:
                    writing = true;
                    npix = 0;
                    break;
                case 0xA0:
                    remap = args[0];
                    break;
                case 0xA1:
                    startLine = (uint)args[0] & 0x7F;
                    break;
                case 0xA2:
                    offset = (uint)args[0] & 0x7F;
                    break;
                case ModeOff: case ModeOn: case ModeNormal: case ModeInverse:
                    mode = cmd;
                    break;
                case 0xAE:
                    displayOn = false;
                    break;
                case 0xAF:
                    displayOn = true;
                    break;
                case 0xCA:
                    mux = Math.Max((uint)args[0] & 0x7F, 15);
                    break;
                case 0xFD:
                    if(args[0] == 0x12 || args[0] == 0x16) locked = args[0] == 0x16;
                    else if(args[0] == 0xB0 || args[0] == 0xB1) protectedCmds = args[0] == 0xB0;
                    break;
                default:
                    break;                          // timing, grey scale, contrast, scrolling
            }
            Changed();
        }

        // 6-bit channels of RAM pixel @v as RGB565, after the display mode
        private ushort Pixel(uint v)
        {
            uint c = (v >> 12) & 0x3F, b = (v >> 6) & 0x3F, a = v & 0x3F;
            switch(mode)
            {
                case ModeOff:
                    return 0;
                case ModeOn:
                    return 0xFFFF;
                case ModeInverse:
                    c ^= 0x3F;
                    b ^= 0x3F;
                    a ^= 0x3F;
                    break;
            }
            return (ushort)((c >> 1) << 11 | b << 5 | a >> 1);
        }

        private const int Size = 128;
        private const byte ModeOff = 0xA4, ModeOn = 0xA5, ModeNormal = 0xA6, ModeInverse = 0xA7;
        private const int RemapVertical = 1, RemapColumns = 2, RemapSwap = 4,
                          RemapComReverse = 0x10, RemapSplit = 0x20;

        private readonly int csPin, dcPin, resetPin, vccPin, width, height, segLeft, comTop;
        // GDDRAM: C in bits 17:12, B in 11:6, A in 5:0
        private readonly uint[] ram = new uint[Size * Size];
        private readonly byte[] args = new byte[63];
        private readonly byte[] pix = new byte[3];
        private byte cmd, mode;
        private int nargs, argc, npix, colStart, colEnd, rowStart, rowEnd, col, row, remap;
        private uint startLine, offset, mux;
        private bool writing, displayOn, locked, protectedCmds;
        private bool selected = true, dc, inReset, vcc;
    }
}
