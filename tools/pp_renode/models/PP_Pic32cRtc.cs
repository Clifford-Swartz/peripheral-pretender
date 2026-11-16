//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// RTC 03608 of the PIC32CZ CA8x/CA9x for Renode: PP_Rtc with its four NVIC
// lines as pp-qemu's mchp_rtc.c drives them (rtc_irq_lines): TAMPER (bit
// 14), OVF (bit 15), PERn (bits 0-7), CMPn (bits 8-11) of INTFLAG &
// INTENSET, as outputs Line0 to Line3 ("Line2 -> nvic@17"). Loaded after
// PP_Rtc.cs.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pic32cRtc : PP_Rtc
    {
        public PP_Pic32cRtc(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
            Line0 = new GPIO();
            Line1 = new GPIO();
            Line2 = new GPIO();
            Line3 = new GPIO();
        }

        public GPIO Line0 { get; }
        public GPIO Line1 { get; }
        public GPIO Line2 { get; }
        public GPIO Line3 { get; }

        // Set with the IRQ (UpdateIrq asks IrqPending); IRQ is unconnected
        protected override bool IrqPending()
        {
            var pending = base.IrqPending();
            if(Line0 == null) return pending;
            var p = PendingFlags();
            Line0.Set((p & (1u << 14)) != 0);
            Line1.Set((p & (1u << 15)) != 0);
            Line2.Set((p & 0x00FF) != 0);
            Line3.Set((p & 0x0F00) != 0);
            return pending;
        }
    }
}
