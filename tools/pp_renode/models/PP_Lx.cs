//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The SAM L1x and PIC32CM LE00/LS00/LS60 system controllers for Renode:
// OSCCTRL U2119 (variants l1x and lx) and SUPC U2117 (l1x), a port of
// pp-qemu's hw/misc/mchp_lx.c.
//
// OSCCTRL (DS60001513J chapter 23, DS60001615L chapter 20): XOSC, OSC16M at
// 4, 8, 12 or 16 MHz (4 MHz from reset), DFLLULP and FDPLL96M, and on the
// PIC32CM Lx a DFLL48M (its DPLL registers sit 0x14 higher; registers are
// found by name here). Oscillators are ready as soon as they are enabled,
// the loops lock as soon as they have a reference, synchronization is
// instant. ONDEMAND is not modelled. The DFLLULP gives RATIO times
// GCLK_DFLLULP, tuned at once, nothing without a reference. The DFLL48M
// gives 48 MHz in open loop and MUL times its reference in closed loop.
// STATUS and DPLLSTATUS are computed at each read; rising ready and lock
// bits (and the DPLL losing lock) raise INTFLAG. PP_Gclk takes the outputs
// through IPP_ClockSources.
//
// SUPC (DS60001513J chapter 25): the BOD33 only holds its settings and
// STATUS follows them; VDDCORE and the regulator are always ready.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_LxOscctrl : PP_RegBlock, IPP_ClockSources
    {
        public PP_LxOscctrl(IMachine machine, string table, long size = 0x400,
            long xoscHz = 0, long xosc32kHz = 0, int dpllRefChannel = -1,
            int dfllRefChannel = -1, int dfllUlpRefChannel = -1, bool clockSource = true)
            : base(machine, table, size, -1, clockSource)
        {
            this.xoscHz = (ulong)xoscHz;
            this.xosc32kHz = (ulong)xosc32kHz;
            this.dpllRef = dpllRefChannel;
            this.dfllRef = dfllRefChannel;
            this.dfllUlpRef = dfllUlpRefChannel;
            status = Status();
        }

        private const ulong Osc16mStepHz = 4000000, DfllHz = 48000000;

        // The SAM L1x has no DFLL48M
        private bool HasDfll48m => Find("DFLLCTRL") != null;

        private uint StatusBit(string name) => Mask("STATUS", name);

        private ulong RefHz(int channel)
        {
            if(channel < 0 || depth > 2) return 0;
            depth++;
            try
            {
                var c = Clocks;
                return c == null ? 0 : (ulong)PP_Gclk_Hz(c.ChannelPeriod(channel));
            }
            finally
            {
                depth--;
            }
        }

        private static double PP_Gclk_Hz(ulong period) =>
            period == 0 ? 0 : 1e9 * 4294967296.0 / period;

        private ulong XoscHz() => Field("XOSCCTRL", "ENABLE") != 0 ? xoscHz : 0;

        private ulong Osc16mHz() =>
            Field("OSC16MCTRL", "ENABLE") != 0 ? Osc16mStepHz * (Field("OSC16MCTRL", "FSEL") + 1) : 0;

        private bool DfllUlpOn() => Field("DFLLULPCTRL", "ENABLE") != 0;

        // fout = RATIO * fGCLK_DFLLULP (DS60001513J 23.6.5.1.3)
        private ulong DfllUlpHz() => DfllUlpOn() ? RefHz(dfllUlpRef) * Field("DFLLULPRATIO", "RATIO") : 0;

        private ulong Dfll48mHz()
        {
            if(!HasDfll48m || Field("DFLLCTRL", "ENABLE") == 0) return 0;
            if(Field("DFLLCTRL", "MODE") != 0 && Field("DFLLCTRL", "USBCRM") == 0)
            {
                var r = RefHz(dfllRef);
                if(r != 0) return r * Field("DFLLMUL", "MUL");
            }
            return DfllHz;
        }

        // The XOSC32K, read from OSC32KCTRL as PP_Gclk does
        private ulong Xosc32kHz()
        {
            var o = Peer<PP_RegBlock>("osc32kctrl");
            return o != null && o.Field("XOSC32K", "ENABLE") != 0 &&
                   o.Field("XOSC32K", "EN32K") != 0 ? xosc32kHz : 0;
        }

        // DPLLCTRLB.REFCLK: XOSC32K, XOSC / (2 (DIV + 1)), GCLK_DPLL
        private ulong DpllRefHz()
        {
            switch(Field("DPLLCTRLB", "REFCLK"))
            {
                case 0: return Xosc32kHz();
                case 1: return XoscHz() / (2 * (Field("DPLLCTRLB", "DIV") + 1));
                case 2: return RefHz(dpllRef);
                default: return 0;
            }
        }

        private bool DpllLocked() => Field("DPLLCTRLA", "ENABLE") != 0 && DpllRefHz() != 0;

        // fCK = fCKR * (LDR + 1 + LDRFRAC / 16) / 2^PRESC (DS60001513J 23.6.6)
        private ulong FdpllHz()
        {
            if(!DpllLocked()) return 0;
            var mul16 = 16UL * (Field("DPLLRATIO", "LDR") + 1) + Field("DPLLRATIO", "LDRFRAC");
            return (DpllRefHz() * mul16 / 16) >> (int)Field("DPLLPRESC", "PRESC");
        }

        public ulong SourceHz(string name)
        {
            switch(name)
            {
                case "xosc": return XoscHz();
                case "osc16m": return Osc16mHz();
                case "dfllulp": return DfllUlpHz();
                case "dfll48m": return Dfll48mHz();
                case "fdpll96m": return FdpllHz();
                default: return 0;
            }
        }

        private uint Status()
        {
            uint s = 0;
            if(XoscHz() != 0) s |= StatusBit("XOSCRDY");
            if(Osc16mHz() != 0) s |= StatusBit("OSC16MRDY");
            if(DfllUlpOn()) s |= StatusBit("DFLLULPRDY");
            if(DfllUlpHz() != 0) s |= StatusBit("DFLLULPLOCK");
            if(HasDfll48m)
            {
                s |= StatusBit("DFLLRDY");
                if(Dfll48mHz() != 0) s |= StatusBit("DFLLLCKF") | StatusBit("DFLLLCKC");
            }
            if(DpllLocked()) s |= StatusBit("DPLLLCKR");
            return s;
        }

        // New ready and lock bits raise their flags, as does losing the lock
        private void Update()
        {
            if(busy) return;
            busy = true;
            try
            {
                var now = Status();
                var rising = StatusBit("XOSCRDY") | StatusBit("OSC16MRDY") | StatusBit("DFLLULPRDY") |
                             StatusBit("DFLLULPLOCK") | StatusBit("DPLLLCKR");
                var flags = now & ~status & rising;
                if((status & ~now & StatusBit("DPLLLCKR")) != 0) flags |= Mask("INTFLAG", "DPLLLCKF");
                if(flags != 0) SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
                status = now;
                UpdateIrq();
            }
            finally
            {
                busy = false;
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "STATUS") return Status();
            if(r.Name == "DPLLSTATUS")
            {
                return DpllLocked() ? Mask("DPLLSTATUS", "LOCK") | Mask("DPLLSTATUS", "CLKRDY") : 0;
            }
            return stored;                          // SYNCBUSY: instant
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) => Update();

        protected override void OnClockChange() => Update();

        protected override void ResetHold()
        {
            if(machine != null) status = Status();
        }

        protected override void ResetExit() => Update();

        private readonly ulong xoscHz, xosc32kHz;
        private readonly int dpllRef, dfllRef, dfllUlpRef;
        private uint status;
        private bool busy;
        private int depth;
    }

    public class PP_LxSupc : PP_RegBlock
    {
        public PP_LxSupc(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        protected override bool IsEnabled() => Field("BOD33", "ENABLE") != 0;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name != "STATUS") return stored;
            return Mask("STATUS", "VREGRDY") | Mask("STATUS", "VCORERDY") | Mask("STATUS", "B33SRDY") |
                   (IsEnabled() ? Mask("STATUS", "BOD33RDY") : 0);
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var flags = Mask("INTFLAG", "B33SRDY");
            if((oldValue & Mask("BOD33", "ENABLE")) == 0 && IsEnabled()) flags |= Mask("INTFLAG", "BOD33RDY");
            SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
        }
    }
}
