//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// MCP9808 digital temperature sensor (the Thermo 8 Click) for Renode: a
// port of pp-qemu's hw/sensor/mchp_mcp9808.c, which follows the MCP9808
// data sheet (DS25095) chapter 5: a register pointer, then 16-bit
// registers MSB first (the resolution register is 8-bit): CONFIG, the
// TUPPER/TLOWER/TCRIT limits (0.25 C), the ambient temperature TA (13-bit
// two's complement in 1/16 C, rounded down to the selected resolution,
// with the TCRIT/TUPPER/TLOWER comparison flags in bits 15:13), the
// manufacturer ID 0x0054 and the device ID 0x0400. Shutdown (CONFIG.SHDN)
// holds TA; the lock bits protect the limits; the Alert output (open
// drain: driven or released) follows CONFIG in comparator and interrupt
// modes, critical temperature always in comparator mode. Conversion time
// and hysteresis are not modelled: TA follows Temperature (milli-degrees
// C, the bench's "temperature") at once.
//
// On a SERCOM's I2C bus: "ext1_thermo8: Miscellaneous.PP_Mcp9808 @
// sercom2 0x18". Alert drives pad @alertPin through PP_Port, released to
// the Click's pull-up (@pullUp) or left floating.
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mcp9808 : IPP_I2CDevice
    {
        public PP_Mcp9808(IMachine machine, int address = 0x18, int alertPin = -1,
            bool pullUp = true)
        {
            this.machine = machine;
            I2CAddress = address;
            this.alertPin = alertPin;
            this.pullUp = pullUp;
            Reset();
        }

        public int I2CAddress { get; }

        // milli-degrees C, -40000 to 125000
        public int Temperature
        {
            get => temperature;
            set
            {
                if(value < -40000 || value > 125000)
                {
                    // the monitor says it and goes on (an ArgumentException ends
                    // its connection)
                    throw new RecoverableException(
                        "temperature out of range (-40000 to 125000 milli-degrees C)");
                }
                temperature = value;
                Update();
            }
        }

        public void Reset()
        {
            pointer = 0;
            len = 0;
            rd = 0;
            config = 0;
            Array.Clear(limit, 0, limit.Length);
            resolution = 3;
            latched = false;
            Update();
        }

        // -- I2C ---------------------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(read) rd = 0;
            else len = 0;
            return true;
        }

        // The pointer, then MSB and LSB (one byte for the resolution register)
        public bool I2CSend(byte data)
        {
            if(len == 0)
            {
                pointer = (byte)(data & 0x0F);
            }
            else if(pointer == RegRes)
            {
                if(len == 1) Write(RegRes, data);
            }
            else if(len <= 2)
            {
                buf[len - 1] = data;
                if(len == 2) Write(pointer, (ushort)(buf[0] << 8 | buf[1]));
            }
            len++;
            return true;
        }

        public byte I2CRecv()
        {
            var val = Read(pointer);
            if(pointer == RegRes) return (byte)val;
            return (byte)((rd++ & 1) != 0 ? val & 0xFF : val >> 8);
        }

        public void I2CNack() { }

        public void I2CStop() { }

        // -- the sensor --------------------------------------------------------

        private const int RegConfig = 1, RegTupper = 2, RegTlower = 3, RegTcrit = 4, RegTa = 5,
            RegManuf = 6, RegDevid = 7, RegRes = 8;
        private const ushort CfgAlertMode = 1 << 0, CfgAlertPol = 1 << 1, CfgAlertSel = 1 << 2,
            CfgAlertCnt = 1 << 3, CfgAlertStat = 1 << 4, CfgIntClear = 1 << 5, CfgWinLock = 1 << 6,
            CfgCritLock = 1 << 7, CfgShdn = 1 << 8, CfgWritable = 0x07FF;
        private const ushort LimitMask = 0x1FFC, ManufId = 0x0054, DeviceId = 0x0400;

        // 13-bit two's complement to int
        private static int Sext13(int v) => (short)(v << 3) >> 3;

        // The temperature in 1/16 C, rounded down to the resolution
        private int T16()
        {
            if((config & CfgShdn) != 0) return held;
            var t = temperature >= 0 ? temperature * 16 / 1000 : -((-temperature * 16 + 999) / 1000);
            t = Math.Max(-4096, Math.Min(4095, t));
            return t & ~((1 << (3 - resolution)) - 1);
        }

        private bool Crit(int t) => t >= Sext13(limit[2] & LimitMask);

        private bool Window(int t) =>
            t > Sext13(limit[0] & LimitMask) || t < Sext13(limit[1] & LimitMask);

        private ushort Ta()
        {
            var t = T16();
            return (ushort)((Crit(t) ? 1 << 15 : 0) |
                            (t > Sext13(limit[0] & LimitMask) ? 1 << 14 : 0) |
                            (t < Sext13(limit[1] & LimitMask) ? 1 << 13 : 0) |
                            (t & 0x1FFF));
        }

        // Re-evaluate the Alert output and CONFIG.Alert Stat
        private void Update()
        {
            var t = T16();
            bool crit = Crit(t), on = false;
            if((config & CfgAlertCnt) != 0 && (config & CfgShdn) == 0)
            {
                if((config & CfgAlertSel) != 0) on = crit;
                else if(crit) on = true;                    // always a comparator output
                else if((config & CfgAlertMode) != 0)
                {
                    latched |= Window(t);
                    on = latched;
                }
                else on = Window(t);
            }
            config = (ushort)((config & ~CfgAlertStat) | (on ? CfgAlertStat : 0));
            // Open drain: the asserted level is driven, the other one released
            var drive = (config & CfgAlertPol) != 0 ? !on : on;
            DriveAlert(drive ? 0 : pullUp ? 1 : -1);
        }

        private void DriveAlert(int level)
        {
            if(alertPin < 0 || level == alertLevel) return;
            if(port == null &&
               machine.TryGetByName<Antmicro.Renode.Peripherals.IPeripheral>("sysbus.port", out var p))
            {
                port = p as IPP_Port;
            }
            if(port == null) return;                        // not on a platform yet
            alertLevel = level;
            port.Drive(alertPin, level);
        }

        private ushort Read(int reg)
        {
            switch(reg)
            {
                case RegConfig: return config;
                case RegTupper:
                case RegTlower:
                case RegTcrit: return (ushort)(limit[reg - RegTupper] & LimitMask);
                case RegTa: return Ta();
                case RegManuf: return ManufId;
                case RegDevid: return DeviceId;
                case RegRes: return resolution;
                default: return 0;
            }
        }

        private void Write(int reg, ushort val)
        {
            switch(reg)
            {
                case RegConfig:
                {
                    ushort keep = CfgAlertStat, old = config;
                    // Locks protect themselves and the alert settings (DS Table 5-3)
                    if((old & (CfgWinLock | CfgCritLock)) != 0) keep |= CfgAlertCnt;
                    if((old & CfgWinLock) != 0) keep |= CfgWinLock | CfgAlertSel;
                    if((old & CfgCritLock) != 0) keep |= CfgCritLock;
                    config = (ushort)((old & keep) | (val & CfgWritable & ~keep));
                    if((val & CfgIntClear) != 0) latched = false;
                    config = (ushort)(config & ~CfgIntClear);       // reads back 0
                    if((config & CfgShdn) != 0 && (old & CfgShdn) == 0)
                    {
                        config = (ushort)(config & ~CfgShdn);
                        held = (short)T16();
                        config |= CfgShdn;
                    }
                    break;
                }
                case RegTupper:
                case RegTlower:
                    if((config & CfgWinLock) == 0) limit[reg - RegTupper] = (ushort)(val & LimitMask);
                    break;
                case RegTcrit:
                    if((config & CfgCritLock) == 0) limit[2] = (ushort)(val & LimitMask);
                    break;
                case RegRes:
                    resolution = (byte)(val & 3);
                    break;
            }
            Update();
        }

        private readonly IMachine machine;
        private readonly int alertPin;
        private readonly bool pullUp;
        private readonly byte[] buf = new byte[2];
        private readonly ushort[] limit = new ushort[3];
        private IPP_Port port;
        private int temperature = 25000;
        private int alertLevel = int.MinValue;
        private short held;
        private byte pointer, len, rd, resolution;
        private ushort config;
        private bool latched;
    }
}
