//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PAC (U2120) for Renode: a port of the PAC of pp-qemu's
// hw/misc/mchp_sysctrl.c. WRCTRL sets, clears and locks (SETLCK, until
// reset) the write protection in STATUSA..D by PERID; a byte or halfword
// write, an unknown PERID, a locked or double clear, an already protected
// set or an invalid key sets INTFLAGA.PAC (DS 12.5.2.6). The interrupt is
// any error flag with INTENSET.ERR. Protected-write rejection is opt-in at
// the consumer (currently the observed JH01 C0 DSU); other consumers still
// need their own access/protection acceptance.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pac : PP_RegBlock
    {
        public PP_Pac(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        private const int Bridges = 4, PeridsPerBridge = 32;
        private static readonly string[] StatusRegs = { "STATUSA", "STATUSB", "STATUSC", "STATUSD" };
        private static readonly string[] FlagRegs = { "INTFLAGAHB", "INTFLAGA", "INTFLAGB", "INTFLAGC", "INTFLAGD" };

        private void Error() => SetReg32("INTFLAGA", Reg32("INTFLAGA") | 1);

        public bool IsWriteProtected(int perid)
        {
            var bridge = perid / PeridsPerBridge;
            return perid >= 0 && bridge < Bridges &&
                (Reg32(StatusRegs[bridge]) & (1u << (perid % PeridsPerBridge))) != 0;
        }

        public void PeripheralError(int perid)
        {
            var bridge = perid / PeridsPerBridge;
            if(perid < 0 || bridge >= Bridges) return;
            var reg = FlagRegs[bridge + 1];
            SetReg32(reg, Reg32(reg) | (1u << (perid % PeridsPerBridge)));
            UpdateIrq();
        }

        protected override bool IrqPending()
        {
            uint flags = 0;
            foreach(var f in FlagRegs) flags |= Value(f);
            return flags != 0 && Field("INTENSET", "ERR") != 0;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name != "WRCTRL") return;
            var key = (written & Mask("WRCTRL", "KEY")) >> (int)Ctz(Mask("WRCTRL", "KEY"));
            var perid = (written & Mask("WRCTRL", "PERID")) >> (int)Ctz(Mask("WRCTRL", "PERID"));
            var bridge = (int)(perid / PeridsPerBridge);
            var bit = 1u << (int)(perid % PeridsPerBridge);
            if(we != uint.MaxValue)
            {
                Error();                            // only word writes change protection
                return;
            }
            if(key == EnumOf("WRCTRL", "KEY", "OFF")) return;
            var sreg = bridge < Bridges ? Find(StatusRegs[bridge]) : null;
            if(sreg == null || (sreg.Impl & bit) == 0)
            {
                Error();                            // no such peripheral
                return;
            }
            var status = Get(sreg, 0);
            if(key == EnumOf("WRCTRL", "KEY", "CLR"))
            {
                if((locked[bridge] & bit) != 0 || (status & bit) == 0) Error();
                status &= ~bit | locked[bridge];
            }
            else if(key == EnumOf("WRCTRL", "KEY", "SET") || key == EnumOf("WRCTRL", "KEY", "SETLCK"))
            {
                if((status & bit) != 0)
                {
                    Error();                        // already protected
                }
                else
                {
                    status |= bit;
                    if(key == EnumOf("WRCTRL", "KEY", "SETLCK")) locked[bridge] |= bit;
                }
            }
            else
            {
                Error();                            // invalid key
            }
            Set(sreg, 0, status);
        }

        protected override void ResetHold()
        {
            for(var i = 0; i < Bridges; i++) locked[i] = 0;
        }

        private readonly uint[] locked = new uint[Bridges];
    }
}
