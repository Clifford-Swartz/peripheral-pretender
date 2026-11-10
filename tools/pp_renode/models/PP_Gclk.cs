//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// GCLK (U2122) for Renode, with the frequencies of the oscillators that
// feed it: a port of the clock tree of pp-qemu's hw/misc/mchp_clock.c
// (DS60001632H chapters 14, 16, 17). Models ask it for the period of
// their peripheral channel (ChannelPeriod), in QEMU's Clock units (2^-32
// ns), computed as pp-qemu computes it so that every division stays exact:
//
//   crystals -> OSCCTRL    (XOSC, OSC48M, FDPLL96M) --+
//               OSC32KCTRL (XOSC32K, OSC32K, ULP32K) -+-> generators -> channels
//
// An oscillator runs as soon as it is enabled (and its crystal is
// fitted), FDPLL96M locks as soon as it has a reference. The OSCCTRL and
// OSC32KCTRL registers are read from their register blocks ("oscctrl",
// "osc32kctrl"). Generators other than 1 keep 8 DIV bits (DS Table 14-3).
// Standby (PM.SLEEPCFG = STANDBY at a WFI), as PIC32CM MC00 silicon showed it
// (firmware/hello APP=sleepprobe, sleepprobe2; pp-qemu's SoC): a channel
// keeps running only while one of its peripherals asks for it, an enabled
// one with RUNSTDBY; channels with no instance that has a RUNSTDBY bit keep
// running. @standby lists them: "channel:instance:offset:size:RUNSTDBY
// mask:ENABLE mask", offset -1 for an instance without RUNSTDBY. Not here:
// the ready flags and interrupts of the oscillators, the CPU clock (MCLK)
// in standby.
//

