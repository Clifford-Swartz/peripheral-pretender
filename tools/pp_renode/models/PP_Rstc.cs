//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// RSTC (U2239) for Renode: a port of the RSTC of pp-qemu's
// hw/misc/mchp_sysctrl.c. RCAUSE describes the reset it survives (DS
// 20.7.1): power-on first, then the cause a source announced
// (SystemReset("WDT")), and a reset no source announced came from the
// reset pin (EXT).
// renode/pic32cm, [e5x]: the sleeps past standby (IPP_SleepExit; PP_Gclk
// or PP_Pm5x enters them): BKUPEXIT and RCAUSE for the reset that ends them
// (one implementation at integration, [e5x]'s).
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Rstc : PP_RegBlock, IPP_ResetController,
        IPP_SleepExit     // [e5x]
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

        // An architectural AIRCR reset is already requested by Renode's NVIC.
        // The exact-device platform hook records its cause before that reset.
        public void RecordSystemResetRequest()
        {
            cause = Mask("RCAUSE", "SYST");
        }

        // -- [e5x] the sleeps past standby ---------------------------------------

        public void ArmSleepExit(string reason, uint bkupexit)
        {
            exitPending = bkupexit;
            if(reason != null) cause = Mask("RCAUSE", reason);
        }

        public void BackupExit()
        {
            cause = Mask("RCAUSE", "BACKUP");
            exitPending |= Mask("BKUPEXIT", "RTC");
            machine.RequestReset();
        }

        private uint exitPending;

        protected override void ResetHold()
        {
            if(exitPending != 0 && Find("BKUPEXIT") != null)     // [e5x]
            {
                SetReg32("BKUPEXIT", exitPending);
                exitPending = 0;
            }
            SetReg32("RCAUSE", cause ?? Mask("RCAUSE", "POR"));
            // A later reset that no source announced came from the reset pin
            cause = Mask("RCAUSE", "EXT");
        }

        private uint? cause;
    }
}
