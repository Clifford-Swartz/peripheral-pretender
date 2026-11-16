//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// SERCOM 03715 of the PIC32CZ CA8x/CA9x (and PIC32CK) for Renode: PP_Sercom
// with the instance's NVIC lines as pp-qemu's pic32cm_soc.c connects them.
// INTFLAG & INTENSET bit k is line k, the last line taking the bits above
// it (mchp_regblock_update_irq()); line k < 5 is NVIC input @irq + k +
// lines - 5 (SERCOMn_0 to _4), the upper ones come first (PIC32CZ: _6, _5;
// PIC32CK: _56). Lines 0-6 are outputs Line0 to Line6 ("Line2 -> nvic@66").
// Loaded after PP_Sercom.cs.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pic32cSercom : PP_Sercom
    {
        public PP_Pic32cSercom(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, int lines = 7)
            : base(machine, table, size, gclkChannel)
        {
            Line0 = new GPIO();
            Line1 = new GPIO();
            Line2 = new GPIO();
            Line3 = new GPIO();
            Line4 = new GPIO();
            Line5 = new GPIO();
            Line6 = new GPIO();
            this.lines = lines;
        }

        public GPIO Line0 { get; }
        public GPIO Line1 { get; }
        public GPIO Line2 { get; }
        public GPIO Line3 { get; }
        public GPIO Line4 { get; }
        public GPIO Line5 { get; }
        public GPIO Line6 { get; }

        // The level of each line, set whenever the IRQ is (UpdateIrq asks
        // IrqPending); IRQ itself is left unconnected
        protected override bool IrqPending()
        {
            var pending = base.IrqPending();
            if(Line0 == null || lines < 2) return pending;
            var flags = PendingFlags();
            var bits = flags & ((1u << (lines - 1)) - 1);
            if((flags >> (lines - 1)) != 0) bits |= 1u << (lines - 1);
            GPIO[] outs = { Line0, Line1, Line2, Line3, Line4, Line5, Line6 };
            for(var k = 0; k < lines && k < outs.Length; k++) outs[k].Set(((bits >> k) & 1) != 0);
            return pending;
        }

        private readonly int lines;
    }
}
