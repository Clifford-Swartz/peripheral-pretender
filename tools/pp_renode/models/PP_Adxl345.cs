//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Analog Devices ADXL345 3-axis accelerometer on I2C (the Accel Click) for
// Renode: a port of pp-qemu's hw/sensor/adxl345.c, which follows the
// ADXL345 data sheet Rev. G: the register map (Table 19, reset values), I2C
// with a register address byte and auto-incrementing multi-byte reads and
// writes. The part powers up in standby; POWER_CTL.Measure starts sampling
// at the BW_RATE output data rate (3200 Hz / 2^(15 - Rate)) on virtual
// time. Each sample takes X, Y, Z (mg) plus the OFSx offsets (15.6 mg/LSB)
// and stores them as DATA_FORMAT asks: full resolution (3.9 mg/LSB, 10 to
// 13 bits by range) or 10-bit mode (the range sets the scale), clipped,
// right-justified with sign extension or left-justified, LSB first.
// DATA_READY is set with each sample; OVERRUN when a sample replaces unread
// data (bypass mode). Both clear when the data registers are read (any of
// 0x32-0x37 here); the WATERMARK bit is set while the FIFO's sample count
// (0 in bypass mode) equals FIFO_CTL.Samples. INT_ENABLE and INT_MAP drive
// the push-pull INT1/INT2 pins, active high unless DATA_FORMAT.INT_INVERT.
// Not modelled (logged when enabled): tap, activity, inactivity and
// free-fall detection, the FIFO modes other than bypass, self-test, sleep
// and low-power timing, SPI. Not checked against a physical part.
//
// On a SERCOM's I2C bus: "ext1_accel: Miscellaneous.PP_Adxl345 @ sercom2
// 0x53". INT1 and INT2 drive pads @int1Pin and @int2Pin (PP_PadDevice; -1:
// not connected). X, Y, Z are pp-qemu's "x", "y", "z": the acceleration the
// sensor measures, in mg (at rest the opposite of gravity, so flat and face
// up reads z = 1000), -16000 to 16000; Xyz sets all three at once ("x y
// z"), so no sample mixes old and new values.
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Adxl345 : PP_PadDevice, IPP_I2CDevice
    {
        public PP_Adxl345(IMachine machine, int address = 0x53, int int1Pin = -1, int int2Pin = -1,
            string port = "port") : base(machine, port)
        {
            I2CAddress = address;
            this.int1Pin = int1Pin;
            this.int2Pin = int2Pin;
            timer = new PadTimer(this, "adxl345", Tick);
            accel[2] = 1000;                        // flat, face up
            Reset();
        }

        public int I2CAddress { get; }

        // mg, -16000 to 16000
        public int X
        {
            get => accel[0];
            set => SetAxis("x", 0, value);
        }

        public int Y
        {
            get => accel[1];
            set => SetAxis("y", 1, value);
        }

        public int Z
        {
            get => accel[2];
            set => SetAxis("z", 2, value);
        }

        // All three axes at once ("x y z" in mg)
        public string Xyz
        {
            get => string.Format("{0} {1} {2}", accel[0], accel[1], accel[2]);
            set
            {
                var parts = (value ?? "").Split(Blank, StringSplitOptions.RemoveEmptyEntries);
                var v = new int[3];
                var ok = parts.Length == 3;
                for(var i = 0; ok && i < 3; i++)
                {
                    ok = int.TryParse(parts[i], out v[i]);
                }
                if(!ok)
                {
                    throw new RecoverableException("xyz must be three integers (mg): \"x y z\"");
                }
                for(var i = 0; i < 3; i++)
                {
                    if(v[i] < -16000 || v[i] > 16000)
                    {
                        throw new RecoverableException("xyz values must be -16000 to 16000 mg");
                    }
                }
                Array.Copy(v, accel, 3);
            }
        }

        // The acceleration stays what the bench set
        public override void Reset()
        {
            timer.Del();
            Array.Clear(regs, 0, regs.Length);
            regs[RegDevid] = Devid;
            regs[RegBwRate] = 0x0A;
            regs[RegIntSource] = IntWatermark;
            pointer = 0;
            addressed = false;
            UpdatePins();
        }

        protected override void OnConnect()
        {
            Drive(int1Pin, level1);
            Drive(int2Pin, level2);
        }

        // -- I2C ---------------------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(!read) addressed = false;
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(!addressed)
            {
                pointer = (byte)(data & 0x3F);
                addressed = true;
                return true;
            }
            Write(pointer, data);
            pointer = (byte)((pointer + 1) & 0x3F);
            return true;
        }

        public byte I2CRecv()
        {
            var val = Read(pointer);
            pointer = (byte)((pointer + 1) & 0x3F);
            return val;
        }

        public void I2CNack() { }

        public void I2CStop() { }

        // -- the sensor --------------------------------------------------------

        private const int RegDevid = 0x00, RegOfsx = 0x1E, RegBwRate = 0x2C, RegPowerCtl = 0x2D,
            RegIntEnable = 0x2E, RegIntMap = 0x2F, RegIntSource = 0x30, RegDataFormat = 0x31,
            RegDatax0 = 0x32, RegDataz1 = 0x37, RegFifoCtl = 0x38, RegCount = 0x40;
        private const byte Devid = 0xE5, PowerMeasure = 1 << 3, IntDataReady = 1 << 7,
            IntWatermark = 1 << 1, IntOverrun = 1 << 0, FmtIntInvert = 1 << 5, FmtFullRes = 1 << 3,
            FmtJustify = 1 << 2;

        private void SetAxis(string name, int axis, int value)
        {
            if(value < -16000 || value > 16000)
            {
                throw new RecoverableException(name + " must be -16000 to 16000 mg");
            }
            accel[axis] = value;
        }

        private void UpdatePins()
        {
            var active = regs[RegIntSource] & regs[RegIntEnable];
            var invert = (regs[RegDataFormat] & FmtIntInvert) != 0;
            var l1 = ((active & ~regs[RegIntMap]) != 0) ^ invert ? 1 : 0;
            var l2 = ((active & regs[RegIntMap]) != 0) ^ invert ? 1 : 0;
            if(l1 != level1)
            {
                level1 = l1;
                Drive(int1Pin, l1);
            }
            if(l2 != level2)
            {
                level2 = l2;
                Drive(int2Pin, l2);
            }
        }

        private void UpdateWatermark()
        {
            // Bypass mode: the FIFO holds no samples
            if((regs[RegFifoCtl] & 0x1F) == 0) regs[RegIntSource] |= IntWatermark;
            else regs[RegIntSource] &= unchecked((byte)~IntWatermark);
        }

        // Output code of @mg for the DATA_FORMAT in force
        private ushort Code(long mg)
        {
            var fmt = regs[RegDataFormat];
            var range = fmt & 3;
            var bits = (fmt & FmtFullRes) != 0 ? 10 + range : 10;
            // 256 LSB/g at full resolution; 10-bit mode halves it per range
            long lsbPerG = (fmt & FmtFullRes) != 0 ? 256 : 256 >> range;
            var code = (mg * lsbPerG + (mg < 0 ? -500 : 500)) / 1000;
            long max = (1 << (bits - 1)) - 1;

            code = Math.Min(Math.Max(code, -max - 1), max);
            if((fmt & FmtJustify) != 0) return unchecked((ushort)(code << (16 - bits)));
            return unchecked((ushort)code);
        }

        private void Sample()
        {
            if((regs[RegIntSource] & IntDataReady) != 0) regs[RegIntSource] |= IntOverrun;
            for(var i = 0; i < 3; i++)
            {
                var mg = accel[i] + (long)(sbyte)regs[RegOfsx + i] * 15625 / 1000;
                var code = Code(mg);

                regs[RegDatax0 + 2 * i] = (byte)code;
                regs[RegDatax0 + 2 * i + 1] = (byte)(code >> 8);
            }
            regs[RegIntSource] |= IntDataReady;
            UpdateWatermark();
            UpdatePins();
        }

        private long PeriodNs() => (1000000000L << (15 - (regs[RegBwRate] & 0x0F))) / 3200;

        private void Schedule()
        {
            if((regs[RegPowerCtl] & PowerMeasure) != 0) timer.After(PeriodNs());
            else timer.Del();
        }

        private void Tick()
        {
            Sample();
            Schedule();
        }

        private void Write(int reg, byte val)
        {
            var old = regs[reg];

            if((reg >= 0x1D && reg <= 0x2A) || reg == RegBwRate || reg == RegIntEnable ||
               reg == RegIntMap || reg == RegDataFormat)
            {
                regs[reg] = val;
            }
            else if(reg == RegPowerCtl)
            {
                regs[reg] = (byte)(val & 0x3F);
                if(((val ^ old) & PowerMeasure) != 0) Schedule();
                if((val & 0x37) != 0)
                {
                    this.Log(LogLevel.Warning, "POWER_CTL link, sleep and wakeup are not modelled");
                }
            }
            else if(reg == RegFifoCtl)
            {
                regs[reg] = val;
                if(val >> 6 != 0)
                {
                    this.Log(LogLevel.Warning, "FIFO modes other than bypass are not modelled");
                }
                UpdateWatermark();
            }
            else
            {
                this.Log(LogLevel.Warning, "write 0x{0:X2} to read-only or reserved register 0x{1:X2}",
                         val, reg);
                return;
            }
            if(reg == RegIntEnable && (val & 0x7C) != 0)
            {
                this.Log(LogLevel.Warning,
                         "tap, activity, inactivity and free-fall interrupts are not modelled");
            }
            UpdatePins();
        }

        private byte Read(int reg)
        {
            var val = reg < RegCount ? regs[reg] : (byte)0;

            if(reg >= 0x01 && reg <= 0x1C) return 0;        // reserved
            if(reg >= RegDatax0 && reg <= RegDataz1)
            {
                regs[RegIntSource] &= unchecked((byte)~(IntDataReady | IntOverrun));
                UpdatePins();
            }
            return val;
        }

        private static readonly char[] Blank = { ' ', '\t', '\r', '\n' };

        private readonly int int1Pin, int2Pin;
        private readonly PadTimer timer;
        private readonly int[] accel = new int[3];          // mg
        private readonly byte[] regs = new byte[RegCount];
        private int level1 = -1, level2 = -1;
        private byte pointer;
        private bool addressed;                             // the register address byte came
    }
}
