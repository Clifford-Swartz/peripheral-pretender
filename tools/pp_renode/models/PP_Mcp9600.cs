//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip MCP9600 thermocouple EMF to temperature converter (the Thermo K
// Click) for Renode: a port of pp-qemu's hw/sensor/mchp_mcp9600.c, which
// follows the MCP960X data sheet (DS20005426F), section 5:
//  - The first byte written sets the register pointer: TH 00h (hot
//    junction, cold-junction compensated), TDELTA 01h (TH - TC), TC 02h
//    (cold junction), raw ADC 03h (24 bits), STATUS 04h, sensor
//    configuration 05h (thermocouple type, filter), device configuration
//    06h (TC resolution, ADC resolution, burst samples, mode), alert
//    configuration 08h-0Bh, hysteresis 0Ch-0Fh, limits 10h-13h, device ID
//    and revision 20h (4010h). Temperatures are 1/16 degree C, two's
//    complement; limits drop the two low bits.
//  - Conversions repeat at the ADC resolution's rate (18/16/14/12 bits:
//    320/80/20/5 ms) in normal mode, stop in shutdown, and in burst mode
//    run the configured number of samples, set Burst Complete and shut
//    down. Each sets TH Update (Burst Complete and TH Update clear when
//    written with 0: the register is R/W, though its table says writing 0
//    "has no effect"). TC at 0.25 degree resolution clears its two low
//    bits. Input Range flags a hot junction outside type K's -200 to 1372
//    degrees C.
//  - Each alert monitors TH or TC, rising (asserts at the limit, releases
//    below limit - hysteresis) or falling (asserts at the limit, releases
//    above limit + hysteresis); in interrupt mode an assertion latches
//    until Interrupt Clear is written. STATUS bits 3:0 show the alerts;
//    enabled outputs drive their active level (push-pull), the inactive
//    level otherwise.
// The model reports the temperatures it is given: the raw ADC holds the
// thermocouple's EMF approximated as 41 uV per degree of TH - TC (type K
// near room temperature) whatever the type selected; the filter, the other
// thermocouple types' ranges, and the alerts' 0.25 degree comparison steps
// are not modelled.
//
// Thermo K Click (MikroElektronika, schematic v102): ADDR to ground (0x60),
// ALERT1 on INT, ALERT2 on PWM, ALERT3 on RST, ALERT4 on AN (as pp-qemu's
// mikrobus_clicks[] wires them), no pull resistors. Not checked against a
// physical Click.
//
// On a SERCOM's I2C bus: "ext1_thermok: Miscellaneous.PP_Mcp9600 @ sercom2
// 0x60". The alerts drive pads @alert1Pin to @alert4Pin (PP_PadDevice; -1:
// not connected). Temperature is pp-qemu's "temperature" (the
// thermocouple's hot junction, milli-degrees C, -200000 to 1372000) and
// Cold its "cold" (the cold junction, the chip's own temperature, -40000 to
// 125000).
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mcp9600 : PP_PadDevice, IPP_I2CDevice
    {
        public PP_Mcp9600(IMachine machine, int address = 0x60, int alert1Pin = -1, int alert2Pin = -1,
            int alert3Pin = -1, int alert4Pin = -1, string port = "port") : base(machine, port)
        {
            I2CAddress = address;
            alertPin = new[] { alert1Pin, alert2Pin, alert3Pin, alert4Pin };
            timer = new PadTimer(this, "mcp9600", Convert);
            Reset();
        }

        public int I2CAddress { get; }

        // The hot junction, milli-degrees C, -200000 to 1372000
        public int Temperature
        {
            get => hot;
            set
            {
                if(value < -200000 || value > 1372000)
                {
                    throw new RecoverableException("temperature must be -200000 to 1372000 milli-degrees C");
                }
                hot = value;
            }
        }

        // The cold junction, milli-degrees C, -40000 to 125000
        public int Cold
        {
            get => cold;
            set
            {
                if(value < -40000 || value > 125000)
                {
                    throw new RecoverableException("cold must be -40000 to 125000 milli-degrees C");
                }
                cold = value;
            }
        }

        // The temperatures stay what the bench set
        public override void Reset()
        {
            th = tdelta = tc = 0;
            adc = 0;
            status = 0;
            sensor = 0;
            device = 0;
            Array.Clear(alertCfg, 0, NAlerts);
            Array.Clear(hyst, 0, NAlerts);
            Array.Clear(limit, 0, NAlerts);
            Array.Clear(asserted, 0, NAlerts);
            Array.Clear(latched, 0, NAlerts);
            ptr = 0;
            ptrSet = false;
            burstLeft = 0;
            DriveAlerts();
            Arm();                                  // normal mode at power-on
        }

        protected override void OnConnect()
        {
            for(var i = 0; i < NAlerts; i++)
            {
                Drive(alertPin[i], alertLevel[i]);
            }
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
                ptr = (byte)(data & 0x3F);
                ptrSet = true;
                return true;
            }
            var width = Width(ptr);
            if(width == 1) WriteReg(ptr, data);
            else if(wcount++ % 2 == 0) wbuf = data;
            else WriteReg(ptr, (uint)(wbuf << 8 | data));
            return true;
        }

        public byte I2CRecv()
        {
            int width = Width(ptr), n = rcount++;
            var v = ReadReg(ptr);

            if(n >= width) return 0;
            return (byte)(v >> (8 * (width - 1 - n)));
        }

        public void I2CNack() { }

        public void I2CStop() { }

        // -- the converter -----------------------------------------------------

        private const int RegTh = 0x00, RegTdelta = 0x01, RegTc = 0x02, RegAdc = 0x03, RegStatus = 0x04,
            RegSensor = 0x05, RegDevice = 0x06, RegAlertCfg = 0x08, RegHyst = 0x0C, RegLimit = 0x10,
            RegId = 0x20;
        private const int StBurst = 1 << 7, StUpdate = 1 << 6, StRange = 1 << 4;
        private const int DevTcRes = 1 << 7, DevAdcShift = 5, DevBurstShift = 2, DevMode = 0x3,
            ModeShutdown = 1, ModeBurst = 2;
        private const int AlClear = 1 << 7, AlTc = 1 << 4, AlRising = 1 << 3, AlHigh = 1 << 2,
            AlInt = 1 << 1, AlEnable = 1 << 0;
        private const int NAlerts = 4, EmfUvPerC = 41;

        private static readonly int[] PeriodMs = { 320, 80, 20, 5 };

        private void DriveAlerts()
        {
            for(var i = 0; i < NAlerts; i++)
            {
                var cfg = alertCfg[i];
                var on = (cfg & AlInt) != 0 ? latched[i] : asserted[i];
                var active = (cfg & AlEnable) != 0 && on;
                var level = active == ((cfg & AlHigh) != 0) ? 1 : 0;

                if(level == alertLevel[i]) continue;
                alertLevel[i] = level;
                Drive(alertPin[i], level);
            }
        }

        private void Alerts()
        {
            status = (byte)(status & ~0x0F);
            for(var i = 0; i < NAlerts; i++)
            {
                var cfg = alertCfg[i];
                int t = (cfg & AlTc) != 0 ? tc : th;
                int lim = limit[i], hy = hyst[i] * 16;
                var was = asserted[i];

                if((cfg & AlRising) != 0) asserted[i] = t >= lim || (was && t >= lim - hy);
                else asserted[i] = t <= lim || (was && t <= lim + hy);
                if(asserted[i] && !was) latched[i] = true;
                if((cfg & AlInt) != 0 ? latched[i] : asserted[i]) status |= (byte)(1 << i);
            }
            DriveAlerts();
        }

        private long PeriodNs() => PeriodMs[(device >> DevAdcShift) & 3] * 1000000L;

        private void Arm()
        {
            if((device & DevMode) == ModeShutdown || ((device & DevMode) == ModeBurst && burstLeft == 0))
            {
                timer.Del();
                return;
            }
            timer.After(PeriodNs());
        }

        private void Convert()
        {
            var res = (device >> DevAdcShift) & 3;
            var emfUv = (long)(hot - cold) * EmfUvPerC / 1000;
            var raw = (int)(emfUv / 2);             // 2 uV a count at 18 bits

            th = (short)(hot * 16 / 1000);
            tc = (short)(cold * 16 / 1000);
            if((device & DevTcRes) != 0) tc = (short)(tc & ~3);
            tdelta = (short)(th - tc);
            raw &= ~((1 << (2 * res)) - 1);         // fewer bits: low ones zero
            adc = raw & 0xFFFFFF;
            status |= StUpdate;
            status = (byte)((status & ~StRange) | (hot < -200000 || hot > 1372000 ? StRange : 0));
            Alerts();
            if((device & DevMode) == ModeBurst && burstLeft != 0 && --burstLeft == 0)
            {
                status |= StBurst;
                device = (byte)((device & ~DevMode) | ModeShutdown);
            }
            Arm();
        }

        private static int Width(int reg)
        {
            if(reg <= RegTc || (reg >= RegLimit && reg < RegLimit + NAlerts) || reg == RegId) return 2;
            return reg == RegAdc ? 3 : 1;
        }

        private uint ReadReg(int reg)
        {
            switch(reg)
            {
                case RegTh: return (ushort)th;
                case RegTdelta: return (ushort)tdelta;
                case RegTc: return (ushort)tc;
                case RegAdc: return (uint)adc;
                case RegStatus: return status;
                case RegSensor: return sensor;
                case RegDevice: return device;
                case RegId: return 0x4010;
            }
            if(reg >= RegAlertCfg && reg < RegAlertCfg + NAlerts)
            {
                return (uint)(alertCfg[reg - RegAlertCfg] & ~AlClear);
            }
            if(reg >= RegHyst && reg < RegHyst + NAlerts) return hyst[reg - RegHyst];
            if(reg >= RegLimit && reg < RegLimit + NAlerts) return (ushort)limit[reg - RegLimit];
            this.Log(LogLevel.Warning, "read of register 0x{0:X2}", reg);
            return 0;
        }

        private void WriteReg(int reg, uint v)
        {
            switch(reg)
            {
                case RegStatus:
                    // Burst Complete and TH Update: writing 0 clears
                    status = (byte)(status & (v | ~(uint)(StBurst | StUpdate)));
                    return;
                case RegSensor:
                    sensor = (byte)(v & 0x77);
                    return;
                case RegDevice:
                    device = (byte)v;
                    if((v & DevMode) == ModeBurst)
                    {
                        burstLeft = (byte)(1 << (int)((v >> DevBurstShift) & 7));
                    }
                    Arm();
                    return;
            }
            if(reg >= RegAlertCfg && reg < RegAlertCfg + NAlerts)
            {
                var i = reg - RegAlertCfg;
                alertCfg[i] = (byte)(v & 0x1F);
                if((v & AlClear) != 0) latched[i] = false;
                Alerts();
            }
            else if(reg >= RegHyst && reg < RegHyst + NAlerts)
            {
                hyst[reg - RegHyst] = (byte)v;
            }
            else if(reg >= RegLimit && reg < RegLimit + NAlerts)
            {
                limit[reg - RegLimit] = unchecked((short)(v & 0xFFFC));
            }
            else
            {
                this.Log(LogLevel.Warning, "write of register 0x{0:X2}", reg);
            }
        }

        private readonly int[] alertPin;
        private readonly PadTimer timer;
        private readonly int[] alertLevel = { int.MinValue, int.MinValue, int.MinValue, int.MinValue };
        private readonly byte[] alertCfg = new byte[NAlerts];
        private readonly byte[] hyst = new byte[NAlerts];
        private readonly short[] limit = new short[NAlerts];
        private readonly bool[] asserted = new bool[NAlerts];       // the comparator
        private readonly bool[] latched = new bool[NAlerts];        // interrupt mode
        private short th, tdelta, tc;                               // 1/16 degree C
        private int adc;                                            // 24-bit raw
        private byte status, sensor, device;
        private byte ptr, wbuf, wcount, rcount, burstLeft;
        private bool ptrSet;
        private int hot = 25000, cold = 25000;                      // milli-degrees C
    }
}
