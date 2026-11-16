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
// PP_BzDsu, until the 2026-11-10 cleanup.) @observedC0Access adds checked
// JH01 C0 PAC rejection, the internal/external mailbox window, dirty-on-
// write/clear-on-read, and advancing ADDR/LENGTH after internal CRC.
// External full-array CRC restrictions, cycle timing and security/debug
// lifecycle remain unqualified.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Dsu : PP_RegBlock
    {
        public PP_Dsu(IMachine machine, string table, long size = 0x400, int gclkChannel = -1,
            bool observedC0Access = false)
            : base(machine, table, size, gclkChannel)
        {
            this.observedC0Access = observedC0Access;
        }

        protected override long AccessOffset(long offset) =>
            observedC0Access && offset >= 0x100 && offset < 0x200 ? offset - 0x100 : offset;

        protected override bool AllowBusWrite(long offset, int size, uint value)
        {
            if(!observedC0Access) return true;
            var pac = Peer<PP_Pac>("pac");
            if(pac == null || !pac.IsWriteProtected(33)) return true;
            for(var p = offset; p < offset + size; p++)
            {
                var r = Lookup((int)p, out _);
                if(r != null && (r.Flags & FlagPac) != 0)
                {
                    pac.PeripheralError(33);
                    return false;
                }
            }
            return true;
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(observedC0Access && r.Name == "DCC" && sideEffects)
            {
                SetReg32("STATUSB", Reg32("STATUSB") & ~Mask("STATUSB", "DCCD" + idx));
            }
            return stored;
        }

        private void Crc32()
        {
            var crc = Reg32("DATA");
            var addr = (ulong)(Reg32("ADDR") & Mask("ADDR", "ADDR"));
            var left = Reg32("LENGTH") & Mask("LENGTH", "LENGTH");
            var status = Mask("STATUSA", "DONE");
            var bus = machine.SystemBus;
            var memory = observedC0Access ? Peer<IPP_MasterMemory>("mcramc") : null;
            while(left != 0)
            {
                if(memory != null && memory.Contains(addr, 4))
                {
                    if(!memory.ReadForMaster(addr, 4, out var word))
                    {
                        status |= Mask("STATUSA", "BERR");
                        break; // retain prefix CRC and the faulting address/count
                    }
                    for(var b = 0; b < 4; b++)
                    {
                        crc ^= (byte)(word >> (8 * b));
                        for(var k = 0; k < 8; k++) crc = (crc & 1) != 0 ? (crc >> 1) ^ 0xEDB88320u : crc >> 1;
                    }
                    addr += 4; left -= 4;
                    continue;
                }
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
            if(observedC0Access)
            {
                SetReg32("ADDR", (uint)addr | (Reg32("ADDR") & Mask("ADDR", "AMOD")));
                SetReg32("LENGTH", left);
            }
            SetReg32("STATUSA", Reg32("STATUSA") | status);
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(observedC0Access && r.Name == "DCC")
            {
                SetReg32("STATUSB", Reg32("STATUSB") | Mask("STATUSB", "DCCD" + idx));
            }
            if(r.Name != "CTRL") return;            // CTRL.SWRST: the block resets
            if((written & we & Mask("CTRL", "CRC")) != 0) Crc32();
        }

        private readonly bool observedC0Access;
    }
}
