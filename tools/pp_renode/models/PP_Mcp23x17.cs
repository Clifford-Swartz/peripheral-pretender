//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The register file, pins and interrupt logic the Microchip MCP23017 (I2C)
// and MCP23S17 (SPI) 16-bit I/O expanders share, for Renode: a port of
// pp-qemu's Mcp23x17 (hw/gpio/mchp_mcp23x17.c), which follows the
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
// Not modelled: the slew-rate control (DISSLW).
//
// Not a peripheral: the bus side owns one. PP_Mcp23017 (the Expand 2
// Click, I2C: the first byte written sets the pointer) and PP_ClickLcdmini
// (its MCP23S17, SPI: an opcode, the register address, then data) set Ptr
// and move bytes through Read() and Write().
//   @interrupt     INTA (0) or INTB (1) at 0, 1, or -1 (released: open
//                  drain)
//   @pinsChanged   called whenever a port's pads have changed, with the
//                  port (0: A, 1: B) and its pads
//

using System;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public sealed class PP_Mcp23x17
    {
        public PP_Mcp23x17(Action<int, int> interrupt, Action<int, byte> pinsChanged = null)
        {
            this.interrupt = interrupt;
            this.pinsChanged = pinsChanged;
        }

        // Register order within a port (the BANK = 1 layout)
        public const int Iodir = 0, Ipol = 1, Gpinten = 2, Defval = 3, Intcon = 4, IoconReg = 5,
            Gppu = 6, Intf = 7, Intcap = 8, Gpio = 9, Olat = 10, NRegs = 11;
        public const byte IoconBank = 0x80, IoconMirror = 0x40, IoconSeqop = 0x20,
            IoconHaen = 0x08, IoconOdr = 0x04, IoconIntpol = 0x02;

        // IOCON is shared by the two ports: port A's
        public byte Iocon => regs[0][IoconReg];

        // The address pointer
        public byte Ptr { get; set; }

        public bool InReset { get; private set; }

        // Register and port of address @addr; false for an unused address
        public bool Decode(byte addr, out int reg, out int port)
        {
            if((Iocon & IoconBank) != 0)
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
            var mirror = (Iocon & IoconMirror) != 0;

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
            else if(reg == IoconReg)
            {
                val = Iocon;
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
                    case IoconReg:
                        regs[0][IoconReg] = (byte)(val & 0xFE);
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
            var bank = (Iocon & IoconBank) != 0;

            if((Iocon & IoconSeqop) != 0)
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
            int level;

            if((Iocon & IoconOdr) != 0) level = active ? 0 : -1;
            else if((Iocon & IoconIntpol) != 0) level = active ? 1 : 0;
            else level = active ? 0 : 1;
            interrupt?.Invoke(pin, level);
        }

        private void ClearInt(int port)
        {
            pending[port] = false;
            regs[port][Intf] = 0;
            reference[port] = Pads(port);
        }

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
