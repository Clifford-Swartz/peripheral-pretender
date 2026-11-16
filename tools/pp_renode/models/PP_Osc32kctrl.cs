//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// OSC32KCTRL (U2246) for Renode: a port of the OSC32KCTRL of pp-qemu's
// hw/misc/mchp_clock.c (DS60001632H chapter 16). STATUS is computed at
// each read: XOSC32KRDY while XOSC32K is enabled and its crystal
// (@xosc32kHz, the board's) is fitted, OSC32KRDY while OSC32K is enabled;
// a rising ready bit sets its INTFLAG bit. A register whose WRTLOCK is set
// ignores writes. The frequencies of its outputs (IPP_ClockSources, for
// PP_Gclk): OSCULP32K always runs; OSC32K and XOSC32K give 32.768 kHz while
// enabled with EN32K (XOSC32K: and its crystal); CLK_RTC_OSC as
// RTCCTRL.RTCSEL selects it (PP_Clocks.RtcHz). (PP_Gclk read these
// registers itself until the 2026-11-10 cleanup.)
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Osc32kctrl : PP_RegBlock, IPP_ClockSources
    {
        public PP_Osc32kctrl(IMachine machine, string table, long size = 0x400,
            bool clockSource = true, long xosc32kHz = 0)
            : base(machine, table, size, -1, clockSource)
        {
            this.xosc32kHz = xosc32kHz;
            status = Status();
        }

        private uint Ready => Mask("STATUS", "XOSC32KRDY") | Mask("STATUS", "OSC32KRDY");

        private const ulong Osc32kHz = 32768;

        public ulong SourceHz(string name)
        {
            switch(name)
            {
                case "osculp32k": return Osc32kHz;
                case "osc32k":
                    return Field("OSC32K", "ENABLE") != 0 && Field("OSC32K", "EN32K") != 0 ? Osc32kHz : 0;
                case "xosc32k":
                    return Field("XOSC32K", "ENABLE") != 0 && Field("XOSC32K", "EN32K") != 0 ?
                        (ulong)xosc32kHz : 0;
                case "rtc": return PP_Clocks.RtcHz(this, (ulong)xosc32kHz);
                default: return 0;
            }
        }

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
