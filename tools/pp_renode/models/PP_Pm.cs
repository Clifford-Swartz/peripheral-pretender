//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PM (U2240) for Renode: as pp-qemu's PM (hw/misc/mchp_sysctrl.c),
// SLEEPCFG and STDBYCFG only store; PP_Gclk reads SLEEPCFG at a WFI and
// stops the clocks of STANDBY. Here PM also tells the NVIC, which owns
// SysTick on Renode: SLEEPCFG = STANDBY is its deep sleep, so the CPU clock
// and SysTick stop in standby as on silicon (firmware/hello APP=sleep).
//
// PLCFG (SAM L21/L22, DS60001477C 20.6.3.5), as pp-qemu's
// mchp_pm_post_write(): a level change completes at once and raises PLRDY,
// also when the level does not change; with PLDIS set, the write of a level
// above 0 is discarded.
//

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.IRQControllers;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pm : PP_RegBlock
    {
        public PP_Pm(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        protected override void AfterWrite() => TellNvic();

        private const uint PlMax = 2;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name != "PLCFG") return;
            var val = Get(r, idx);
            var plsel = Mask("PLCFG", "PLSEL");
            var pldis = Mask("PLCFG", "PLDIS");
            var pl = (val & plsel) >> (int)Ctz(plsel);
            if(pl > PlMax || (pl != 0 && ((oldValue | val) & pldis) != 0))
            {
                Set(r, idx, oldValue);
                return;
            }
            SetReg32("INTFLAG", Value("INTFLAG") | Mask("INTFLAG", "PLRDY"));
        }

        protected override void ResetHold() => TellNvic();

        private void TellNvic()
        {
            var nvic = Peer<IPeripheral>("nvic") as NVIC;
            if(nvic == null) return;
            nvic.HaltSystickOnDeepSleep = true;
            nvic.DeepSleepEnabled = Field("SLEEPCFG", "SLEEPMODE") == EnumOf("SLEEPCFG", "SLEEPMODE", "STANDBY");
        }
    }
}
