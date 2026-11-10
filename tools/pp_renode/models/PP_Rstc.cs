//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// RSTC (U2239) for Renode: a port of the RSTC of pp-qemu's
// hw/misc/mchp_sysctrl.c. RCAUSE describes the reset it survives (DS
// 20.7.1): power-on first, then the cause a source announced
// (SystemReset("WDT")), and a reset no source announced came from the
// reset pin (EXT).
// renode/pic32cm: the sleeps past standby (IPP_SleepExit; PP_Gclk enters
// them): BKUPEXIT and RCAUSE for the reset that ends them.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Rstc : PP_RegBlock, IPP_ResetController, IPP_SleepExit
    {
        public PP_Rstc(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        public void SystemReset(string reason)
        {
            cause = Mask("RCAUSE", reason);
            machine.RequestReset();
        }

        // -- renode/pic32cm
        public void ArmSleepExit(bool por, string exit)
        {
            bkupexit = exit == "" ? 0 : Mask("BKUPEXIT", exit);
            if(por) cause = Mask("RCAUSE", "POR");
        }

        public void BackupExit()
        {
            cause = Mask("RCAUSE", "BACKUP");
            bkupexit |= Mask("BKUPEXIT", "RTC");
            machine.RequestReset();
        }

        private uint bkupexit;
        // -- end renode/pic32cm

        protected override void ResetHold()
        {
            SetReg32("RCAUSE", cause ?? Mask("RCAUSE", "POR"));
            if(bkupexit != 0)       // renode/pic32cm
            {
                SetReg32("BKUPEXIT", bkupexit);
                bkupexit = 0;
            }
            // A later reset that no source announced came from the reset pin
            cause = Mask("RCAUSE", "EXT");
        }

        private uint? cause;
    }
}
