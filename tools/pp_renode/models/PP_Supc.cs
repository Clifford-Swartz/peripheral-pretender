//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// SUPC (U2117) for Renode: a port of the SUPC of pp-qemu's
// hw/misc/mchp_sysctrl.c. Synchronization is instant, so STATUS.BVDDSRDY
// always reads 1 (DS 18.6.4); BODVDDRDY follows BODVDD.ENABLE, and writing
// BODVDD sets the ready flags. BODVDD's enable-protected bits follow
// BODVDD.ENABLE. The BOD was ready when the device left reset.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Supc : PP_RegBlock
    {
        public PP_Supc(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        private uint Status()
        {
            var status = Mask("STATUS", "BVDDSRDY");
            if(Field("BODVDD", "ENABLE") != 0) status |= Mask("STATUS", "BODVDDRDY");
            return status;
        }

        protected override bool IsEnabled() => Field("BODVDD", "ENABLE") != 0;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            r.Name == "STATUS" ? Status() : stored;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name != "BODVDD") return;
            var flags = Mask("INTFLAG", "BVDDSRDY");
            if((oldValue & Mask("BODVDD", "ENABLE")) == 0 && IsEnabled()) flags |= Mask("INTFLAG", "BODVDDRDY");
            SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
        }

        protected override void ResetHold() => SetReg32("INTFLAG", Status());
    }
}
