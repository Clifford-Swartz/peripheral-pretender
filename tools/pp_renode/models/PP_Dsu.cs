//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DSU (U2209) for Renode: a port of the DSU of pp-qemu's
// hw/misc/mchp_sysctrl.c. CTRL.CRC computes the CRC32 of the memory range
// ADDR, LENGTH (both word-aligned) seeded by DATA: the reversed polynomial
// 0xEDB88320, not complemented ("32-bit Cyclic Redundancy Check CRC32" in
// the DSU chapter of the data sheets). It finishes at once, with
// STATUSA.DONE; memory the bus cannot read ends it with STATUSA.BERR. The
// part's DID.REVISION comes from the platform's table. Not modelled: chip
// erase (CTRL.CE), MBIST, the debugger's side.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Dsu : PP_RegBlock
    {
        public PP_Dsu(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            // CTRL.SWRST is PP_RegBlock's
            if(r.Name == "CTRL" && (written & we & Mask("CTRL", "CRC")) != 0) Crc32();
        }

        private void Crc32()
        {
            var crc = Value("DATA");
            var addr = (ulong)(Value("ADDR") & Mask("ADDR", "ADDR"));
            var left = Value("LENGTH") & Mask("LENGTH", "LENGTH");
            var status = Mask("STATUSA", "DONE");
            var bus = machine.SystemBus;
            while(left != 0)
            {
                var n = left < 256 ? left : 256u;
                // Every byte must be on a peripheral or memory of the bus
                if(bus.WhatIsAt(addr) == null || bus.WhatIsAt(addr + n - 1) == null)
                {
                    status |= Mask("STATUSA", "BERR");
                    break;
                }
                var buf = bus.ReadBytes(addr, (int)n);
                foreach(var b in buf)
                {
                    crc ^= b;
                    for(var i = 0; i < 8; i++) crc = (crc & 1) != 0 ? (crc >> 1) ^ 0xEDB88320u : crc >> 1;
                }
                addr += n;
                left -= n;
            }
            SetReg32("DATA", crc);
            SetReg32("STATUSA", Value("STATUSA") | status);
        }
    }
}
