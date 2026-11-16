//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Serial flash parts on a board's QSPI bus (PP_Qspi), for Renode:
//
// PP_Sst26: a port of pp-qemu's hw/block/sst26vf.c, the SST26VF016B/032B/
// 064B command set that CircuitPython uses (DS20005218): JEDEC ID, status
// and configuration registers, write enable, reset, read (0x03), fast read
// (0x0B) and its dual (0x3B) and quad (0x6B) output forms (one dummy byte),
// page program (0x02, 0x32), 4 KiB sector erase (0x20), block erase (0xD8:
// 64 KiB here), chip erase (0xC7) and the block protection register (0x72,
// 0x42, 0x98). Like the part, it powers up with every block write-protected
// until ULBPR or a WBPR of zeros. Operations finish at once.
//
// PP_N25q: the subset of QEMU's hw/block/m25p80.c that the Micron
// N25Q256A13 (JEDEC 20 BA 19, 32 MiB, 64 KiB sectors, 4 KiB subsectors)
// answers as pp-qemu's mchp-kit sets it up (nonvolatile configuration
// 0xFFFF: dummy cycles "default", 3-byte addresses, standard SPI):
// status, flag status, JEDEC and multiple-I/O IDs, write enable, the
// volatile, enhanced volatile and nonvolatile configuration registers,
// 4-byte address mode and the extended address register, reset, reads
// (0x03, 0x0B, 0x3B, 0x6B, 0xBB, 0xEB and their 4-byte forms) with the
// part's dummy bytes, page programs (bits only clear), erases (4 KiB,
// 32 KiB, sector, bulk) - all without write protection other than WEL.
// An unknown command answers zeros, as m25p80 does.
//
// @image: the contents (a raw file, the flash's size or less); else erased.
// Changes stay in memory.
//

