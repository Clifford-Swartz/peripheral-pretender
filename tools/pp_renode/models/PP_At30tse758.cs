//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip AT30TSE758A / AT30TS75A Digital Temperature Sensor (DS20005851)
// for Renode.
//
// Supports both Peripheral Pretender's IPP_I2CDevice (PP_Sercom / PP_SamBus)
// and standard Renode II2CPeripheral (Write / Read / FinishTransmission).
//
// Pointer registers (16-bit big-endian):
//   0x00 TEMP       Signed 12-bit Q8.4 temperature (bits [15:4], 0.0625 C/LSB)
//   0x01 CONFIG     Configuration register (default 0x6000: 12-bit resolution)
//   0x02 T_LOW      Low temperature limit (default 0x4B00 = 75.0 C)
//   0x03 T_HIGH     High temperature limit (default 0x5000 = 80.0 C)
//   0x11 NV_CONFIG  Non-volatile configuration register
//   0x12 NV_TLOW    Non-volatile low limit
//   0x13 NV_THIGH   Non-volatile high limit
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_At30tse758 : PP_PadDevice, IPP_I2CDevice, II2CPeripheral
    {
        public PP_At30tse758(IMachine machine, int address = 0x4F, int alertPin = -1,
            bool pullUp = true, string port = "port") : base(machine, port)
        {
            I2CAddress = address;
            this.alertPin = alertPin;
            this.pullUp = pullUp;
            Reset();
        }

        public int I2CAddress { get; }

        // Monitor-callable temperature in degrees C (-55.0 to 125.0)
        public double TemperatureC
        {
            get => temperatureC;
            set
            {
                if(value < -55.0 || value > 125.0 || double.IsNaN(value))
                {
                    throw new RecoverableException("TemperatureC must be -55.0 to 125.0 C");
                }
                temperatureC = value;
                UpdateAlert();
            }
        }

        public ushort RawTemp => EncodeTemp(temperatureC, ResolutionBits);

        public ushort Config => config;

        public ushort TLow => tLow;

        public ushort THigh => tHigh;

        // Temperature stays what the bench set
        public override void Reset()
        {
            pointer = RegTemp;
            writeLen = 0;
            readIdx = 0;
            config = DefaultConfig;
            tLow = DefaultTLow;
            tHigh = DefaultTHigh;
            nvConfig = DefaultConfig;
            nvTLow = DefaultTLow;
            nvTHigh = DefaultTHigh;
            alertActive = false;
            UpdateAlert();
        }

        protected override void OnConnect()
        {
            alertLevel = int.MinValue;
            UpdateAlert();
        }

        // -- IPP_I2CDevice -----------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(read) readIdx = 0;
            else writeLen = 0;
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(writeLen == 0)
            {
                pointer = data;
            }
            else if(writeLen == 1)
            {
                msbBuf = data;
                // CONFIG accepts 1-byte (MSB) or 2-byte writes
                if(pointer == RegConfig)
                {
                    WriteReg16(RegConfig, (ushort)((msbBuf << 8) | (config & 0xFF)));
                }
            }
            else if(writeLen == 2)
            {
                WriteReg16(pointer, (ushort)((msbBuf << 8) | data));
            }
            writeLen++;
            return true;
        }

        public byte I2CRecv()
        {
            var val = ReadReg16(pointer);
            var b = (readIdx & 1) == 0 ? (byte)((val >> 8) & 0xFF) : (byte)(val & 0xFF);
            readIdx++;
            return b;
        }

        public void I2CNack() { }

        public void I2CStop()
        {
            writeLen = 0;
        }

        // -- II2CPeripheral ----------------------------------------------------

        public void Write(byte[] data)
        {
            if(data == null || data.Length == 0) return;
            I2CStart(false);
            for(var i = 0; i < data.Length; i++)
            {
                if(!I2CSend(data[i])) break;
            }
        }

        public byte[] Read(int count = 1)
        {
            var result = new byte[Math.Max(0, count)];
            I2CStart(true);
            for(var i = 0; i < result.Length; i++)
            {
                result[i] = I2CRecv();
            }
            I2CNack();
            return result;
        }

        public void FinishTransmission()
        {
            I2CStop();
        }

        // -- Sensor & register logic -------------------------------------------

        // R1:R0 in CONFIG bits [14:13]: 0=9-bit, 1=10-bit, 2=11-bit, 3=12-bit
        private int ResolutionBits => (config >> 13) & 0x03;

        private static ushort EncodeTemp(double tempC, int resCode)
        {
            // Q8.4 signed 12-bit left-justified in bits [15:4]
            var q4 = (int)Math.Round(tempC * 16.0);
            q4 = Math.Max(-2048, Math.Min(2047, q4));
            var mask = ~((1 << (3 - resCode)) - 1);
            q4 &= mask;
            return unchecked((ushort)(q4 << 4));
        }

        private ushort ReadReg16(byte reg)
        {
            switch(reg)
            {
                case RegTemp: return EncodeTemp(temperatureC, ResolutionBits);
                case RegConfig: return config;
                case RegTLow: return tLow;
                case RegTHigh: return tHigh;
                case RegNvConfig: return nvConfig;
                case RegNvTLow: return nvTLow;
                case RegNvTHigh: return nvTHigh;
                default: return 0x0000;
            }
        }

        private void WriteReg16(byte reg, ushort val)
        {
            switch(reg)
            {
                case RegConfig:
                    // OS bit (15) self-clears
                    config = (ushort)(val & 0x7FFF);
                    break;
                case RegTLow:
                    tLow = (ushort)(val & 0xFFF0);
                    break;
                case RegTHigh:
                    tHigh = (ushort)(val & 0xFFF0);
                    break;
                case RegNvConfig:
                    nvConfig = (ushort)(val & 0x7FFF);
                    break;
                case RegNvTLow:
                    nvTLow = (ushort)(val & 0xFFF0);
                    break;
                case RegNvTHigh:
                    nvTHigh = (ushort)(val & 0xFFF0);
                    break;
            }
            UpdateAlert();
        }

        private void UpdateAlert()
        {
            var raw = (short)EncodeTemp(temperatureC, ResolutionBits);
            var hi = (short)tHigh;
            var lo = (short)tLow;
            if(raw >= hi) alertActive = true;
            else if(raw <= lo) alertActive = false;

            bool activeHigh = (config & (1 << 10)) != 0; // POL bit 10
            int level = activeHigh
                ? (alertActive ? 1 : 0)
                : (alertActive ? 0 : (pullUp ? 1 : -1));
            if(level != alertLevel)
            {
                alertLevel = level;
                Drive(alertPin, level);
            }
        }

        private const byte RegTemp = 0x00;
        private const byte RegConfig = 0x01;
        private const byte RegTLow = 0x02;
        private const byte RegTHigh = 0x03;
        private const byte RegNvConfig = 0x11;
        private const byte RegNvTLow = 0x12;
        private const byte RegNvTHigh = 0x13;

        private const ushort DefaultConfig = 0x6000; // R1:R0=11 (12-bit Q8.4)
        private const ushort DefaultTLow = 0x4B00;   // 75.0 C
        private const ushort DefaultTHigh = 0x5000;  // 80.0 C

        private readonly int alertPin;
        private readonly bool pullUp;
        private double temperatureC = 25.0;
        private ushort config, tLow, tHigh;
        private ushort nvConfig, nvTLow, nvTHigh;
        private byte pointer, msbBuf;
        private int writeLen, readIdx;
        private bool alertActive;
        private int alertLevel = int.MinValue;
    }
}
