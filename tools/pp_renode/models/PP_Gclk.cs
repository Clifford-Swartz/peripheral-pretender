//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// GCLK (U2122, and the PIC32C generation's 03726 and 03588) for Renode: a
// port of the GCLK of pp-qemu's hw/misc/mchp_clock.c (DS60001632H chapter
// 14). Models ask it for the period of their peripheral channel
// (ChannelPeriod), in QEMU's Clock units (2^-32 ns), computed as pp-qemu
// computes it so that every division stays exact:
//
//   crystals -> OSCCTRL    (by family: XOSC, OSC48M, OSC16M, DFLL48M, ...) --+
//               OSC32KCTRL (XOSC32K, OSC32K, OSCULP32K) ----------------------+
//     -> generators (GENCTRL.SRC by name) -> channels (PCHCTRL)
//
// The oscillator controllers give their outputs' frequencies by name
// (IPP_ClockSources): the 32 kHz ones and CLK_RTC_OSC ("rtc") the
// OSC32KCTRL, the others the OSCCTRL. @sources names GENCTRL.SRC's sources
// in SRC order per family (pp-qemu's mchp_gclk_src_*[]; "gen1" is
// GCLK_GEN1, "-" reserved); empty, the PIC32CM JH/MC numbering (DS60001632H
// Table 14-4). Generators other than 1 keep 8 DIV bits (DS Table 14-3). A
// PCHCTRL with WRTLOCK ignores writes, as pp-qemu has it (the data sheet
// also locks the channel's generator until a power reset; neither engine
// models that). Synchronization is instant.
//
// Standby (PM.SLEEPCFG = STANDBY at a WFI), as PIC32CM MC00 silicon showed it
// (firmware/hello APP=sleepprobe, sleepprobe2; pp-qemu's SoC): a channel
// keeps running only while one of its peripherals asks for it, an enabled
// one with RUNSTDBY; channels with no instance that has a RUNSTDBY bit keep
// running. @standby lists them: "channel:instance:offset:size:RUNSTDBY
// mask:ENABLE mask", offset -1 for an instance without RUNSTDBY. @family
// "same5x": the SAM D5x/E5x's hibernate, backup and off stop what standby
// stops. @deepSleep: the SAM L2x's backup and off (below). Not here: the CPU
// clock, which is the MCLK's (it follows generator 0: ClockChanged() tells
// it, as every other user).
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
            string standby = "", string sources = "", string family = "",
            bool deepSleep = false)
            : base(machine, table, size)
        {
            same5x = family == "same5x";
            if(sources != "") srcNames = sources.Split(',');
            this.deepSleep = deepSleep;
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
            ClockChanged();
        }

        // The CPU's WFI: halted (@asleep) or woken up
        private void OnWfi(bool asleep)
        {
            var pm = Peer<PP_RegBlock>("pm");
            var mode = pm?.Field("SLEEPCFG", "SLEEPMODE") ?? 0;
            if(DeepSleep(asleep, pm, mode)) return;
            var stby = asleep && pm != null && mode == pm.EnumOf("SLEEPCFG", "SLEEPMODE", "STANDBY");
            // SAM D5x/E5x: hibernate, backup and off stop what standby stops
            if(same5x && asleep && pm != null && mode >= 5 && mode <= 7) stby = true;
            Standby(stby);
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

        // The sleeps past standby on the SAM L2x (@deepSleep; pp-qemu's
        // pic32cm_deep_sleep()): backup and off stop what standby stops (the
        // RTC, without a GCLK, runs on); whatever wakes the CPU from backup
        // leaves by a backup reset. Off leaves by a reset only, reported as a
        // power-on: the CPU stays halted until then. What the power domains
        // lose is not modelled: SRAM stays.
        private bool DeepSleep(bool asleep, PP_RegBlock pm, uint mode)
        {
            var rstc = Peer<IPeripheral>("rstc") as IPP_SleepExit;
            if(!deepSleep || pm == null || rstc == null) return false;
            if(!asleep && deepSleeping)
            {
                if(offMode)
                {
                    foreach(var cpu in machine.SystemBus.GetCPUs())
                    {
                        if(cpu is TranslationCPU t) t.IsHalted = true;
                    }
                    return true;
                }
                deepSleeping = false;
                Standby(false);
                rstc.BackupExit();
                return true;
            }
            if(!asleep) return false;
            if(mode == pm.EnumOf("SLEEPCFG", "SLEEPMODE", "BACKUP")) rstc.ArmSleepExit(null, 0);
            else if(mode == pm.EnumOf("SLEEPCFG", "SLEEPMODE", "OFF"))
            {
                rstc.ArmSleepExit("POR", 0);
                offMode = true;
            }
            else return false;
            deepSleeping = true;
            Standby(true);
            return true;
        }

        private void Standby(bool stby)
        {
            if(stby == inStandby) return;
            inStandby = stby;
            keep = stby ? StandbyChannels() : ulong.MaxValue;
            ClockChanged();
        }

        protected override void ResetHold()
        {
            if(deepSleeping || offMode)
            {
                foreach(var cpu in machine.SystemBus.GetCPUs())
                {
                    if(cpu is TranslationCPU t) t.IsHalted = false;
                }
            }
            deepSleeping = offMode = false;
            inStandby = false;
            keep = ulong.MaxValue;
        }

        // Peripheral channel @m's period (PCHCTRLm), 0 when it does not run
        public ulong ChannelPeriod(int m)
        {
            if(depth > 2) return 0;                 // a loop through a PLL's reference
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

        // CLK_RTC_OSC, the OSC32KCTRL's
        public ulong RtcPeriod()
        {
            var o = Peer<IPP_ClockSources>("osc32kctrl");
            return o == null ? 0 : PP_Clocks.PeriodFromHz(o.SourceHz("rtc"));
        }

        public ulong GeneratorPeriod(int n)
        {
            var gen1 = n == Gen1 ? 0 : GenPeriod(Gen1, 0);
            return GenPeriod(n, gen1);
        }

        private const int Gen1 = 1;
        // GENCTRL.SRC to source (PIC32CM JH/MC, DS60001632H Table 14-4):
        // XOSC, GCLK_IN, GCLK_GEN1, OSCULP32K, OSC32K, XOSC32K, OSC48M, FDPLL96M
        private readonly string[] srcNames =
            { "xosc", "gclk-in", "gen1", "osculp32k", "osc32k", "xosc32k", "osc48m", "fdpll96m" };

        // Generator @n's period: its source's times the divider
        private ulong GenPeriod(int n, ulong gen1)
        {
            if(Field("GENCTRL", "GENEN", n) == 0) return 0;
            var src = (int)Field("GENCTRL", "SRC", n);
            var div = Field("GENCTRL", "DIV", n);
            var name = src < srcNames.Length ? srcNames[src] : "-";
            var period = name == "gen1" ? (n == Gen1 ? 0 : gen1) : SourcePeriod(name);
            if(Field("GENCTRL", "DIVSEL", n) != 0)
            {
                if(div + 1 >= 64 || (period >> (int)(63 - div)) != 0) return 0;
                return period << (int)(div + 1);
            }
            var mul = (ulong)(div > 1 ? div : 1);
            if(period != 0 && mul > ulong.MaxValue / period) return 0;
            return period * mul;
        }

        // A source's period by name, from the controller that has it
        private ulong SourcePeriod(string name)
        {
            switch(name)
            {
                case "gclk-in": case "-": case "": return 0;     // GCLK_IN, reserved
            }
            var owner = name == "osculp32k" || name == "osc32k" || name == "xosc32k" ? "osc32kctrl" : "oscctrl";
            var o = Peer<IPP_ClockSources>(owner);
            return o == null ? 0 : PP_Clocks.PeriodFromHz(o.SourceHz(name));
        }

        public void Subscribe(IPP_ClockUser user)
        {
            if(!users.Contains(user)) users.Add(user);
        }

        // Every clock may have a new rate: the users see to their counters
        public void ClockChanged()
        {
            if(notifying) return;
            // MCLK follows generator 0 from the start
            if(!mclkSubscribed && Peer<PP_RegBlock>("mclk") is IPP_ClockUser mclk)
            {
                mclkSubscribed = true;
                Subscribe(mclk);
            }
            notifying = true;
            try
            {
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
            else if(r.Name == "PCHCTRL" && (oldValue & Mask("PCHCTRL", "WRTLOCK")) != 0)
            {
                Set(r, idx, oldValue);      // locked: the write is ignored
            }
        }

        private readonly bool same5x, deepSleep;
        private bool deepSleeping, offMode;
        private readonly List<string[]> standbyUsers = new List<string[]>();
        private bool inStandby, wfiHooked;
        private ulong keep = ulong.MaxValue;
        private readonly List<IPP_ClockUser> users = new List<IPP_ClockUser>();
        private bool notifying;
        private bool mclkSubscribed;
        private int depth;
    }
}
