//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// TI OPT3001 ambient light sensor (the Ambient 2 Click) for Renode: a port
// of pp-qemu's hw/sensor/opt3001.c, which follows the OPT3001 data sheet
// (SBOS681C), sections 7.3-7.6:
//  - Registers (16 bits, MSB first; the first byte written sets the
//    pointer): result 00h, configuration 01h (power-on C810h: automatic
//    range, 800 ms, shutdown, latched), low limit 02h (C000h), high limit
//    03h (BFFFh), manufacturer ID 7Eh (5449h), device ID 7Fh (3001h).
//  - Results are E[3:0] R[11:0], lux = 0.01 * 2^E * R. Range RN 0-11 gives
//    a full scale of 40.95 * 2^RN lux (OVF above it); RN 12 picks the
//    smallest range that holds the light. ME zeroes the reported exponent
//    of a manual range.
//  - Conversions take 100 or 800 ms (CT); single-shot (M = 01) returns to
//    shutdown after one, continuous (M = 1x) repeats. CRF is set at each
//    end and cleared by reading the configuration or writing it with a
//    non-shutdown mode.
//  - Results above the high limit or below the low limit for FC (1, 2, 4
//    or 8) conversions in a row are faults. Latched window mode (L = 1):
//    FH or FL and INT latch until the configuration is read. Transparent
//    hysteresis (L = 0): above the high limit INT goes active with FH,
//    below the low limit inactive with FL; configuration reads do not
//    change them. With the low limit's two exponent MSBs set (the reset
//    value) INT goes active at every conversion end instead, cleared like
//    a latched fault, and only the high limit is compared.
//  - INT is open drain: active pulls low (POL 0), or releases (POL 1).
// Not modelled: the SMBus alert response, the reduced resolution of 100 ms
// conversions in the low ranges, and noise.
//
// Ambient 2 Click (MikroElektronika, schematic v100): ADDR to ground (0x44,
// MikroElektronika's driver default), INT on INT with R3 4.7 kOhm pull-up.
// Not checked against a physical Click.
//
// On a SERCOM's I2C bus: "ext1_ambient2: Miscellaneous.PP_Opt3001 @ sercom2
// 0x44". INT drives pad @intPin low (PP_PadDevice), released to the Click's
// pull-up (@pullUp) or left floating. Lux is pp-qemu's "lux": the light the
// sensor sees, in milli-lux, 0 to 83865600.
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Opt3001 : PP_PadDevice, IPP_I2CDevice
    {
        public PP_Opt3001(IMachine machine, int address = 0x44, int intPin = -1, bool pullUp = true,
            string port = "port") : base(machine, port)
        {
            I2CAddress = address;
            this.intPin = intPin;
            this.pullUp = pullUp;
            timer = new PadTimer(this, "opt3001", Convert);
            Reset();
        }

        public int I2CAddress { get; }

        // milli-lux, 0 to 83865600
        public uint Lux
        {
            get => lux;
            set
            {
                if(value > LuxMaxMlx)
                {
                    throw new RecoverableException("lux must be 0 to " + LuxMaxMlx + " milli-lux");
                }
                lux = value;
            }
        }

        // The light stays what the bench set
        public override void Reset()
        {
            result = 0;
            config = 0xC810;
            low = 0xC000;
            high = 0xBFFF;
            ptr = 0;
            ptrSet = false;
            wcount = 0;
            rcount = 0;
            highFaults = 0;
            lowFaults = 0;
            intActive = false;
            timer.Del();
            UpdateIrq();
        }

        protected override void OnConnect()
        {
            Drive(intPin, intLevel);
        }

        // -- I2C ---------------------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(read)
            {
                rcount = 0;
            }
            else
            {
                ptrSet = false;
                wcount = 0;
            }
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(!ptrSet)
            {
                ptr = data;
                ptrSet = true;
                return true;
            }
            if(wcount++ % 2 == 0) wbuf = data;
            else WriteReg(ptr, (ushort)(wbuf << 8 | data));
            return true;
        }

        public byte I2CRecv()
        {
            var v = ReadReg(ptr);

            if(rcount++ % 2 == 0) return (byte)(v >> 8);
            if(ptr == RegConfig) ConfigRead();
            return (byte)v;
        }

        public void I2CNack() { }

        public void I2CStop() { }

        // -- the sensor --------------------------------------------------------

        private const int RegResult = 0x00, RegConfig = 0x01, RegLow = 0x02, RegHigh = 0x03,
            RegManuf = 0x7E, RegDevice = 0x7F;
        private const int CfgRnShift = 12, CfgCt = 1 << 11, CfgMShift = 9, CfgM = 3 << CfgMShift,
            CfgOvf = 1 << 8, CfgCrf = 1 << 7, CfgFh = 1 << 6, CfgFl = 1 << 5, CfgL = 1 << 4,
            CfgPol = 1 << 3, CfgMe = 1 << 2, CfgFc = 0x3, CfgRo = CfgOvf | CfgCrf | CfgFh | CfgFl;
        private const int RnAuto = 12;
        private const uint LuxMaxMlx = 83865600;            // 0.01 lux * 2^11 * 4095

        // A result-format register in hundredths of a lux
        private static ulong Value(ushort reg) => (ulong)(reg & 0xFFF) << (reg >> 12);

        // Open drain: driven low, or released
        private void UpdateIrq()
        {
            var isLow = intActive != ((config & CfgPol) != 0);
            var level = isLow ? 0 : pullUp ? 1 : -1;
            if(level == intLevel) return;
            intLevel = level;
            Drive(intPin, level);
        }

        private bool EocMode() => (low >> 14) == 3;

        private void Arm()
        {
            if((config & CfgM) != 0) timer.After(((config & CfgCt) != 0 ? 800 : 100) * 1000000L);
            else timer.Del();
        }

        private void Convert()
        {
            int rn = config >> CfgRnShift, e = rn;
            ulong centi = lux / 10;                         // hundredths of a lux
            var need = 1 << (config & CfgFc);               // 1, 2, 4, 8

            if(rn >= RnAuto)
            {
                for(e = 0; e < 11 && (centi >> e) > 0xFFF; e++)
                {
                }
            }
            var over = (centi >> e) > 0xFFF;
            result = (ushort)((uint)e << 12 | (uint)Math.Min(centi >> e, 0xFFF));
            config = (ushort)((config & ~CfgOvf) | (over ? CfgOvf : 0) | CfgCrf);

            // Faults, compared in lux whatever ME says
            highFaults = Value(result) > Value(high) ? Math.Min(highFaults + 1, 8) : 0;
            lowFaults = !EocMode() && Value(result) < Value(low) ? Math.Min(lowFaults + 1, 8) : 0;
            if((config & CfgL) != 0)
            {
                if(highFaults >= need)
                {
                    config |= CfgFh;
                    intActive = true;
                }
                if(lowFaults >= need)
                {
                    config |= CfgFl;
                    intActive = true;
                }
            }
            else if(highFaults >= need)
            {
                config = (ushort)((config | CfgFh) & ~CfgFl);
                intActive = true;
            }
            else if(lowFaults >= need)
            {
                config = (ushort)((config | CfgFl) & ~CfgFh);
                intActive = false;
            }
            if(EocMode()) intActive = true;
            if(((config & CfgM) >> CfgMShift) == 1)
            {
                config = (ushort)(config & ~CfgM);          // single shot done: shutdown
            }
            UpdateIrq();
            Arm();
        }

        private ushort ReadReg(byte reg)
        {
            switch(reg)
            {
                case RegResult:
                {
                    var v = result;
                    if((config & CfgMe) != 0 && (config >> CfgRnShift) < RnAuto) v &= 0x0FFF;
                    return v;
                }
                case RegConfig: return config;
                case RegLow: return low;
                case RegHigh: return high;
                case RegManuf: return 0x5449;
                case RegDevice: return 0x3001;
            }
            this.Log(LogLevel.Warning, "read of register 0x{0:X2}", reg);
            return 0;
        }

        // Reading the configuration clears CRF, and latched flags and INT
        private void ConfigRead()
        {
            config = (ushort)(config & ~CfgCrf);
            if((config & CfgL) != 0 || EocMode())
            {
                config = (ushort)(config & ~(CfgFh | CfgFl));
                intActive = false;
            }
            UpdateIrq();
        }

        private void WriteReg(byte reg, ushort v)
        {
            switch(reg)
            {
                case RegConfig:
                {
                    var old = config;
                    if((v >> CfgRnShift) > RnAuto)
                    {
                        this.Log(LogLevel.Warning, "reserved range {0}", v >> CfgRnShift);
                    }
                    config = (ushort)((v & ~CfgRo) | (old & CfgRo));
                    if((v & CfgM) != 0)
                    {
                        config = (ushort)(config & ~CfgCrf);
                        if(EocMode()) intActive = false;
                        if(((v ^ old) & (CfgM | CfgCt | (0xF << CfgRnShift))) != 0 || !timer.Armed)
                        {
                            Arm();
                        }
                    }
                    else
                    {
                        timer.Del();
                    }
                    UpdateIrq();
                    break;
                }
                case RegLow:
                    low = v;
                    break;
                case RegHigh:
                    high = v;
                    break;
                default:
                    this.Log(LogLevel.Warning, "write of register 0x{0:X2}", reg);
                    break;
            }
        }

        private readonly int intPin;
        private readonly bool pullUp;
        private readonly PadTimer timer;
        private int intLevel = int.MinValue;
        private uint lux = 250000;                          // milli-lux
        private ushort result, config, low, high;
        private byte ptr, wbuf;
        private bool ptrSet;                                // the first byte of a write came
        private int wcount, rcount;
        private int highFaults, lowFaults;                  // conversions past a limit in a row
        private bool intActive;
    }
}
