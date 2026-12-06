//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Bosch Sensortec BNO055 9-DOF Absolute Orientation Sensor (BST-BNO055-DS000)
// for Renode.
//
// Supports both Peripheral Pretender's IPP_I2CDevice (PP_Sercom / PP_SamBus)
// and standard Renode II2CPeripheral (Write / Read / FinishTransmission).
//
// Features:
//   - Page 0 / Page 1 switching via PAGE_ID (0x07)
//   - Chip/Sensor IDs: CHIP_ID=0xA0, ACC_ID=0xFB, MAG_ID=0x32, GYR_ID=0x0F,
//     SW_REV=0x0311 (LSB 0x11 at 0x04, MSB 0x03 at 0x05), BL_REV_ID=0x15
//   - OPR_MODE (0x3D), PWR_MODE (0x3E), SYS_TRIGGER (0x3F, RST_SYS resets chip),
//     CALIB_STAT (0x35 = 0xFF), ST_RESULT (0x36 = 0x0F), TEMP (0x34)
//   - ACC_DATA (0x08..0x0D), MAG_DATA (0x0E..0x13), GYR_DATA (0x14..0x19),
//     EUL_DATA (0x1A..0x1F), QUA_DATA (0x20..0x27), LIA_DATA, GRV_DATA
//   - Monitor-callable SetEuler(headingDeg, rollDeg, pitchDeg),
//     SetAccel(ax, ay, az), SetGyro(gx, gy, gz), TemperatureC
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Bno055 : IPP_I2CDevice, II2CPeripheral
    {
        public PP_Bno055(IMachine machine, int address = 0x28)
        {
            this.machine = machine;
            I2CAddress = address;
            accel[2] = 9.81; // flat, face up (m/s^2)
            Reset();
        }

        public int I2CAddress { get; }

        public byte OprMode => page0[RegOprMode];

        public byte PwrMode => page0[RegPwrMode];

        public byte PageId => pageId;

        public sbyte TemperatureC
        {
            get => tempC;
            set
            {
                tempC = value;
                UpdateSensorRegisters();
            }
        }

        // Monitor-callable: set Euler orientation in degrees; updates EUL_DATA and QUA_DATA
        public void SetEuler(double headingDeg, double rollDeg, double pitchDeg)
        {
            eulerDeg[0] = headingDeg;
            eulerDeg[1] = rollDeg;
            eulerDeg[2] = pitchDeg;
            UpdateSensorRegisters();
        }

        // Monitor-callable: set accelerometer in m/s^2; updates ACC_DATA
        public void SetAccel(double ax, double ay, double az)
        {
            accel[0] = ax;
            accel[1] = ay;
            accel[2] = az;
            UpdateSensorRegisters();
        }

        // Monitor-callable: set gyroscope in deg/s; updates GYR_DATA
        public void SetGyro(double gx, double gy, double gz)
        {
            gyro[0] = gx;
            gyro[1] = gy;
            gyro[2] = gz;
            UpdateSensorRegisters();
        }

        public void Reset()
        {
            Array.Clear(page0, 0, page0.Length);
            Array.Clear(page1, 0, page1.Length);
            pageId = 0;
            pointer = 0;
            addressed = false;

            // Page 0 defaults (BST-BNO055-DS000 Table 4-2)
            page0[0x00] = 0xA0; // CHIP_ID
            page0[0x01] = 0xFB; // ACC_ID
            page0[0x02] = 0x32; // MAG_ID
            page0[0x03] = 0x0F; // GYR_ID
            page0[0x04] = 0x11; // SW_REV_ID_LSB (0x0311)
            page0[0x05] = 0x03; // SW_REV_ID_MSB
            page0[0x06] = 0x15; // BL_REV_ID
            page0[0x07] = 0x00; // PAGE_ID
            page0[0x35] = 0xFF; // CALIB_STAT (fully calibrated)
            page0[0x36] = 0x0F; // ST_RESULT (all self-tests passed)
            page0[0x37] = 0x00; // INT_STA
            page0[0x38] = 0x00; // SYS_CLK_STATUS
            page0[0x39] = 0x01; // SYS_STATUS (Idle in CONFIGMODE)
            page0[0x3A] = 0x00; // SYS_ERR
            page0[0x3B] = 0x00; // UNIT_SEL (m/s^2, dps, deg, C, Windows)
            page0[0x3D] = 0x00; // OPR_MODE (CONFIGMODE)
            page0[0x3E] = 0x00; // PWR_MODE (NORMAL)
            page0[0x3F] = 0x00; // SYS_TRIGGER
            page0[0x40] = 0x00; // TEMP_SOURCE
            page0[0x41] = 0x24; // AXIS_MAP_CONFIG
            page0[0x42] = 0x00; // AXIS_MAP_SIGN

            // Page 1 defaults (BST-BNO055-DS000 Table 4-3)
            page1[0x07] = 0x00; // PAGE_ID
            page1[0x08] = 0x0D; // ACC_CONFIG
            page1[0x09] = 0x0B; // MAG_CONFIG
            page1[0x0A] = 0x38; // GYR_CONFIG_0
            page1[0x0B] = 0x00; // GYR_CONFIG_1
            for(var i = 0; i < 16; i++)
            {
                page1[0x50 + i] = (byte)(0xB0 + i); // BNO_UNIQUE_ID
            }

            UpdateSensorRegisters();
        }

        // -- IPP_I2CDevice -----------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(!read) addressed = false;
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(!addressed)
            {
                pointer = (byte)(data & 0x7F);
                addressed = true;
                return true;
            }
            WriteReg(pointer, data);
            pointer = (byte)((pointer + 1) & 0x7F);
            return true;
        }

        public byte I2CRecv()
        {
            var val = ReadReg(pointer);
            pointer = (byte)((pointer + 1) & 0x7F);
            return val;
        }

        public void I2CNack() { }

        public void I2CStop()
        {
            addressed = false;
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

        // -- Register access & sensor encoding ---------------------------------

        private byte ReadReg(byte reg)
        {
            if(reg == RegPageId) return pageId;
            return pageId == 0 ? page0[reg] : page1[reg];
        }

        private void WriteReg(byte reg, byte val)
        {
            if(reg == RegPageId)
            {
                pageId = (byte)(val & 0x01);
                page0[RegPageId] = pageId;
                page1[RegPageId] = pageId;
                return;
            }

            if(pageId == 1)
            {
                if(reg >= 0x08 && reg < 0x50)
                {
                    page1[reg] = val;
                }
                return;
            }

            // Page 0 writable registers
            if(reg == RegUnitSel)
            {
                page0[reg] = val;
                UpdateSensorRegisters();
            }
            else if(reg == RegOprMode)
            {
                page0[reg] = (byte)(val & 0x0F);
                page0[RegSysStatus] = (byte)(page0[reg] == 0 ? 0x01 : 0x05);
            }
            else if(reg == RegPwrMode)
            {
                page0[reg] = (byte)(val & 0x03);
            }
            else if(reg == RegSysTrigger)
            {
                if((val & 0x20) != 0)
                {
                    // RST_SYS: soft reset
                    Reset();
                    return;
                }
                if((val & 0x40) != 0)
                {
                    page0[0x37] = 0x00; // RST_INT clears INT_STA
                }
                if((val & 0x01) != 0)
                {
                    page0[0x36] = 0x0F; // Self_Test passes
                }
                // CLK_SEL (bit 7) persists; trigger bits self-clear
                page0[reg] = (byte)(val & 0x80);
            }
            else if(reg == 0x40 || reg == 0x41 || reg == 0x42 || (reg >= 0x55 && reg <= 0x6A))
            {
                page0[reg] = val;
            }
        }

        private void UpdateSensorRegisters()
        {
            var unit = page0[RegUnitSel];
            bool accMg = (unit & 0x01) != 0;
            bool gyrRad = (unit & 0x02) != 0;
            bool eulRad = (unit & 0x04) != 0;
            bool tempF = (unit & 0x10) != 0;

            // ACC_DATA (0x08..0x0D): 1 m/s^2 = 100 LSB, or 1 mg = 1 LSB
            double accScale = accMg ? (1000.0 / 9.80665) : 100.0;
            WriteInt16LE(0x08, ClampInt16(accel[0] * accScale));
            WriteInt16LE(0x0A, ClampInt16(accel[1] * accScale));
            WriteInt16LE(0x0C, ClampInt16(accel[2] * accScale));

            // GYR_DATA (0x14..0x19): 1 dps = 16 LSB, or 1 rad/s = 900 LSB
            double gyrScale = gyrRad ? (900.0 * Math.PI / 180.0) : 16.0;
            WriteInt16LE(0x14, ClampInt16(gyro[0] * gyrScale));
            WriteInt16LE(0x16, ClampInt16(gyro[1] * gyrScale));
            WriteInt16LE(0x18, ClampInt16(gyro[2] * gyrScale));

            // EUL_DATA (0x1A..0x1F): Heading, Roll, Pitch (1 deg = 16 LSB, or 1 rad = 900 LSB)
            double eulScale = eulRad ? (900.0 * Math.PI / 180.0) : 16.0;
            WriteInt16LE(0x1A, ClampInt16(eulerDeg[0] * eulScale));
            WriteInt16LE(0x1C, ClampInt16(eulerDeg[1] * eulScale));
            WriteInt16LE(0x1E, ClampInt16(eulerDeg[2] * eulScale));

            // QUA_DATA (0x20..0x27): W, X, Y, Z scaled by 2^14 (16384)
            double halfYaw = eulerDeg[0] * Math.PI / 360.0;
            double halfRoll = eulerDeg[1] * Math.PI / 360.0;
            double halfPitch = eulerDeg[2] * Math.PI / 360.0;
            double cy = Math.Cos(halfYaw), sy = Math.Sin(halfYaw);
            double cr = Math.Cos(halfRoll), sr = Math.Sin(halfRoll);
            double cp = Math.Cos(halfPitch), sp = Math.Sin(halfPitch);

            double qw = cr * cp * cy + sr * sp * sy;
            double qx = sr * cp * cy - cr * sp * sy;
            double qy = cr * sp * cy + sr * cp * sy;
            double qz = cr * cp * sy - sr * sp * cy;

            WriteInt16LE(0x20, ClampInt16(qw * 16384.0));
            WriteInt16LE(0x22, ClampInt16(qx * 16384.0));
            WriteInt16LE(0x24, ClampInt16(qy * 16384.0));
            WriteInt16LE(0x26, ClampInt16(qz * 16384.0));

            // GRV_DATA (0x2E..0x33): gravity vector in m/s^2 (100 LSB/(m/s^2))
            WriteInt16LE(0x2E, 0);
            WriteInt16LE(0x30, 0);
            WriteInt16LE(0x32, ClampInt16(9.81 * accScale));

            // TEMP (0x34): 1 C/LSB or 2 F/LSB
            int tVal = tempF ? (int)Math.Round((tempC * 9.0 / 5.0 + 32.0) / 2.0) : (int)tempC;
            tVal = Math.Max(-128, Math.Min(127, tVal));
            page0[RegTemp] = unchecked((byte)(sbyte)tVal);
        }

        private static short ClampInt16(double val)
        {
            var r = (long)Math.Round(val);
            if(r < short.MinValue) return short.MinValue;
            if(r > short.MaxValue) return short.MaxValue;
            return (short)r;
        }

        private void WriteInt16LE(int reg, short val)
        {
            page0[reg] = (byte)(val & 0xFF);
            page0[reg + 1] = (byte)((val >> 8) & 0xFF);
        }

        private const byte RegPageId = 0x07;
        private const byte RegTemp = 0x34;
        private const byte RegSysStatus = 0x39;
        private const byte RegUnitSel = 0x3B;
        private const byte RegOprMode = 0x3D;
        private const byte RegPwrMode = 0x3E;
        private const byte RegSysTrigger = 0x3F;

        private readonly IMachine machine;
        private readonly byte[] page0 = new byte[128];
        private readonly byte[] page1 = new byte[128];
        private readonly double[] eulerDeg = new double[3];
        private readonly double[] accel = new double[3];
        private readonly double[] gyro = new double[3];
        private sbyte tempC = 25;
        private byte pageId;
        private byte pointer;
        private bool addressed;
    }
}
