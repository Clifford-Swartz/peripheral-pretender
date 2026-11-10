//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The PIC32CZ CA8x/CA9x (and PIC32CK SG/GC) clock tree and system blocks
// for Renode: a port of pp-qemu's hw/misc/mchp_pic32c.c (OSCCTRL 03718,
// OSC32KCTRL 03717, MCLK 04158, SUPC 03926, RSTC 03926, the stored blocks)
// and of its GCLK (hw/misc/mchp_clock.c, GCLK 03726 with the PIC32CZ or
// PIC32CK GENCTRL.SRC table):
//
//   crystals -> OSCCTRL    (XOSC, DFLL48M, PLL0, PIC32CZ: PLL1) ---+
//               OSC32KCTRL (XOSC32K, OSCULP32K) -------------------+->
//   GCLK generators (PP_Pic32cGclk) -> peripheral channels -> peripherals
//   GCLK generator 0 -> MCLK (/ CLKDIV0) -> the CPU clock, SysTick's
//
// As in pp-qemu: oscillators are ready as soon as they are enabled, the
// PLLs lock as soon as they have a reference, synchronization is instant,
// ONDEMAND is not modelled. The DFLL48M gives 48 MHz in open loop and MUL
// times its reference in closed loop. A PLL: FVCO = reference / REFDIV *
// FBDIV, output n = FVCO / POSTDIVn while OUTENn is set; output 0 passes
// the fractional divider: F / (2 * (INTDIV + REMDIV / 512)), or F when both
// are 0. MCLK: CLKDIV0 divides the CPU clock (0 as 1); the NVIC's SysTick
// runs at it (Renode's NVIC has one SysTick frequency). SUPC: an additional
// regulator is ready once enabled. RSTC: RCAUSE describes the reset it
// survives (SystemReset("WDT"); a reset nobody announced: EXT).
// Clock periods are in QEMU's Clock units (2^-32 ns), as PP_Gclk's.
// Loaded after PP_RegBlock.cs.
//

