//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// LCD mini Click: a 16x2 character LCD behind an MCP23S17, for Renode: a
// port of pp-qemu's hw/display/click_lcdmini.c and of the MCP23S17 it
// stands on (hw/gpio/mchp_mcp23x17.c: the register file, pins and
// interrupt logic the MCP23017 shares).
//
// LCD mini Click (MikroElektronika, schematic v101) with its LCD mini
// display (Topway LMB162XFW, an ST7066U controller):
//  - An MCP23S17 on SPI (CS# with R4 10 kOhm pull-up, A2..A0 on ground,
//    RESET# on RST, INTB on INT) drives the LCD from port B: RS on GPB2, E
//    on GPB3, DB4-DB7 on GPB4-GPB7. DB0-DB3 are tied to ground and R/W to
//    ground, so the LCD is write-only and its busy flag unreadable. SPI
//    frames are an opcode (0100 A2 A1 A0 R/W, the address bits checked only
//    with IOCON.HAEN), the register address, then data at the advancing
//    pointer.
//  - An MCP4161 digital potentiometer (CS# on AN with R5 10 kOhm pull-up)
//    sets the LCD's contrast voltage from its wiper (DS22059B section 7:
//    16-bit commands AD3:AD0 C1:C0 D9:D8 then D7:D0, write C = 00; 8-bit
//    increment C = 01 and decrement C = 10; wiper 0 is address 0, 0-256,
//    mid-scale at power-on). Only the volatile wiper is modelled; the
//    MCP4161 has no SDO line on the Click. MikroElektronika's driver writes
//    255 - contrast: a low wiper is a dark display.
//  - The backlight is switched by a transistor from PWM, R1 1 kOhm pulling
//    it on.
//  - The ST7066U follows the HD44780's instruction set: it starts in 8-bit
//    mode, one line, display off; each falling E latches DB7-DB0 (a nibble
//    at a time, high first, once function set picks 4 bits), RS choosing
//    data or instruction. Clear, home, entry mode, display on/off with
//    cursor and blink, cursor and display shift, function set, CGRAM and
//    DDRAM addresses, data to DDRAM (two lines of 40 at 00h and 40h, or one
//    of 80) or CGRAM. Execution times are not modelled. The panel shows
//    codes 00h-0Fh from CGRAM, 20h-7Fh in a 5x7 font with the A00 ROM's yen
//    and arrows, and nothing for the ROM's other codes. Until the first
//    instruction the first line shows blocks, as a powered, uninitialised
//    module does.
//  - The picture: blue background, white dots (as the Click's product
//    photograph shows; the LMB162XFW manual describes a yellow-green part),
//    their strength following the contrast wiper, dim with the backlight
//    off. The window's size is estimated from the photograph.
// Not checked against a physical Click.
//
// The MCP23S17 (MCP23017/MCP23S17 data sheet DS20001952D, section 3):
//  - Registers in two layouts: IOCON.BANK = 0 pairs each port A register
//    with its port B twin (00h IODIRA, 01h IODIRB ... 15h OLATB), BANK = 1
//    puts port A at 00h-0Ah and port B at 10h-1Ah. IOCON appears at both of
//    its addresses. Power-on: IODIR FFh, everything else 0.
//  - The address pointer advances after each byte (IOCON.SEQOP = 0),
//    rolling over to 00h after the last register; in byte mode (SEQOP = 1)
//    it stays, except that with BANK = 0 it toggles within an A/B pair.
//  - Pads: an output (IODIR 0) drives OLAT; an input reads an external
//    driver, else its 100 kOhm pull-up (GPPU), else it floats (read as 0
//    here). GPIO reads the pads, inputs inverted by IPOL; writing GPIO
//    writes OLAT.
//  - Interrupt on change, for inputs with GPINTEN set: against the previous
//    value (INTCON 0) or against DEFVAL (INTCON 1). The first event
//    captures GPIO into INTCAP and sets INTF; the port's interrupt stays
//    active until GPIO or INTCAP of that port is read, which also takes the
//    pads as the new previous value. A pin that still differs from DEFVAL
//    raises it again at once.
//  - INTA follows port A, INTB port B, or either with IOCON.MIRROR;
//    active-low push-pull, active-high with INTPOL, open-drain (active low,
//    released otherwise) with ODR. RESET# low holds the power-on state.
// Not modelled: the slew-rate control (DISSLW).
//
// Pads (PP_PadDevice): @csPin (the MCP23S17's CS#), @cs2Pin (the MCP4161's
// CS#), @resetPin (RESET#), @backlightPin in; @intPin (INTB) out. RESET#
// has no resistor on the Click: as on pp-qemu it reads high while nothing
// drives it, so it holds the reset only while the MCU drives its pad low.
// "Frame" (pp-qemu's "frame": base64 of 296 x 82 RGB565 pixels, 2 bytes
// each, high byte first, rows top to bottom), "FrameGen" (moves when the
// picture may have changed), "Text" (the two visible lines, separated by a
// newline), "Contrast" (the MCP4161's wiper, 0-256) and "BacklightOn" are
// what the bench shows.
//

