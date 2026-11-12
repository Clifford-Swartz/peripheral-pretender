//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip MCP23017 16-bit I2C I/O expander (the Expand 2 Click) for
// Renode: a port of pp-qemu's hw/gpio/mchp_mcp23x17.c. The register file,
// pins and interrupt logic are PP_Mcp23x17 (PP_Mcp23x17.cs, with what the
// data sheet, DS20001952D section 3, says of them), which the MCP23S17 of
// the LCD mini Click stands on too; this is the I2C side, where the first
// byte written sets the address pointer.
//  - On the MCP23017, GPA7 and GPB7 are outputs only (revision D, section
//    3.5.1: IO7 must be written 0). They still work as inputs here, and a
//    write of IODIR with IO7 set logs a warning.
// Not modelled: the I2C general call and the 1.7 MHz high-speed mode.
//
// Expand 2 Click (MikroElektronika, schematic v100): an MCP23017 at 0x20
// (A2..A0 to ground through J3-J5, 100 kOhm pull-ups for the other
// position), INTA on INT (J2), RESET# on RST with no pull resistor, the
// ports on two headers. Not checked against a physical Click.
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
            core = new PP_Mcp23x17(DriveInt);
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
                if(core.Decode(core.Ptr, out var reg, out var port) && reg == PP_Mcp23x17.Iodir &&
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

        private readonly PP_Mcp23x17 core;
        private readonly int[] intPin;
        private readonly int[] intLevel = { int.MinValue, int.MinValue };
        private readonly int resetPin;
        private readonly string portName;
        private IPP_Port mcu;
        private bool wantPtr;                   // next byte written: the pointer
        private ushort grounded;                // "pa0".."pb7" held down
        private ushort driveMask, driveLevel;   // "drive"
    }
}