using System;
using System.Collections.Generic;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.IRQControllers;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The oscillator controllers' outputs by name, in Hz (0: stopped)
    public interface IPP_Pic32cSources : IPeripheral
    {
        ulong SourceHz(string name);
    }

    public static class PP_Pic32cClock
    {
        public static ulong PeriodFromHz(ulong hz) => hz == 0 ? 0 : (1000000000UL << 32) / hz;

        public static ulong HzFromPeriod(ulong period) =>
            period == 0 ? 0 : (ulong)Math.Round(1e9 * 4294967296.0 / period);
    }

    public class PP_Pic32cOscctrl : PP_RegBlock, IPP_Pic32cSources
    {
        public PP_Pic32cOscctrl(IMachine machine, string table, long size = 0x400,
            long xoscHz = 0, int dfllRef = -1, int pll0Ref = -1, int pll1Ref = -1,
            bool clockSource = false)
            : base(machine, table, size)
        {
            this.xoscHz = (ulong)xoscHz;
            refs = new[] { pll0Ref, pll1Ref };
            this.dfllRef = dfllRef;
        }

        private const ulong DfllHz = 48000000;

        private ulong RefHz(int channel)
        {
            var g = Peer<IPP_ClockTree>("gclk");
            return channel < 0 || g == null ? 0 : PP_Pic32cClock.HzFromPeriod(g.ChannelPeriod(channel));
        }

        private ulong XoscHz() => Field("XOSCCTRLA", "ENABLE") != 0 ? xoscHz : 0;

        private ulong DfllHzNow()
        {
            if(Field("DFLLCTRLA", "ENABLE") == 0) return 0;
            var mul = Field("DFLLMUL", "MUL");
            var refHz = RefHz(dfllRef);
            // Closed loop with a reference (USB clock recovery: open loop here)
            if(Field("DFLLCTRLB", "LOOPEN") != 0 && Field("DFLLCTRLB", "USBCRM") == 0 && refHz != 0 && mul != 0)
            {
                return refHz * mul;
            }
            return DfllHz;
        }

        private string P(int n, string reg) => $"PLL{n}{reg}";

        // The VCO of PLL @n: 0 until it is enabled and has a reference
        private ulong VcoHz(int n)
        {
            if(Find(P(n, "CTRL")) == null) return 0;
            var fbdiv = Field(P(n, "FBDIV"), "FBDIV");
            var refdiv = Field(P(n, "REFDIV"), "REFDIV");
            if(Field(P(n, "CTRL"), "ENABLE") == 0 || fbdiv == 0 || refdiv == 0) return 0;
            ulong refHz;
            switch(Field(P(n, "CTRL"), "REFSEL"))
            {
                case 0: refHz = RefHz(refs[n]); break;
                case 1: refHz = XoscHz(); break;
                case 2: refHz = DfllHzNow(); break;
                default: return 0;
            }
            return refHz * fbdiv / refdiv;
        }

        // Output @out of PLL @n: POSTDIVA holds outputs 0-3, POSTDIVB 4, 5
        private ulong PllOutHz(int n, int output)
        {
            var hz = VcoHz(n);
            uint post;
            if(output >= 4)
            {
                if(n != 0) return 0;            // PLL1 has POSTDIVA alone
                post = Value("PLL0POSTDIVB") >> (8 * (output - 4));
            }
            else
            {
                post = Value(P(n, "POSTDIVA")) >> (8 * output);
            }
            post &= 0xFF;
            if(hz == 0 || (post & 0x80) == 0 || (post & 0x3F) == 0) return 0;
            hz /= post & 0x3F;
            if(output != 0) return hz;
            var frac = $"FRACDIV{n}";
            // 2 * (INTDIV + REMDIV / 512) in 1/256 steps
            var scaled = (ulong)Field(frac, "INTDIV") * 512 + Field(frac, "REMDIV");
            return scaled != 0 ? hz * 256 / scaled : hz;
        }

        public ulong SourceHz(string name)
        {
            switch(name)
            {
                case "xosc": return XoscHz();
                case "dfll48m": return DfllHzNow();
            }
            if(name.Length == 6 && name.StartsWith("pll", StringComparison.Ordinal) && name[4] == '-')
            {
                return PllOutHz(name[3] - '0', name[5] - '0');
            }
            return 0;
        }

        private uint StatusNow()
        {
            uint status = 0;
            if(XoscHz() != 0) status |= Mask("STATUS", "XOSCRDY");
            if(DfllHzNow() != 0)
            {
                status |= Mask("STATUS", "DFLLRDY");
                if(Field("DFLLCTRLB", "LOOPEN") != 0) status |= Mask("STATUS", "DFLLLOCK");
            }
            for(var n = 0; n < 2; n++)
            {
                if(VcoHz(n) != 0) status |= Mask("STATUS", $"PLL{n}LOCK");
            }
            return status;
        }

        private void Compute()
        {
            var st = StatusNow();
            var rise = st & ~status;
            var flags = rise & (Mask("INTFLAG", "XOSCRDY") | Mask("INTFLAG", "DFLLRDY") | Mask("INTFLAG", "DFLLLOCK"));
            // PLLnLOCKR sits at bits 24 and 26, the STATUS bits at 24 and 25
            for(var n = 0; n < 2; n++)
            {
                if((rise & Mask("STATUS", $"PLL{n}LOCK")) != 0) flags |= Mask("INTFLAG", $"PLL{n}LOCKR");
            }
            if(flags != 0) SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
            status = st;
        }

        // A change of the clocks the GCLK takes from here
        private void Changed()
        {
            Compute();
            UpdateIrq();
            Peer<IPP_ClockTree>("gclk")?.ClockChanged();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            r.Name == "STATUS" ? StatusNow() : 0;      // SYNCBUSY: instant; DFLLDIFF: locked

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) => Changed();

        protected override void OnClockChange() => Compute();

        protected override void ResetHold() => status = StatusNow();

        protected override void ResetExit() => Changed();

        private readonly ulong xoscHz;
        private readonly int[] refs;
        private readonly int dfllRef;
        private uint status;
    }

    public class PP_Pic32cOsc32k : PP_RegBlock, IPP_Pic32cSources
    {
        public PP_Pic32cOsc32k(IMachine machine, string table, long size = 0x400,
            long xosc32kHz = 0, bool clockSource = false)
            : base(machine, table, size)
        {
            this.xosc32kHz = (ulong)xosc32kHz;
        }

        private const ulong Osc32kHz = 32768;

        protected override bool PorOnly => true;

        private bool XoscOn() => Field("XOSC32K", "ENABLE") != 0 && xosc32kHz != 0;

        public ulong SourceHz(string name)
        {
            var xosc = XoscOn() ? Osc32kHz : 0;
            switch(name)
            {
                case "osculp32k": return Osc32kHz;
                case "xosc32k": return xosc;
                case "rtc":
                    // CLKSELCTRL.RTCSEL, DS60001795H 22.7: ULP32K, ULP1K, XOSC32K, XOSC1K
                    ulong[] rtc = { Osc32kHz, Osc32kHz / 32, xosc, xosc / 32 };
                    return rtc[Field("CLKSELCTRL", "RTCSEL") & 3];
            }
            return 0;
        }

        private void Changed()
        {
            var st = XoscOn() ? Mask("STATUS", "XOSC32KRDY") : 0;
            if((st & ~status) != 0) SetReg32("INTFLAG", Reg32("INTFLAG") | (st & ~status));
            status = st;
            UpdateIrq();
            Peer<IPP_ClockTree>("gclk")?.ClockChanged();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            XoscOn() ? Mask("STATUS", "XOSC32KRDY") : 0;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) => Changed();

        protected override void ResetExit() => Changed();

        private readonly ulong xosc32kHz;
        private uint status;
    }

    // GCLK 03726 (pp-qemu's mchp-gclk with src-family PIC32CZ or PIC32CK)
    public class PP_Pic32cGclk : PP_RegBlock, IPP_ClockTree
    {
        public PP_Pic32cGclk(IMachine machine, string table, long size = 0x400,
            string family = "pic32cz")
            : base(machine, table, size)
        {
            srcMap = family == "pic32ck" ? SrcPic32ck : SrcPic32cz;
        }

        private const int Gen1 = 1, SrcGen1 = -2;
        // The GCLK's source inputs (pp-qemu's mchp_gclk_src_names, in order)
        private static readonly string[] SrcNames =
        {
            "xosc", "gclk-in", "osculp32k", "osc32k", "xosc32k", "osc48m",
            "fdpll96m", "xosc0", "xosc1", "dfll48m", "dpll0", "dpll1", "osc16m",
            "pll0-0", "pll0-1", "pll0-2", "pll0-3", "pll0-4", "pll0-5",
            "pll1-0", "pll1-1", "pll1-2", "pll1-3", "dfllulp",
        };
        // PIC32CK (DS60001795 Table 20-8), PIC32CZ (DFP: GCLK_GENCTRL_SRC_*_Val)
        private static readonly int[] SrcPic32ck = { 0, 1, SrcGen1, 2, 4, 9, 13, 14, 15, 16, 17, 18 };
        private static readonly int[] SrcPic32cz = { 0, 1, SrcGen1, 2, 4, 9, 13, 14, 15, 16, 19, 20, 21, 22 };

        private ulong SourcePeriod(int idx)
        {
            if(idx < 0 || idx >= SrcNames.Length) return 0;
            var name = SrcNames[idx];
            var owner = name == "osculp32k" || name == "xosc32k" ? "osc32kctrl" : "oscctrl";
            var src = Peer<IPP_Pic32cSources>(owner);
            return src == null ? 0 : PP_Pic32cClock.PeriodFromHz(src.SourceHz(name));
        }

        // Generator @n's period: its source's times the divider
        private ulong GenPeriod(int n, ulong gen1)
        {
            if(Field("GENCTRL", "GENEN", n) == 0) return 0;
            var src = (int)Field("GENCTRL", "SRC", n);
            var div = Field("GENCTRL", "DIV", n);
            var idx = src < srcMap.Length ? srcMap[src] : -1;
            var period = idx == SrcGen1 ? (n == Gen1 ? 0 : gen1) : SourcePeriod(idx);
            if(Field("GENCTRL", "DIVSEL", n) != 0)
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
            if(depth > 2) return 0;             // a loop through a PLL's reference
            depth++;
            try
            {
                var gen1 = n == Gen1 ? 0 : GenPeriod(Gen1, 0);
                return GenPeriod(n, gen1);
            }
            finally
            {
                depth--;
            }
        }

        public ulong ChannelPeriod(int m)
        {
            if(m < 0 || Field("PCHCTRL", "CHEN", m) == 0) return 0;
            return GeneratorPeriod((int)Field("PCHCTRL", "GEN", m));
        }

        public ulong RtcPeriod()
        {
            var o = Peer<IPP_Pic32cSources>("osc32kctrl");
            return o == null ? 0 : PP_Pic32cClock.PeriodFromHz(o.SourceHz("rtc"));
        }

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
                foreach(var u in users.ToArray()) u.OnClocksChanged();
                // The oscillator controllers take references from channels
                foreach(var n in new[] { "oscctrl", "mclk" })
                {
                    if(Peer<IPeripheral>(n) is IPP_ClockUser u && !users.Contains(u)) u.OnClocksChanged();
                }
            }
            finally
            {
                notifying = false;
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) => 0;   // SYNCBUSY

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "GENCTRL" && idx != Gen1)
            {
                // Only generator 1 has 16 DIV bits, the others 8
                var divMask = Mask("GENCTRL", "DIV");
                Set(r, idx, Get(r, idx) & (~divMask | (divMask & 0x00FF0000)));
            }
            else if(r.Name == "PCHCTRL" && (oldValue & Mask("PCHCTRL", "WRTLOCK")) != 0)
            {
                Set(r, idx, oldValue);      // locked
            }
            ClockChanged();
        }

        protected override void ResetExit() => ClockChanged();

        private readonly int[] srcMap;
        private readonly List<IPP_ClockUser> users = new List<IPP_ClockUser>();
        private bool notifying;
        private int depth;
    }

    public class PP_Pic32cMclk : PP_RegBlock
    {
        public PP_Pic32cMclk(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        // The CPU clock: generator 0 / CLKDIV0; SysTick runs at it
        public ulong CpuHz()
        {
            var g = Peer<IPP_ClockTree>("gclk") as PP_Pic32cGclk;
            var div = Value("CLKDIV", 0) & 0xFF;
            return g == null ? 0 : PP_Pic32cClock.HzFromPeriod(g.GeneratorPeriod(0)) / Math.Max(div, 1);
        }

        private void Update()
        {
            var hz = CpuHz();
            var nvic = Peer<IPeripheral>("nvic") as NVIC;
            if(nvic != null && hz != 0 && nvic.Frequency != hz) nvic.Frequency = hz;
        }

        // DIV takes powers of two up to 128; CKRDY sets again
        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var div = Get(r, idx) & 0xFF;
            if(div > 128 || (div & (div - 1)) != 0 || div == 0) Set(r, idx, oldValue);
            SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "CKRDY"));
            Update();
        }

        protected override void OnClockChange() => Update();

        protected override void ResetExit() => Update();
    }

    public class PP_Pic32cSupc : PP_RegBlock
    {
        public PP_Pic32cSupc(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        // AVREGEN bit n enables additional regulator n: ADDVREGRDYn
        private uint Ready() => Field("VREGCTRL", "AVREGEN") << (int)Ctz(Mask("STATUS", "ADDVREGRDY0"));

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            r.Name == "STATUS" ? Ready() : 0;          // SYNCBUSY: instant

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            SetReg32("INTFLAG", Reg32("INTFLAG") | Ready());
            UpdateIrq();
        }
    }

    public class PP_Pic32cRstc : PP_RegBlock, IPP_ResetController
    {
        public PP_Pic32cRstc(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        public void SystemReset(string reason)
        {
            cause = Mask("RCAUSE", reason);
            machine.RequestReset();
        }

        protected override void ResetHold()
        {
            Poke(0, 2, cause ?? Mask("RCAUSE", "POR"));
            // A later reset that no source announced came from the reset pin
            cause = Mask("RCAUSE", "EXT");
        }

        private uint? cause;
    }

    // The settings of blocks with no behaviour here: store and read back
    // (pp-qemu's TYPE_MCHP_PIC32C_STORED: PM, DSU)
    public class PP_Pic32cStored : PP_RegBlock
    {
        public PP_Pic32cStored(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }
    }
}
