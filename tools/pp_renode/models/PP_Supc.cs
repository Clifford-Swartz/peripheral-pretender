//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// SUPC (U2117) for Renode: a port of the SUPC of pp-qemu's
// hw/misc/mchp_sysctrl.c. Synchronization is instant, so STATUS.BVDDSRDY
// always reads 1 (DS 18.6.4); BODVDDRDY follows BODVDD.ENABLE, and writing
// BODVDD sets the ready flags. BODVDD's enable-protected bits follow
// BODVDD.ENABLE. The BOD was ready when the device left reset.
//
// The SAM L21/L22/R34 version (variant l2x, its table has BOD33): a port of
// the SUPC of pp-qemu's hw/misc/mchp_l2x.c (DS60001477C chapter 23). The
// BOD33 only holds its settings (no supply is modelled); STATUS: VREGRDY and
// VCORERDY always, BOD33RDY while BOD33 is enabled, APWSRDY while BBPS.CONF
// is APWS, and B33SRDY from the first BOD33 write on (0 from reset). Writing
// BOD33 sets B33SRDY, and BOD33RDY when it enables it; INTFLAG after reset is
// VREGRDY, and BOD33RDY with BOD33 enabled.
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

        private bool L2x => Find("BOD33") != null;

        private uint Status()
        {
            var status = Mask("STATUS", "BVDDSRDY");
            if(Field("BODVDD", "ENABLE") != 0) status |= Mask("STATUS", "BODVDDRDY");
            return status;
        }

        // -- renode/pic32cm: the l2x version
        private bool Apws() =>
            Find("BBPS") != null && Field("BBPS", "CONF") == EnumOf("BBPS", "CONF", "APWS");

        // B33SRDY from the stored bit (@stored has PP_RegBlock's ...RDY bits)
        private uint StatusL2x()
        {
            var status = Mask("STATUS", "VREGRDY") | Mask("STATUS", "VCORERDY") |
                (Value("STATUS") & Mask("STATUS", "B33SRDY"));
            if(Field("BOD33", "ENABLE") != 0) status |= Mask("STATUS", "BOD33RDY");
            if(Apws()) status |= Mask("STATUS", "APWSRDY");
            return status;
        }

        private void PostWriteL2x(Reg r, uint oldValue)
        {
            uint flags = 0;
            if(r.Name == "BOD33")
            {
                SetReg32("STATUS", Mask("STATUS", "B33SRDY"));
                flags = Mask("INTFLAG", "B33SRDY");
                if((oldValue & Mask("BOD33", "ENABLE")) == 0 && IsEnabled()) flags |= Mask("INTFLAG", "BOD33RDY");
            }
            else if(r.Name == "BBPS")
            {
                var conf = Mask("BBPS", "CONF");
                if(((oldValue & conf) >> (int)Ctz(conf)) != EnumOf("BBPS", "CONF", "APWS") && Apws())
                {
                    flags = Mask("INTFLAG", "APWSRDY");
                }
            }
            if(flags != 0) SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
        }
        // -- end renode/pic32cm

        protected override bool IsEnabled() =>
            L2x ? Field("BOD33", "ENABLE") != 0 : Field("BODVDD", "ENABLE") != 0;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name != "STATUS") return stored;
            return L2x ? StatusL2x() : Status();
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(L2x)
            {
                PostWriteL2x(r, oldValue);
                return;
            }
            if(r.Name != "BODVDD") return;
            var flags = Mask("INTFLAG", "BVDDSRDY");
            if((oldValue & Mask("BODVDD", "ENABLE")) == 0 && IsEnabled()) flags |= Mask("INTFLAG", "BODVDDRDY");
            SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
        }

        protected override void ResetHold()
        {
            if(!L2x)
            {
                SetReg32("INTFLAG", Status());
                return;
            }
            SetReg32("STATUS", 0);
            SetReg32("INTFLAG", Mask("INTFLAG", "VREGRDY") |
                (Field("BOD33", "ENABLE") != 0 ? Mask("INTFLAG", "BOD33RDY") : 0));
        }
    }
}
