//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PAC (U2211, SAM D2x/D1x/DA1/R21/HA1) for Renode: as pp-qemu's
// TYPE_MCHP_PAC_U2211 (hw/misc/mchp_sysctrl_u2100.c), WPSET/WPCLR
// bookkeeping only: the register file's set/clear aliases do it. Writes are
// expected, not a model gap.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_PacU2211 : PP_RegBlock
    {
        public PP_PacU2211(IMachine machine, string table, long size = 0x400, int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
        }
    }
}
