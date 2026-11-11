//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DSU (U2209) for Renode: a port of the DSU of pp-qemu's
// hw/misc/mchp_sysctrl.c. CTRL.CRC computes the CRC32 of the memory range
// ADDR, LENGTH (both word-aligned) seeded by DATA: the reversed polynomial
// 0xEDB88320, not complemented (the DSU chapter's "32-bit Cyclic Redundancy
// Check CRC32"). It finishes at once, with STATUSA.DONE; memory the bus
// cannot read ends it with STATUSA.BERR and DONE. DID.REVISION is the
// table's (the platform writes the part's revision there; on the BZ parts,
// pp-qemu's keep-did, it leaves the table's DID whole). Not modelled, as in
// pp-qemu: chip erase, MBIST. (The BZ parts had a copy of this model,
// PP_BzDsu, until the 2026-11-10 cleanup.)
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Dsu : PP_RegBlock
    {
        public PP_Dsu(IMachine machine, string table, long size = 0x400, int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
        }

        private void Crc32()
        {
            var crc = Reg32("DATA");
            var addr = (ulong)(Reg32("ADDR") & Mask("ADDR", "ADDR"));
            var left = Reg32("LENGTH") & Mask("LENGTH", "LENGTH");
            var status = Mask("STATUSA", "DONE");
            var bus = machine.SystemBus;
            while(left != 0)
            {
                var n = (int)System.Math.Min(left, 256u);
                if(bus.WhatIsAt(addr) == null || bus.WhatIsAt(addr + (ulong)n - 1) == null)
                {
                    status |= Mask("STATUSA", "BERR");
                    break;
                }
                var buf = bus.ReadBytes(addr, n);
                foreach(var b in buf)
                {
                    crc ^= b;
                    for(var k = 0; k < 8; k++) crc = (crc & 1) != 0 ? (crc >> 1) ^ 0xEDB88320u : crc >> 1;
                }
                addr += (ulong)n;
                left -= (uint)n;
            }
            SetReg32("DATA", crc);
            SetReg32("STATUSA", Reg32("STATUSA") | status);
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name != "CTRL") return;            // CTRL.SWRST: the block resets
            if((written & we & Mask("CTRL", "CRC")) != 0) Crc32();
        }
    }
}
