//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip ENC28J60 Stand-Alone Ethernet Controller with SPI Interface
// (DS39662E) for Renode.
//
// Supports both Peripheral Pretender's IPP_SpiDevice (PP_Sercom / PP_SamBus)
// and standard Renode ISPIPeripheral (Transmit / FinishTransmission).
//
// SPI opcodes (top 3 bits of instruction byte):
//   000 RCR  Read Control Register (inserts 1 dummy byte for MAC/MII registers)
//   001 RBM  Read Buffer Memory (8 KB SRAM, auto-increments ERDPT when ECON2.AUTOINC=1)
//   010 WCR  Write Control Register
//   011 WBM  Write Buffer Memory (8 KB SRAM, auto-increments EWRPT when ECON2.AUTOINC=1)
//   100 BFS  Bit Field Set (ETH registers only)
//   101 BFC  Bit Field Clear (ETH registers only)
//   111 SRC  System Reset Command (0xFF)
//
// Register banks: 4 banks selected by ECON1.BSEL [1:0] (0x1F); common
// registers 0x1B..0x1F (EIE, EIR, ESTAT with CLKRDY=1, ECON2, ECON1) appear in
// every bank. EREVID (Bank 3, 0x12) defaults to 0x06. MII PHY read/write
// accesses internal PHY registers (PHID1=0x0083, PHID2=0x1400, MISTAT.BUSY=0).
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Peripherals.SPI;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Enc28j60 : PP_PadDevice, IPP_SpiDevice, ISPIPeripheral
    {
        public PP_Enc28j60(IMachine machine, int csPin = -1, int intPin = -1, int resetPin = -1,
            byte revId = 0x06, string port = "port") : base(machine, port)
        {
            this.csPin = csPin;
            this.intPin = intPin;
            this.resetPin = resetPin;
            this.revId = revId;
            Reset();
        }

        // Monitor-callable properties and helpers

        public byte RevId => revId;

        public uint TransmittedPackets => txPackets;

        public bool LinkUp
        {
            get => linkUp;
            set
            {
                linkUp = value;
                UpdatePhyLinkBits();
            }
        }

        public ushort ReadPhy(int reg)
        {
            if(reg < 0 || reg >= PhyRegCount)
            {
                throw new RecoverableException("PHY register must be 0..31");
            }
            return phyRegs[reg];
        }

        public void WritePhy(int reg, ushort value)
        {
            if(reg < 0 || reg >= PhyRegCount)
            {
                throw new RecoverableException("PHY register must be 0..31");
            }
            phyRegs[reg] = value;
        }

        public byte ReadBufferByte(int addr)
        {
            if(addr < 0 || addr >= BufferSize)
            {
                throw new RecoverableException("Buffer address must be 0..8191");
            }
            return buffer[addr];
        }

        public void WriteBufferByte(int addr, byte value)
        {
            if(addr < 0 || addr >= BufferSize)
            {
                throw new RecoverableException("Buffer address must be 0..8191");
            }
            buffer[addr] = value;
        }

        public override void Reset()
        {
            Array.Clear(bankRegs, 0, bankRegs.Length);
            Array.Clear(commonRegs, 0, commonRegs.Length);
            Array.Clear(phyRegs, 0, phyRegs.Length);

            // Common registers (0x1B..0x1F)
            commonRegs[0] = 0x00; // EIE (0x1B)
            commonRegs[1] = 0x00; // EIR (0x1C)
            commonRegs[2] = 0x01; // ESTAT (0x1D): CLKRDY=1 (bit 0)
            commonRegs[3] = 0x80; // ECON2 (0x1E): AUTOINC=1 (bit 7)
            commonRegs[4] = 0x00; // ECON1 (0x1F): BSEL=0

            // Bank 0 reset defaults (DS39662E Table 3-1)
            bankRegs[0, 0x00] = 0xFA; // ERDPTL
            bankRegs[0, 0x01] = 0x05; // ERDPTH
            bankRegs[0, 0x08] = 0xFA; // ERXSTL
            bankRegs[0, 0x09] = 0x05; // ERXSTH
            bankRegs[0, 0x0A] = 0xFF; // ERXNDL
            bankRegs[0, 0x0B] = 0x1F; // ERXNDH
            bankRegs[0, 0x0C] = 0xFA; // ERXRDPTL
            bankRegs[0, 0x0D] = 0x05; // ERXRDPTH

            // Bank 1 reset defaults
            bankRegs[1, 0x18] = 0xA1; // ERXFCON (UCEN | CRCEN | BCEN)
            bankRegs[1, 0x19] = 0x00; // EPKTCNT

            // Bank 2 reset defaults
            bankRegs[2, 0x08] = 0x0F; // MACLCON1
            bankRegs[2, 0x09] = 0x37; // MACLCON2
            bankRegs[2, 0x0A] = 0x00; // MAMXFLL (0x0600 = 1536)
            bankRegs[2, 0x0B] = 0x06; // MAMXFLH

            // Bank 3 reset defaults
            bankRegs[3, 0x0A] = 0x00; // MISTAT (BUSY=0)
            bankRegs[3, 0x12] = revId; // EREVID (default 0x06)
            bankRegs[3, 0x15] = 0x04; // ECOCON
            bankRegs[3, 0x18] = 0x00; // EPAUSL
            bankRegs[3, 0x19] = 0x10; // EPAUSH

            // PHY registers (DS39662E Section 3.3)
            phyRegs[0x00] = 0x0000; // PHCON1
            phyRegs[0x01] = 0x1800; // PHSTAT1 (PFDPX | PHDPX)
            phyRegs[0x02] = 0x0083; // PHID1
            phyRegs[0x03] = 0x1400; // PHID2
            phyRegs[0x10] = 0x0000; // PHCON2
            phyRegs[0x11] = 0x0000; // PHSTAT2
            phyRegs[0x12] = 0x0000; // PHIE
            phyRegs[0x13] = 0x0000; // PHIR
            phyRegs[0x14] = 0x3422; // PHLCON
            UpdatePhyLinkBits();

            txPackets = 0;
            UpdateIntPin();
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
            InputDrivenLow(resetPin, low =>
            {
                if(low) Reset();
            });
            UpdateIntPin();
        }

        // -- IPP_SpiDevice & ISPIPeripheral ------------------------------------

        public uint SpiTransfer(uint tx)
        {
            if(!selected) return 0;
            return Transmit((byte)(tx & 0xFF));
        }

        public byte Transmit(byte data)
        {
            if(spiState == SpiState.Opcode)
            {
                op = (byte)((data >> 5) & 0x07);
                arg = (byte)(data & 0x1F);

                switch(op)
                {
                    case OpRcr:
                        spiState = IsMacOrMii(CurrentBank, arg) ? SpiState.RcrDummy : SpiState.RcrData;
                        return 0x00;
                    case OpRbm:
                        spiState = SpiState.RbmData;
                        return 0x00;
                    case OpWcr:
                        spiState = SpiState.WcrData;
                        return 0x00;
                    case OpWbm:
                        spiState = SpiState.WbmData;
                        return 0x00;
                    case OpBfs:
                        spiState = SpiState.BfsData;
                        return 0x00;
                    case OpBfc:
                        spiState = SpiState.BfcData;
                        return 0x00;
                    case OpSrc:
                        Reset();
                        spiState = SpiState.Done;
                        return 0x00;
                    default:
                        spiState = SpiState.Done;
                        return 0x00;
                }
            }

            switch(spiState)
            {
                case SpiState.RcrDummy:
                    spiState = SpiState.RcrData;
                    return 0x00;

                case SpiState.RcrData:
                    spiState = SpiState.Done;
                    return ReadControlReg(CurrentBank, arg);

                case SpiState.RbmData:
                    return ReadBufferMemory();

                case SpiState.WcrData:
                    WriteControlReg(CurrentBank, arg, data);
                    spiState = SpiState.Done;
                    return 0x00;

                case SpiState.WbmData:
                    WriteBufferMemory(data);
                    return 0x00;

                case SpiState.BfsData:
                    if(!IsMacOrMii(CurrentBank, arg))
                    {
                        var cur = ReadControlReg(CurrentBank, arg);
                        WriteControlReg(CurrentBank, arg, (byte)(cur | data));
                    }
                    spiState = SpiState.Done;
                    return 0x00;

                case SpiState.BfcData:
                    if(!IsMacOrMii(CurrentBank, arg))
                    {
                        var cur = ReadControlReg(CurrentBank, arg);
                        WriteControlReg(CurrentBank, arg, (byte)(cur & ~data));
                    }
                    spiState = SpiState.Done;
                    return 0x00;

                default:
                    return 0x00;
            }
        }

        public void FinishTransmission()
        {
            spiState = SpiState.Opcode;
        }

        // -- Register bank & buffer logic --------------------------------------

        private int CurrentBank => commonRegs[4] & 0x03;

        private bool AutoInc => (commonRegs[3] & 0x80) != 0;

        // DS39662E Section 4.2.1: MAC and MII registers require a dummy byte on RCR
        private static bool IsMacOrMii(int bank, byte addr)
        {
            if(addr >= 0x1B) return false; // Common ETH registers
            if(bank == 2) return addr <= 0x19;
            if(bank == 3) return addr <= 0x05 || addr == 0x0A;
            return false;
        }

        private byte ReadControlReg(int bank, byte addr)
        {
            if(addr >= 0x1B) return commonRegs[addr - 0x1B];
            if(bank == 3 && addr == 0x12) return revId; // EREVID
            if(bank == 3 && addr == 0x0A) return (byte)(bankRegs[3, 0x0A] & ~0x01); // MISTAT.BUSY=0
            return bankRegs[bank, addr];
        }

        private void WriteControlReg(int bank, byte addr, byte val)
        {
            if(addr >= 0x1B)
            {
                var idx = addr - 0x1B;
                if(idx == 2)
                {
                    // ESTAT: CLKRDY (bit 0) stays 1
                    commonRegs[2] = (byte)((val & 0xFE) | 0x01);
                }
                else if(idx == 3)
                {
                    // ECON2: PKTDEC (bit 6) decrements EPKTCNT and self-clears
                    if((val & 0x40) != 0 && bankRegs[1, 0x19] > 0)
                    {
                        bankRegs[1, 0x19]--;
                    }
                    commonRegs[3] = (byte)(val & ~0x40);
                }
                else if(idx == 4)
                {
                    // ECON1: TXRTS (bit 3) triggers immediate transmit completion
                    commonRegs[4] = val;
                    if((val & 0x08) != 0)
                    {
                        txPackets++;
                        commonRegs[4] = (byte)(commonRegs[4] & ~0x08);
                        commonRegs[1] |= 0x08; // EIR.TXIF
                    }
                    // DMAST (bit 5) completes immediately
                    if((val & 0x20) != 0)
                    {
                        commonRegs[4] = (byte)(commonRegs[4] & ~0x20);
                        commonRegs[1] |= 0x20; // EIR.DMAIF
                    }
                }
                else
                {
                    commonRegs[idx] = val;
                }
                UpdateIntPin();
                return;
            }

            // EREVID (Bank 3, 0x12) and MISTAT (Bank 3, 0x0A) are read-only
            if(bank == 3 && (addr == 0x12 || addr == 0x0A)) return;

            bankRegs[bank, addr] = val;

            // Bank 2 MII PHY interface
            if(bank == 2)
            {
                if(addr == 0x12 && (val & 0x01) != 0)
                {
                    // MICMD.MIIRD -> read PHY register into MIRDL/MIRDH
                    var phyAddr = bankRegs[2, 0x14] & 0x1F;
                    var phyVal = phyRegs[phyAddr];
                    bankRegs[2, 0x18] = (byte)(phyVal & 0xFF);
                    bankRegs[2, 0x19] = (byte)((phyVal >> 8) & 0xFF);
                    bankRegs[3, 0x0A] &= 0xFE; // MISTAT.BUSY = 0
                }
                else if(addr == 0x17)
                {
                    // MIWRH write commits MIWR[15:0] to PHY register
                    var phyAddr = bankRegs[2, 0x14] & 0x1F;
                    var phyVal = (ushort)(bankRegs[2, 0x16] | (val << 8));
                    // PHSTAT1(0x01), PHID1(0x02), PHID2(0x03), PHSTAT2(0x11) are RO
                    if(phyAddr != 0x01 && phyAddr != 0x02 && phyAddr != 0x03 && phyAddr != 0x11)
                    {
                        phyRegs[phyAddr] = phyVal;
                    }
                    bankRegs[3, 0x0A] &= 0xFE; // MISTAT.BUSY = 0
                }
            }
        }

        private byte ReadBufferMemory()
        {
            int erdpt = (bankRegs[0, 0x00] | (bankRegs[0, 0x01] << 8)) & 0x1FFF;
            var b = buffer[erdpt];
            if(AutoInc)
            {
                int erxst = (bankRegs[0, 0x08] | (bankRegs[0, 0x09] << 8)) & 0x1FFF;
                int erxnd = (bankRegs[0, 0x0A] | (bankRegs[0, 0x0B] << 8)) & 0x1FFF;
                if(erdpt == erxnd && erxnd > erxst)
                {
                    erdpt = erxst;
                }
                else
                {
                    erdpt = (erdpt + 1) & 0x1FFF;
                }
                bankRegs[0, 0x00] = (byte)(erdpt & 0xFF);
                bankRegs[0, 0x01] = (byte)((erdpt >> 8) & 0x1F);
            }
            return b;
        }

        private void WriteBufferMemory(byte data)
        {
            int ewrpt = (bankRegs[0, 0x02] | (bankRegs[0, 0x03] << 8)) & 0x1FFF;
            buffer[ewrpt] = data;
            if(AutoInc)
            {
                ewrpt = (ewrpt + 1) & 0x1FFF;
                bankRegs[0, 0x02] = (byte)(ewrpt & 0xFF);
                bankRegs[0, 0x03] = (byte)((ewrpt >> 8) & 0x1F);
            }
        }

        private void UpdatePhyLinkBits()
        {
            if(linkUp)
            {
                phyRegs[0x01] |= 0x0004; // PHSTAT1.LLSTAT
                phyRegs[0x11] |= 0x0400; // PHSTAT2.LSTAT
            }
            else
            {
                phyRegs[0x01] = (ushort)(phyRegs[0x01] & ~0x0004);
                phyRegs[0x11] = (ushort)(phyRegs[0x11] & ~0x0400);
            }
        }

        private void UpdateIntPin()
        {
            bool globalEn = (commonRegs[0] & 0x80) != 0; // EIE.INTIE
            bool pending = (commonRegs[0] & commonRegs[1] & 0x7B) != 0;
            Drive(intPin, (globalEn && pending) ? 0 : 1);
        }

        private enum SpiState
        {
            Opcode,
            RcrDummy,
            RcrData,
            RbmData,
            WcrData,
            WbmData,
            BfsData,
            BfcData,
            Done
        }

        private const byte OpRcr = 0;
        private const byte OpRbm = 1;
        private const byte OpWcr = 2;
        private const byte OpWbm = 3;
        private const byte OpBfs = 4;
        private const byte OpBfc = 5;
        private const byte OpSrc = 7;

        private const int BufferSize = 8192;
        private const int PhyRegCount = 32;

        private readonly int csPin;
        private readonly int intPin;
        private readonly int resetPin;
        private readonly byte revId;

        private readonly byte[,] bankRegs = new byte[4, 32];
        private readonly byte[] commonRegs = new byte[5]; // 0x1B..0x1F
        private readonly byte[] buffer = new byte[BufferSize];
        private readonly ushort[] phyRegs = new ushort[PhyRegCount];

        private bool selected = true;
        private bool linkUp = true;
        private SpiState spiState = SpiState.Opcode;
        private byte op, arg;
        private uint txPackets;
    }
}
