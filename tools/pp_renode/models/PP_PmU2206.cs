//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PM (U2206) for Renode: a port of the PM of pp-qemu's
// hw/misc/mchp_sysctrl_u2100.c (SAM D2x/D1x/DA1/R21/HA1, DS40001882H
// chapter 16). INTFLAG.CKRDY sets when a new CPUSEL or APBxSEL divider
// takes effect (at once); RCAUSE describes the reset it survives (16.8.15),
// as the RSTC's does on the newer generation: power-on first, then the
// cause a source announced (SystemReset("WDT")), else the reset pin (EXT).
// The CPU clock (GCLK_MAIN / 2^CPUDIV) reaches SysTick only (PP_GclkU2102
// sets the NVIC's frequency): Renode's CPU runs at the platform's rate. The
// APB and AHB masks only store, as in pp-qemu.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_PmU2206 : PP_RegBlock, IPP_ResetController
    {
        public PP_PmU2206(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        public void SystemReset(string reason)
        {
            cause = Mask("RCAUSE", reason);
            machine.RequestReset();
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "CKRDY"));
            if(r.Name == "CPUSEL") Clocks?.ClockChanged();      // SysTick's rate
        }

        protected override void ResetHold()
        {
            SetReg32("RCAUSE", cause ?? Mask("RCAUSE", "POR"));
            cause = Mask("RCAUSE", "EXT");
        }

        private uint? cause;
    }
}