using System;
using System.Collections.Generic;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.CPU;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Gclk : PP_RegBlock, IPP_ClockTree
    {
        public PP_Gclk(IMachine machine, string table, long size = 0x400,
            long xoscHz = 0, long xosc32kHz = 0, string standby = "",
            string sources = "", bool cpuClock = false,     // group tz
            string family = "")                             // [e5x]
            : base(machine, table, size)
        {
            // [e5x] "same5x": the SAM D5x/E5x's GENCTRL.SRC and oscillators
            same5x = family == "same5x";
            this.xoscHz = (ulong)xoscHz;
            this.xosc32kHz = (ulong)xosc32kHz;
            // group tz: GENCTRL.SRC by name per clock family, the CPU clock
            if(sources != "") srcNames = sources.Split(',');
            this.cpuClock = cpuClock;
            foreach(var item in standby.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                standbyUsers.Add(item.Split(':'));
            }
        }

        // The CPU's WFI hook, set at the first access (the CPU is not on the
        // bus yet while the platform is built)
        private void HookWfi()
        {
            if(wfiHooked) return;
            foreach(var cpu in machine.SystemBus.GetCPUs())
            {
                if(cpu is TranslationCPU t)
                {
                    t.AddHookAtWfiStateChange(OnWfi);
                    wfiHooked = true;
                }
            }
        }

        protected override void AfterWrite()
        {
            HookWfi();
            // [e5x] MCLK's CPU clock is generator 0's: it hears of changes
            if(same5x && !mclkSubscribed && Peer<IPP_ClockUser>("mclk") is IPP_ClockUser mclk)
            {
                mclkSubscribed = true;
                Subscribe(mclk);
            }
            ClockChanged();
        }

        private bool mclkSubscribed;        // [e5x]

        // The CPU's WFI: halted (@asleep) or woken up
        private void OnWfi(bool asleep)
        {
            var pm = Peer<PP_RegBlock>("pm");
            var mode = pm?.Field("SLEEPCFG", "SLEEPMODE") ?? 0;
            var stby = asleep && pm != null && mode == pm.EnumOf("SLEEPCFG", "SLEEPMODE", "STANDBY");
            // [e5x] Hibernate, backup and off stop what standby stops
            if(same5x && asleep && pm != null && mode >= 5 && mode <= 7) stby = true;
            if(stby == inStandby) return;
            inStandby = stby;
            keep = stby ? StandbyChannels() : ulong.MaxValue;
            ClockChanged();
        }

        // The channels that keep running in standby
        private ulong StandbyChannels()
        {
            ulong used = 0, kept = 0;
            foreach(var u in standbyUsers)
            {
                var ch = int.Parse(u[0]);
                if(ch < 0 || ch >= 64) continue;
                used |= 1UL << ch;
                var offset = int.Parse(u[2]);
                var block = Peer<PP_RegBlock>(u[1]);
                if(offset < 0 || block == null)
                {
                    kept |= 1UL << ch;              // no RUNSTDBY: not ours to stop
                    continue;
                }
                var v = block.Peek(offset, int.Parse(u[3]));
                if((v & Convert.ToUInt32(u[4], 16)) != 0 && (v & Convert.ToUInt32(u[5], 16)) != 0)
                {
                    kept |= 1UL << ch;
                }
            }
            return kept | ~used;
        }

        // A clock of @hz in Clock units; 0 stopped (CLOCK_PERIOD_FROM_HZ)
        public static ulong PeriodFromHz(ulong hz) => hz == 0 ? 0 : (1000000000UL << 32) / hz;

        public static double HzFromPeriod(ulong period) =>
            period == 0 ? 0 : 1e9 * 4294967296.0 / period;

        // Peripheral channel @m's period (PCHCTRLm), 0 when it does not run
        public ulong ChannelPeriod(int m)
        {
            if(depth > 2) return 0;                 // a loop through FDPLL96M
            depth++;
            try
            {
                if(m < 0 || (Field("PCHCTRL", "CHEN", m)) == 0) return 0;
                if(inStandby && m < 64 && ((keep >> m) & 1) == 0) return 0;
                var gen = (int)Field("PCHCTRL", "GEN", m);
                return GeneratorPeriod(gen);
            }
            finally
            {
                depth--;
            }
        }

        // CLK_RTC_OSC (DS 16.6.6): the 1.024 kHz or 32.768 kHz output that
        // RTCCTRL selects, each needing its oscillator and its EN1K/EN32K bit
        // (an OSCULP32K without enable bits always runs them)
        public ulong RtcPeriod()
        {
            // group tz: an OSC32KCTRL that computes CLK_RTC (the PIC32C's)
            if(Peer<IPeripheral>("osc32kctrl") is IPP_Oscillators o32)
            {
                return PeriodFromHz(o32.SourceHz("rtc"));
            }
            var o = Osc32k;
            if(o == null) return 0;
            var ulpGated = o.Mask("OSCULP32K", "EN1K") != 0 || o.Mask("OSCULP32K", "EN32K") != 0;
            bool oscOn = o.Field("OSC32K", "ENABLE") != 0;
            bool xoscOn = o.Field("XOSC32K", "ENABLE") != 0 && xosc32kHz != 0;
            ulong hz;
            switch(o.Field("RTCCTRL", "RTCSEL"))
            {
                case 0: hz = !ulpGated || o.Field("OSCULP32K", "EN1K") != 0 ? Osc32kHz / 32 : 0; break;
                case 1: hz = !ulpGated || o.Field("OSCULP32K", "EN32K") != 0 ? Osc32kHz : 0; break;
                case 2: hz = oscOn && o.Field("OSC32K", "EN1K") != 0 ? Osc32kHz / 32 : 0; break;
                case 3: hz = oscOn && o.Field("OSC32K", "EN32K") != 0 ? Osc32kHz : 0; break;
                case 4: hz = xoscOn && o.Field("XOSC32K", "EN1K") != 0 ? xosc32kHz / 32 : 0; break;
                case 5: hz = xoscOn && o.Field("XOSC32K", "EN32K") != 0 ? xosc32kHz : 0; break;
                default: hz = 0; break;
            }
            return PeriodFromHz(hz);
        }

        public ulong GeneratorPeriod(int n)
        {
            var gen1 = n == Gen1 ? 0 : GenPeriod(Gen1, 0);
            return GenPeriod(n, gen1);
        }

        private const int Gen1 = 1;
        private const int SrcGen1 = -2;
        // GENCTRL.SRC to source (PIC32CM JH/MC, DS60001632H Table 14-4):
        // XOSC, GCLK_IN, GCLK_GEN1, OSCULP32K, OSC32K, XOSC32K, OSC48M, FDPLL96M
        private static readonly int[] SrcMap = { 0, 1, SrcGen1, 2, 3, 4, 5, 6 };
        private const ulong Osc48mHz = 48000000, Osc32kHz = 32768;

        // Generator @n's period: its source's times the divider
        private ulong GenPeriod(int n, ulong gen1)
        {
            if(Field("GENCTRL", "GENEN", n) == 0) return 0;
            var src = (int)Field("GENCTRL", "SRC", n);
            var div = Field("GENCTRL", "DIV", n);
            var idx = src < SrcMap.Length ? SrcMap[src] : -1;
            if(same5x) idx = src < SrcMap5x.Length ? SrcMap5x[src] : -1;    // [e5x]
            ulong period = idx == SrcGen1 ? (n == Gen1 ? 0 : gen1) :
                same5x ? SourcePeriod5x(idx) : SourcePeriod(idx);
            if(srcNames != null)                    // group tz
            {
                var name = src < srcNames.Length ? srcNames[src] : "";
                period = name == "gen1" ? (n == Gen1 ? 0 : gen1) : NamedSourcePeriod(name);
            }
            if(Field("GENCTRL", "DIVSEL", n) != 0)
            {
                if(div + 1 >= 64 || (period >> (int)(63 - div)) != 0) return 0;
                return period << (int)(div + 1);
            }
            var mul = (ulong)(div > 1 ? div : 1);
            if(period != 0 && mul > ulong.MaxValue / period) return 0;
            return period * mul;
        }

        private ulong SourcePeriod(int idx)
        {
            switch(idx)
            {
                case 0: return PeriodFromHz(XoscHz());
                case 2: return PeriodFromHz(Osc32kHz);           // OSCULP32K
                case 3: return PeriodFromHz(Osc32kEnabled() ? Osc32kHz : 0);
                case 4: return PeriodFromHz(Xosc32kHz());
                case 5: return PeriodFromHz(Osc48mHzNow());
                case 6: return PeriodFromHz(FdpllHz());
                default: return 0;                               // GCLK_IN, reserved
            }
        }

        // --- group tz: sources by name (pp-qemu's mchp_gclk_src_names[] and
        // mchp_gclk_src_l1x/lx[]); an OSCCTRL that computes its outputs
        // (IPP_Oscillators) gives its own
        private ulong NamedSourcePeriod(string name)
        {
            var osc = Peer<IPeripheral>("oscctrl") as IPP_Oscillators;
            var osc32 = Peer<IPeripheral>("osc32kctrl") as IPP_Oscillators;
            if(osc32 != null && (name == "osculp32k" || name == "xosc32k"))
            {
                return PeriodFromHz(osc32.SourceHz(name));
            }
            switch(name)
            {
                case "osculp32k": return SourcePeriod(2);
                case "osc32k": return SourcePeriod(3);
                case "xosc32k": return SourcePeriod(4);
                case "gclk-in": case "": return 0;
            }
            if(osc != null) return PeriodFromHz(osc.SourceHz(name));
            switch(name)
            {
                case "xosc": return SourcePeriod(0);
                case "osc48m": return SourcePeriod(5);
                case "fdpll96m": return SourcePeriod(6);
                default: return 0;
            }
        }

        // The CPU clock (generator 0 / MCLK.CPUDIV) to the NVIC's SysTick,
        // which counts it on Renode as on silicon (pp-qemu: armv7m cpuclk)
        private void UpdateCpuClock()
        {
            if(!cpuClock) return;
            var nvic = Peer<IPeripheral>("nvic") as Antmicro.Renode.Peripherals.IRQControllers.NVIC;
            var mclk = Peer<PP_RegBlock>("mclk");
            // MCLK.CPUDIV, or the PIC32C's CLKDIV.DIV (0 as 1)
            var div = mclk == null ? 1 : mclk.Mask("CPUDIV", "CPUDIV") != 0 ?
                mclk.Value("CPUDIV") : mclk.Field("CLKDIV", "DIV");
            var hz = (ulong)HzFromPeriod(GeneratorPeriod(0)) / (div == 0 ? 1 : div);
            if(nvic != null && hz != 0 && hz != cpuHz)
            {
                cpuHz = hz;
                nvic.Frequency = hz;
            }
        }

        private readonly string[] srcNames;
        private readonly bool cpuClock;
        private ulong cpuHz;
        // --- end group tz

        // -- [e5x] SAM D5x/E5x (GCLK 1.2.0, DS60001507 14.8.3) -------------------

        // GENCTRL.SRC: XOSC0, XOSC1, GCLK_IN, GCLK_GEN1, OSCULP32K, XOSC32K,
        // DFLL, DPLL0, DPLL1 (pp-qemu's mchp_gclk_src_same5x)
        private static readonly int[] SrcMap5x = { 0, 1, -1, SrcGen1, 2, 3, 4, 5, 6 };
        private static readonly string[] Src5x = { "xosc0", "xosc1", "osculp32k", "xosc32k",
                                                   "dfll48m", "dpll0", "dpll1" };

        private ulong SourcePeriod5x(int idx)
        {
            if(idx < 0 || idx >= Src5x.Length) return 0;
            var owner = idx == 2 || idx == 3 ? "osc32kctrl" : "oscctrl";
            var src = Peer<IPP_ClockSources>(owner);
            return src == null ? 0 : PeriodFromHz(src.SourceHz(Src5x[idx]));
        }

        private readonly bool same5x;

        private PP_RegBlock Osc => Peer<PP_RegBlock>("oscctrl");

        private PP_RegBlock Osc32k => Peer<PP_RegBlock>("osc32kctrl");

        private ulong XoscHz() =>
            Osc != null && Osc.Field("XOSCCTRL", "ENABLE") != 0 ? xoscHz : 0;

        private ulong Osc48mHzNow()
        {
            if(Osc == null || Osc.Field("OSC48MCTRL", "ENABLE") == 0) return 0;
            return Osc48mHz / (Osc.Field("OSC48MDIV", "DIV") + 1);
        }

        private bool Osc32kEnabled() =>
            Osc32k != null && Osc32k.Field("OSC32K", "ENABLE") != 0 &&
            Osc32k.Field("OSC32K", "EN32K") != 0;

        private ulong Xosc32kHz() =>
            Osc32k != null && Osc32k.Field("XOSC32K", "ENABLE") != 0 &&
            Osc32k.Field("XOSC32K", "EN32K") != 0 ? xosc32kHz : 0;

        // DPLLCTRLB.REFCLK: XOSC32K, XOSC / (2 (DIV + 1)), or GCLK channel 0
        private ulong DpllRefHz()
        {
            var o = Osc;
            switch(o.Field("DPLLCTRLB", "REFCLK"))
            {
                case 0: return Xosc32kHz();
                case 1: return XoscHz() / (2 * (o.Field("DPLLCTRLB", "DIV") + 1));
                case 2: return (ulong)HzFromPeriod(ChannelPeriod(0));
                default: return 0;
            }
        }

        // fCK = fCKR * (LDR + 1 + LDRFRAC / 16) / 2^PRESC (DS 17.6.5)
        private ulong FdpllHz()
        {
            var o = Osc;
            if(o == null || o.Field("DPLLCTRLA", "ENABLE") == 0) return 0;
            var refHz = DpllRefHz();
            if(refHz == 0) return 0;
            var mul16 = 16UL * (o.Field("DPLLRATIO", "LDR") + 1) + o.Field("DPLLRATIO", "LDRFRAC");
            return (refHz * mul16 / 16) >> (int)o.Field("DPLLPRESC", "PRESC");
        }

        public void Subscribe(IPP_ClockUser user)
        {
            if(!users.Contains(user)) users.Add(user);
        }

        // Every clock may have a new rate: the users see to their counters
        public void ClockChanged()
        {
            if(notifying) return;
            notifying = true;
            try
            {
                UpdateCpuClock();                   // group tz
                foreach(var u in users.ToArray()) u.OnClocksChanged();
            }
            finally
            {
                notifying = false;
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "GENCTRL" && idx != Gen1)
            {
                var divMask = Mask("GENCTRL", "DIV");
                Set(r, idx, Get(r, idx) & (~divMask | (divMask & 0x00FF0000)));
            }
        }

        private readonly ulong xoscHz, xosc32kHz;
        private readonly List<string[]> standbyUsers = new List<string[]>();
        private bool inStandby, wfiHooked;
        private ulong keep = ulong.MaxValue;
        private readonly List<IPP_ClockUser> users = new List<IPP_ClockUser>();
        private bool notifying;
        private int depth;
    }
}
