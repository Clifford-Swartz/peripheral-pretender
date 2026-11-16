//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Bosch BME280 humidity, pressure and temperature sensor on I2C (the
// Weather Click) for Renode: a port of pp-qemu's hw/sensor/bme280.c, which
// follows the BME280 data sheet (BST-BME280-DS002-15 rev 1.6), I2C only
// (the SPI interface is not modelled). Reads run from the register pointer
// and auto-increment; a write is pairs of register and data. 0xD0 reads
// the chip ID 0x60, 0xB6 to 0xE0 resets. The calibration image (0x88-0xA1,
// 0xE1-0xE7) is a fixed set of typical values; the raw readings are found
// by bisection over the data sheet's integer compensation (4.2.3) so that
// firmware compensating them reads the properties back: temperature to
// 0.01 degree, pressure to about 0.1 Pa, humidity to about 0.01 %RH.
//
// ctrl_hum takes effect with the next ctrl_meas write. Forced mode makes
// one measurement and goes back to sleep; normal mode measures and waits
// the standby time t_sb, over and over. A measurement takes the typical
// time of section 9.1 for its oversampling (status.measuring meanwhile);
// its results reach the data registers at its end, or, during a burst
// read, at that read's STOP. A skipped measurement reads 0x80000 (0x8000
// for humidity). Without the IIR filter, temperature and pressure have
// 16 + (oversampling - 1) bits; with it, 20 bits through
// (old * (c - 1) + new) / c, reset by writing the filter field. The
// config register is written in normal mode too (MikroElektronika's
// driver relies on it). No physical part checked it.
//
// On a SERCOM's I2C bus: "ext1_weather: Miscellaneous.PP_Bme280 @ sercom2
// 0x76" (0x76 with SDO low, or 0x77). No pins; it is a PP_PadDevice for
// virtual time. The air it measures: Temperature (milli-degrees Celsius,
// -40000 to 85000), Pressure (Pa, 30000 to 110000) and Humidity
// (thousandths of %RH, 0 to 100000), settable while running.
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Bme280 : PP_PadDevice, IPP_I2CDevice
    {
        public PP_Bme280(IMachine machine, int address = 0x76, string port = "port")
            : base(machine, port)
        {
            I2CAddress = address;
            timer = new PadTimer(this, "bme280", OnTimer);
            Reset();
        }

        public int I2CAddress { get; }

        // milli-degrees C
        public int Temperature
        {
            get => temperature;
            set => temperature = Checked("temperature", value, -40000, 85000);
        }

        // Pa
        public int Pressure
        {
            get => pressure;
            set => pressure = Checked("pressure", value, 30000, 110000);
        }

        // thousandths of %RH
        public int Humidity
        {
            get => humidity;
            set => humidity = Checked("humidity", value, 0, 100000);
        }

        // The air stays as the bench set it
        public override void Reset()
        {
            ptr = 0;
            ptrSet = false;
            reading = false;
            ResetState();
        }

        protected override void OnConnect() { }

        // -- I2C ---------------------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(read)
            {
                reading = true;
            }
            else
            {
                ptrSet = false;
                reading = false;
            }
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(!ptrSet)
            {
                ptr = data;
                ptrSet = true;
            }
            else
            {
                Write(ptr, data);                   // pairs: no auto-increment
                ptrSet = false;
            }
            return true;
        }

        public byte I2CRecv() => Read(ptr++);

        public void I2CNack() { }

        public void I2CStop()
        {
            reading = false;
            if(pending) Land();
        }

        // -- the data sheet's compensation (4.2.3) and its inverse -------------

        private static int CompT(int adc, out int tFine)
        {
            unchecked
            {
                var var1 = (((adc >> 3) - (CalT1 << 1)) * CalT2) >> 11;
                var d = (adc >> 4) - CalT1;
                var var2 = (((d * d) >> 12) * CalT3) >> 14;
                tFine = var1 + var2;
                return (tFine * 5 + 128) >> 8;
            }
        }

        // Q24.8 Pa
        private static uint CompP(int adc, int tFine)
        {
            unchecked
            {
                long var1 = (long)tFine - 128000, var2, p;

                var2 = var1 * var1 * CalP[6];
                var2 += (var1 * CalP[5]) * 131072;
                var2 += (long)CalP[4] * 34359738368L;
                var1 = ((var1 * var1 * CalP[3]) >> 8) + ((var1 * CalP[2]) * 4096);
                var1 = ((1L << 47) + var1) * CalP1 >> 33;
                if(var1 == 0) return 0;
                p = 1048576 - adc;
                p = ((p * 2147483648L) - var2) * 3125 / var1;
                var1 = ((long)CalP[9] * (p >> 13) * (p >> 13)) >> 25;
                var2 = ((long)CalP[8] * p) >> 19;
                return (uint)(((p + var1 + var2) >> 8) + ((long)CalP[7] << 4));
            }
        }

        // Q22.10 %RH
        private static uint CompH(int adc, int tFine)
        {
            unchecked
            {
                var v = tFine - 76800;

                v = ((((adc << 14) - (CalH4 << 20) - (CalH5 * v)) + 16384) >> 15) *
                    (((((((v * CalH6) >> 10) * (((v * CalH3) >> 11) + 32768)) >> 10)
                       + 2097152) * CalH2 + 8192) >> 14);
                v -= ((((v >> 15) * (v >> 15)) >> 7) * CalH1) >> 4;
                v = Math.Max(v, 0);
                v = Math.Min(v, 419430400);
                return (uint)v >> 12;
            }
        }

        // The smallest 20-bit reading giving at least @centi (0.01 C)
        private static uint InvT(int centi, out int tFine)
        {
            uint lo = 0, hi = (1 << 20) - 1;

            while(lo < hi)
            {
                var mid = (lo + hi) / 2;
                if(CompT((int)mid, out tFine) >= centi) hi = mid;
                else lo = mid + 1;
            }
            CompT((int)lo, out tFine);
            return lo;
        }

        // The reading nearest @pa (pressure falls as the reading rises)
        private static uint InvP(int pa, int tFine)
        {
            var tgt = (long)pa * 256;
            uint lo = 0, hi = (1 << 20) - 1;

            while(lo < hi)
            {
                var mid = (lo + hi) / 2;
                if(CompP((int)mid, tFine) <= tgt) hi = mid;
                else lo = mid + 1;
            }
            if(lo > 0 && Math.Abs(CompP((int)(lo - 1), tFine) - tgt) <
                         Math.Abs(CompP((int)lo, tFine) - tgt))
            {
                lo--;
            }
            return lo;
        }

        private static uint InvH(int milli, int tFine)
        {
            var tgt = (long)milli * 1024 / 1000;
            uint lo = 0, hi = 0xFFFF;

            while(lo < hi)
            {
                var mid = (lo + hi) / 2;
                if(CompH((int)mid, tFine) >= tgt) hi = mid;
                else lo = mid + 1;
            }
            if(lo > 0 && Math.Abs(CompH((int)(lo - 1), tFine) - tgt) <
                         Math.Abs(CompH((int)lo, tFine) - tgt))
            {
                lo--;
            }
            return lo;
        }

        // -- measurements ------------------------------------------------------

        private static int OsrsFactor(int code) => code != 0 ? 1 << (Math.Min(code, 5) - 1) : 0;

        // Section 9.1, typical: 1 + 2 T + (2 P + 0.5) + (2 H + 0.5) ms
        private long MeasUs()
        {
            var t = OsrsFactor(ctrlMeas >> 5);
            var p = OsrsFactor((ctrlMeas >> 2) & 7);
            var h = OsrsFactor(osrsH);
            long us = 1000 + 2000 * t;

            if(p != 0) us += 2000 * p + 500;
            if(h != 0) us += 2000 * h + 500;
            return us;
        }

        private uint Iir(ref uint mem, uint adc)
        {
            var code = (config >> 2) & 7;
            var c = 1u << Math.Min(code, 4);        // off, 2, 4, 8, 16

            if(c == 1) return adc;
            if(filterFresh) mem = adc;
            else mem = (uint)(((ulong)mem * (c - 1) + adc) / c);
            return mem;
        }

        // The finished measurement's readings, at its oversampling and filter
        private void Measure()
        {
            int ot = ctrlMeas >> 5, op = (ctrlMeas >> 2) & 7;
            var filt = ((config >> 2) & 7) != 0;
            var centi = (temperature + (temperature < 0 ? -5 : 5)) / 10;
            var t = InvT(centi, out var tFine);
            var p = InvP(pressure, tFine);
            var h = InvH(humidity, tFine);

            if(!filt)
            {
                // 16 + (osrs - 1) bits, the rest zero
                t &= ~((1u << (5 - Math.Min(Math.Max(ot, 1), 5))) - 1);
                p &= ~((1u << (5 - Math.Min(Math.Max(op, 1), 5))) - 1);
            }
            newT = ot != 0 ? Iir(ref filtT, t) : SkippedTp;
            newP = op != 0 ? Iir(ref filtP, p) : SkippedTp;
            newH = osrsH != 0 ? h : SkippedH;
            if(filt && (ot != 0 || op != 0)) filterFresh = false;
        }

        private void Land()
        {
            adcT = newT;
            adcP = newP;
            adcH = newH;
            pending = false;
        }

        private void StartMeasurement()
        {
            measuring = true;
            standby = false;
            timer.After(MeasUs() * 1000);
        }

        private void OnTimer()
        {
            if(standby)
            {
                StartMeasurement();
                return;
            }
            measuring = false;
            Measure();
            if(reading) pending = true;
            else Land();
            if((ctrlMeas & 3) == ModeNormal)
            {
                standby = true;
                timer.After(TsbUs[config >> 5] * 1000L);
            }
            else
            {
                ctrlMeas = (byte)(ctrlMeas & ~3);   // forced: back to sleep
            }
        }

        private void ResetState()
        {
            ctrlHum = 0;
            osrsH = 0;
            ctrlMeas = 0;
            config = 0;
            measuring = false;
            standby = false;
            filterFresh = true;
            pending = false;
            adcT = newT = SkippedTp;
            adcP = newP = SkippedTp;
            adcH = newH = SkippedH;
            timer.Del();
        }

        private void Write(byte reg, byte v)
        {
            switch(reg)
            {
                case RegReset:
                    if(v == ResetCmd) ResetState();
                    break;
                case RegCtrlHum:
                    ctrlHum = (byte)(v & 7);
                    break;
                case RegCtrlMeas:
                {
                    ctrlMeas = v;
                    osrsH = ctrlHum;
                    var mode = v & 3;
                    if(measuring) break;            // takes effect after this one
                    if(mode == ModeSleep)
                    {
                        standby = false;
                        timer.Del();
                    }
                    else if(mode != ModeNormal || !standby)
                    {
                        StartMeasurement();
                    }
                    break;
                }
                case RegConfig:
                    if((((v ^ config) >> 2) & 7) != 0) filterFresh = true;
                    config = (byte)(v & 0xFD);
                    break;
                default:
                    break;                          // read-only
            }
        }

        private static byte CalibByte(int off)
        {
            var lo = new byte[26];
            var hi = new byte[7];
            ushort[] w = { CalT1, unchecked((ushort)CalT2), unchecked((ushort)CalT3), CalP1,
                           unchecked((ushort)CalP[2]), unchecked((ushort)CalP[3]),
                           unchecked((ushort)CalP[4]), unchecked((ushort)CalP[5]),
                           unchecked((ushort)CalP[6]), unchecked((ushort)CalP[7]),
                           unchecked((ushort)CalP[8]), unchecked((ushort)CalP[9]) };

            for(var i = 0; i < 12; i++)
            {
                lo[2 * i] = (byte)(w[i] & 0xFF);
                lo[2 * i + 1] = (byte)(w[i] >> 8);
            }
            lo[24] = 0;
            lo[25] = CalH1;
            hi[0] = (byte)(CalH2 & 0xFF);
            hi[1] = (byte)(unchecked((ushort)CalH2) >> 8);
            hi[2] = CalH3;
            hi[3] = (byte)((CalH4 >> 4) & 0xFF);
            hi[4] = (byte)((CalH5 & 0xF) << 4 | (CalH4 & 0xF));
            hi[5] = (byte)((CalH5 >> 4) & 0xFF);
            hi[6] = unchecked((byte)CalH6);
            if(off >= RegCalib0 && off < RegCalib0 + lo.Length) return lo[off - RegCalib0];
            if(off >= RegCalib1 && off < RegCalib1 + hi.Length) return hi[off - RegCalib1];
            return 0;
        }

        private byte Read(byte reg)
        {
            switch(reg)
            {
                case RegId: return ChipId;
                case RegCtrlHum: return ctrlHum;
                case RegStatus: return (byte)(measuring ? StMeasuring : 0);
                case RegCtrlMeas: return ctrlMeas;
                case RegConfig: return config;
                case RegData: return (byte)(adcP >> 12);
                case RegData + 1: return (byte)(adcP >> 4);
                case RegData + 2: return (byte)((adcP & 0xF) << 4);
                case RegData + 3: return (byte)(adcT >> 12);
                case RegData + 4: return (byte)(adcT >> 4);
                case RegData + 5: return (byte)((adcT & 0xF) << 4);
                case RegData + 6: return (byte)(adcH >> 8);
                case RegData + 7: return (byte)(adcH & 0xFF);
                default: return CalibByte(reg);
            }
        }

        private static int Checked(string name, int val, int lo, int hi)
        {
            if(val < lo || val > hi)
            {
                throw new RecoverableException(string.Format("{0} must be {1} to {2}", name, lo, hi));
            }
            return val;
        }

        private const int RegCalib0 = 0x88;         // to 0xA1
        private const int RegId = 0xD0, RegReset = 0xE0;
        private const int RegCalib1 = 0xE1;         // to 0xE7
        private const int RegCtrlHum = 0xF2, RegStatus = 0xF3, RegCtrlMeas = 0xF4, RegConfig = 0xF5;
        private const int RegData = 0xF7;           // to 0xFE
        private const byte ChipId = 0x60, ResetCmd = 0xB6, StMeasuring = 1 << 3;
        private const int ModeSleep = 0, ModeNormal = 3;
        private const uint SkippedTp = 0x80000, SkippedH = 0x8000;

        // Typical calibration (dig_T3 positive and 0xE4/0xE6 below 0x80)
        private const ushort CalT1 = 28009;
        private const short CalT2 = 25654, CalT3 = 50;
        private const ushort CalP1 = 37064;
        private static readonly short[] CalP = { 0, 0, -10664, 3024, 7487, -72, -7,
                                                 9900, -10230, 4285 };     // P2..P9
        private const byte CalH1 = 75, CalH3 = 0;
        private const short CalH2 = 362, CalH4 = 321, CalH5 = 50;
        private const sbyte CalH6 = 30;

        // t_sb codes in microseconds
        private static readonly uint[] TsbUs = { 500, 62500, 125000, 250000, 500000,
                                                 1000000, 10000, 20000 };

        private readonly PadTimer timer;
        private byte ptr;
        private bool ptrSet;                // a write's register byte came
        private bool reading;               // in a read transfer (results held)
        private bool pending;               // results to land at the read's end
        private byte ctrlHum;
        private byte osrsH;                 // ctrl_hum as of the last ctrl_meas
        private byte ctrlMeas, config;
        private bool measuring;
        private bool standby;               // normal mode, between measurements
        private bool filterFresh;           // next sample passes the IIR unchanged
        private uint filtT, filtP;
        private uint adcT, adcP, adcH;      // the data registers
        private uint newT, newP, newH;      // the measurement that finished
        private int temperature = 25000;    // milli-degrees C
        private int pressure = 101325;      // Pa
        private int humidity = 50000;       // thousandths of %RH
    }
}
