//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The system controllers of the PIC32C generation for Renode: the PIC32CK
// SG/GC, the PIC32CZ CA8x/CA9x and the PIC32CM SG00/GC00. OSCCTRL 03718,
// OSC32KCTRL 03717, MCLK 04158, SUPC 03926, RSTC 03926, CMCC 03708 and the
// blocks that only store (PP_Stored), a port of pp-qemu's
// hw/misc/mchp_pic32c.c (DS60001795, DS60001749). Their GCLK (03726, 03588)
// is PP_Gclk with the family's GENCTRL.SRC numbering:
//
//   crystals -> OSCCTRL    (XOSC, DFLL48M, PLL0, PIC32CZ: PLL1) ---+
//               OSC32KCTRL (XOSC32K, OSCULP32K) -------------------+->
//   GCLK generators (PP_Gclk, sources by name) -> channels -> peripherals
//   GCLK generator 0 -> MCLK (/ CLKDIV0.DIV) -> the CPU clock (SysTick)
//
// Oscillators are ready as soon as they are enabled, the PLLs lock as soon
// as they have a reference, synchronization is instant; ONDEMAND is not
// modelled. The DFLL48M gives 48 MHz in open loop, MUL times its reference
// in closed loop (USB clock recovery: open loop). A PLL: FVCO = reference /
// REFDIV * FBDIV, output n = FVCO / POSTDIVn while OUTENn; output 0 through
// the fractional divider: F / (2 * (INTDIV + REMDIV / 512)), F itself when
// both are 0. MCLK: DIV takes powers of two up to 128 (another value is
// ignored), CKRDY sets again; CLKDIV0 divides the CPU clock (0 as 1), which
// SysTick counts (Renode's NVIC frequency); CLKMSK and the other dividers
// are stored. SUPC: no supply; an additional regulator is ready once
// enabled. RSTC: RCAUSE POR at power-on, EXT after a reset no source
// announced. CMCC: no cache, SR.CSTS follows CTRL.CEN.
//
// (Until the 2026-11-10 cleanup two ports of the same pp-qemu file lived
// here: group tz's PP_Pic32ck* for the PIC32CK and group sam7's PP_Pic32c*
// with its own GCLK for the PIC32CZ. This is tz's, which runs on PP_Gclk,
// with sam7's MCLK: the CPU clock is MCLK's, as on every other chip.)
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pic32cOscctrl : PP_RegBlock, IPP_ClockSources
    {
        public PP_Pic32cOscctrl(IMachine machine, string table, long size = 0x400,
            long xoscHz = 0, int dfllRefChannel = -1, int pll0RefChannel = -1,
            int pll1RefChannel = -1, bool clockSource = true)
            : base(machine, table, size, -1, clockSource)
        {
            this.xoscHz = (ulong)xoscHz;
            dfllRef = dfllRefChannel;
            pllRef = new[] { pll0RefChannel, pll1RefChannel };
            status = Status();
        }

        private const ulong DfllHz = 48000000;

        // A GCLK channel's frequency (the references), 0 stopped
        private ulong RefHz(int channel)
        {
            if(channel < 0 || depth > 2) return 0;
            depth++;
            try
            {
                var c = Clocks;
                return c == null ? 0 : PP_Clocks.HzFromPeriod(c.ChannelPeriod(channel));
            }
            finally
            {
                depth--;
            }
        }

        private ulong XoscHz() => Field("XOSCCTRLA", "ENABLE") != 0 ? xoscHz : 0;

        private ulong DfllHzNow()
        {
            if(Field("DFLLCTRLA", "ENABLE") == 0) return 0;
            var mul = Field("DFLLMUL", "MUL");
            if(Field("DFLLCTRLB", "LOOPEN") != 0 && Field("DFLLCTRLB", "USBCRM") == 0 && mul != 0)
            {
                var r = RefHz(dfllRef);
                if(r != 0) return r * mul;
            }
            return DfllHz;
        }

        private bool HasPll(int n) => Find($"PLL{n}CTRL") != null;

        // The VCO of PLL @n: 0 until it is enabled and has a reference
        private ulong VcoHz(int n)
        {
            if(!HasPll(n)) return 0;
            var fbdiv = Field($"PLL{n}FBDIV", "FBDIV");
            var refdiv = Field($"PLL{n}REFDIV", "REFDIV");
            if(Field($"PLL{n}CTRL", "ENABLE") == 0 || fbdiv == 0 || refdiv == 0) return 0;
            ulong r;
            switch(Field($"PLL{n}CTRL", "REFSEL"))
            {
                case 0: r = RefHz(pllRef[n]); break;
                case 1: r = XoscHz(); break;
                case 2: r = DfllHzNow(); break;
                default: return 0;
            }
            return r * fbdiv / refdiv;
        }

        // Output @o of PLL @n: POSTDIVA holds outputs 0-3, POSTDIVB 4 and 5
        private ulong PllOutHz(int n, int o)
        {
            var hz = VcoHz(n);
            uint post;
            if(o >= 4)
            {
                if(n != 0) return 0;               // PLL1 has POSTDIVA alone
                post = Value("PLL0POSTDIVB") >> (8 * (o - 4));
            }
            else
            {
                post = Value($"PLL{n}POSTDIVA") >> (8 * o);
            }
            post &= 0xFF;
            if(hz == 0 || (post & 0x80) == 0 || (post & 0x3F) == 0) return 0;
            hz /= post & 0x3F;
            if(o != 0) return hz;
            // 2 * (INTDIV + REMDIV / 512) in 1/256 steps
            var scaled = (ulong)Field($"FRACDIV{n}", "INTDIV") * 512 + Field($"FRACDIV{n}", "REMDIV");
            return scaled != 0 ? hz * 256 / scaled : hz;
        }

        // "xosc", "dfll48m", "pll<n>-<output>"
        public ulong SourceHz(string name)
        {
            if(name == "xosc") return XoscHz();
            if(name == "dfll48m") return DfllHzNow();
            if(name.Length == 6 && name.StartsWith("pll", StringComparison.Ordinal) && name[4] == '-')
            {
                return PllOutHz(name[3] - '0', name[5] - '0');
            }
            return 0;
        }

        // STATUS.PLLnLOCK, bits 24 and 25 (pp-qemu's merged constants; the
        // PIC32CK ATDF names no field there)
        private uint PllLock(int n)
        {
            var m = Mask("STATUS", $"PLL{n}LOCK");
            return m != 0 ? m : HasPll(n) ? 1u << (24 + n) : 0;
        }

        private uint Status()
        {
            uint s = 0;
            if(XoscHz() != 0) s |= Mask("STATUS", "XOSCRDY");
            if(DfllHzNow() != 0)
            {
                s |= Mask("STATUS", "DFLLRDY");
                if(Field("DFLLCTRLB", "LOOPEN") != 0) s |= Mask("STATUS", "DFLLLOCK");
            }
            for(var n = 0; n < 2; n++)
            {
                if(VcoHz(n) != 0) s |= PllLock(n);
            }
            return s;
        }

        private void Update()
        {
            if(busy) return;
            busy = true;
            try
            {
                var now = Status();
                var rise = now & ~status;
                var flags = rise & (Mask("INTFLAG", "XOSCRDY") | Mask("INTFLAG", "DFLLRDY") | Mask("INTFLAG", "DFLLLOCK"));
                // PLLnLOCKR sits elsewhere in INTFLAG than PLLnLOCK in STATUS
                for(var n = 0; n < 2; n++)
                {
                    if((rise & PllLock(n)) != 0) flags |= Mask("INTFLAG", $"PLL{n}LOCKR");
                }
                if(flags != 0) SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
                status = now;
                UpdateIrq();
            }
            finally
            {
                busy = false;
            }
        }

        // STATUS computed; SYNCBUSY instant, DFLLDIFF: locked
        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            r.Name == "STATUS" ? Status() : 0;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) => Update();

        protected override void OnClockChange() => Update();

        // (the base constructor runs it before this one's fields are set)
        protected override void ResetHold()
        {
            if(pllRef != null) status = Status();
        }

        protected override void ResetExit() => Update();

        private readonly ulong xoscHz;
        private readonly int dfllRef;
        private readonly int[] pllRef;
        private uint status;
        private bool busy;
        private int depth;
    }

    public class PP_Pic32cOsc32kctrl : PP_RegBlock, IPP_ClockSources
    {
        public PP_Pic32cOsc32kctrl(IMachine machine, string table, long size = 0x400,
            long xosc32kHz = 0, bool clockSource = true)
            : base(machine, table, size, -1, clockSource)
        {
            this.xosc32kHz = (ulong)xosc32kHz;
        }

        private const ulong Osc32kHz = 32768;

        private bool XoscOn() => Field("XOSC32K", "ENABLE") != 0 && xosc32kHz != 0;

        // "osculp32k", "xosc32k", and "rtc": CLK_RTC_OSC
        public ulong SourceHz(string name)
        {
            switch(name)
            {
                case "osculp32k": return Osc32kHz;
                case "xosc32k": return XoscOn() ? Osc32kHz : 0;
                // CLKSELCTRL.RTCSEL (DS60001795H 22.7): ULP32K, ULP1K, XOSC32K, XOSC1K
                case "rtc":
                    var x = XoscOn() ? Osc32kHz : 0;
                    switch(Field("CLKSELCTRL", "RTCSEL") & 3)
                    {
                        case 0: return Osc32kHz;
                        case 1: return Osc32kHz / 32;
                        case 2: return x;
                        default: return x / 32;
                    }
                default: return 0;
            }
        }

        protected override bool PorOnly => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            XoscOn() ? Mask("STATUS", "XOSC32KRDY") : 0;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) => Update();

        protected override void ResetExit() => Update();

        private void Update()
        {
            var now = XoscOn() ? Mask("STATUS", "XOSC32KRDY") : 0;
            if((now & ~status) != 0) SetReg32("INTFLAG", Reg32("INTFLAG") | (now & ~status));
            status = now;
            UpdateIrq();
        }

        private readonly ulong xosc32kHz;
        private uint status;
    }

    public class PP_Pic32cMclk : PP_RegBlock
    {
        public PP_Pic32cMclk(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        // The CPU clock: generator 0 / CLKDIV0.DIV (0 as 1); SysTick runs at it
        private void Update()
        {
            var g = Clocks;
            if(g == null) return;
            var div = Math.Max(Field("CLKDIV", "DIV", 0), 1u);
            SetCpuClock(PP_Clocks.HzFromPeriod(g.GeneratorPeriod(0)) / div);
        }

        // DIV takes powers of two up to 128; CKRDY sets again
        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name != "CLKDIV") return;
            var div = Field("CLKDIV", "DIV", idx);
            if(div == 0 || (div & (div - 1)) != 0 || div > 128) Set(r, idx, oldValue);
            SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "CKRDY"));
            UpdateIrq();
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

        // STATUS computed; SYNCBUSY: instant
        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            r.Name == "STATUS" ? Ready() : 0;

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
            SetReg32("RCAUSE", cause ?? Mask("RCAUSE", "POR"));
            // A later reset that no source announced came from the reset pin
            cause = Mask("RCAUSE", "EXT");
        }

        private uint? cause;
    }

    public class PP_Pic32cCmcc : PP_RegBlock
    {
        public PP_Pic32cCmcc(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            Field("CTRL", "CEN") != 0 ? Mask("SR", "CSTS") : 0;
    }

    // A block with no behaviour on either engine: it stores its settings
    // (pp-qemu's TYPE_MCHP_PIC32C_STORED, which logs no writes: PM, DSU)
    public class PP_Stored : PP_RegBlock
    {
        public PP_Stored(IMachine machine, string table, long size = 0x400, int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
        }
    }
}
