//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// TCC 03610 of the PIC32CZ CA8x/CA9x for Renode: PP_Tcc with the
// instance's consecutive NVIC lines as pp-qemu's mchp_regblock_update_irq()
// drives them for a block without its own mapping: INTFLAG & INTENSET bit
// k is line k, the last line taking the bits above it. Outputs Line0 to
// Line9 ("Line0 -> nvic@125"). Loaded after PP_Tcc.cs.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pic32cTcc : PP_Tcc
    {
        public PP_Pic32cTcc(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, int counterBits = 0, int channels = 0, int outputs = 0,
            string features = "", int lines = 10)
            : base(machine, table, size, gclkChannel, counterBits, channels, outputs, features)
        {
            outs = new GPIO[MaxLines];
            for(var k = 0; k < MaxLines; k++) outs[k] = new GPIO();
            this.lines = lines < MaxLines ? lines : MaxLines;
        }

        private const int MaxLines = 10;

        public GPIO Line0 => outs[0];
        public GPIO Line1 => outs[1];
        public GPIO Line2 => outs[2];
        public GPIO Line3 => outs[3];
        public GPIO Line4 => outs[4];
        public GPIO Line5 => outs[5];
        public GPIO Line6 => outs[6];
        public GPIO Line7 => outs[7];
        public GPIO Line8 => outs[8];
        public GPIO Line9 => outs[9];

        protected override bool IrqPending()
        {
            var pending = base.IrqPending();
            if(outs == null || lines < 2) return pending;
            var flags = PendingFlags();
            var bits = flags & ((1u << (lines - 1)) - 1);
            if((flags >> (lines - 1)) != 0) bits |= 1u << (lines - 1);
            for(var k = 0; k < lines; k++) outs[k].Set(((bits >> k) & 1) != 0);
            return pending;
        }

        private readonly GPIO[] outs;
        private readonly int lines;
    }
}
