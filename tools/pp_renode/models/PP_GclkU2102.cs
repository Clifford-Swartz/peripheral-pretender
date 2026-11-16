//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// GCLK (U2102) for Renode: a port of the GCLK of pp-qemu's
// hw/misc/mchp_sysctrl_u2100.c, the clock tree of the SAM D2x/D1x/DA1/R21/
// HA1 (DS40001882H chapter 15), for the models that ask the clock tree
// (IPP_ClockTree, as PP_Gclk does for the newer generation):
//
//   SYSCTRL's oscillators (PP_Sysctrl, IPP_ClockSources) -> 9 generators
//   (GENCTRL, GENDIV) -> 64 channels (CLKCTRL) -> peripherals
//
// GENCTRL, GENDIV and CLKCTRL are indirect: an access that reaches only the
// ID byte selects what reads return (DS 15.6.4.1), one that reaches other
// bytes also writes the element of that ID. Generator periods are computed
// as pp-qemu computes them (Clock units, 2^-32 ns): DIVSEL 1 divides by
// 2^(DIV + 1), DIVSEL 0 by DIV where 0 and 1 do not divide; generator 1
// keeps 16 DIV bits, generator 2 five, the others eight. A channel with
// WRTLOCK locks its generator (but generator 0), and keeps its own
// configuration. A power reset sets Table 15-3's values; any other reset
// (and CTRL.SWRST) keeps locked channels and their generators, and the
// RTC's channel and generator when enabled (Table 15-4). The WDT's channel
// runs from generator 2, enabled and locked by the user row's WDT Enable
// and Always-On (@userWord: bits 25, 26). Synchronization is instant.
// Not modelled, as in pp-qemu: sleep, GENCTRL.IDC, OE and the GCLK_IO pads.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_GclkU2102 : PP_RegBlock, IPP_ClockTree
    {
        public PP_GclkU2102(IMachine machine, string table, long size = 0x400,
            int wdtChannel = 0, int rtcChannel = 0, long userWord = 0xFFFFFFFF)
            : base(machine, table, size)
        {
            this.wdtChannel = wdtChannel;
            this.rtcChannel = rtcChannel;
            this.userWord = (uint)userWord;
            configured = false;
            ResetHold();        // the base class's constructor ran it too early
        }

        private const int NGen = 9, NCh = 64, Gen1 = 1, Gen2 = 2, SrcGen1 = 2;
        // DS 15.8.4: GENCTRL at a power reset, generators 0 and 2
        private const uint GenCtrl0 = 0x00010600, GenCtrl2 = 0x00010302;
        private const uint UserWdtEn = 1u << 25, UserWdtAlwaysOn = 1u << 26;

        private uint F(string reg, string field, uint v)
        {
            var m = Mask(reg, field);
            return m == 0 ? 0 : (v & m) >> (int)Ctz(m);
        }

        private uint Dp(string reg, string field, uint v, uint f)
        {
            var m = Mask(reg, field);
            return (v & ~m) | ((f << (int)Ctz(m)) & m);
        }

        private uint ClkEn => Mask("CLKCTRL", "CLKEN");

        private uint WrtLock => Mask("CLKCTRL", "WRTLOCK");

        // DS 15.8.5: DIV bits per generator
        private static uint DivMask(int gen) => gen == Gen1 ? 0xFFFFu : gen == Gen2 ? 0x1Fu : 0xFFu;

        // A locked channel locks its generator, except generator 0 (15.6.3.4)
        private bool GenLocked(int gen)
        {
            if(gen == 0) return false;
            for(var m = 0; m < NCh; m++)
            {
                if((clkctrl[m] & WrtLock) != 0 && F("CLKCTRL", "GEN", clkctrl[m]) == gen) return true;
            }
            return false;
        }

        private IPP_ClockSources Sysctrl => Peer<IPP_ClockSources>("sysctrl");

        // GENCTRL.SRC (DS 15.8.4): XOSC, GCLK_IN, GCLKGEN1, OSCULP32K, OSC32K,
        // XOSC32K, OSC8M, DFLL48M, FDPLL96M
        private static readonly string[] SrcNames =
            { "xosc", "gclk-in", "gen1", "osculp32k", "osc32k", "xosc32k", "osc8m", "dfll48m", "fdpll96m" };

        private static ulong PeriodFromHz(ulong hz) => hz == 0 ? 0 : (1000000000UL << 32) / hz;

        // Generator @n's period: its source's times the divider
        private ulong GenPeriod(int n, ulong gen1)
        {
            var ctrl = genctrl[n];
            var src = (int)F("GENCTRL", "SRC", ctrl);
            var div = F("GENDIV", "DIV", gendiv[n]);
            if(F("GENCTRL", "GENEN", ctrl) == 0) return 0;
            ulong period;
            if(src == SrcGen1) period = n == Gen1 ? 0 : gen1;
            else if(src <= 8) period = src == 1 ? 0 : PeriodFromHz(Sysctrl?.SourceHz(SrcNames[src]) ?? 0);
            else return 0;                          // reserved
            if(F("GENCTRL", "DIVSEL", ctrl) != 0)
            {
                if(div + 1 >= 64 || (period >> (int)(63 - div)) != 0) return 0;
                return period << (int)(div + 1);
            }
            var mul = (ulong)(div > 1 ? div : 1);
            if(period != 0 && mul > ulong.MaxValue / period) return 0;
            return period * mul;
        }

        public ulong GeneratorPeriod(int n)
        {
            if(n < 0 || n >= NGen) return 0;
            var gen1 = n == Gen1 ? 0 : GenPeriod(Gen1, 0);
            return GenPeriod(n, gen1);
        }

        // Channel @m's period (CLKCTRL ID m), 0 when it does not run
        public ulong ChannelPeriod(int m)
        {
            if(m < 0 || m >= NCh || depth > 2) return 0;     // a loop through the DFLL
            depth++;
            try
            {
                var gen = (int)F("CLKCTRL", "GEN", clkctrl[m]);
                return (clkctrl[m] & ClkEn) != 0 && gen < NGen ? GeneratorPeriod(gen) : 0;
            }
            finally
            {
                depth--;
            }
        }

        // No CLK_RTC_OSC here: the RTC (U2202) runs from its GCLK channel
        public ulong RtcPeriod() => 0;

        public void Subscribe(IPP_ClockUser user)
        {
            if(!users.Contains(user)) users.Add(user);
        }

        public void ClockChanged()
        {
            if(notifying) return;
            notifying = true;
            try
            {
                UpdateSysTick();
                foreach(var u in users.ToArray()) u.OnClocksChanged();
            }
            finally
            {
                notifying = false;
            }
        }

        // SysTick counts the CPU clock, GCLK_MAIN (generator 0) / 2^PM.CPUSEL.
        // CPUDIV (DS 16.8.3), as QEMU's armv7m cpuclk does; Renode's NVIC
        // has a frequency of its own, set here (PP_PmU2206 tells of CPUSEL
        // writes). A stopped generator 0 leaves SysTick's rate as it was
        private void UpdateSysTick()
        {
            var cpudiv = Peer<PP_RegBlock>("pm")?.Field("CPUSEL", "CPUDIV") ?? 0;
            SetCpuClock(PP_Clocks.HzFromPeriod(GeneratorPeriod(0)) >> (int)cpudiv);
        }

        // An access naming only the ID byte selects; one reaching other
        // bytes writes the element of that ID too
        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var val = Get(r, idx);
            var update = (we & ~0xFFu) != 0;
            int id;
            switch(r.Name)
            {
                case "CLKCTRL":
                    id = (int)F("CLKCTRL", "ID", val);
                    if(update && (clkctrl[id] & WrtLock) == 0)
                    {
                        clkctrl[id] = Dp("CLKCTRL", "ID", (clkctrl[id] & ~we) | (written & we), (uint)id);
                    }
                    Set(r, idx, clkctrl[id]);
                    break;
                case "GENCTRL":
                    id = (int)F("GENCTRL", "ID", val);
                    if(id >= NGen)
                    {
                        Set(r, idx, oldValue);          // a reserved generator
                        return;
                    }
                    if(update && !GenLocked(id))
                    {
                        genctrl[id] = Dp("GENCTRL", "ID", (genctrl[id] & ~we) | (written & we), (uint)id);
                    }
                    Set(r, idx, genctrl[id]);
                    break;
                case "GENDIV":
                    id = (int)F("GENDIV", "ID", val);
                    if(id >= NGen)
                    {
                        Set(r, idx, oldValue);
                        return;
                    }
                    if(update && !GenLocked(id))
                    {
                        var v = Dp("GENDIV", "ID", (gendiv[id] & ~we) | (written & we), (uint)id);
                        var dm = Mask("GENDIV", "DIV");
                        gendiv[id] = v & (~dm | (DivMask(id) << (int)Ctz(dm)));
                    }
                    Set(r, idx, gendiv[id]);
                    break;
                default:
                    return;
            }
            if(update) changed = true;
        }

        protected override void AfterWrite()
        {
            if(!changed) return;
            changed = false;
            ClockChanged();
        }

        // DS 15.8.3 to 15.8.5 (see the header)
        protected override void ResetHold()
        {
            if(clkctrl == null || Find("CLKCTRL") == null) return;
            var rtcGen = (int)F("CLKCTRL", "GEN", clkctrl[rtcChannel]);
            var power = !configured;
            for(var n = 0; n < NGen; n++)
            {
                if(!power && n != 0 && (GenLocked(n) || n == rtcGen)) continue;
                genctrl[n] = (uint)n;
                gendiv[n] = (uint)n;
            }
            genctrl[0] = GenCtrl0;
            if(power || !(GenLocked(Gen2) || rtcGen == Gen2)) genctrl[Gen2] = GenCtrl2;
            for(var m = 0; m < NCh; m++)
            {
                if(!power && (clkctrl[m] & WrtLock) != 0) continue;
                if(!power && m == rtcChannel && (clkctrl[m] & ClkEn) != 0) continue;
                clkctrl[m] = (uint)m;
            }
            if((clkctrl[wdtChannel] & WrtLock) == 0)
            {
                clkctrl[wdtChannel] = Dp("CLKCTRL", "GEN", (uint)wdtChannel, Gen2) |
                    ((userWord & UserWdtEn) != 0 ? ClkEn : 0) |
                    ((userWord & UserWdtAlwaysOn) != 0 ? WrtLock : 0);
            }
            configured = true;
            Set(Find("CLKCTRL"), 0, clkctrl[0]);
            Set(Find("GENCTRL"), 0, genctrl[0]);
            Set(Find("GENDIV"), 0, gendiv[0]);
        }

        protected override void ResetExit() => ClockChanged();

        private readonly uint[] genctrl = new uint[NGen];
        private readonly uint[] gendiv = new uint[NGen];
        private readonly uint[] clkctrl = new uint[NCh];
        private readonly int wdtChannel, rtcChannel;
        private readonly uint userWord;
        private bool configured, changed, notifying;
        private int depth;
        private readonly List<IPP_ClockUser> users = new List<IPP_ClockUser>();
    }
}
