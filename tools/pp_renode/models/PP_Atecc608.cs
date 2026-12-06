//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip ATECC608B / ATECC508A CryptoAuthentication device (DS40001977)
// for Renode.
//
// Supports both Peripheral Pretender's IPP_I2CDevice (PP_Sercom / PP_SamBus)
// and standard Renode II2CPeripheral (Write / Read / FinishTransmission).
//
// I2C word-address protocol:
//   0x00 Reset    Resets I/O pointer (wakes from sleep with [0x04,0x11,0x33,0x43])
//   0x01 Sleep    Enters sleep mode (next wake returns [0x04,0x11,0x33,0x43])
//   0x02 Idle     Enters idle mode (retains TempKey)
//   0x03 Command  [count, opcode, param1, param2_lo, param2_hi, data..., crc_lo, crc_hi]
//
// Microchip CRC-16 (poly 0x8005, LSB-first bit order matching CryptoAuthLib atCRC).
// Commands:
//   0x30 Info      Revision [0x00, 0x00, 0x60, 0x02] (configurable), KeyValid, State, GPIO
//   0x1B Random    32 deterministic PRNG bytes
//   0x02 Read      4B or 32B from Config (0), OTP (1), or Data (2) zones
//   0x12 Write     4B or 32B to Config / OTP / Data zones
//   0x47 SHA       Start (0x00), Update (0x01), End (0x02) using real SHA-256
//   0x16 Nonce     Random (0x00/0x01) and Pass-through (0x03)
//   0x77 SelfTest  Returns 0x00 (passed)
//

