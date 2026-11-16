//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// OSCCTRL (U2119) for Renode: a port of pp-qemu's OSCCTRL models, the
// PIC32CM JH/MC one (hw/misc/mchp_clock.c: XOSC, OSC48M, FDPLL96M;
// DS60001632H chapter 17) and the SAM L21/L22/R34 one (hw/misc/mchp_l2x.c,
// variant l2x: XOSC, OSC16M, DFLL48M, FDPLL96M; DS60001477C chapter 21).
// The register table tells them apart: OSC48MCTRL or OSC16MCTRL.
//
// An oscillator is ready as soon as it is enabled (XOSC: and its crystal,
// @xoscHz, is fitted), FDPLL96M locks as soon as it has a reference, and
// synchronization is instant (*SYNCBUSY read 0). STATUS and DPLLSTATUS are
// computed at each read; a rising ready bit sets its INTFLAG bit, the loss
// of the DPLL lock sets DPLLLCKF. OSC16M runs at 4 MHz * (FSEL + 1). The
// DFLL48M gives 48 MHz in open loop and MUL times its GCLK reference
// (@dfllRefChannel) in closed loop, locked at once; closed loop without a
// reference keeps 48 MHz and sets DFLLRCS. DFLLRDY always reads 1.
// FDPLL96M: fCKR * (LDR + 1 + LDRFRAC / 16) / 2^PRESC from XOSC32K
// (@xosc32kHz, while OSC32KCTRL enables it), XOSC / (2 (DIV + 1)) or its
// GCLK channel (@dpllRefChannel). ONDEMAND is not modelled.
//
// PP_Gclk takes the oscillators' frequencies from here (IPP_ClockSources).
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Oscctrl : PP_RegBlock, IPP_ClockSources
    {
        public PP_Oscctrl(IMachine machine, string table, long size = 0x400,
            bool clockSource = true, long xoscHz = 0, long xosc32kHz = 0,
            int dpllRefChannel = -1, int dfllRefChannel = -1)
            : base(machine, table, size, -1, clockSource)
        {
            this.xoscHz = (ulong)xoscHz;
            this.xosc32kHz = (ulong)xosc32kHz;
            this.dpllRefChannel = dpllRefChannel;
            this.dfllRefChannel = dfllRefChannel;
            status = Status();
        }

        private const ulong Osc48mHz = 48000000, Osc16mStepHz = 4000000, DfllHz = 48000000;

        private bool L2x => Find("OSC16MCTRL") != null;

        // -- the oscillators ----------------------------------------------------

        public ulong SourceHz(string name)
        {
            switch(name)
            {
                case "xosc": return XoscHz();
                case "osc48m": return L2x ? 0 : Osc48mHzNow();
                case "osc16m": return L2x ? Osc16mHz() : 0;
                case "dfll48m": return L2x ? DfllHzNow() : 0;
                case "fdpll96m": return FdpllHz();
                default: return 0;
            }
        }

        private ulong XoscHz() => Field("XOSCCTRL", "ENABLE") != 0 ? xoscHz : 0;

        private ulong Osc48mHzNow()
        {
            if(Field("OSC48MCTRL", "ENABLE") == 0) return 0;
            return Osc48mHz / (Field("OSC48MDIV", "DIV") + 1);
        }

        private ulong Osc16mHz() =>
            Field("OSC16MCTRL", "ENABLE") == 0 ? 0 : Osc16mStepHz * (Field("OSC16MCTRL", "FSEL") + 1);

        // A GCLK channel's frequency, 0 stopped
        private ulong ChannelHz(int channel)
        {
            if(channel < 0) return 0;
            var p = Clocks?.ChannelPeriod(channel) ?? 0;
            return p == 0 ? 0 : (ulong)(1e9 * 4294967296.0 / p);
        }

        // Closed loop against a GCLK reference (not USB clock recovery)
        private bool DfllClosed() =>
            Field("DFLLCTRL", "ENABLE") != 0 && Field("DFLLCTRL", "MODE") != 0 &&
            Field("DFLLCTRL", "USBCRM") == 0;

        // fCLK_DFLL48M = fCLK_DFLL48M_REF * DFLLMUL.MUL (DS60001477C 21.6.4.2)
        private ulong DfllHzNow()
        {
            if(Field("DFLLCTRL", "ENABLE") == 0) return 0;
            var refHz = ChannelHz(dfllRefChannel);
            var mul = Field("DFLLMUL", "MUL");
            if(DfllClosed() && refHz != 0 && mul != 0) return refHz * mul;
            return DfllHz;
        }

        private ulong Xosc32kHz()
        {
            var o = Peer<PP_RegBlock>("osc32kctrl");
            return o != null && o.Field("XOSC32K", "ENABLE") != 0 &&
                (o.Mask("XOSC32K", "EN32K") == 0 || o.Field("XOSC32K", "EN32K") != 0) ? xosc32kHz : 0;
        }

        // DPLLCTRLB.REFCLK: XOSC32K, XOSC / (2 (DIV + 1)), or the GCLK channel
        private ulong DpllRefHz()
        {
            switch(Field("DPLLCTRLB", "REFCLK"))
            {
                case 0: return Xosc32kHz();
                case 1: return XoscHz() / (2 * (Field("DPLLCTRLB", "DIV") + 1));
                case 2: return ChannelHz(dpllRefChannel);
                default: return 0;
            }
        }

        private bool DpllLocked() => Field("DPLLCTRLA", "ENABLE") != 0 && DpllRefHz() != 0;

        // fCK = fCKR * (LDR + 1 + LDRFRAC / 16) / 2^PRESC
        private ulong FdpllHz()
        {
            if(!DpllLocked()) return 0;
            var mul16 = 16UL * (Field("DPLLRATIO", "LDR") + 1) + Field("DPLLRATIO", "LDRFRAC");
            return (DpllRefHz() * mul16 / 16) >> (int)Field("DPLLPRESC", "PRESC");
        }

        // -- status and flags ---------------------------------------------------

        private uint Status()
        {
            if(Find("STATUS") == null) return 0;     // the base is still loading
            uint st = 0;
            if(XoscHz() != 0) st |= Mask("STATUS", "XOSCRDY");
            if(DpllLocked()) st |= Mask("STATUS", "DPLLLCKR");
            if(!L2x)
            {
                if(Field("OSC48MCTRL", "ENABLE") != 0) st |= Mask("STATUS", "OSC48MRDY");
                return st;
            }
            st |= Mask("STATUS", "DFLLRDY");
            if(Osc16mHz() != 0) st |= Mask("STATUS", "OSC16MRDY");
            if(Field("DFLLCTRL", "ENABLE") != 0 && Field("DFLLCTRL", "MODE") != 0)
            {
                if(DfllClosed() && ChannelHz(dfllRefChannel) == 0) st |= Mask("STATUS", "DFLLRCS");
                else st |= Mask("STATUS", "DFLLLCKF") | Mask("STATUS", "DFLLLCKC");
            }
            return st;
        }

        private uint Rising()
        {
            var m = Mask("STATUS", "XOSCRDY") | Mask("STATUS", "DPLLLCKR");
            if(!L2x) return m | Mask("STATUS", "OSC48MRDY");
            return m | Mask("STATUS", "OSC16MRDY") | Mask("STATUS", "DFLLLCKF") |
                Mask("STATUS", "DFLLLCKC") | Mask("STATUS", "DFLLRCS");
        }

        // STATUS changed: the INTFLAG bits of its rising ready bits (the same
        // positions), DPLLLCKF when the lock went
        private void Update()
        {
            if(updating) return;
            updating = true;
            try
            {
                var st = Status();
                var flags = st & ~status & Rising();
                if((status & ~st & Mask("STATUS", "DPLLLCKR")) != 0) flags |= Mask("INTFLAG", "DPLLLCKF");
                status = st;
                if(flags != 0) SetReg32("INTFLAG", Value("INTFLAG") | flags);
                UpdateIrq();
            }
            finally
            {
                updating = false;
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            switch(r.Name)
            {
                case "STATUS": return Status();
                case "DPLLSTATUS":
                    return DpllLocked() ? Mask("DPLLSTATUS", "LOCK") | Mask("DPLLSTATUS", "CLKRDY") : 0;
                default: return stored;     // *SYNCBUSY: synchronization is instant
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) => Update();

        protected override void OnClockChange() => Update();

        protected override void ResetHold() => status = Status();

        protected override void ResetExit() => Update();

        private readonly ulong xoscHz, xosc32kHz;
        private readonly int dpllRefChannel, dfllRefChannel;
        private uint status;
        private bool updating;
    }
}
