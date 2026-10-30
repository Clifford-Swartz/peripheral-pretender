//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PM (U2240) for Renode: as pp-qemu's PM (hw/misc/mchp_sysctrl.c),
// SLEEPCFG and STDBYCFG only store; PP_Gclk reads SLEEPCFG at a WFI and
// stops the clocks of STANDBY. Here PM also tells the NVIC, which owns
// SysTick on Renode: SLEEPCFG = STANDBY is its deep sleep, so the CPU clock
// and SysTick stop in standby as on silicon (firmware/hello APP=sleep).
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