using System;
using System.IO;
using System.Security.Cryptography;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Atecc608 : IPP_I2CDevice, II2CPeripheral
    {
        public PP_Atecc608(IMachine machine, int address = 0x60, uint deviceRevision = 0x00006002)
        {
            this.machine = machine;
            I2CAddress = address;
            this.deviceRevision = deviceRevision;
            Reset();
        }

        public int I2CAddress { get; }

        public uint DeviceRevision => deviceRevision;

        public ulong RandomSeed
        {
            get => prngState;
            set => prngState = value == 0 ? DefaultSeed : value;
        }

        public bool TempKeyValid => tempKeyValid;

        public void Wake()
        {
            sleeping = false;
            idle = false;
            LoadWakeResponse();
        }

        public void Reset()
        {
            Array.Clear(configZone, 0, configZone.Length);
            Array.Clear(otpZone, 0, otpZone.Length);
            Array.Clear(dataZone, 0, dataZone.Length);
            Array.Clear(tempKey, 0, tempKey.Length);
            tempKeyValid = false;
            shaBuf.SetLength(0);
            prngState = DefaultSeed;

            // Realistic ATECC608B factory Config zone bytes (DS40001977 Table 2-5)
            // SN[0..3]
            configZone[0] = 0x01;
            configZone[1] = 0x23;
            configZone[2] = 0xAA;
            configZone[3] = 0x55;
            // RevNum (big-endian)
            configZone[4] = (byte)((deviceRevision >> 24) & 0xFF);
            configZone[5] = (byte)((deviceRevision >> 16) & 0xFF);
            configZone[6] = (byte)((deviceRevision >> 8) & 0xFF);
            configZone[7] = (byte)(deviceRevision & 0xFF);
            // SN[4..8] (SN[8] = 0xEE constant on real silicon)
            configZone[8] = 0x10;
            configZone[9] = 0x20;
            configZone[10] = 0x30;
            configZone[11] = 0x40;
            configZone[12] = 0xEE;
            configZone[13] = 0x01; // AES_Enable
            configZone[14] = 0x01; // I2C_Enable
            configZone[16] = (byte)((I2CAddress & 0x7F) << 1); // I2C_Address (8-bit)
            configZone[86] = 0x55; // LockValue (unlocked)
            configZone[87] = 0x55; // LockConfig (unlocked)

            sleeping = false;
            idle = false;
            rxState = RxState.WordAddr;
            cmdPos = 0;
            cmdExpected = 0;
            LoadWakeResponse();
        }

        // -- IPP_I2CDevice -----------------------------------------------------

        public bool I2CStart(bool read)
        {
            if(!read)
            {
                rxState = RxState.WordAddr;
                cmdPos = 0;
                cmdExpected = 0;
            }
            return true;
        }

        public bool I2CSend(byte data)
        {
            switch(rxState)
            {
                case RxState.WordAddr:
                    if(data == WordAddrReset)
                    {
                        if(sleeping || idle)
                        {
                            sleeping = false;
                            idle = false;
                            LoadWakeResponse();
                        }
                        else
                        {
                            txPos = 0;
                        }
                        rxState = RxState.Ignore;
                    }
                    else if(data == WordAddrSleep)
                    {
                        sleeping = true;
                        idle = false;
                        tempKeyValid = false;
                        shaBuf.SetLength(0);
                        LoadWakeResponse();
                        rxState = RxState.Ignore;
                    }
                    else if(data == WordAddrIdle)
                    {
                        idle = true;
                        txPos = 0;
                        rxState = RxState.Ignore;
                    }
                    else if(data == WordAddrCommand)
                    {
                        sleeping = false;
                        idle = false;
                        cmdPos = 0;
                        cmdExpected = 0;
                        rxState = RxState.CmdCount;
                    }
                    else
                    {
                        rxState = RxState.Ignore;
                    }
                    return true;

                case RxState.CmdCount:
                    cmdExpected = data;
                    cmdBuf[0] = data;
                    cmdPos = 1;
                    if(cmdExpected < 7 || cmdExpected > cmdBuf.Length)
                    {
                        LoadStatusResponse(StatusParseError);
                        rxState = RxState.Ignore;
                    }
                    else
                    {
                        rxState = RxState.CmdBody;
                    }
                    return true;

                case RxState.CmdBody:
                    if(cmdPos < cmdBuf.Length)
                    {
                        cmdBuf[cmdPos++] = data;
                    }
                    if(cmdPos >= cmdExpected)
                    {
                        ExecuteCommand();
                        rxState = RxState.Ignore;
                    }
                    return true;

                default:
                    return true;
            }
        }

        public byte I2CRecv()
        {
            if(txPos < txLen)
            {
                return txBuf[txPos++];
            }
            return 0xFF;
        }

        public void I2CNack() { }

        public void I2CStop()
        {
            rxState = RxState.WordAddr;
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

        // -- Microchip CRC-16 (poly 0x8005, LSB-first bit-order) ---------------

        public static ushort ComputeCrc16(byte[] data, int offset, int length)
        {
            ushort crc = 0x0000;
            const ushort poly = 0x8005;
            for(var i = 0; i < length; i++)
            {
                byte b = data[offset + i];
                for(var shift = 0x01; shift < 0x100; shift <<= 1)
                {
                    int dataBit = (b & shift) != 0 ? 1 : 0;
                    int crcBit = (crc >> 15) & 1;
                    crc <<= 1;
                    if((dataBit ^ crcBit) != 0)
                    {
                        crc ^= poly;
                    }
                }
            }
            return crc;
        }

        // -- Command execution -------------------------------------------------

        private void ExecuteCommand()
        {
            var count = cmdExpected;
            var rxCrc = (ushort)(cmdBuf[count - 2] | (cmdBuf[count - 1] << 8));
            var calcCrc = ComputeCrc16(cmdBuf, 0, count - 2);
            if(rxCrc != calcCrc)
            {
                LoadStatusResponse(StatusCrcError);
                return;
            }

            byte opcode = cmdBuf[1];
            byte param1 = cmdBuf[2];
            ushort param2 = (ushort)(cmdBuf[3] | (cmdBuf[4] << 8));
            int dataOffset = 5;
            int dataLen = count - 7;

            switch(opcode)
            {
                case OpInfo:
                    HandleInfo(param1);
                    break;
                case OpRandom:
                    HandleRandom();
                    break;
                case OpRead:
                    HandleRead(param1, param2);
                    break;
                case OpWrite:
                    HandleWrite(param1, param2, dataOffset, dataLen);
                    break;
                case OpSha:
                    HandleSha(param1, param2, dataOffset, dataLen);
                    break;
                case OpNonce:
                    HandleNonce(param1, dataOffset, dataLen);
                    break;
                case OpSelfTest:
                    LoadStatusResponse(StatusSuccess);
                    break;
                default:
                    LoadStatusResponse(StatusParseError);
                    break;
            }
        }

        private void HandleInfo(byte mode)
        {
            var resp = new byte[4];
            if(mode == 0x00)
            {
                // Revision: 0x00, 0x00, 0x60, 0x02 for ATECC608B
                resp[0] = (byte)((deviceRevision >> 24) & 0xFF);
                resp[1] = (byte)((deviceRevision >> 16) & 0xFF);
                resp[2] = (byte)((deviceRevision >> 8) & 0xFF);
                resp[3] = (byte)(deviceRevision & 0xFF);
            }
            else if(mode == 0x01)
            {
                resp[0] = 0x01; // KeyValid = true
            }
            else if(mode == 0x02)
            {
                resp[0] = (byte)(tempKeyValid ? 0x01 : 0x00);
            }
            LoadDataResponse(resp, 0, 4);
        }

        private void HandleRandom()
        {
            var rnd = GenerateRandomBytes(32);
            LoadDataResponse(rnd, 0, 32);
        }

        private void HandleRead(byte param1, ushort addr)
        {
            int zone = param1 & 0x03;
            int len = (param1 & 0x80) != 0 ? 32 : 4;
            var resp = new byte[len];
            byte[] src;
            int byteOff;

            if(!ResolveZoneAddress(zone, addr, out src, out byteOff) || byteOff + len > src.Length)
            {
                LoadStatusResponse(StatusExecutionError);
                return;
            }
            Array.Copy(src, byteOff, resp, 0, len);
            LoadDataResponse(resp, 0, len);
        }

        private void HandleWrite(byte param1, ushort addr, int dataOffset, int dataLen)
        {
            int zone = param1 & 0x03;
            int len = (param1 & 0x80) != 0 ? 32 : 4;
            byte[] dst;
            int byteOff;

            if(dataLen < len || !ResolveZoneAddress(zone, addr, out dst, out byteOff) ||
               byteOff + len > dst.Length)
            {
                LoadStatusResponse(StatusExecutionError);
                return;
            }
            Array.Copy(cmdBuf, dataOffset, dst, byteOff, len);
            LoadStatusResponse(StatusSuccess);
        }

        private void HandleSha(byte param1, ushort length, int dataOffset, int dataLen)
        {
            int mode = param1 & 0x07;
            if(mode == 0x00)
            {
                // Start
                shaBuf.SetLength(0);
                LoadStatusResponse(StatusSuccess);
            }
            else if(mode == 0x01)
            {
                // Update
                int n = Math.Min((int)length, dataLen);
                if(n > 0) shaBuf.Write(cmdBuf, dataOffset, n);
                LoadStatusResponse(StatusSuccess);
            }
            else if(mode == 0x02)
            {
                // End (or Public/HMAC end)
                int n = Math.Min((int)length, dataLen);
                if(n > 0) shaBuf.Write(cmdBuf, dataOffset, n);
                byte[] digest;
                using(var sha = SHA256.Create())
                {
                    digest = sha.ComputeHash(shaBuf.ToArray());
                }
                shaBuf.SetLength(0);
                Array.Copy(digest, 0, tempKey, 0, 32);
                tempKeyValid = true;
                LoadDataResponse(digest, 0, 32);
            }
            else
            {
                LoadStatusResponse(StatusSuccess);
            }
        }

        private void HandleNonce(byte param1, int dataOffset, int dataLen)
        {
            int mode = param1 & 0x03;
            if(mode == 0x03)
            {
                // Pass-through: load NumIn directly into TempKey
                int n = Math.Min(32, dataLen);
                Array.Clear(tempKey, 0, tempKey.Length);
                if(n > 0) Array.Copy(cmdBuf, dataOffset, tempKey, 0, n);
                tempKeyValid = true;
                LoadStatusResponse(StatusSuccess);
            }
            else
            {
                // Random Nonce: RandOut (32B), TempKey = SHA256(RandOut || NumIn[0..19] || 0x16 || mode || 0x00)
                var randOut = GenerateRandomBytes(32);
                var msg = new byte[32 + 20 + 3];
                Array.Copy(randOut, 0, msg, 0, 32);
                int numInLen = Math.Min(20, dataLen);
                if(numInLen > 0) Array.Copy(cmdBuf, dataOffset, msg, 32, numInLen);
                msg[52] = OpNonce;
                msg[53] = param1;
                msg[54] = 0x00;
                using(var sha = SHA256.Create())
                {
                    var digest = sha.ComputeHash(msg);
                    Array.Copy(digest, 0, tempKey, 0, 32);
                }
                tempKeyValid = true;
                LoadDataResponse(randOut, 0, 32);
            }
        }

        private bool ResolveZoneAddress(int zone, ushort addr, out byte[] buf, out int byteOff)
        {
            if(zone == 0)
            {
                buf = configZone;
                int block = (addr >> 3) & 0x03;
                int wordOff = addr & 0x07;
                byteOff = block * 32 + wordOff * 4;
                return true;
            }
            if(zone == 1)
            {
                buf = otpZone;
                int block = (addr >> 3) & 0x01;
                int wordOff = addr & 0x07;
                byteOff = block * 32 + wordOff * 4;
                return true;
            }
            if(zone == 2)
            {
                buf = dataZone;
                int slot = (addr >> 3) & 0x0F;
                int block = (addr >> 8) & 0x03;
                int wordOff = addr & 0x07;
                byteOff = slot * 128 + block * 32 + wordOff * 4;
                return true;
            }
            buf = null;
            byteOff = 0;
            return false;
        }

        private byte[] GenerateRandomBytes(int count)
        {
            var result = new byte[count];
            for(var i = 0; i < count; i += 8)
            {
                // xorshift64*
                ulong x = prngState;
                x ^= x >> 12;
                x ^= x << 25;
                x ^= x >> 27;
                prngState = x;
                ulong v = x * 2685821657736338717UL;
                for(var b = 0; b < 8 && i + b < count; b++)
                {
                    result[i + b] = (byte)((v >> (b * 8)) & 0xFF);
                }
            }
            return result;
        }

        private void LoadWakeResponse()
        {
            LoadStatusResponse(StatusWake); // [0x04, 0x11, 0x33, 0x43]
        }

        private void LoadStatusResponse(byte status)
        {
            var payload = new[] { status };
            LoadDataResponse(payload, 0, 1);
        }

        private void LoadDataResponse(byte[] payload, int offset, int length)
        {
            int total = 1 + length + 2;
            txBuf[0] = (byte)total;
            Array.Copy(payload, offset, txBuf, 1, length);
            ushort crc = ComputeCrc16(txBuf, 0, 1 + length);
            txBuf[1 + length] = (byte)(crc & 0xFF);
            txBuf[2 + length] = (byte)((crc >> 8) & 0xFF);
            txLen = total;
            txPos = 0;
        }

        private enum RxState
        {
            WordAddr,
            CmdCount,
            CmdBody,
            Ignore
        }

        private const byte WordAddrReset = 0x00;
        private const byte WordAddrSleep = 0x01;
        private const byte WordAddrIdle = 0x02;
        private const byte WordAddrCommand = 0x03;

        private const byte OpRead = 0x02;
        private const byte OpWrite = 0x12;
        private const byte OpNonce = 0x16;
        private const byte OpRandom = 0x1B;
        private const byte OpInfo = 0x30;
        private const byte OpSha = 0x47;
        private const byte OpSelfTest = 0x77;

        private const byte StatusSuccess = 0x00;
        private const byte StatusParseError = 0x03;
        private const byte StatusExecutionError = 0x0F;
        private const byte StatusWake = 0x11;
        private const byte StatusCrcError = 0xFF;

        private const ulong DefaultSeed = 0x5050608B20260001UL;

        private readonly IMachine machine;
        private readonly uint deviceRevision;
        private readonly byte[] configZone = new byte[128];
        private readonly byte[] otpZone = new byte[64];
        private readonly byte[] dataZone = new byte[16 * 128];
        private readonly byte[] tempKey = new byte[32];
        private readonly byte[] cmdBuf = new byte[256];
        private readonly byte[] txBuf = new byte[256];
        private readonly MemoryStream shaBuf = new MemoryStream();

        private RxState rxState = RxState.WordAddr;
        private int cmdPos, cmdExpected, txPos, txLen;
        private bool sleeping, idle, tempKeyValid;
        private ulong prngState = DefaultSeed;
    }
}
