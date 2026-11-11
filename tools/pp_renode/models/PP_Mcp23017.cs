//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip MCP23017 16-bit I2C I/O expander (the Expand 2 Click) for
// Renode: a port of pp-qemu's hw/gpio/mchp_mcp23x17.c, which follows the
// MCP23017/MCP23S17 data sheet (DS20001952D), section 3:
//  - Registers in two layouts: IOCON.BANK = 0 pairs each port A register
//    with its port B twin (00h IODIRA, 01h IODIRB ... 15h OLATB), BANK = 1
//    puts port A at 00h-0Ah and port B at 10h-1Ah. IOCON appears at both
//    of its addresses. Power-on: IODIR FFh, everything else 0.
//  - The address pointer advances after each byte (IOCON.SEQOP = 0),
//    rolling over to 00h after the last register; in byte mode (SEQOP = 1)
//    it stays, except that with BANK = 0 it toggles within an A/B pair.
//  - Pads: an output (IODIR 0) drives OLAT; an input reads an external
//    driver, else its 100 kOhm pull-up (GPPU), else it floats (read as 0
//    here). GPIO reads the pads, inputs inverted by IPOL; writing GPIO
//    writes OLAT.
//  - Interrupt on change, for inputs with GPINTEN set: against the
//    previous value (INTCON 0) or against DEFVAL (INTCON 1). The first
//    event captures GPIO into INTCAP and sets INTF; the port's interrupt
//    stays active until GPIO or INTCAP of that port is read, which also
//    takes the pads as the new previous value. A pin that still differs
//    from DEFVAL raises it again at once.
//  - INTA follows port A, INTB port B, or either with IOCON.MIRROR;
//    active-low push-pull, active-high with INTPOL, open-drain (active
//    low, released otherwise) with ODR. RESET# low holds the power-on
//    state.
//  - On the MCP23017, GPA7 and GPB7 are outputs only (revision D, section
//    3.5.1: IO7 must be written 0). They still work as inputs here, and a
//    write of IODIR with IO7 set logs a warning.
// Not modelled: the slew-rate control (DISSLW), the I2C general call and
// the 1.7 MHz high-speed mode.
//
// Expand 2 Click (MikroElektronika, schematic v100): an MCP23017 at 0x20
// (A2..A0 to ground through J3-J5, 100 kOhm pull-ups for the other
// position), INTA on INT (J2), RESET# on RST with no pull resistor, the
// ports on two headers. Not checked against a physical Click.
//
// PP_Mcp23017.Mcp23x17 is pp-qemu's Mcp23x17: the register file, pins and
// interrupt logic the MCP23017 and the MCP23S17 share; the bus side (I2C
// here, the first byte written sets the pointer) sets the address pointer
// and moves bytes through Read() and Write().
//
// On a SERCOM's I2C bus: "ext1_expand2: Miscellaneous.PP_Mcp23017 @
// sercom2 0x20". INTA and INTB drive pads @intaPin and @intbPin (0/1
// push-pull, or 0 and released with IOCON.ODR); RESET# is pad @resetPin:
// the MCU driving it low holds the registers at their power-on values,
// and, as in pp-qemu (whose pad line is -1 then), a pad the MCU does not
// drive reads high. "Levels" is pp-qemu's "levels" (the pads, GPA in bits
// 7:0, GPB in 15:8), "Drive" its "drive" ("<mask> <level>" in hex:
// external drivers on the pads) and "Pa0".."Pa7", "Pb0".."Pb7" its
// "pa0".."pb7" (that pad held to ground, as a button on the Click's
// header would).
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mcp23017 : PP_PadDevice, IPP_I2CDevice
    {
        public PP_Mcp23017(IMachine machine, int address = 0x20, int intaPin = -1,
            int resetPin = -1, int intbPin = -1, string port = "port") : base(machine, port)
        {
            I2CAddress = address;
            intPin = new[] { intaPin, intbPin };
            this.resetPin = resetPin;
            portName = port;
            core = new Mcp23x17(DriveInt);
            Reset();
        }

        public int I2CAddress { get; }

        // The pads: GPA in bits 7:0, GPB in 15:8
        public uint Levels => (uint)(core.Pads(0) | core.Pads(1) << 8);

        // "<mask> <level>" in hex: external drivers on the pads
        public new string Drive
        {
            get => string.Format("{0:x} {1:x}", driveMask, driveLevel);
            set
            {
                // sscanf(value, "%x %x", &mask, &level) == 2
                var i = 0;
                uint mask = 0, level = 0;
                if(value == null || !ScanHex(value, ref i, out mask) ||
                   !ScanHex(value, ref i, out level) || mask > 0xFFFF)
                {
                    throw new RecoverableException("drive must be \"<mask> <level>\" in hex");
                }
                driveMask = (ushort)mask;
                driveLevel = (ushort)(level & mask);
                Apply();
            }
        }

        // A pad held to ground
        public bool Pa0 { get => Held(0); set => Hold(0, value); }
        public bool Pa1 { get => Held(1); set => Hold(1, value); }
        public bool Pa2 { get => Held(2); set => Hold(2, value); }
        public bool Pa3 { get => Held(3); set => Hold(3, value); }
        public bool Pa4 { get => Held(4); set => Hold(4, value); }
        public bool Pa5 { get => Held(5); set => Hold(5, value); }
        public bool Pa6 { get => Held(6); set => Hold(6, value); }
        public bool Pa7 { get => Held(7); set => Hold(7, value); }
        public bool Pb0 { get => Held(8); set => Hold(8, value); }
        public bool Pb1 { get => Held(9); set => Hold(9, value); }
        public bool Pb2 { get => Held(10); set => Hold(10, value); }
        public bool Pb3 { get => Held(11); set => Hold(11, value); }
        public bool Pb4 { get => Held(12); set => Hold(12, value); }
        public bool Pb5 { get => Held(13); set => Hold(13, value); }
        public bool Pb6 { get => Held(14); set => Hold(14, value); }
        public bool Pb7 { get => Held(15); set => Hold(15, value); }

        // As pp-qemu's reset: the registers; RESET#'s level and what the
        // bench holds or drives stay
        public override void Reset()
        {
            wantPtr = false;
            core.Reset();
        }

        protected override void OnConnect()
        {
            // pp-qemu's pad line into "reset": the level the MCU drives, -1
            // (read as high: the Click has no resistor on RST) while it does
            // not. IPP_Port.Watch() is that line; Input() would read a
            // floating pad as low
            if(resetPin >= 0 && machine.TryGetByName<IPeripheral>("sysbus." + portName, out var p))
            {
                mcu = p as IPP_Port;
                if(mcu != null) mcu.Watch(resetPin, ResetPad);
            }
            ResetPad();
            for(var pin = 0; pin < 2; pin++)
            {
                if(intLevel[pin] != int.MinValue) base.Drive(intPin[pin], intLevel[pin]);
            }
        }

        // -- I2C: the first byte written sets the pointer ------------------------

        public bool I2CStart(bool read)
        {
            if(!read) wantPtr = true;
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(wantPtr)
            {
                wantPtr = false;
                core.Ptr = data;
            }
            else
            {
                if(core.Decode(core.Ptr, out var reg, out var port) && reg == Mcp23x17.Iodir &&
                   (data & 0x80) != 0)
                {
                    this.Log(LogLevel.Warning, "IODIR{0} with IO7 set: GP{0}7 is an output only " +
                             "on the MCP23017", (char)('A' + port));
                }
                core.Write(data);
            }
            return true;
        }

        public byte I2CRecv() => core.Read();

        public void I2CNack() { }

        public void I2CStop() { }

        // -- pins ----------------------------------------------------------------

        private void ResetPad()
        {
            core.SetReset(mcu != null && mcu.PadDriven(resetPin, out var level) && !level);
        }

        // INTA (0) or INTB (1): 0, 1, or -1 released
        private void DriveInt(int pin, int level)
        {
            if(level == intLevel[pin]) return;
            intLevel[pin] = level;
            base.Drive(intPin[pin], level);
        }

        private bool Held(int bit) => (grounded & (1 << bit)) != 0;

        private void Hold(int bit, bool held)
        {
            grounded = (ushort)(held ? grounded | (1 << bit) : grounded & ~(1 << bit));
            Apply();
        }

        private void Apply()
        {
            var mask = (ushort)(driveMask | grounded);
            var level = (ushort)(driveLevel & ~grounded);

            core.Drive(0, (byte)(mask & 0xFF), (byte)(level & 0xFF));
            core.Drive(1, (byte)(mask >> 8), (byte)(level >> 8));
        }

        // %x: white space, a sign, 0x, hex digits
        private static bool ScanHex(string s, ref int i, out uint v)
        {
            v = 0;
            while(i < s.Length && (s[i] == ' ' || (s[i] >= '\t' && s[i] <= '\r'))) i++;
            var negative = false;
            if(i < s.Length && (s[i] == '+' || s[i] == '-'))
            {
                negative = s[i] == '-';
                i++;
            }
            if(i + 2 < s.Length && s[i] == '0' && (s[i + 1] == 'x' || s[i + 1] == 'X') &&
               Uri.IsHexDigit(s[i + 2]))
            {
                i += 2;
            }
            var start = i;
            ulong n = 0;
            for(; i < s.Length && Uri.IsHexDigit(s[i]); i++)
            {
                n = Math.Min(n << 4 | (uint)Uri.FromHex(s[i]), uint.MaxValue);
            }
            if(i == start) return false;
            v = negative ? unchecked((uint)(0 - n)) : (uint)n;
            return true;
        }

        private readonly Mcp23x17 core;
        private readonly int[] intPin;
        private readonly int[] intLevel = { int.MinValue, int.MinValue };
        private readonly int resetPin;
        private readonly string portName;
        private IPP_Port mcu;
        private bool wantPtr;                   // next byte written: the pointer
        private ushort grounded;                // "pa0".."pb7" held down
        private ushort driveMask, driveLevel;   // "drive"

        // The register file, pins and interrupt logic of the MCP23017 and the
        // MCP23S17 (pp-qemu's Mcp23x17). @interrupt: INTA (0) or INTB (1) at
        // 0, 1, or -1 (released: open drain); @pinsChanged: called whenever a
        // port's pads may have changed, with the port and its pads
        public sealed class Mcp23x17
        {
            public Mcp23x17(Action<int, int> interrupt, Action<int, byte> pinsChanged = null)
            {
                this.interrupt = interrupt;
                this.pinsChanged = pinsChanged;
            }

            // Register order within a port (the BANK = 1 layout)
            public const int Iodir = 0, Ipol = 1, Gpinten = 2, Defval = 3, Intcon = 4, Iocon = 5,
                Gppu = 6, Intf = 7, Intcap = 8, Gpio = 9, Olat = 10, NRegs = 11;
            public const byte IoconBank = 0x80, IoconMirror = 0x40, IoconSeqop = 0x20,
                IoconHaen = 0x08, IoconOdr = 0x04, IoconIntpol = 0x02;

            // The address pointer
            public byte Ptr { get; set; }

            public bool InReset { get; private set; }

            // Register and port of address @addr; false for an unused address
            public bool Decode(byte addr, out int reg, out int port)
            {
                if((reg0[Iocon] & IoconBank) != 0)
                {
                    port = (addr >> 4) & 1;
                    reg = addr & 0x0F;
                    return addr < 0x20 && reg < NRegs;
                }
                port = addr & 1;
                reg = addr >> 1;
                return addr < 2 * NRegs;
            }

            public byte Pads(int port)
            {
                var r = regs[port];
                var input = r[Iodir];
                var ext = (byte)(extMask[port] & input);
                var pull = (byte)(r[Gppu] & input & ~ext);

                return (byte)((r[Olat] & ~input) | (extLevel[port] & ext) | pull);
            }

            public void Update()
            {
                var mirror = (reg0[Iocon] & IoconMirror) != 0;

                for(var port = 0; port < 2; port++)
                {
                    var r = regs[port];
                    var pads = Pads(port);
                    var armed = (byte)(r[Gpinten] & r[Iodir]);
                    var against = (byte)((r[Defval] & r[Intcon]) | (reference[port] & ~r[Intcon]));
                    var hit = (byte)((pads ^ against) & armed);

                    if(!pending[port] && hit != 0 && !InReset)
                    {
                        pending[port] = true;
                        r[Intf] = hit;
                        r[Intcap] = GpioValue(port);
                    }
                    if(pads != levels[port])
                    {
                        levels[port] = pads;
                        pinsChanged?.Invoke(port, pads);
                    }
                }
                DriveInt(0, pending[0] || (mirror && pending[1]));
                DriveInt(1, pending[1] || (mirror && pending[0]));
            }

            public void Reset()
            {
                Array.Clear(regs[0], 0, NRegs);
                Array.Clear(regs[1], 0, NRegs);
                regs[0][Iodir] = 0xFF;
                regs[1][Iodir] = 0xFF;
                Ptr = 0;
                for(var port = 0; port < 2; port++)
                {
                    pending[port] = false;
                    reference[port] = Pads(port);
                }
                Update();
            }

            // At the pointer, which advances
            public byte Read()
            {
                byte val = 0;

                if(!Decode(Ptr, out var reg, out var port))
                {
                    Logger.Log(LogLevel.Warning, "mcp23x17: read of unused address 0x{0:X2}", Ptr);
                }
                else if(reg == Gpio)
                {
                    val = GpioValue(port);
                    ClearInt(port);
                    Update();
                }
                else if(reg == Intcap)
                {
                    val = regs[port][reg];
                    ClearInt(port);
                    Update();
                }
                else if(reg == Iocon)
                {
                    val = reg0[Iocon];
                }
                else
                {
                    val = regs[port][reg];
                }
                Advance();
                return val;
            }

            public void Write(byte val)
            {
                if(InReset) return;
                if(!Decode(Ptr, out var reg, out var port))
                {
                    Logger.Log(LogLevel.Warning, "mcp23x17: write of unused address 0x{0:X2}", Ptr);
                }
                else
                {
                    switch(reg)
                    {
                        case Intf:
                        case Intcap:
                            break;                      // read-only
                        case Iocon:
                            reg0[Iocon] = (byte)(val & 0xFE);
                            break;
                        case Gpio:
                            regs[port][Olat] = val;
                            break;
                        default:
                            regs[port][reg] = val;
                            break;
                    }
                    Update();
                }
                Advance();
            }

            // RESET#: low holds the power-on state
            public void SetReset(bool low)
            {
                if(low)
                {
                    InReset = false;
                    Reset();
                }
                InReset = low;
            }

            // External drivers on a port's pads
            public void Drive(int port, byte mask, byte level)
            {
                extMask[port] = mask;
                extLevel[port] = (byte)(level & mask);
                Update();
            }

            private void Advance()
            {
                var bank = (reg0[Iocon] & IoconBank) != 0;

                if((reg0[Iocon] & IoconSeqop) != 0)
                {
                    if(!bank) Ptr ^= 1;                 // toggle within the A/B pair
                    return;
                }
                if(!bank) Ptr = (byte)((Ptr + 1) % (2 * NRegs));
                else if((Ptr & 0x0F) + 1 < NRegs) Ptr++;
                else Ptr = (byte)((Ptr & 0x10) != 0 ? 0x00 : 0x10);
            }

            private byte GpioValue(int port)
            {
                var r = regs[port];
                return (byte)(Pads(port) ^ (r[Ipol] & r[Iodir]));
            }

            private void DriveInt(int pin, bool active)
            {
                var iocon = reg0[Iocon];
                int level;

                if((iocon & IoconOdr) != 0) level = active ? 0 : -1;
                else if((iocon & IoconIntpol) != 0) level = active ? 1 : 0;
                else level = active ? 0 : 1;
                interrupt?.Invoke(pin, level);
            }

            private void ClearInt(int port)
            {
                pending[port] = false;
                regs[port][Intf] = 0;
                reference[port] = Pads(port);
            }

            // IOCON is shared: regs[0]
            private byte[] reg0 => regs[0];

            private readonly Action<int, int> interrupt;
            private readonly Action<int, byte> pinsChanged;
            private readonly byte[][] regs = { new byte[NRegs], new byte[NRegs] };
            private readonly byte[] extMask = new byte[2];      // external drivers on the pads
            private readonly byte[] extLevel = new byte[2];
            private readonly byte[] reference = new byte[2];    // pin-change reference
            private readonly byte[] levels = new byte[2];       // pads as last reported
            private readonly bool[] pending = new bool[2];      // a port's interrupt
        }
    }
}
