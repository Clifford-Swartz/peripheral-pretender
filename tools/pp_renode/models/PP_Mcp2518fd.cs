//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip MCP2518FD / MCP2517FD external CAN FD controller with SPI
// interface (DS20006027 / DS20005688) for Renode.
//
// Supports both Peripheral Pretender's IPP_SpiDevice (for PP_Sercom / PP_SamBus)
// and standard Renode ISPIPeripheral (Transmit / FinishTransmission).
//
// SPI instruction set (4-bit opcode + 12-bit address):
//   0x0 RESET       Soft reset (returns to Configuration mode OPMOD=4)
//   0x2 WRITE       Write SFR / RAM bytes with address auto-increment
//   0x3 READ        Read SFR / RAM bytes with address auto-increment
//   0xA WRITE_CRC   Write N bytes with CRC-16/CMS (poly 0x8005, init 0xFFFF)
//   0xB READ_CRC    Read N bytes + 2-byte CRC-16/CMS
//   0xC WRITE_SAFE  Write 1 SFR byte (or 4 RAM bytes) guarded by CRC-16/CMS
//
// Core SFRs:
//   0x000 C1CON     REQOP [26:24] updates OPMOD [23:21] (0=Normal FD, 2=IntLoopback, 4=Config)
//   0x004 C1NBTCFG  Nominal bit time configuration
//   0x008 C1DBTCFG  Data bit time configuration
//   0x00C C1TDC     Transmitter delay compensation
//   0x010 C1TBC     Time base counter
//   0x01C C1INT     Interrupt flags & enables (TXIF, RXIF, MODIF)
//   0x020 C1RXIF    Receive FIFO interrupt flags
//   0x028 C1TXIF    Transmit FIFO interrupt flags
//   0x02C C1TXREQ   TX request bitmap
//   0x050..0x1CF    TXQ (FIFO 0) and FIFOs 1..31 CON/STA/UA
//   0x400..0xBFF    2 KB message RAM
//   0xE00 OSC       Oscillator control & ready flags (PLLRDY, OSCRDY, SCLKRDY)
//   0xE04 IOCON     I/O control
//   0xE08 CRC       CRC result & CRCERRIF/FERRIF flags
//   0xE0C ECCCON    ECC control
//   0xE10 ECCSTAT   ECC status
//   0xE14 DEVID     Device ID / revision (default 0x00000000)
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Peripherals.SPI;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mcp2518fd : PP_PadDevice, IPP_SpiDevice, ISPIPeripheral
    {
        public PP_Mcp2518fd(IMachine machine, int csPin = -1, int intPin = -1,
            uint deviceId = 0x00000000, string port = "port") : base(machine, port)
        {
            this.csPin = csPin;
            this.intPin = intPin;
            this.deviceId = deviceId;
            Reset();
        }

        // Monitor-visible properties and helpers

        public uint DeviceId => deviceId;

        public uint OpMode => (c1Con >> 21) & 0x7u;

        public uint TransmittedFrames => txFrameCount;

        public uint ReceivedFrames => rxFrameCount;

        public uint ReadSfr(uint addr) => ReadWord(addr & 0xFFCu);

        public void WriteSfr(uint addr, uint value) => WriteWord(addr & 0xFFCu, value);

        public byte ReadRamByte(int offset)
        {
            if(offset < 0 || offset >= RamSize)
            {
                throw new RecoverableException("RAM offset must be 0..2047");
            }
            return ram[offset];
        }

        public void InjectFrame(uint id, byte[] payload, bool extended = false, bool fd = false)
        {
            var data = payload ?? new byte[0];
            uint t0 = extended
                ? (((id >> 18) & 0x7FFu) | ((id & 0x3FFFFu) << 11))
                : (id & 0x7FFu);
            uint dlc = LengthToDlc(data.Length);
            uint t1 = dlc | (extended ? (1u << 4) : 0u) | (fd ? (1u << 7) : 0u);
            DeliverToRxFifo(t0, t1, data);
        }

        public override void Reset()
        {
            Array.Clear(canSfrs, 0, canSfrs.Length);
            Array.Clear(ram, 0, ram.Length);
            Array.Clear(fifoHead, 0, fifoHead.Length);
            Array.Clear(fifoTail, 0, fifoTail.Length);
            Array.Clear(fifoCount, 0, fifoCount.Length);
            Array.Clear(fifoBase, 0, fifoBase.Length);
            Array.Clear(fifoObjSize, 0, fifoObjSize.Length);
            Array.Clear(fifoDepth, 0, fifoDepth.Length);

            // DS20006027 Table 4-1 reset values
            c1Con = 0x04980760u;    // REQOP=4 (Config), OPMOD=4 (Config), TXQEN=1, STEF=1, WAKFIL=1, WFT=3, PXEDIS=1, ISOCRCEN=1
            WriteCanSfrRaw(0x000, c1Con);
            WriteCanSfrRaw(0x004, 0x003E0F0Fu); // C1NBTCFG
            WriteCanSfrRaw(0x008, 0x000E0303u); // C1DBTCFG
            WriteCanSfrRaw(0x00C, 0x00021000u); // C1TDC
            WriteCanSfrRaw(0x010, 0x00000000u); // C1TBC
            WriteCanSfrRaw(0x014, 0x00000000u); // C1TSCON
            WriteCanSfrRaw(0x018, 0x40400040u); // C1VEC
            WriteCanSfrRaw(0x01C, 0x00000000u); // C1INT
            WriteCanSfrRaw(0x040, 0x00000400u); // C1TEFCON (FRESET=1 at POR)
            WriteCanSfrRaw(0x050, 0x00000480u); // C1TXQCON (TXEN=1)
            for(var k = 1; k <= 31; k++)
            {
                WriteCanSfrRaw((uint)(0x05C + (k - 1) * 12), 0x00000400u);
            }

            // Device control SFRs (0xE00..0xE14)
            oscReg = 0x00000060u;   // CLKODIV=3, OSCDIS=0, PLLEN=0, LPMEN=0
            ioconReg = 0x00000003u; // TRIS0=1, TRIS1=1
            crcReg = 0x00000000u;
            eccConReg = 0x00000000u;
            eccStatReg = 0x00000000u;

            txFrameCount = 0;
            rxFrameCount = 0;
            RecalculateFifoLayout();
            UpdateInterrupts();
            FinishTransmission();
        }

        protected override void OnConnect()
        {
            Input(csPin, high =>
            {
                var was = selected;
                selected = !high;
                if(!selected && was)
                {
                    FinishTransmission();
                }
            });
            UpdateInterrupts();
        }

        // -- IPP_SpiDevice & ISPIPeripheral ------------------------------------

        public uint SpiTransfer(uint tx)
        {
            if(!selected) return 0;
            return Transmit((byte)(tx & 0xFF));
        }

        public byte Transmit(byte data)
        {
            switch(spiState)
            {
                case SpiState.CmdHi:
                    cmdHi = data;
                    cmdOp = (byte)((data >> 4) & 0x0F);
                    spiState = SpiState.CmdLo;
                    return 0x00;

                case SpiState.CmdLo:
                    cmdLo = data;
                    spiAddr = (ushort)(((cmdHi & 0x0F) << 8) | cmdLo);
                    if(cmdOp == OpReset)
                    {
                        Reset();
                        spiState = SpiState.Done;
                    }
                    else if(cmdOp == OpRead)
                    {
                        spiState = SpiState.ReadData;
                    }
                    else if(cmdOp == OpWrite)
                    {
                        spiState = SpiState.WriteData;
                    }
                    else if(cmdOp == OpReadCrc)
                    {
                        spiState = SpiState.ReadCrcLen;
                    }
                    else if(cmdOp == OpWriteCrc)
                    {
                        spiState = SpiState.WriteCrcLen;
                    }
                    else if(cmdOp == OpWriteSafe)
                    {
                        crcPayloadLen = (spiAddr >= RamBase && spiAddr < RamEnd) ? 4 : 1;
                        crcBufLen = 0;
                        crcBuf[crcBufLen++] = cmdHi;
                        crcBuf[crcBufLen++] = cmdLo;
                        crcDataCount = 0;
                        spiState = SpiState.WriteSafeData;
                    }
                    else
                    {
                        spiState = SpiState.Done;
                    }
                    return 0x00;

                case SpiState.ReadData:
                {
                    var b = ReadAddressByte(spiAddr);
                    spiAddr = (ushort)((spiAddr + 1) & 0x0FFF);
                    return b;
                }

                case SpiState.WriteData:
                    WriteAddressByte(spiAddr, data);
                    spiAddr = (ushort)((spiAddr + 1) & 0x0FFF);
                    return 0x00;

                case SpiState.ReadCrcLen:
                {
                    crcPayloadLen = data;
                    crcBufLen = 0;
                    crcBuf[crcBufLen++] = cmdHi;
                    crcBuf[crcBufLen++] = cmdLo;
                    crcBuf[crcBufLen++] = data;
                    for(var i = 0; i < crcPayloadLen; i++)
                    {
                        var b = ReadAddressByte((ushort)((spiAddr + i) & 0x0FFF));
                        crcBuf[crcBufLen++] = b;
                    }
                    crcComputed = ComputeCrc16Cms(crcBuf, 0, crcBufLen);
                    crcReg = (crcReg & 0xFFFF0000u) | crcComputed;
                    crcOutIdx = 0;
                    spiState = crcPayloadLen > 0 ? SpiState.ReadCrcData : SpiState.ReadCrcHi;
                    return 0x00;
                }

                case SpiState.ReadCrcData:
                {
                    var b = crcBuf[3 + crcOutIdx];
                    crcOutIdx++;
                    if(crcOutIdx >= crcPayloadLen) spiState = SpiState.ReadCrcHi;
                    return b;
                }

                case SpiState.ReadCrcHi:
                    spiState = SpiState.ReadCrcLo;
                    return (byte)((crcComputed >> 8) & 0xFF);

                case SpiState.ReadCrcLo:
                    spiState = SpiState.Done;
                    return (byte)(crcComputed & 0xFF);

                case SpiState.WriteCrcLen:
                    crcPayloadLen = data;
                    crcBufLen = 0;
                    crcBuf[crcBufLen++] = cmdHi;
                    crcBuf[crcBufLen++] = cmdLo;
                    crcBuf[crcBufLen++] = data;
                    crcDataCount = 0;
                    spiState = crcPayloadLen > 0 ? SpiState.WriteCrcData : SpiState.WriteCrcHi;
                    return 0x00;

                case SpiState.WriteCrcData:
                    if(crcBufLen < crcBuf.Length) crcBuf[crcBufLen++] = data;
                    crcDataCount++;
                    if(crcDataCount >= crcPayloadLen) spiState = SpiState.WriteCrcHi;
                    return 0x00;

                case SpiState.WriteCrcHi:
                    crcRxHi = data;
                    spiState = SpiState.WriteCrcLo;
                    return 0x00;

                case SpiState.WriteCrcLo:
                {
                    var rxCrc = (ushort)((crcRxHi << 8) | data);
                    var calc = ComputeCrc16Cms(crcBuf, 0, crcBufLen);
                    crcReg = (crcReg & 0xFFFF0000u) | calc;
                    if(rxCrc == calc)
                    {
                        for(var i = 0; i < crcPayloadLen; i++)
                        {
                            WriteAddressByte((ushort)((spiAddr + i) & 0x0FFF), crcBuf[3 + i]);
                        }
                    }
                    else
                    {
                        crcReg |= CrcErrIf;
                        UpdateInterrupts();
                    }
                    spiState = SpiState.Done;
                    return 0x00;
                }

                case SpiState.WriteSafeData:
                    if(crcBufLen < crcBuf.Length) crcBuf[crcBufLen++] = data;
                    crcDataCount++;
                    if(crcDataCount >= crcPayloadLen) spiState = SpiState.WriteSafeCrcHi;
                    return 0x00;

                case SpiState.WriteSafeCrcHi:
                    crcRxHi = data;
                    spiState = SpiState.WriteSafeCrcLo;
                    return 0x00;

                case SpiState.WriteSafeCrcLo:
                {
                    var rxCrc = (ushort)((crcRxHi << 8) | data);
                    var calc = ComputeCrc16Cms(crcBuf, 0, crcBufLen);
                    crcReg = (crcReg & 0xFFFF0000u) | calc;
                    if(rxCrc == calc)
                    {
                        for(var i = 0; i < crcPayloadLen; i++)
                        {
                            WriteAddressByte((ushort)((spiAddr + i) & 0x0FFF), crcBuf[2 + i]);
                        }
                    }
                    else
                    {
                        crcReg |= CrcErrIf;
                        UpdateInterrupts();
                    }
                    spiState = SpiState.Done;
                    return 0x00;
                }

                default:
                    return 0x00;
            }
        }

        public void FinishTransmission()
        {
            spiState = SpiState.CmdHi;
        }

        // -- CRC-16/CMS (poly 0x8005, init 0xFFFF, MSB-first, no final XOR) ----

        public static ushort ComputeCrc16Cms(byte[] buf, int offset, int length)
        {
            ushort crc = 0xFFFF;
            for(var i = 0; i < length; i++)
            {
                crc ^= (ushort)(buf[offset + i] << 8);
                for(var bit = 0; bit < 8; bit++)
                {
                    if((crc & 0x8000) != 0)
                    {
                        crc = (ushort)((crc << 1) ^ 0x8005);
                    }
                    else
                    {
                        crc <<= 1;
                    }
                }
            }
            return crc;
        }

        // -- Address decoding & SFR logic --------------------------------------

        private byte ReadAddressByte(ushort addr)
        {
            if(addr >= RamBase && addr < RamEnd)
            {
                return ram[addr - RamBase];
            }
            var word = ReadWord((uint)(addr & 0xFFCu));
            var shift = (addr & 3) * 8;
            return (byte)((word >> shift) & 0xFFu);
        }

        private void WriteAddressByte(ushort addr, byte val)
        {
            if(addr >= RamBase && addr < RamEnd)
            {
                ram[addr - RamBase] = val;
                return;
            }
            var aligned = (uint)(addr & 0xFFCu);
            var shift = (addr & 3) * 8;
            var cur = ReadWord(aligned);
            var updated = (cur & ~(0xFFu << shift)) | ((uint)val << shift);
            WriteWord(aligned, updated);
        }

        private uint ReadWord(uint aligned)
        {
            if(aligned < 0x400u)
            {
                if(aligned == 0x000u) return c1Con;
                if(aligned == 0x01Cu) return ComputeC1Int();
                if(aligned == 0x020u) return ComputeRxIfBitmap();
                if(aligned == 0x028u) return ComputeTxIfBitmap();
                if(aligned == 0x02Cu) return ComputeTxReqBitmap();

                // TXQ (FIFO 0): 0x050 CON, 0x054 STA, 0x058 UA
                if(aligned == 0x054u) return ComputeFifoSta(0);
                if(aligned == 0x058u) return ComputeFifoUa(0);

                // FIFOs 1..31: 0x05C + (k-1)*12 -> +0 CON, +4 STA, +8 UA
                if(aligned >= 0x05Cu && aligned < 0x1D0u)
                {
                    var rel = aligned - 0x05Cu;
                    var k = (int)(rel / 12) + 1;
                    var sub = rel % 12;
                    if(k >= 1 && k <= 31)
                    {
                        if(sub == 4) return ComputeFifoSta(k);
                        if(sub == 8) return ComputeFifoUa(k);
                    }
                }
                return ReadCanSfrRaw(aligned);
            }

            switch(aligned)
            {
                case 0xE00u: return ComputeOsc();
                case 0xE04u: return ioconReg;
                case 0xE08u: return crcReg;
                case 0xE0Cu: return eccConReg;
                case 0xE10u: return eccStatReg;
                case 0xE14u: return deviceId;
                default: return 0u;
            }
        }

        private void WriteWord(uint aligned, uint val)
        {
            if(aligned < 0x400u)
            {
                if(aligned == 0x000u)
                {
                    var oldOpMod = (c1Con >> 21) & 0x7u;
                    var reqOp = (val >> 24) & 0x7u;
                    // REQOP immediately updates OPMOD [23:21]; ABAT [27] self-clears
                    c1Con = (val & ~((0x7u << 21) | (1u << 27))) | (reqOp << 21);
                    WriteCanSfrRaw(0x000u, c1Con);
                    if(reqOp != oldOpMod)
                    {
                        // Set MODIF (bit 3 in C1INT)
                        var c1Int = ReadCanSfrRaw(0x01Cu) | (1u << 3);
                        WriteCanSfrRaw(0x01Cu, c1Int);
                    }
                    RecalculateFifoLayout();
                    UpdateInterrupts();
                    return;
                }

                if(aligned == 0x01Cu)
                {
                    // Bits 31:16 are IE (R/W); bits 15:0 writable IF flags clear on write 0
                    var old = ReadCanSfrRaw(0x01Cu);
                    var newIe = val & 0xFFFF0000u;
                    var newIf = old & (val & 0xFFFFu);
                    WriteCanSfrRaw(0x01Cu, newIe | newIf);
                    UpdateInterrupts();
                    return;
                }

                if(aligned == 0x02Cu)
                {
                    // C1TXREQ: writing 1 to bit k requests transmission on FIFO k
                    for(var k = 0; k < NumFifos; k++)
                    {
                        if((val & (1u << k)) != 0 && IsTxFifo(k))
                        {
                            ProcessTxFifo(k);
                        }
                    }
                    UpdateInterrupts();
                    return;
                }

                if(aligned == 0x050u)
                {
                    WriteFifoCon(0, val);
                    return;
                }

                if(aligned >= 0x05Cu && aligned < 0x1D0u)
                {
                    var rel = aligned - 0x05Cu;
                    var k = (int)(rel / 12) + 1;
                    var sub = rel % 12;
                    if(k >= 1 && k <= 31 && sub == 0)
                    {
                        WriteFifoCon(k, val);
                        return;
                    }
                }

                WriteCanSfrRaw(aligned, val);
                if(aligned == 0x040u) RecalculateFifoLayout();
                return;
            }

            switch(aligned)
            {
                case 0xE00u:
                    // Writable bits: PLLEN(0), OSCDIS(2), LPMEN(3), SCLKDIV(4), CLKODIV(6:5)
                    oscReg = val & 0x0000007Du;
                    break;
                case 0xE04u:
                    ioconReg = val;
                    break;
                case 0xE08u:
                    // CRCERRIF(16) and FERRIF(17) clear on write 0; IE bits 25:24 R/W
                    crcReg = (crcReg & 0x0000FFFFu)
                           | (val & 0x03000000u)
                           | (crcReg & val & 0x00030000u);
                    UpdateInterrupts();
                    break;
                case 0xE0Cu:
                    eccConReg = val & 0x00007F07u;
                    break;
                case 0xE10u:
                    eccStatReg = (eccStatReg & 0xFFFF0000u) | (eccStatReg & val & 0x00000006u);
                    break;
                case 0xE14u:
                    // DEVID is read-only
                    break;
            }
        }

        private uint ComputeOsc()
        {
            uint flags = 0;
            bool oscDis = (oscReg & (1u << 2)) != 0;
            bool pllEn = (oscReg & (1u << 0)) != 0;
            bool lpmEn = (oscReg & (1u << 3)) != 0;
            if(!oscDis)
            {
                flags |= (1u << 10); // OSCRDY
                flags |= (1u << 12); // SCLKRDY
                if(pllEn) flags |= (1u << 8); // PLLRDY
            }
            if(lpmEn)
            {
                flags |= (1u << 3);
            }
            return oscReg | flags;
        }

        // -- FIFO Management & Loopback ----------------------------------------

        private bool IsTxFifo(int k)
        {
            if(k == 0) return (c1Con & (1u << 20)) != 0; // TXQEN
            var con = ReadCanSfrRaw((uint)(0x05C + (k - 1) * 12));
            return (con & (1u << 7)) != 0; // TXEN
        }

        private void WriteFifoCon(int k, uint val)
        {
            var regAddr = k == 0 ? 0x050u : (uint)(0x05C + (k - 1) * 12);
            bool uinc = (val & (1u << 8)) != 0;
            bool txreq = (val & (1u << 9)) != 0;
            bool freset = (val & (1u << 10)) != 0;

            // Keep TXEN=1 for TXQ; UINC and FRESET self-clear
            var stored = val & ~((1u << 8) | (1u << 10));
            if(k == 0) stored |= (1u << 7);
            WriteCanSfrRaw(regAddr, stored);

            if(freset)
            {
                fifoHead[k] = 0;
                fifoTail[k] = 0;
                fifoCount[k] = 0;
            }
            RecalculateFifoLayout();

            if(uinc && fifoDepth[k] > 0)
            {
                if(IsTxFifo(k))
                {
                    if(fifoCount[k] < fifoDepth[k])
                    {
                        fifoHead[k] = (fifoHead[k] + 1) % fifoDepth[k];
                        fifoCount[k]++;
                    }
                }
                else
                {
                    if(fifoCount[k] > 0)
                    {
                        fifoTail[k] = (fifoTail[k] + 1) % fifoDepth[k];
                        fifoCount[k]--;
                    }
                }
            }

            if(txreq && IsTxFifo(k))
            {
                ProcessTxFifo(k);
                // Clear TXREQ once transmitted
                WriteCanSfrRaw(regAddr, stored & ~(1u << 9));
            }
            UpdateInterrupts();
        }

        private void ProcessTxFifo(int k)
        {
            var opMod = OpMode;
            if(opMod == 4u || opMod == 1u) return; // Config or Sleep: do not transmit

            while(fifoCount[k] > 0)
            {
                var off = fifoBase[k] + fifoTail[k] * fifoObjSize[k];
                uint t0 = ReadRamWord(off);
                uint t1 = ReadRamWord(off + 4);
                var dlc = (int)(t1 & 0xFu);
                var len = DlcToLength(dlc);
                var payload = new byte[len];
                for(var i = 0; i < len && off + 8 + i < RamSize; i++)
                {
                    payload[i] = ram[off + 8 + i];
                }

                fifoTail[k] = (fifoTail[k] + 1) % fifoDepth[k];
                fifoCount[k]--;
                txFrameCount++;

                // Internal Loopback (2) or External Loopback (5) echoes to RX FIFO
                if(opMod == 2u || opMod == 5u)
                {
                    DeliverToRxFifo(t0, t1, payload);
                }
            }
        }

        private void DeliverToRxFifo(uint t0, uint t1, byte[] payload)
        {
            var rxFifo = FindTargetRxFifo();
            if(rxFifo < 1) return;
            if(fifoCount[rxFifo] >= fifoDepth[rxFifo]) return;

            var con = ReadCanSfrRaw((uint)(0x05C + (rxFifo - 1) * 12));
            bool rxtsen = (con & (1u << 5)) != 0;
            var off = fifoBase[rxFifo] + fifoHead[rxFifo] * fifoObjSize[rxFifo];
            WriteRamWord(off, t0);
            WriteRamWord(off + 4, t1);
            var dataOff = off + 8;
            if(rxtsen)
            {
                WriteRamWord(off + 8, ReadCanSfrRaw(0x010u)); // C1TBC timestamp
                dataOff += 4;
            }
            var maxPay = Math.Max(0, fifoObjSize[rxFifo] - (dataOff - off));
            var copyLen = Math.Min(payload.Length, maxPay);
            for(var i = 0; i < copyLen && dataOff + i < RamSize; i++)
            {
                ram[dataOff + i] = payload[i];
            }

            fifoHead[rxFifo] = (fifoHead[rxFifo] + 1) % fifoDepth[rxFifo];
            fifoCount[rxFifo]++;
            rxFrameCount++;
            UpdateInterrupts();
        }

        private int FindTargetRxFifo()
        {
            // Check enabled filters first (C1FLTCON0..7 at 0x1D0..0x1EC, 4 filters per word)
            for(var f = 0; f < 32; f++)
            {
                var word = ReadCanSfrRaw((uint)(0x1D0 + (f / 4) * 4));
                var fltByte = (word >> ((f % 4) * 8)) & 0xFFu;
                if((fltByte & 0x80u) != 0)
                {
                    var bp = (int)(fltByte & 0x1Fu);
                    if(bp >= 1 && bp <= 31 && !IsTxFifo(bp) && fifoDepth[bp] > 0)
                    {
                        return bp;
                    }
                }
            }
            // Fallback: first configured RX FIFO (1..31) with space
            for(var k = 1; k <= 31; k++)
            {
                if(!IsTxFifo(k) && fifoDepth[k] > 0 && fifoCount[k] < fifoDepth[k])
                {
                    return k;
                }
            }
            return -1;
        }

        private void RecalculateFifoLayout()
        {
            int offset = 0;
            // TEF
            if((c1Con & (1u << 19)) != 0)
            {
                var tefCon = ReadCanSfrRaw(0x040u);
                var tefDepth = (int)((tefCon >> 24) & 0x1Fu) + 1;
                var tefObj = (tefCon & (1u << 5)) != 0 ? 12 : 8;
                offset += tefDepth * tefObj;
            }
            // TXQ (FIFO 0)
            {
                var con = ReadCanSfrRaw(0x050u);
                var depth = (int)((con >> 24) & 0x1Fu) + 1;
                var pl = PayloadSizes[(con >> 29) & 0x7u];
                var obj = 8 + pl;
                fifoDepth[0] = depth;
                fifoObjSize[0] = obj;
                if((c1Con & (1u << 20)) != 0)
                {
                    fifoBase[0] = Math.Min(offset, Math.Max(0, RamSize - obj));
                    offset += depth * obj;
                }
                else
                {
                    fifoBase[0] = 0;
                }
            }
            // FIFOs 1..31
            for(var k = 1; k <= 31; k++)
            {
                var con = ReadCanSfrRaw((uint)(0x05C + (k - 1) * 12));
                var depth = (int)((con >> 24) & 0x1Fu) + 1;
                var pl = PayloadSizes[(con >> 29) & 0x7u];
                bool tx = (con & (1u << 7)) != 0;
                bool rxts = !tx && (con & (1u << 5)) != 0;
                var obj = 8 + (rxts ? 4 : 0) + pl;
                fifoDepth[k] = depth;
                fifoObjSize[k] = obj;
                fifoBase[k] = Math.Min(offset, Math.Max(0, RamSize - obj));
                offset += depth * obj;
            }
        }

        private uint ComputeFifoSta(int k)
        {
            uint sta = 0;
            if(IsTxFifo(k))
            {
                if(fifoCount[k] < fifoDepth[k]) sta |= (1u << 0); // TFNRFNIF (Not Full)
                if(fifoCount[k] <= fifoDepth[k] / 2) sta |= (1u << 1); // TFHRFHIF (Half Empty)
                if(fifoCount[k] == 0) sta |= (1u << 2);           // TFERFFIF (Empty)
                sta |= ((uint)(fifoHead[k] & 0x1F) << 8);         // FIFOCI
            }
            else
            {
                if(fifoCount[k] > 0) sta |= (1u << 0);            // TFNRFNIF (Not Empty)
                if(fifoCount[k] >= (fifoDepth[k] + 1) / 2) sta |= (1u << 1); // Half Full
                if(fifoCount[k] >= fifoDepth[k]) sta |= (1u << 2); // Full
                sta |= ((uint)(fifoTail[k] & 0x1F) << 8);         // FIFOCI
            }
            return sta;
        }

        private uint ComputeFifoUa(int k)
        {
            var idx = IsTxFifo(k) ? fifoHead[k] : fifoTail[k];
            return (uint)(fifoBase[k] + idx * fifoObjSize[k]);
        }

        private uint ComputeRxIfBitmap()
        {
            uint mask = 0;
            for(var k = 1; k <= 31; k++)
            {
                if(!IsTxFifo(k) && fifoCount[k] > 0) mask |= (1u << k);
            }
            return mask;
        }

        private uint ComputeTxIfBitmap()
        {
            uint mask = 0;
            for(var k = 0; k <= 31; k++)
            {
                if(IsTxFifo(k) && fifoCount[k] < fifoDepth[k]) mask |= (1u << k);
            }
            return mask;
        }

        private uint ComputeTxReqBitmap() => 0u;

        private uint ComputeC1Int()
        {
            var raw = ReadCanSfrRaw(0x01Cu);
            if(ComputeTxIfBitmap() != 0) raw |= (1u << 0); // TXIF
            else raw &= ~(1u << 0);
            if(ComputeRxIfBitmap() != 0) raw |= (1u << 1); // RXIF
            else raw &= ~(1u << 1);
            return raw;
        }

        private void UpdateInterrupts()
        {
            var c1Int = ComputeC1Int();
            bool active = ((c1Int & (c1Int >> 16)) & 0xFFFFu) != 0;
            // INT# is active low
            Drive(intPin, active ? 0 : 1);
        }

        private uint ReadCanSfrRaw(uint aligned)
        {
            var idx = aligned >> 2;
            return idx < canSfrs.Length ? canSfrs[idx] : 0u;
        }

        private void WriteCanSfrRaw(uint aligned, uint val)
        {
            var idx = aligned >> 2;
            if(idx < canSfrs.Length) canSfrs[idx] = val;
        }

        private uint ReadRamWord(int offset)
        {
            if(offset < 0 || offset + 3 >= RamSize) return 0u;
            return (uint)(ram[offset]
                        | (ram[offset + 1] << 8)
                        | (ram[offset + 2] << 16)
                        | (ram[offset + 3] << 24));
        }

        private void WriteRamWord(int offset, uint val)
        {
            if(offset < 0 || offset + 3 >= RamSize) return;
            ram[offset] = (byte)(val & 0xFF);
            ram[offset + 1] = (byte)((val >> 8) & 0xFF);
            ram[offset + 2] = (byte)((val >> 16) & 0xFF);
            ram[offset + 3] = (byte)((val >> 24) & 0xFF);
        }

        private static int DlcToLength(int dlc)
        {
            if(dlc <= 8) return dlc;
            switch(dlc)
            {
                case 9: return 12;
                case 10: return 16;
                case 11: return 20;
                case 12: return 24;
                case 13: return 32;
                case 14: return 48;
                default: return 64;
            }
        }

        private static uint LengthToDlc(int len)
        {
            if(len <= 8) return (uint)Math.Max(0, len);
            if(len <= 12) return 9u;
            if(len <= 16) return 10u;
            if(len <= 20) return 11u;
            if(len <= 24) return 12u;
            if(len <= 32) return 13u;
            if(len <= 48) return 14u;
            return 15u;
        }

        private enum SpiState
        {
            CmdHi,
            CmdLo,
            ReadData,
            WriteData,
            ReadCrcLen,
            ReadCrcData,
            ReadCrcHi,
            ReadCrcLo,
            WriteCrcLen,
            WriteCrcData,
            WriteCrcHi,
            WriteCrcLo,
            WriteSafeData,
            WriteSafeCrcHi,
            WriteSafeCrcLo,
            Done
        }

        private const byte OpReset = 0x0;
        private const byte OpWrite = 0x2;
        private const byte OpRead = 0x3;
        private const byte OpWriteCrc = 0xA;
        private const byte OpReadCrc = 0xB;
        private const byte OpWriteSafe = 0xC;

        private const ushort RamBase = 0x400;
        private const ushort RamEnd = 0xC00;
        private const int RamSize = 2048;
        private const int NumFifos = 32;
        private const uint CrcErrIf = 1u << 16;

        private static readonly int[] PayloadSizes = { 8, 12, 16, 20, 24, 32, 48, 64 };

        private readonly int csPin;
        private readonly int intPin;
        private readonly uint deviceId;
        private readonly uint[] canSfrs = new uint[256]; // 0x000..0x3FC
        private readonly byte[] ram = new byte[RamSize];
        private readonly int[] fifoBase = new int[NumFifos];
        private readonly int[] fifoObjSize = new int[NumFifos];
        private readonly int[] fifoDepth = new int[NumFifos];
        private readonly int[] fifoHead = new int[NumFifos];
        private readonly int[] fifoTail = new int[NumFifos];
        private readonly int[] fifoCount = new int[NumFifos];
        private readonly byte[] crcBuf = new byte[264];

        private bool selected = true;
        private SpiState spiState = SpiState.CmdHi;
        private byte cmdOp, cmdHi, cmdLo, crcRxHi;
        private ushort spiAddr, crcComputed;
        private int crcPayloadLen, crcBufLen, crcDataCount, crcOutIdx;

        private uint c1Con, oscReg, ioconReg, crcReg, eccConReg, eccStatReg;
        private uint txFrameCount, rxFrameCount;
    }
}