using System;
using System.IO;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Sst26 : IPP_SerialFlash
    {
        public PP_Sst26(IMachine machine, int sizeMiB = 4, string image = "")
        {
            size = sizeMiB << 20;
            capacityId = (byte)(sizeMiB == 2 ? 0x41 : sizeMiB == 8 ? 0x43 : 0x42);
            storage = new byte[size];
            for(var i = 0; i < size; i++) storage[i] = 0xFF;
            if(!string.IsNullOrEmpty(image))
            {
                var data = File.ReadAllBytes(image);
                Array.Copy(data, storage, Math.Min(data.Length, size));
            }
            Reset();
        }

        private const int Sector = 4096, PageSize = 256, Block = 65536, BprBytes = 18;
        private const byte SrWel = 0x02;

        private enum Phase { Idle, Addr, Dummy, Read, Program, RegOut, RegIn, Ignore }

        public void Reset()
        {
            state = Phase.Idle;
            status = 0;
            config = 0x08;
            for(var i = 0; i < BprBytes; i++) bpr[i] = 0xFF;    // all blocks protected
            resetEnabled = false;
        }

        private bool Protected()
        {
            foreach(var b in bpr) if(b != 0) return true;
            return false;
        }

        private bool WriteAllowed() => (status & SrWel) != 0 && !Protected();

        private void Erase(int addr, int len)
        {
            addr &= ~(len - 1);
            if(addr >= size) return;
            len = Math.Min(len, size - addr);
            for(var i = 0; i < len; i++) storage[addr + i] = 0xFF;
        }

        private void RegOut(byte[] data, int len)
        {
            Array.Copy(data, reg, len);
            regLen = len;
            regPos = 0;
            state = Phase.RegOut;
        }

        private void Command(byte c)
        {
            cmd = c;
            state = Phase.Ignore;
            if(c != 0x99) resetEnabled = c == 0x66;
            switch(c)
            {
                case 0x03: case 0x0B: case 0x3B: case 0x6B:
                case 0x02: case 0x32: case 0x20: case 0xD8:
                    addr = 0;
                    addrBytes = 3;
                    state = Phase.Addr;
                    break;
                case 0x9F:
                    RegOut(new byte[] { 0xBF, 0x26, capacityId }, 3);
                    break;
                case 0x05:
                    RegOut(new[] { status }, 1);
                    regLen = 0;                 // repeats the status register
                    break;
                case 0x35:
                    RegOut(new[] { config }, 1);
                    regLen = 0;
                    break;
                case 0x72:
                    RegOut(bpr, BprBytes);
                    break;
                case 0x06: status |= SrWel; break;
                case 0x04: status &= unchecked((byte)~SrWel); break;
                case 0x01:
                case 0x42:
                    regLen = c == 0x01 ? 2 : BprBytes;
                    regPos = 0;
                    state = Phase.RegIn;
                    break;
                case 0x98:
                    if((status & SrWel) != 0)
                    {
                        Array.Clear(bpr, 0, BprBytes);
                        status &= unchecked((byte)~SrWel);
                    }
                    break;
                case 0xC7:
                    if(WriteAllowed())
                    {
                        Erase(0, size);
                        status &= unchecked((byte)~SrWel);
                    }
                    break;
                case 0x66: case 0xAB:
                    break;
                case 0x99:
                    if(resetEnabled)
                    {
                        status = 0;
                        config = 0x08;
                    }
                    resetEnabled = false;
                    break;
            }
        }

        // All address bytes are in: start the data phase of the command
        private void Addressed()
        {
            addr %= size;
            switch(cmd)
            {
                case 0x03: state = Phase.Read; break;
                case 0x0B: case 0x3B: case 0x6B:
                    dummy = 1;                  // 8 dummy clocks on one line
                    state = Phase.Dummy;
                    break;
                case 0x02: case 0x32:
                    state = WriteAllowed() ? Phase.Program : Phase.Ignore;
                    break;
                case 0x20:
                case 0xD8:
                    if(WriteAllowed())
                    {
                        Erase(addr, cmd == 0x20 ? Sector : Block);
                        status &= unchecked((byte)~SrWel);
                    }
                    state = Phase.Ignore;
                    break;
                default: state = Phase.Ignore; break;
            }
        }

        public byte Transfer(byte tx)
        {
            byte rx = 0xFF;
            switch(state)
            {
                case Phase.Idle: Command(tx); break;
                case Phase.Addr:
                    addr = (addr << 8) | tx;
                    if(--addrBytes == 0) Addressed();
                    break;
                case Phase.Dummy:
                    if(--dummy == 0) state = Phase.Read;
                    break;
                case Phase.Read:
                    rx = storage[addr];
                    addr = (addr + 1) % size;
                    break;
                case Phase.Program:
                    storage[addr] &= tx;        // programming clears bits only
                    addr = (addr & ~(PageSize - 1)) | ((addr + 1) & (PageSize - 1));
                    break;
                case Phase.RegOut:
                    if(regLen == 0) rx = reg[0];
                    else
                    {
                        rx = reg[regPos];
                        regPos = (regPos + 1) % regLen;
                    }
                    break;
                case Phase.RegIn:
                    if(regPos < regLen) reg[regPos++] = tx;
                    break;
            }
            return rx;
        }

        public void Select(bool selected)
        {
            if(selected)
            {
                state = Phase.Idle;
                return;
            }
            // Released: a register write or a program completes
            if(state == Phase.RegIn && (status & SrWel) != 0)
            {
                if(cmd == 0x01 && regPos >= 2) config = (byte)((config & ~0x0A) | (reg[1] & 0x0A));
                else if(cmd == 0x42 && regPos == BprBytes)
                {
                    // The BPR is sent most significant byte first
                    for(var i = 0; i < BprBytes; i++) bpr[i] = reg[BprBytes - 1 - i];
                }
                status &= unchecked((byte)~SrWel);
            }
            if(state == Phase.Program) status &= unchecked((byte)~SrWel);
            state = Phase.Idle;
        }

        private readonly int size;
        private readonly byte capacityId;
        private readonly byte[] storage;
        private readonly byte[] reg = new byte[BprBytes];
        private readonly byte[] bpr = new byte[BprBytes];
        private Phase state;
        private byte cmd, status, config;
        private int addrBytes, dummy, addr, regLen, regPos;
        private bool resetEnabled;
    }

    public class PP_N25q : IPP_SerialFlash
    {
        public PP_N25q(IMachine machine, int sizeMiB = 32, int nonvolatileCfg = 0xFFFF, string image = "")
        {
            size = sizeMiB << 20;
            storage = new byte[size];
            for(var i = 0; i < size; i++) storage[i] = 0xFF;
            if(!string.IsNullOrEmpty(image))
            {
                var data = File.ReadAllBytes(image);
                Array.Copy(data, storage, Math.Min(data.Length, size));
            }
            nvcfg = (uint)nonvolatileCfg;
            Reset();
        }

        private const int SectorSize = 64 << 10;
        private static readonly byte[] Id = { 0x20, 0xBA, 0x19, 0, 0, 0 };

        private enum St { Idle, Page, Read, Collecting, ReadingData }

        // reset_memory() of m25p80 for a Numonyx part
        public void Reset()
        {
            cmdInProgress = 0;
            curAddr = 0;
            ear = 0;
            fourByte = false;
            len = needed = pos = 0;
            state = St.Idle;
            writeEnable = resetEnable = false;
            vcfg = 0x1 | 0x2;                           // VCFG_DUMMY, WRAP_SEQUENTIAL
            if((nvcfg & (7u << 9)) == (7u << 9)) vcfg |= 1 << 3;   // XIP disabled
            vcfg |= ((nvcfg >> 12) & 0xF) << 4;         // dummy clocks
            evcfg = 7 | (1 << 3) | (1 << 4);
            if((nvcfg & (1 << 2)) != 0) evcfg |= 1 << 6; // dual I/O disabled
            if((nvcfg & (1 << 3)) != 0) evcfg |= 1 << 7; // quad I/O disabled
            if((nvcfg & 1) == 0) fourByte = true;
            if((nvcfg & 2) == 0) ear = (uint)(size / (16 << 20) - 1);
        }

        private const int ModeStd = 0, ModeDio = 1, ModeQio = 2;

        private int Mode() =>
            (evcfg & (1 << 7)) == 0 ? ModeQio : (evcfg & (1 << 6)) == 0 ? ModeDio : ModeStd;

        private int AddrLength()
        {
            switch(cmdInProgress)
            {
                case 0x5A: return 3;
                case 0x12: case 0x3E: case 0x34: case 0x13: case 0xEC: case 0x21: case 0x5C:
                case 0xDC: case 0x0C: case 0x3C: case 0x6C: case 0xBC:
                    return 4;
                default: return fourByte ? 4 : 3;
            }
        }

        private int DummyBytes()
        {
            var mode = Mode();
            var bits = (int)((vcfg >> 4) & 0xF);
            if(bits == 0 || bits == 0xF) bits = mode == ModeQio ? 10 : 8;
            if(mode == ModeQio) bits *= 4;
            else if(mode == ModeDio) bits *= 2;
            else if(cmdInProgress == 0xEB || cmdInProgress == 0xEC) bits *= 4;
            else if(cmdInProgress == 0xBB || cmdInProgress == 0xBC) bits *= 2;
            return bits / 8;
        }

        private void Collect(int n)
        {
            needed = n;
            pos = 0;
            len = 0;
            state = St.Collecting;
        }

        private void ReadOut(int n, bool loop)
        {
            len = n;
            pos = 0;
            readLoop = loop;
            state = St.ReadingData;
        }

        private void Erase(uint offset, int length)
        {
            if(!writeEnable) return;
            if(offset + length > size) length = (int)(size - offset);
            for(var i = 0; i < length; i++) storage[offset + i] = 0xFF;
        }

        private void Decode(byte value)
        {
            cmdInProgress = value;
            if(value != 0x99) resetEnable = false;
            switch(value)
            {
                case 0x20: case 0x21: case 0x52: case 0x5C: case 0xD8: case 0xDC:
                case 0x02: case 0x12: case 0xC4: case 0x90: case 0xAB:
                    Collect(AddrLength());
                    break;
                case 0x03: case 0x13:
                    if(Mode() == ModeStd) Collect(AddrLength());
                    break;
                case 0xA2:
                    if(Mode() != ModeQio) Collect(AddrLength());
                    break;
                case 0x32: case 0x34: case 0x3E:
                    if(Mode() != ModeDio) Collect(AddrLength());
                    break;
                case 0x0B: case 0x0C:
                    Collect(AddrLength() + DummyBytes());
                    break;
                case 0x3B: case 0x3C: case 0xBB: case 0xBC:
                    if(Mode() != ModeQio) Collect(AddrLength() + DummyBytes());
                    break;
                case 0x6B: case 0x6C: case 0xEB: case 0xEC:
                    if(Mode() != ModeDio) Collect(AddrLength() + DummyBytes());
                    break;
                case 0x01:
                    if(writeEnable) Collect(1);
                    break;
                case 0x04: writeEnable = false; break;
                case 0x06: writeEnable = true; break;
                case 0x05:
                    data[0] = (byte)(writeEnable ? 2 : 0);
                    ReadOut(1, true);
                    break;
                case 0x70:
                    data[0] = (byte)(0x80 | (fourByte ? 1 : 0));
                    ReadOut(1, true);
                    break;
                case 0xAF:
                case 0x9F:
                    if(Mode() == ModeStd || value == 0xAF)
                    {
                        Array.Copy(Id, data, Id.Length);
                        ReadOut(Id.Length, false);
                    }
                    break;
                case 0x15:
                    data[0] = (byte)((vcfg & 0xFF) | (fourByte ? 0x20u : 0));
                    ReadOut(1, false);
                    break;
                case 0x60:
                case 0xC7:
                    Erase(0, size);
                    break;
                case 0x00: break;
                case 0xB7: fourByte = true; break;
                case 0xE9: fourByte = false; break;
                case 0x16:
                case 0xC8:
                    data[0] = (byte)ear;
                    ReadOut(1, false);
                    break;
                case 0x17:
                case 0xC5:
                    if(writeEnable) Collect(1);
                    break;
                case 0xB5:
                    data[0] = (byte)nvcfg;
                    data[1] = (byte)(nvcfg >> 8);
                    ReadOut(2, false);
                    break;
                case 0xB1:
                    if(writeEnable) Collect(2);
                    break;
                case 0x85:
                    data[0] = (byte)vcfg;
                    ReadOut(1, false);
                    break;
                case 0x81:
                    if(writeEnable) Collect(1);
                    break;
                case 0x65:
                    data[0] = (byte)evcfg;
                    ReadOut(1, false);
                    break;
                case 0x61:
                    if(writeEnable) Collect(1);
                    break;
                case 0x66: resetEnable = true; break;
                case 0x99:
                    if(resetEnable) Reset();
                    break;
                case 0x35:
                case 0xF5:
                    break;
                default:
                    data[0] = 0;
                    ReadOut(1, true);
                    break;
            }
        }

        private void Complete()
        {
            var n = AddrLength();
            curAddr = n == 3 ? ear : 0;
            for(var i = 0; i < n; i++) curAddr = (curAddr << 8) | data[i];
            curAddr &= (uint)(size - 1);
            state = St.Idle;
            switch(cmdInProgress)
            {
                case 0xA2: case 0x32: case 0x34: case 0x02: case 0x12: case 0x3E:
                    state = St.Page;
                    break;
                case 0x03: case 0x13: case 0x0B: case 0x0C: case 0x3B: case 0x3C:
                case 0x6B: case 0x6C: case 0xBB: case 0xBC: case 0xEB: case 0xEC:
                    state = St.Read;
                    break;
                case 0x20: case 0x21: Erase(curAddr & ~4095u, 4096); break;
                case 0x52: case 0x5C: Erase(curAddr & ~32767u, 32768); break;
                case 0xD8: case 0xDC: Erase(curAddr & ~(uint)(SectorSize - 1), SectorSize); break;
                case 0x01:
                    if(writeEnable) writeEnable = false;
                    break;
                case 0x17: case 0xC5: ear = data[0]; break;
                case 0xB1: nvcfg = (uint)(data[0] | (data[1] << 8)); break;
                case 0x81: vcfg = data[0]; break;
                case 0x61: evcfg = data[0]; break;
            }
        }

        public byte Transfer(byte tx)
        {
            byte r = 0;
            switch(state)
            {
                case St.Page:
                    if(writeEnable) storage[curAddr] &= tx;
                    curAddr = (curAddr + 1) & (uint)(size - 1);
                    break;
                case St.Read:
                    r = storage[curAddr];
                    curAddr = (curAddr + 1) & (uint)(size - 1);
                    break;
                case St.Collecting:
                    if(len >= data.Length)
                    {
                        len = pos = 0;
                        state = St.Idle;
                        break;
                    }
                    data[len++] = tx;
                    if(len == needed) Complete();
                    break;
                case St.ReadingData:
                    r = data[pos++];
                    if(pos == len)
                    {
                        pos = 0;
                        if(!readLoop) state = St.Idle;
                    }
                    break;
                default:
                    Decode(tx);
                    break;
            }
            return r;
        }

        // m25p80_cs(): the chip select rising ends the command
        public void Select(bool selected)
        {
            if(selected) return;
            len = 0;
            pos = 0;
            state = St.Idle;
            readLoop = false;
        }

        private readonly int size;
        private readonly byte[] storage;
        private readonly byte[] data = new byte[16];
        private uint nvcfg, vcfg, evcfg, curAddr, ear;
        private byte cmdInProgress;
        private St state;
        private int len, needed, pos;
        private bool fourByte, writeEnable, resetEnable, readLoop;
    }
}
