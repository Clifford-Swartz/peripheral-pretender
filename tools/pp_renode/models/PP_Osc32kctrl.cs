//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// OSC32KCTRL (U2246) for Renode: a port of the OSC32KCTRL of pp-qemu's
// hw/misc/mchp_clock.c (DS60001632H chapter 16). STATUS is computed at
// each read: XOSC32KRDY while XOSC32K is enabled and its crystal
// (@xosc32kHz, the board's) is fitted, OSC32KRDY while OSC32K is enabled;
// a rising ready bit sets its INTFLAG bit. A register whose WRTLOCK is set
// ignores writes. The frequencies (the 32 kHz sources, CLK_RTC_OSC) are
// PP_Gclk's, read from these registers.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Osc32kctrl : PP_RegBlock
    {
        public PP_Osc32kctrl(IMachine machine, string table, long size = 0x400,
            bool clockSource = true, long xosc32kHz = 0)
            : base(machine, table, size, -1, clockSource)
        {
            this.xosc32kHz = xosc32kHz;
            status = Status();
        }

        private uint Ready => Mask("STATUS", "XOSC32KRDY") | Mask("STATUS", "OSC32KRDY");

        private uint Status()
        {
            if(Find("STATUS") == null) return 0;
            uint st = 0;
            if(Field("XOSC32K", "ENABLE") != 0 && xosc32kHz != 0) st |= Mask("STATUS", "XOSC32KRDY");
            if(Field("OSC32K", "ENABLE") != 0) st |= Mask("STATUS", "OSC32KRDY");
            return st;
        }

        private void Update()
        {
            var st = Status();
            var flags = st & ~status & Ready;
            status = st;
            if(flags != 0) SetReg32("INTFLAG", Value("INTFLAG") | flags);
            UpdateIrq();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            r.Name == "STATUS" ? Status() : stored;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if((r.Name == "XOSC32K" || r.Name == "OSC32K") && (oldValue & Mask(r.Name, "WRTLOCK")) != 0)
            {
                Set(r, idx, oldValue);          // locked: the write is ignored
            }
            Update();
        }

        protected override void ResetHold() => status = Status();

        protected override void ResetExit() => Update();

        private readonly long xosc32kHz;
        private uint status;
    }
}
