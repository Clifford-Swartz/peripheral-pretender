//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// An AT24C-style I2C EEPROM on a SERCOM's bus, as QEMU's at24c-eeprom
// (hw/nvram/eeprom_at24c.c) that pp-qemu's mchp-kit puts on a kit's board
// (board.json "kit": eeprom-sercom, eeprom-addr, eeprom-size: the SAM E54
// Xplained Pro's AT24MAC402): one address byte up to 256 bytes, two above;
// after a write's address bytes every byte is stored and the pointer moves
// on, wrapping at the end of the memory (no page wrap); reads go on from
// the pointer. A write's START forgets the address bytes. Every byte is
// acknowledged. Blank (zeros) at power-on; it keeps its contents across
// resets.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_At24 : IPP_I2CDevice
    {
        public PP_At24(IMachine machine, int address = 0x50, int size = 256)
        {
            I2CAddress = address;
            mem = new byte[size];
            asize = size > 256 ? 2 : 1;
        }

        public int I2CAddress { get; }

        public bool I2CStart(bool read)
        {
            if(!read) haveAddr = 0;
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(haveAddr < asize)
            {
                cur = (cur << 8) | data;
                haveAddr++;
                if(haveAddr == asize) cur %= mem.Length;
            }
            else
            {
                mem[cur] = data;
                cur = (cur + 1) % mem.Length;
            }
            return true;
        }

        public byte I2CRecv()
        {
            if(haveAddr > 0 && haveAddr < asize) return 0xFF;
            var b = mem[cur];
            cur = (cur + 1) % mem.Length;
            return b;
        }

        public void I2CNack() { }

        public void I2CStop() => haveAddr = 0;

        public void Reset() { }

        private readonly byte[] mem;
        private readonly int asize;
        private int cur, haveAddr;
    }
}
