//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// SYSCTRL (U2100) for Renode: a port of the SYSCTRL of pp-qemu's
// hw/misc/mchp_sysctrl_u2100.c, the oscillators of the SAM D2x/D1x/DA1/
// R21/HA1 clock generation (DS40001882H chapter 17) as sources of their
// GCLK (PP_GclkU2102, which asks SourceHz):
//
//   crystals -> XOSC, XOSC32K; OSC32K, OSCULP32K, OSC8M (/ 2^PRESC);
//   DFLL48M (open loop: its nominal 48 MHz; closed loop: DFLLMUL.MUL times
//   its reference, GCLK channel @dfllRef, or 48 MHz with USBCRM or without
//   a reference); FDPLL96M (fREF * (LDR + 1 + LDRFRAC / 16), its reference
//   XOSC32K, XOSC / (2 (DIV + 1)) or GCLK channel @dpllRef)
//
// An oscillator is ready as soon as it is enabled (and its crystal fitted),
// the DFLL locks at once; PCLKSR.DFLLRDY, B33SRDY and BOD33RDY read 1.
// INTFLAG sets on each rising PCLKSR bit (DPLLLCKF on DPLLLCKR's fall).
// XOSC32K keeps its configuration across resets but the power-on one;
// DFLLVAL keeps its value in closed loop (the tuner owns it). Not modelled,
// as in pp-qemu: ONDEMAND, sleep, BOD33 detection.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Sysctrl : PP_RegBlock, IPP_ClockSources
    {
        public PP_Sysctrl(IMachine machine, string table, long size = 0x400,
            long xoscHz = 0, long xosc32kHz = 0, int dfllRef = -1, int dpllRef = -1)
            : base(machine, table, size)
        {
            this.xoscHz = (ulong)xoscHz;
            this.xosc32kHz = (ulong)xosc32kHz;
            this.dfllRef = dfllRef;
            this.dpllRef = dpllRef;
            hasDpll = Find("DPLLCTRLA") != null;
            configured = false;
            ResetHold();        // the base class's constructor ran it too early
        }

        private const ulong Osc8mHz = 8000000, DfllNominal = 48000000, Osc32kHz = 32768;

        // A GCLK channel's frequency (the references), 0 when it does not run
        private ulong RefHz(int channel)
        {
            if(channel < 0 || depth > 2) return 0;
            depth++;
            try
            {
                var period = Clocks?.ChannelPeriod(channel) ?? 0;
                return period == 0 ? 0 : (1000000000UL << 32) / period;
            }
            finally
            {
                depth--;
            }
        }

        private ulong XoscHz() => Field("XOSC", "ENABLE") != 0 ? xoscHz : 0;

        // XOSC32K is ready with its crystal; its 32.768 kHz output needs EN32K
        private bool Xosc32kRdy() => Field("XOSC32K", "ENABLE") != 0 && xosc32kHz != 0;

        private ulong Xosc32kHz() => Xosc32kRdy() && Field("XOSC32K", "EN32K") != 0 ? xosc32kHz : 0;

        // DS 17.6.4: ENABLE and an output enabled start the oscillator
        private bool Osc32kRdy() =>
            Field("OSC32K", "ENABLE") != 0 &&
            (Field("OSC32K", "EN32K") != 0 || Field("OSC32K", "EN1K") != 0);

        private ulong Osc8mHzNow() =>
            Field("OSC8M", "ENABLE") != 0 ? Osc8mHz >> (int)Field("OSC8M", "PRESC") : 0;

        // Closed loop with something to lock on: a reference or the USB SOF
        private bool DfllClosed(out bool locked)
        {
            var closed = Field("DFLLCTRL", "ENABLE") != 0 && Field("DFLLCTRL", "MODE") != 0;
            locked = closed && (Field("DFLLCTRL", "USBCRM") != 0 || RefHz(dfllRef) != 0);
            return closed;
        }

        // DS 17.6.7: open loop nominal, closed loop DFLLMUL.MUL * reference
        private ulong DfllHz()
        {
            if(Field("DFLLCTRL", "ENABLE") == 0) return 0;
            var mul = Field("DFLLMUL", "MUL");
            if(DfllClosed(out var locked) && locked && mul != 0 && Field("DFLLCTRL", "USBCRM") == 0)
            {
                return mul * RefHz(dfllRef);
            }
            return DfllNominal;
        }

        // DS 17.6.8.3: fCK = fREF * (LDR + 1 + LDRFRAC / 16)
        private ulong DpllRefHz()
        {
            var div = Field("DPLLCTRLB", "DIV");
            switch(Field("DPLLCTRLB", "REFCLK"))
            {
                case 0: return Xosc32kHz();
                case 1: return XoscHz() / (2 * (div + 1));
                case 2: return RefHz(dpllRef);
                default: return 0;
            }
        }

        private bool DpllLocked() => hasDpll && Field("DPLLCTRLA", "ENABLE") != 0 && DpllRefHz() != 0;

        private ulong DpllHz()
        {
            if(!DpllLocked()) return 0;
            var mul16 = 16UL * (Field("DPLLRATIO", "LDR") + 1) + Field("DPLLRATIO", "LDRFRAC");
            return DpllRefHz() * mul16 / 16;
        }

        // The GENCTRL.SRC sources by name (PP_GclkU2102 numbers them)
        public ulong SourceHz(string name)
        {
            switch(name)
            {
                case "xosc": return XoscHz();
                case "osculp32k": return Osc32kHz;
                case "osc32k": return Osc32kRdy() && Field("OSC32K", "EN32K") != 0 ? Osc32kHz : 0;
                case "xosc32k": return Xosc32kHz();
                case "osc8m": return Osc8mHzNow();
                case "dfll48m": return DfllHz();
                case "fdpll96m": return DpllHz();
                default: return 0;
            }
        }

        private uint Pclksr()
        {
            var sr = Mask("PCLKSR", "DFLLRDY") | Mask("PCLKSR", "BOD33RDY") | Mask("PCLKSR", "B33SRDY");
            if(XoscHz() != 0) sr |= Mask("PCLKSR", "XOSCRDY");
            if(Xosc32kRdy()) sr |= Mask("PCLKSR", "XOSC32KRDY");
            if(Osc32kRdy()) sr |= Mask("PCLKSR", "OSC32KRDY");
            if(Osc8mHzNow() != 0) sr |= Mask("PCLKSR", "OSC8MRDY");
            if(DfllClosed(out var locked))
            {
                sr |= locked ? Mask("PCLKSR", "DFLLLCKC") | Mask("PCLKSR", "DFLLLCKF")
                             : Mask("PCLKSR", "DFLLRCS");
            }
            if(DpllLocked()) sr |= Mask("PCLKSR", "DPLLLCKR");
            return sr;
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            switch(r.Name)
            {
                case "PCLKSR":
                    return Pclksr();
                case "DPLLSTATUS":
                    return DpllLocked() ? Mask("DPLLSTATUS", "LOCK") | Mask("DPLLSTATUS", "CLKRDY") |
                                          Mask("DPLLSTATUS", "ENABLE") : 0;
                default:
                    return stored;
            }
        }

        // INTFLAG: each PCLKSR bit that rose, DPLLLCKF when DPLLLCKR fell
        private void Update()
        {
            var sr = Pclksr();
            var flags = sr & ~pclksr;
            if((pclksr & ~sr & Mask("PCLKSR", "DPLLLCKR")) != 0) flags |= Mask("INTFLAG", "DPLLLCKF");
            if(flags != 0) SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
            pclksr = sr;
            UpdateIrq();
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "XOSC32K") xosc32kReg = Get(r, idx);
            // DS 17.6.7.1.2: the tuner owns DFLLVAL in closed loop
            if(r.Name == "DFLLVAL" && DfllClosed(out _)) Set(r, idx, oldValue);
        }

        protected override void AfterWrite()
        {
            Update();
            Clocks?.ClockChanged();         // the sources may have changed
        }

        // A reference changed (the GCLK's channels)
        protected override void OnClockChange() => Update();

        // DS 17.6.3: XOSC32K keeps running across resets, except POR
        protected override void ResetHold()
        {
            var x = Find("XOSC32K");
            if(x == null) return;
            if(configured) Set(x, 0, xosc32kReg);
            xosc32kReg = Get(x, 0);
            configured = true;
            pclksr = Pclksr();
        }

        protected override void ResetExit() => Update();

        private readonly ulong xoscHz, xosc32kHz;
        private readonly int dfllRef, dpllRef;
        private readonly bool hasDpll;
        private bool configured;
        private uint xosc32kReg, pclksr;
        private int depth;
    }
}
