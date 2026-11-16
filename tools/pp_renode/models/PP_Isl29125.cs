//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Renesas (Intersil) ISL29125 RGB colour light sensor (the Color 2 Click)
// for Renode: a port of pp-qemu's hw/sensor/isl29125.c, which follows the
// ISL29125 data sheet (FN8424): fifteen byte registers at I2C 0x44, read
// and written with an auto-incrementing pointer that wraps from 0x0E to
// 0x00. Writing CONFIG1 picks the mode (green, red, blue, or the three,
// green/red, green/blue in that order; standby and power-down stop), the
// range (375 or 10000 lux full scale) and 12- or 16-bit conversions, and
// restarts the conversions. A 16-bit conversion of one channel takes 101
// ms, a 12-bit one 1/16 of that; each finished channel lands in its data
// registers (green, red, blue, little-endian), STATUS.GRBCF tells which
// channel converts now. When the last channel of a cycle finishes,
// STATUS.CONVENF sets and, with CONFIG3.CONVEN, INT goes low. The channel
// CONFIG3.INTSEL chooses is compared with the thresholds: at or below the
// low one or above the high one for PRST (1, 2, 4 or 8) cycles in a row
// sets STATUS.RGBTHF and pulls INT low. Reading STATUS clears both flags
// and releases INT. STATUS.BOUTF is 1 from power-up until firmware writes
// it 0. Writing 0x46 to register 0x00 resets every register. SYNC mode
// (INT as a start input) and the IR compensation of CONFIG2 are stored but
// not modelled.
//
// The light: each sRGB component (Red, Green, Blue, 0-255) is linearised
// and times Lux (the brightness of white, 0-100000) gives that channel's
// illuminance; counts are that over the full scale, plus the one-count
// dark level of the data sheet (so no channel reads 0, as
// MikroElektronika's colour classifier needs). No physical part checked
// it.
//
// On a SERCOM's I2C bus: "ext1_color2: Miscellaneous.PP_Isl29125 @ sercom2
// 0x44". INT (open drain) drives pad @intPin low (PP_PadDevice), released
// to the Click's pull-up (@pullUp) or left floating.
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Isl29125 : PP_PadDevice, IPP_I2CDevice
    {
        public PP_Isl29125(IMachine machine, int address = 0x44, int intPin = -1, bool pullUp = true,
            string port = "port") : base(machine, port)
        {
            I2CAddress = address;
            this.intPin = intPin;
            this.pullUp = pullUp;
            timer = new PadTimer(this, "isl29125", Convert);
            rgb[ChR] = 255;
            rgb[ChG] = 0;
            rgb[ChB] = 0;
            Reset();
        }

        public int I2CAddress { get; }

        // The light it sees: sRGB components (0-255) and the brightness of
        // white (0-100000 lux)
        public uint Green
        {
            get => rgb[ChG];
            set => rgb[ChG] = value;
        }

        public uint Red
        {
            get => rgb[ChR];
            set => rgb[ChR] = value;
        }

        public uint Blue
        {
            get => rgb[ChB];
            set => rgb[ChB] = value;
        }

        public uint Lux { get; set; } = 5000;

        // The light stays what the bench set
        public override void Reset()
        {
            ptr = 0;
            ptrSet = false;
            ResetRegs();
        }

        protected override void OnConnect()
        {
            Drive(intPin, intLevel);
        }

        // -- I2C ---------------------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(!read) ptrSet = false;
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(!ptrSet)
            {
                ptr = (byte)(data % NRegs);
                ptrSet = true;
            }
            else
            {
                Write(ptr, data);
                ptr = (byte)((ptr + 1) % NRegs);
            }
            return true;
        }

        public byte I2CRecv()
        {
            var v = Read(ptr);
            ptr = (byte)((ptr + 1) % NRegs);
            return v;
        }

        public void I2CNack() { }

        public void I2CStop() { }

        // -- the sensor --------------------------------------------------------

        private const int RegId = 0x00, RegConfig1 = 0x01, RegConfig2 = 0x02, RegConfig3 = 0x03,
            RegLtL = 0x04, RegHtL = 0x06, RegStatus = 0x08, RegData = 0x09, NRegs = 0x0F;
        private const byte DeviceId = 0x7D, ResetCmd = 0x46;
        private const int Cfg1Mode = 0x07, Cfg1Rng = 1 << 3, Cfg1Bits = 1 << 4, Cfg3Intsel = 0x03,
            Cfg3PrstShift = 2, Cfg3Conven = 1 << 4, StRgbthf = 1 << 0, StConvenf = 1 << 1,
            StBoutf = 1 << 2, StGrbcfShift = 4;
        private const long ConvNs = 101 * 1000000L;
        private const int ChG = 0, ChR = 1, ChB = 2, ChNone = -1;

        // The channels each mode converts, in order
        private static readonly int[][] Modes =
        {
            new[] { ChNone },                       // power-down
            new[] { ChG, ChNone },
            new[] { ChR, ChNone },
            new[] { ChB, ChNone },
            new[] { ChNone },                       // standby
            new[] { ChG, ChR, ChB, ChNone },
            new[] { ChG, ChR, ChNone },
            new[] { ChG, ChB, ChNone },
        };

        // Open drain: driven low, or released
        private void UpdateIrq()
        {
            var level = irqOn ? 0 : pullUp ? 1 : -1;
            if(level == intLevel) return;
            intLevel = level;
            Drive(intPin, level);
        }

        private ushort Counts(int ch)
        {
            var v = Math.Min(rgb[ch], 255) / 255.0;
            var lin = v <= 0.04045 ? v / 12.92 : Math.Pow((v + 0.055) / 1.055, 2.4);
            var fs = (regs[RegConfig1] & Cfg1Rng) != 0 ? 10000.0 : 375.0;
            var max = (regs[RegConfig1] & Cfg1Bits) != 0 ? 4095 : 65535;
            var c = Math.Round(Math.Min(Lux, 100000) * lin / fs * max,
                               MidpointRounding.AwayFromZero) + 1;

            return (ushort)Math.Min(c, max);
        }

        private void Grbcf()
        {
            var ch = Modes[regs[RegConfig1] & Cfg1Mode][step];

            regs[RegStatus] = (byte)(regs[RegStatus] & ~(3 << StGrbcfShift));
            if(ch != ChNone) regs[RegStatus] |= (byte)((ch + 1) << StGrbcfShift);
        }

        private long ConvTimeNs() => (regs[RegConfig1] & Cfg1Bits) != 0 ? ConvNs / 16 : ConvNs;

        // CONFIG1 written: start over at the mode's first channel
        private void Restart()
        {
            step = 0;
            persist = 0;
            Grbcf();
            if(Modes[regs[RegConfig1] & Cfg1Mode][0] != ChNone) timer.After(ConvTimeNs());
            else timer.Del();
        }

        private void Threshold(int ch, ushort v)
        {
            var lo = regs[RegLtL] | regs[RegLtL + 1] << 8;
            var hi = regs[RegHtL] | regs[RegHtL + 1] << 8;
            var sel = regs[RegConfig3] & Cfg3Intsel;
            var need = 1 << ((regs[RegConfig3] >> Cfg3PrstShift) & 3);

            if(sel != ch + 1) return;
            if(v <= lo || v > hi)
            {
                if(++persist >= need)
                {
                    persist = need;
                    regs[RegStatus] |= StRgbthf;
                    irqOn = true;
                }
            }
            else
            {
                persist = 0;
            }
        }

        private void Convert()
        {
            var seq = Modes[regs[RegConfig1] & Cfg1Mode];
            var ch = seq[step];

            if(ch == ChNone) return;
            var v = Counts(ch);
            regs[RegData + 2 * ch] = (byte)v;
            regs[RegData + 2 * ch + 1] = (byte)(v >> 8);
            Threshold(ch, v);
            if(seq[++step] == ChNone)
            {
                step = 0;
                regs[RegStatus] |= StConvenf;
                if((regs[RegConfig3] & Cfg3Conven) != 0) irqOn = true;
            }
            Grbcf();
            UpdateIrq();
            timer.After(ConvTimeNs());
        }

        private void ResetRegs()
        {
            Array.Clear(regs, 0, regs.Length);
            regs[RegHtL] = 0xFF;
            regs[RegHtL + 1] = 0xFF;
            regs[RegStatus] = StBoutf;
            step = 0;
            persist = 0;
            irqOn = false;
            timer.Del();
            UpdateIrq();
        }

        private void Write(int reg, byte v)
        {
            switch(reg)
            {
                case RegId:
                    if(v == ResetCmd) ResetRegs();
                    break;
                case RegConfig1:
                    regs[reg] = (byte)(v & 0x3F);
                    Restart();
                    break;
                case RegConfig2:
                    regs[reg] = (byte)(v & 0xBF);
                    break;
                case RegConfig3:
                    regs[reg] = (byte)(v & 0x1F);
                    break;
                case RegLtL:
                case RegLtL + 1:
                case RegHtL:
                case RegHtL + 1:
                    regs[reg] = v;
                    break;
                case RegStatus:
                    if((v & StBoutf) == 0) regs[reg] = (byte)(regs[reg] & ~StBoutf);
                    break;
                default:
                    this.Log(LogLevel.Warning, "write 0x{0:X2} to read-only 0x{1:X2}", v, reg);
                    break;
            }
        }

        private byte Read(int reg)
        {
            if(reg == RegId) return DeviceId;
            var v = regs[reg];
            if(reg == RegStatus)
            {
                regs[reg] = (byte)(regs[reg] & ~(StRgbthf | StConvenf));
                irqOn = false;
                UpdateIrq();
            }
            return v;
        }

        private readonly int intPin;
        private readonly bool pullUp;
        private readonly PadTimer timer;
        private readonly byte[] regs = new byte[NRegs];
        private readonly uint[] rgb = new uint[3];          // the light: green, red, blue (sRGB)
        private int intLevel = int.MinValue;
        private int step;                                   // index into the mode's channels
        private int persist;                                // cycles outside the window in a row
        private byte ptr;
        private bool ptrSet;                                // the first byte of a write came
        private bool irqOn;
    }
}
