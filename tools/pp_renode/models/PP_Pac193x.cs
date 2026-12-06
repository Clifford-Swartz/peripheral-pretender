//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip PAC1934 / PAC1944 / PAC1954 4-channel DC power/energy monitor
// (DS20005850E) for Renode.
//
// Supports both Peripheral Pretender's IPP_I2CDevice (PP_Sercom / PP_SamBus)
// and standard Renode II2CPeripheral (Write / Read / FinishTransmission).
//
// Register map (DS20005850E Table 5-1):
//   0x00 REFRESH           Latch live readings & reset accumulators
//   0x01 CTRL              Control register (1B R/W)
//   0x02 ACC_COUNT         Accumulator count (3B RO, 24-bit big-endian)
//   0x03..0x06 VPOWERn_ACC Power accumulators ch 1..4 (6B RO, 48-bit big-endian)
//   0x07..0x0A VBUSn       Bus voltage ch 1..4 (2B RO, 0..32V -> 0..65535 unipolar)
//   0x0B..0x0E VSENSEn     Sense voltage ch 1..4 (2B RO, 0..100mV -> 0..65535 unipolar)
//   0x0F..0x12 VBUSn_AVG   Rolling average VBUS ch 1..4 (2B RO)
//   0x13..0x16 VSENSEn_AVG Rolling average VSENSE ch 1..4 (2B RO)
//   0x17..0x1A VPOWERn     Instantaneous power ch 1..4 (4B RO, 28-bit in bits [31:4])
//   0x1C CHANNEL_DIS       Channel disable mask (1B R/W)
//   0x1D NEG_PWR           Bipolar sign config (1B R/W)
//   0x1E REFRESH_G         General call refresh (latch & reset accumulators)
//   0x1F REFRESH_V         Latch live readings without resetting accumulators
//   0x20 SLOW              Slow/alert pin config (1B R/W)
//   0x21..0x26 *_ACT/*_LAT Active and latched config copies
//   0xFD PRODUCT_ID        0x5B (PAC1934, configurable)
//   0xFE MANUFACTURER_ID   0x5D (Microchip)
//   0xFF REVISION_ID       0x03
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pac193x : IPP_I2CDevice, II2CPeripheral
    {
        public PP_Pac193x(IMachine machine, int address = 0x10, byte productId = 0x5B,
            byte revisionId = 0x03)
        {
            this.machine = machine;
            I2CAddress = address;
            this.productId = productId;
            this.revisionId = revisionId;
            Reset();
        }

        public int I2CAddress { get; }

        public byte ProductId => productId;

        public byte ManufacturerId => ManufId;

        public byte RevisionId => revisionId;

        public uint AccCount => accCount;

        // Monitor-callable: update live readings for channel ch (1..4).
        // Latched registers update on the next REFRESH (0x00/0x1E) or REFRESH_V (0x1F).
        public void SetChannel(int ch, double busVolts, double senseMillivolts)
        {
            if(ch < 1 || ch > 4)
            {
                throw new RecoverableException("channel must be 1 to 4");
            }
            liveBusVolts[ch - 1] = busVolts;
            liveSenseMv[ch - 1] = senseMillivolts;
        }

        public double GetChannelBusVolts(int ch)
        {
            if(ch < 1 || ch > 4) throw new RecoverableException("channel must be 1 to 4");
            return liveBusVolts[ch - 1];
        }

        public double GetChannelSenseMillivolts(int ch)
        {
            if(ch < 1 || ch > 4) throw new RecoverableException("channel must be 1 to 4");
            return liveSenseMv[ch - 1];
        }

        public void RefreshNow(bool resetAccumulators = true)
        {
            DoRefresh(resetAccumulators);
        }

        public void Reset()
        {
            pointer = 0;
            writeLen = 0;
            readOffset = 0;
            ctrl = 0x00;
            channelDis = 0x00;
            negPwr = 0x00;
            slow = 0x00;
            ctrlAct = ctrlLat = 0x00;
            channelDisAct = channelDisLat = 0x00;
            negPwrAct = negPwrLat = 0x00;
            accCount = 0;
            Array.Clear(vbusLat, 0, 4);
            Array.Clear(vsenseLat, 0, 4);
            Array.Clear(vbusAvgLat, 0, 4);
            Array.Clear(vsenseAvgLat, 0, 4);
            Array.Clear(vpowerLat, 0, 4);
            Array.Clear(vpowerAcc, 0, 4);
            DoRefresh(true);
        }

        // -- IPP_I2CDevice -----------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(read)
            {
                readOffset = 0;
            }
            else
            {
                writeLen = 0;
            }
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(writeLen == 0)
            {
                pointer = data;
                readOffset = 0;
                if(data == RegRefresh || data == RegRefreshG)
                {
                    DoRefresh(true);
                }
                else if(data == RegRefreshV)
                {
                    DoRefresh(false);
                }
            }
            else
            {
                WriteRegByte(pointer, data);
                pointer = (byte)((pointer + 1) & 0xFF);
            }
            writeLen++;
            return true;
        }

        public byte I2CRecv()
        {
            var bytes = ReadRegBytes(pointer);
            if(bytes.Length == 0) return 0x00;
            var val = bytes[readOffset];
            readOffset++;
            if(readOffset >= bytes.Length)
            {
                readOffset = 0;
                pointer = (byte)((pointer + 1) & 0xFF);
            }
            return val;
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

        // -- Register implementation -------------------------------------------

        private void DoRefresh(bool resetAcc)
        {
            ctrlLat = ctrlAct;
            channelDisLat = channelDisAct;
            negPwrLat = negPwrAct;
            ctrlAct = ctrl;
            channelDisAct = channelDis;
            negPwrAct = negPwr;

            if(resetAcc)
            {
                accCount = 1;
            }
            else
            {
                accCount = (accCount + 1) & 0x00FFFFFFu;
            }

            for(var i = 0; i < 4; i++)
            {
                bool disabled = (channelDisAct & (1 << (7 - i))) != 0;
                if(disabled)
                {
                    vbusLat[i] = 0;
                    vsenseLat[i] = 0;
                    vbusAvgLat[i] = 0;
                    vsenseAvgLat[i] = 0;
                    vpowerLat[i] = 0;
                    if(resetAcc) vpowerAcc[i] = 0;
                    continue;
                }

                bool bipSense = (negPwrAct & (1 << (7 - i))) != 0;
                bool bipBus = (negPwrAct & (1 << (3 - i))) != 0;

                ushort vbRaw = EncodeVbus(liveBusVolts[i], bipBus);
                ushort vsRaw = EncodeVsense(liveSenseMv[i], bipSense);

                vbusLat[i] = vbRaw;
                vsenseLat[i] = vsRaw;
                vbusAvgLat[i] = vbRaw;
                vsenseAvgLat[i] = vsRaw;

                long vbSigned = bipBus ? (short)vbRaw : (long)vbRaw;
                long vsSigned = bipSense ? (short)vsRaw : (long)vsRaw;
                long vp28;
                if(bipBus || bipSense)
                {
                    // Bipolar: 28-bit signed proportional power
                    vp28 = (vbSigned * vsSigned) >> 3;
                }
                else
                {
                    // Unipolar: 28-bit unsigned proportional power in bits [31:4]
                    vp28 = (vbSigned * vsSigned) >> 4;
                }

                vpowerLat[i] = unchecked((uint)(vp28 << 4));

                if(resetAcc)
                {
                    vpowerAcc[i] = unchecked((ulong)(vp28 & 0x0000FFFFFFFFFFFFL));
                }
                else
                {
                    vpowerAcc[i] = unchecked((ulong)((long)vpowerAcc[i] + vp28)) & 0x0000FFFFFFFFFFFFUL;
                }
            }
        }

        private static ushort EncodeVbus(double volts, bool bipolar)
        {
            if(bipolar)
            {
                var raw = (long)Math.Round(volts / 32.0 * 32768.0);
                raw = Math.Max(-32768L, Math.Min(32767L, raw));
                return unchecked((ushort)(short)raw);
            }
            var u = (long)Math.Round(volts / 32.0 * 65536.0);
            u = Math.Max(0L, Math.Min(65535L, u));
            return (ushort)u;
        }

        private static ushort EncodeVsense(double millivolts, bool bipolar)
        {
            if(bipolar)
            {
                var raw = (long)Math.Round(millivolts / 100.0 * 32768.0);
                raw = Math.Max(-32768L, Math.Min(32767L, raw));
                return unchecked((ushort)(short)raw);
            }
            var u = (long)Math.Round(millivolts / 100.0 * 65536.0);
            u = Math.Max(0L, Math.Min(65535L, u));
            return (ushort)u;
        }

        private void WriteRegByte(byte reg, byte val)
        {
            switch(reg)
            {
                case RegCtrl:
                    ctrl = val;
                    break;
                case RegChannelDis:
                    channelDis = val;
                    break;
                case RegNegPwr:
                    negPwr = val;
                    break;
                case RegSlow:
                    slow = val;
                    break;
            }
        }

        private byte[] ReadRegBytes(byte reg)
        {
            if(reg == RegCtrl) return new[] { ctrl };
            if(reg == RegAccCount)
            {
                return new[]
                {
                    (byte)((accCount >> 16) & 0xFF),
                    (byte)((accCount >> 8) & 0xFF),
                    (byte)(accCount & 0xFF)
                };
            }
            if(reg >= RegVpower1Acc && reg <= RegVpower4Acc)
            {
                var v = vpowerAcc[reg - RegVpower1Acc];
                return new[]
                {
                    (byte)((v >> 40) & 0xFF),
                    (byte)((v >> 32) & 0xFF),
                    (byte)((v >> 24) & 0xFF),
                    (byte)((v >> 16) & 0xFF),
                    (byte)((v >> 8) & 0xFF),
                    (byte)(v & 0xFF)
                };
            }
            if(reg >= RegVbus1 && reg <= RegVbus4)
            {
                var v = vbusLat[reg - RegVbus1];
                return new[] { (byte)(v >> 8), (byte)(v & 0xFF) };
            }
            if(reg >= RegVsense1 && reg <= RegVsense4)
            {
                var v = vsenseLat[reg - RegVsense1];
                return new[] { (byte)(v >> 8), (byte)(v & 0xFF) };
            }
            if(reg >= RegVbus1Avg && reg <= RegVbus4Avg)
            {
                var v = vbusAvgLat[reg - RegVbus1Avg];
                return new[] { (byte)(v >> 8), (byte)(v & 0xFF) };
            }
            if(reg >= RegVsense1Avg && reg <= RegVsense4Avg)
            {
                var v = vsenseAvgLat[reg - RegVsense1Avg];
                return new[] { (byte)(v >> 8), (byte)(v & 0xFF) };
            }
            if(reg >= RegVpower1 && reg <= RegVpower4)
            {
                var v = vpowerLat[reg - RegVpower1];
                return new[]
                {
                    (byte)((v >> 24) & 0xFF),
                    (byte)((v >> 16) & 0xFF),
                    (byte)((v >> 8) & 0xFF),
                    (byte)(v & 0xFF)
                };
            }

            switch(reg)
            {
                case RegChannelDis: return new[] { channelDis };
                case RegNegPwr: return new[] { negPwr };
                case RegSlow: return new[] { slow };
                case RegCtrlAct: return new[] { ctrlAct };
                case RegChannelDisAct: return new[] { channelDisAct };
                case RegNegPwrAct: return new[] { negPwrAct };
                case RegCtrlLat: return new[] { ctrlLat };
                case RegChannelDisLat: return new[] { channelDisLat };
                case RegNegPwrLat: return new[] { negPwrLat };
                case RegProductId: return new[] { productId };
                case RegManufId: return new[] { ManufId };
                case RegRevId: return new[] { revisionId };
                default: return new byte[] { 0x00 };
            }
        }

        private const byte RegRefresh = 0x00;
        private const byte RegCtrl = 0x01;
        private const byte RegAccCount = 0x02;
        private const byte RegVpower1Acc = 0x03;
        private const byte RegVpower4Acc = 0x06;
        private const byte RegVbus1 = 0x07;
        private const byte RegVbus4 = 0x0A;
        private const byte RegVsense1 = 0x0B;
        private const byte RegVsense4 = 0x0E;
        private const byte RegVbus1Avg = 0x0F;
        private const byte RegVbus4Avg = 0x12;
        private const byte RegVsense1Avg = 0x13;
        private const byte RegVsense4Avg = 0x16;
        private const byte RegVpower1 = 0x17;
        private const byte RegVpower4 = 0x1A;
        private const byte RegChannelDis = 0x1C;
        private const byte RegNegPwr = 0x1D;
        private const byte RegRefreshG = 0x1E;
        private const byte RegRefreshV = 0x1F;
        private const byte RegSlow = 0x20;
        private const byte RegCtrlAct = 0x21;
        private const byte RegChannelDisAct = 0x22;
        private const byte RegNegPwrAct = 0x23;
        private const byte RegCtrlLat = 0x24;
        private const byte RegChannelDisLat = 0x25;
        private const byte RegNegPwrLat = 0x26;
        private const byte RegProductId = 0xFD;
        private const byte RegManufId = 0xFE;
        private const byte RegRevId = 0xFF;

        private const byte ManufId = 0x5D;

        private readonly IMachine machine;
        private readonly byte productId;
        private readonly byte revisionId;

        private readonly double[] liveBusVolts = new double[4];
        private readonly double[] liveSenseMv = new double[4];
        private readonly ushort[] vbusLat = new ushort[4];
        private readonly ushort[] vsenseLat = new ushort[4];
        private readonly ushort[] vbusAvgLat = new ushort[4];
        private readonly ushort[] vsenseAvgLat = new ushort[4];
        private readonly uint[] vpowerLat = new uint[4];
        private readonly ulong[] vpowerAcc = new ulong[4];

        private byte pointer;
        private int writeLen, readOffset;
        private byte ctrl, channelDis, negPwr, slow;
        private byte ctrlAct, channelDisAct, negPwrAct;
        private byte ctrlLat, channelDisLat, negPwrLat;
        private uint accCount;
    }
}