using System;
using System.Text;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_ClickLcdmini : PP_PadDevice, IPP_SpiDevice
    {
        public PP_ClickLcdmini(IMachine machine, int csPin = -1, int cs2Pin = -1,
            int resetPin = -1, int backlightPin = -1, int intPin = -1, string port = "port")
            : base(machine, port)
        {
            this.csPin = csPin;
            this.cs2Pin = cs2Pin;
            this.resetPin = resetPin;
            this.backlightPin = backlightPin;
            this.intPin = intPin;
            io = new Mcp23x17(this);
            blink = new PadTimer(this, "lcdmini-blink", Blink);
            PowerOn();
        }

        public int PanelWidth => FrameW;
        public int PanelHeight => FrameH;
        public uint FrameGen { get; private set; }

        public string Frame
        {
            get
            {
                var fb = new ushort[FrameW * FrameH];
                var bytes = new byte[fb.Length * 2];
                Render(fb);
                for(var i = 0; i < fb.Length; i++)
                {
                    bytes[2 * i] = (byte)(fb[i] >> 8);
                    bytes[2 * i + 1] = (byte)fb[i];
                }
                return Convert.ToBase64String(bytes);
            }
        }

        public string Text
        {
            get
            {
                var text = new StringBuilder();
                for(var line = 0; line < Lines; line++)
                {
                    for(var col = 0; col < Cols; col++)
                    {
                        var code = displayOn ? Visible(line, col) : (byte)' ';
                        text.Append(code >= 0x20 && code < 0x7F ? (char)code : '?');
                    }
                    if(line == 0) text.Append('\n');
                }
                return text.ToString();
            }
        }

        public uint Contrast => wiper;

        public bool BacklightOn => backlight;

        // Power-on of the three parts; the pins keep their pads' levels
        public override void Reset()
        {
            PowerOn();
            blink.Del();
        }

        public uint SpiTransfer(uint tx)
        {
            uint ret = 0;
            if(!cs) ret = IoByte((byte)tx);
            if(!cs2) PotByte((byte)tx);
            return ret;
        }

        protected override void OnConnect()
        {
            Input(csPin, high =>
            {
                if(cs && !high) ioPhase = 0;
                cs = high;
            });
            Input(cs2Pin, high =>
            {
                if(cs2 && !high) potPhase = 0;
                cs2 = high;
            });
            InputDrivenLow(resetPin, low => io.SetReset(low));
            Input(backlightPin, on =>
            {
                if(on == backlight) return;
                backlight = on;
                Changed();
            });
            io.Update();                    // INTB onto its pad
        }

        private void PowerOn()
        {
            ioPhase = 0;
            potPhase = 0;
            wiper = PotWiperMax / 2;
            portb = 0;
            io.Reset();
            io.InReset = false;
            // ST7066U power-on: 8-bit, one line, display off, increment
            for(var i = 0; i < ddram.Length; i++) ddram[i] = (byte)' ';
            Array.Clear(cgram, 0, cgram.Length);
            ac = 0;
            acCgram = false;
            bus8 = true;
            nibbleLow = false;
            twoLines = false;
            increment = true;
            shiftOnWrite = false;
            displayOn = false;
            cursorOn = false;
            blinkOn = false;
            blinkPhase = false;
            initialised = false;
            shift = 0;
            Changed();
        }

        private void Changed() => FrameGen++;

        // -- the ST7066U ---------------------------------------------------------

        private void BlinkArm()
        {
            if(displayOn && blinkOn)
            {
                blink.After(BlinkNs);
            }
            else
            {
                blink.Del();
                blinkPhase = false;
            }
        }

        private void Blink()
        {
            blinkPhase = !blinkPhase;
            Changed();
            BlinkArm();
        }

        private byte Wrap(int addr)
        {
            if(!twoLines) return (byte)((addr + Ddram) % Ddram);
            // Two lines: 00h-27h and 40h-67h
            if(addr < 0) return 0x67;
            if(addr > 0x67) return 0x00;
            if(addr > 0x27 && addr < 0x40) return (byte)(increment ? 0x40 : 0x27);
            return (byte)addr;
        }

        private int Index(byte addr) => twoLines && addr >= 0x40 ? 40 + (addr - 0x40) : addr;

        private void ShiftDisplay(bool right)
        {
            var width = twoLines ? 40 : Ddram;
            shift = (shift + (right ? width - 1 : 1)) % width;
        }

        private void Step()
        {
            if(acCgram) ac = (byte)((ac + (increment ? 1 : Cgram - 1)) % Cgram);
            else ac = Wrap(ac + (increment ? 1 : -1));
        }

        private void Instruction(byte op)
        {
            initialised = true;
            if((op & 0x80) != 0)                    // set DDRAM address
            {
                ac = Wrap(op & 0x7F);
                acCgram = false;
            }
            else if((op & 0x40) != 0)               // set CGRAM address
            {
                ac = (byte)(op & 0x3F);
                acCgram = true;
            }
            else if((op & 0x20) != 0)               // function set
            {
                bus8 = (op & 0x10) != 0;
                twoLines = (op & 0x08) != 0;
                nibbleLow = false;
            }
            else if((op & 0x10) != 0)               // cursor or display shift
            {
                var right = (op & 0x04) != 0;
                if((op & 0x08) != 0) ShiftDisplay(right);
                else if(!acCgram) ac = Wrap(ac + (right ? 1 : -1));
            }
            else if((op & 0x08) != 0)               // display on/off control
            {
                displayOn = (op & 0x04) != 0;
                cursorOn = (op & 0x02) != 0;
                blinkOn = (op & 0x01) != 0;
                BlinkArm();
            }
            else if((op & 0x04) != 0)               // entry mode set
            {
                increment = (op & 0x02) != 0;
                shiftOnWrite = (op & 0x01) != 0;
            }
            else if((op & 0x02) != 0)               // return home
            {
                ac = 0;
                acCgram = false;
                shift = 0;
            }
            else if((op & 0x01) != 0)               // clear display
            {
                for(var i = 0; i < ddram.Length; i++) ddram[i] = (byte)' ';
                ac = 0;
                acCgram = false;
                shift = 0;
                increment = true;
            }
            Changed();
        }

        private void Data(byte val)
        {
            if(acCgram)
            {
                cgram[ac] = (byte)(val & 0x1F);
            }
            else
            {
                ddram[Index(ac)] = val;
                if(shiftOnWrite) ShiftDisplay(!increment);
            }
            Step();
            Changed();
        }

        // A falling E: DB7-DB4 from GPB7-GPB4, DB3-DB0 tied low
        private void Latch(byte levels)
        {
            byte nib = (byte)(levels >> 4), val;
            if(bus8)
            {
                val = (byte)(nib << 4);
            }
            else if(!nibbleLow)
            {
                nibble = nib;
                nibbleLow = true;
                return;
            }
            else
            {
                val = (byte)(nibble << 4 | nib);
                nibbleLow = false;
            }
            if((levels & LcdRs) != 0) Data(val);
            else Instruction(val);
        }

        // The MCP23S17's pads moved
        private void Pins(int ioPort, byte levels)
        {
            if(ioPort != 1) return;
            if((portb & LcdE) != 0 && (levels & LcdE) == 0)
            {
                Latch(portb);               // data stable before E fell
            }
            portb = levels;
        }

        // -- the picture ---------------------------------------------------------

        // The character cell's dots: bit c of row r is column c from the left
        private void Glyph(byte code, byte[] rows)
        {
            Array.Clear(rows, 0, 8);
            if(code < 0x10)
            {
                for(var r = 0; r < 8; r++)
                {
                    var line = cgram[(code & 7) * 8 + r];
                    for(var c = 0; c < 5; c++)
                    {
                        rows[r] |= (byte)(((line >> (4 - c)) & 1) << c);
                    }
                }
            }
            else if(code >= 0x20 && code < 0x80)
            {
                var g = (code - 0x20) * 5;
                for(var c = 0; c < 5; c++)
                {
                    for(var r = 0; r < 7; r++)
                    {
                        rows[r] |= (byte)(((Font[g + c] >> r) & 1) << c);
                    }
                }
            }
        }

        private byte Visible(int line, int col)
        {
            var width = twoLines ? 40 : Ddram;
            var b = twoLines ? line * 40 : 0;
            if(line != 0 && !twoLines) return (byte)' ';
            return ddram[b + (col + shift) % width];
        }

        private static ushort Rgb565(int r, int g, int b) =>
            (ushort)(((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3));

        private static ushort Mix(byte[] a, byte[] b, int k) =>
            Rgb565(a[0] + (b[0] - a[0]) * k / 256, a[1] + (b[1] - a[1]) * k / 256,
                   a[2] + (b[2] - a[2]) * k / 256);

        private void Render(ushort[] fb)
        {
            var bg = backlight ? BgLit : BgDark;
            var on = backlight ? DotLit : DotDark;
            // Contrast: a low wiper is a low LCD voltage, a strong picture
            var k = (int)Math.Min(256, (PotWiperMax - wiper) * 360 / PotWiperMax);
            var back = Rgb565(bg[0], bg[1], bg[2]);
            var dotOff = Mix(bg, on, 24);
            var dotOn = Mix(bg, on, k);
            var cursor = twoLines && ac >= 0x40 ? 40 + ac - 0x40 : ac;
            var rows = new byte[8];

            for(var i = 0; i < fb.Length; i++) fb[i] = back;
            for(var line = 0; line < Lines; line++)
            {
                for(var col = 0; col < Cols; col++)
                {
                    var width = twoLines ? 40 : Ddram;
                    var at = (twoLines ? line * 40 : 0) + (col + shift) % width;
                    var here = !acCgram && at == cursor && (line == 0 || twoLines);

                    if(!initialised)
                    {
                        for(var r = 0; r < 8; r++) rows[r] = (byte)(line == 0 ? 0x1F : 0);
                    }
                    else if(!displayOn)
                    {
                        Array.Clear(rows, 0, 8);
                    }
                    else
                    {
                        Glyph(Visible(line, col), rows);
                        if(here && cursorOn) rows[7] = 0x1F;
                        if(here && blinkOn && blinkPhase)
                        {
                            for(var r = 0; r < 8; r++) rows[r] = 0x1F;
                        }
                    }
                    for(var r = 0; r < 8; r++)
                    {
                        for(var c = 0; c < 5; c++)
                        {
                            var px = ((rows[r] >> c) & 1) != 0 ? dotOn : dotOff;
                            var x = TextX + col * CellW + c * Dot;
                            var y = TextY + line * CellH + r * Dot;
                            for(var dy = 0; dy < Dot - 1; dy++)
                            {
                                for(var dx = 0; dx < Dot - 1; dx++)
                                {
                                    fb[(y + dy) * FrameW + x + dx] = px;
                                }
                            }
                        }
                    }
                }
            }
        }

        // -- the two SPI parts ---------------------------------------------------

        private uint IoByte(byte val)
        {
            byte ret = 0;
            switch(ioPhase)
            {
                case 0:
                    ioRead = (val & 1) != 0;
                    ioIgnore = (val & 0xF0) != 0x40 ||
                               ((io.Iocon & Mcp23x17.IoconHaen) != 0 && (val & 0x0E) != 0);
                    ioPhase = 1;
                    break;
                case 1:
                    if(!ioIgnore) io.Ptr = val;
                    ioPhase = 2;
                    break;
                default:
                    if(ioIgnore) break;
                    if(ioRead) ret = io.Read();
                    else io.Write(val);
                    break;
            }
            return ret;
        }

        private void PotByte(byte val)
        {
            int addr, op;
            if(potPhase == 1)
            {
                addr = potCmd >> 4;
                if((potCmd & 0x0C) == 0x0C)
                {
                    // the read's data byte: the Click has no SDO
                }
                else if(addr == 0)
                {
                    wiper = (uint)Math.Min(PotWiperMax, (potCmd & 3) << 8 | val);
                    Changed();
                }
                // a write to another address: not modelled
                potPhase = 0;
                return;
            }
            addr = val >> 4;
            op = (val >> 2) & 3;
            switch(op)
            {
                case 0:                             // write: a data byte follows
                case 3:                             // read: no SDO on the Click
                    potCmd = val;
                    potPhase = 1;
                    break;
                default:                            // increment, decrement
                    if(addr == 0)
                    {
                        if(op == 1 && wiper < PotWiperMax) wiper++;
                        else if(op == 2 && wiper > 0) wiper--;
                        Changed();
                    }
                    break;
            }
        }

        // The MCP23S17's register file, pins and interrupts: pp-qemu's
        // Mcp23x17 core (hw/gpio/mchp_mcp23x17.c)
        private sealed class Mcp23x17
        {
            public Mcp23x17(PP_ClickLcdmini owner)
            {
                this.owner = owner;
            }

            public const int Iodir = 0, Ipol = 1, Gpinten = 2, Defval = 3, Intcon = 4,
                IoconReg = 5, Gppu = 6, Intf = 7, Intcap = 8, Gpio = 9, Olat = 10, Nregs = 11;
            public const byte IoconBank = 0x80, IoconMirror = 0x40, IoconSeqop = 0x20,
                IoconHaen = 0x08, IoconOdr = 0x04, IoconIntpol = 0x02;

            public byte Iocon => reg[0, IoconReg];      // shared: port A's

            public byte Ptr { get; set; }               // address pointer

            public bool InReset { get; set; }

            // Register and port of address @addr; false for an unused address
            private bool Decode(byte addr, out int r, out int p)
            {
                if((Iocon & IoconBank) != 0)
                {
                    p = (addr >> 4) & 1;
                    r = addr & 0x0F;
                    return addr < 0x20 && r < Nregs;
                }
                p = addr & 1;
                r = addr >> 1;
                return addr < 2 * Nregs;
            }

            private void Advance()
            {
                var bank = (Iocon & IoconBank) != 0;
                if((Iocon & IoconSeqop) != 0)
                {
                    if(!bank) Ptr ^= 1;             // toggle within the A/B pair
                    return;
                }
                if(!bank) Ptr = (byte)((Ptr + 1) % (2 * Nregs));
                else if((Ptr & 0x0F) + 1 < Nregs) Ptr++;
                else Ptr = (byte)((Ptr & 0x10) != 0 ? 0x00 : 0x10);
            }

            public byte Pads(int p)
            {
                var dirIn = reg[p, Iodir];
                var ext = (byte)(extMask[p] & dirIn);
                var pull = (byte)(reg[p, Gppu] & dirIn & ~ext);
                return (byte)((reg[p, Olat] & ~dirIn) | (extLevel[p] & ext) | pull);
            }

            private byte GpioOf(int p) => (byte)(Pads(p) ^ (reg[p, Ipol] & reg[p, Iodir]));

            private void DriveInt(int pin, bool active)
            {
                int level;
                if((Iocon & IoconOdr) != 0) level = active ? 0 : -1;
                else if((Iocon & IoconIntpol) != 0) level = active ? 1 : 0;
                else level = active ? 0 : 1;
                owner.IntPin(pin, level);
            }

            public void Update()
            {
                var mirror = (Iocon & IoconMirror) != 0;
                for(var p = 0; p < 2; p++)
                {
                    var pads = Pads(p);
                    var armed = (byte)(reg[p, Gpinten] & reg[p, Iodir]);
                    var against = (byte)((reg[p, Defval] & reg[p, Intcon]) |
                                         (refv[p] & ~reg[p, Intcon]));
                    var hit = (byte)((pads ^ against) & armed);
                    if(!pending[p] && hit != 0 && !InReset)
                    {
                        pending[p] = true;
                        reg[p, Intf] = hit;
                        reg[p, Intcap] = GpioOf(p);
                    }
                    if(pads != levels[p])
                    {
                        levels[p] = pads;
                        owner.Pins(p, pads);
                    }
                }
                DriveInt(0, pending[0] || (mirror && pending[1]));
                DriveInt(1, pending[1] || (mirror && pending[0]));
            }

            private void ClearInt(int p)
            {
                pending[p] = false;
                reg[p, Intf] = 0;
                refv[p] = Pads(p);
            }

            public void Reset()
            {
                Array.Clear(reg, 0, reg.Length);
                reg[0, Iodir] = 0xFF;
                reg[1, Iodir] = 0xFF;
                Ptr = 0;
                for(var p = 0; p < 2; p++)
                {
                    pending[p] = false;
                    refv[p] = Pads(p);
                }
                Update();
            }

            public byte Read()                      // at the pointer, advances
            {
                byte val = 0;
                if(!Decode(Ptr, out var r, out var p))
                {
                    // an unused address reads 0
                }
                else if(r == Gpio)
                {
                    val = GpioOf(p);
                    ClearInt(p);
                    Update();
                }
                else if(r == Intcap)
                {
                    val = reg[p, r];
                    ClearInt(p);
                    Update();
                }
                else if(r == IoconReg)
                {
                    val = Iocon;
                }
                else
                {
                    val = reg[p, r];
                }
                Advance();
                return val;
            }

            public void Write(byte val)
            {
                if(InReset) return;
                if(Decode(Ptr, out var r, out var p))
                {
                    switch(r)
                    {
                        case Intf:
                        case Intcap:
                            break;                  // read-only
                        case IoconReg:
                            reg[0, IoconReg] = (byte)(val & 0xFE);
                            break;
                        case Gpio:
                            reg[p, Olat] = val;
                            break;
                        default:
                            reg[p, r] = val;
                            break;
                    }
                    Update();
                }
                Advance();
            }

            public void SetReset(bool low)
            {
                if(low)
                {
                    InReset = false;
                    Reset();
                }
                InReset = low;
            }

            private readonly PP_ClickLcdmini owner;
            private readonly byte[,] reg = new byte[2, Nregs];
            private readonly byte[] extMask = new byte[2];      // external drivers on the pads
            private readonly byte[] extLevel = new byte[2];
            private readonly byte[] refv = new byte[2];         // pin-change reference
            private readonly byte[] levels = new byte[2];       // pads as last reported
            private readonly bool[] pending = new bool[2];      // a port's interrupt
        }

        // INTA (0) is not connected on the Click; INTB (1) is on INT
        private void IntPin(int pin, int level)
        {
            if(pin == 1) Drive(intPin, level);
        }

        private const byte LcdRs = 1 << 2, LcdE = 1 << 3;       // on port B
        private const int Cols = 16, Lines = 2, Ddram = 80, Cgram = 64;
        private const long BlinkNs = 409 * 1000000L;
        // The picture: 3-pixel dots (2 lit, 1 gap), cells of 5x8 dots
        private const int Dot = 3, CellW = 6 * Dot, CellH = 10 * Dot;
        private const int FrameW = 296, FrameH = 82, TextX = 6, TextY = 14;
        private const uint PotWiperMax = 256;

        private static readonly byte[] BgLit = { 36, 72, 222 }, BgDark = { 14, 22, 66 },
            DotLit = { 236, 242, 255 }, DotDark = { 70, 80, 120 };

        // 20h (space) to 7Fh, five bytes a character, a column a byte, bit 0
        // at the top
        private static readonly byte[] Font =
        {
            0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x5F, 0x00, 0x00, 0x00, 0x07, 0x00, 0x07, 0x00, 0x14, 0x7F, 0x14, 0x7F, 0x14,
            0x24, 0x2A, 0x7F, 0x2A, 0x12, 0x23, 0x13, 0x08, 0x64, 0x62, 0x36, 0x49, 0x55, 0x22, 0x50, 0x00, 0x05, 0x03, 0x00, 0x00,
            0x00, 0x1C, 0x22, 0x41, 0x00, 0x00, 0x41, 0x22, 0x1C, 0x00, 0x14, 0x08, 0x3E, 0x08, 0x14, 0x08, 0x08, 0x3E, 0x08, 0x08,
            0x00, 0x50, 0x30, 0x00, 0x00, 0x08, 0x08, 0x08, 0x08, 0x08, 0x00, 0x60, 0x60, 0x00, 0x00, 0x20, 0x10, 0x08, 0x04, 0x02,
            0x3E, 0x51, 0x49, 0x45, 0x3E, 0x00, 0x42, 0x7F, 0x40, 0x00, 0x42, 0x61, 0x51, 0x49, 0x46, 0x21, 0x41, 0x45, 0x4B, 0x31,
            0x18, 0x14, 0x12, 0x7F, 0x10, 0x27, 0x45, 0x45, 0x45, 0x39, 0x3C, 0x4A, 0x49, 0x49, 0x30, 0x01, 0x71, 0x09, 0x05, 0x03,
            0x36, 0x49, 0x49, 0x49, 0x36, 0x06, 0x49, 0x49, 0x29, 0x1E, 0x00, 0x36, 0x36, 0x00, 0x00, 0x00, 0x56, 0x36, 0x00, 0x00,
            0x08, 0x14, 0x22, 0x41, 0x00, 0x14, 0x14, 0x14, 0x14, 0x14, 0x00, 0x41, 0x22, 0x14, 0x08, 0x02, 0x01, 0x51, 0x09, 0x06,
            0x32, 0x49, 0x79, 0x41, 0x3E, 0x7E, 0x11, 0x11, 0x11, 0x7E, 0x7F, 0x49, 0x49, 0x49, 0x36, 0x3E, 0x41, 0x41, 0x41, 0x22,
            0x7F, 0x41, 0x41, 0x22, 0x1C, 0x7F, 0x49, 0x49, 0x49, 0x41, 0x7F, 0x09, 0x09, 0x09, 0x01, 0x3E, 0x41, 0x49, 0x49, 0x7A,
            0x7F, 0x08, 0x08, 0x08, 0x7F, 0x00, 0x41, 0x7F, 0x41, 0x00, 0x20, 0x40, 0x41, 0x3F, 0x01, 0x7F, 0x08, 0x14, 0x22, 0x41,
            0x7F, 0x40, 0x40, 0x40, 0x40, 0x7F, 0x02, 0x0C, 0x02, 0x7F, 0x7F, 0x04, 0x08, 0x10, 0x7F, 0x3E, 0x41, 0x41, 0x41, 0x3E,
            0x7F, 0x09, 0x09, 0x09, 0x06, 0x3E, 0x41, 0x51, 0x21, 0x5E, 0x7F, 0x09, 0x19, 0x29, 0x46, 0x46, 0x49, 0x49, 0x49, 0x31,
            0x01, 0x01, 0x7F, 0x01, 0x01, 0x3F, 0x40, 0x40, 0x40, 0x3F, 0x1F, 0x20, 0x40, 0x20, 0x1F, 0x3F, 0x40, 0x38, 0x40, 0x3F,
            0x63, 0x14, 0x08, 0x14, 0x63, 0x07, 0x08, 0x70, 0x08, 0x07, 0x61, 0x51, 0x49, 0x45, 0x43, 0x00, 0x7F, 0x41, 0x41, 0x00,
            0x15, 0x16, 0x7C, 0x16, 0x15, 0x00, 0x41, 0x41, 0x7F, 0x00, 0x04, 0x02, 0x01, 0x02, 0x04, 0x40, 0x40, 0x40, 0x40, 0x40,
            0x00, 0x01, 0x02, 0x04, 0x00, 0x20, 0x54, 0x54, 0x54, 0x78, 0x7F, 0x48, 0x44, 0x44, 0x38, 0x38, 0x44, 0x44, 0x44, 0x20,
            0x38, 0x44, 0x44, 0x48, 0x7F, 0x38, 0x54, 0x54, 0x54, 0x18, 0x08, 0x7E, 0x09, 0x01, 0x02, 0x0C, 0x52, 0x52, 0x52, 0x3E,
            0x7F, 0x08, 0x04, 0x04, 0x78, 0x00, 0x44, 0x7D, 0x40, 0x00, 0x20, 0x40, 0x44, 0x3D, 0x00, 0x7F, 0x10, 0x28, 0x44, 0x00,
            0x00, 0x41, 0x7F, 0x40, 0x00, 0x7C, 0x04, 0x18, 0x04, 0x78, 0x7C, 0x08, 0x04, 0x04, 0x78, 0x38, 0x44, 0x44, 0x44, 0x38,
            0x7C, 0x14, 0x14, 0x14, 0x08, 0x08, 0x14, 0x14, 0x18, 0x7C, 0x7C, 0x08, 0x04, 0x04, 0x08, 0x48, 0x54, 0x54, 0x54, 0x20,
            0x04, 0x3F, 0x44, 0x40, 0x20, 0x3C, 0x40, 0x40, 0x20, 0x7C, 0x1C, 0x20, 0x40, 0x20, 0x1C, 0x3C, 0x40, 0x30, 0x40, 0x3C,
            0x44, 0x28, 0x10, 0x28, 0x44, 0x0C, 0x50, 0x50, 0x50, 0x3C, 0x44, 0x64, 0x54, 0x4C, 0x44, 0x00, 0x08, 0x36, 0x41, 0x00,
            0x00, 0x00, 0x7F, 0x00, 0x00, 0x00, 0x41, 0x36, 0x08, 0x00, 0x08, 0x08, 0x2A, 0x1C, 0x08, 0x08, 0x1C, 0x2A, 0x08, 0x08,
        };

        private readonly int csPin, cs2Pin, resetPin, backlightPin, intPin;
        private readonly Mcp23x17 io;
        private readonly PadTimer blink;
        private bool cs = true, cs2 = true;         // CS# levels: pulled up
        private int ioPhase;                        // 0 opcode, 1 address, 2 data
        private bool ioRead, ioIgnore;
        private int potPhase;                       // 0 command, 1 data
        private byte potCmd;
        private uint wiper;
        private bool backlight = true;              // R1 pulls it on
        private byte portb;                         // port B as last seen

        // ST7066U
        private readonly byte[] ddram = new byte[Ddram];
        private readonly byte[] cgram = new byte[Cgram];
        private byte ac;                            // address counter
        private bool acCgram;                       // AC addresses CGRAM
        private bool bus8;                          // 8-bit interface
        private bool nibbleLow;                     // 4-bit: the high nibble came
        private byte nibble;
        private bool twoLines, increment, shiftOnWrite, displayOn, cursorOn, blinkOn;
        private bool blinkPhase;
        private bool initialised;                   // an instruction arrived
        private int shift;                          // display shift, 0..39
    }
}
