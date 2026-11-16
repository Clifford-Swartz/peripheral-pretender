//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PMC (44006: SAM E7x/V7x, PIC32CZ CA70; 11116: SAM G55) for Renode: a port
// of pp-qemu's hw/misc/mchp_sam_pmc.c (DS60001527J 30 and 31; Atmel-11289F
// 17 and 18). The Main RC (4, 8, 12 MHz; G55 8, 16, 24) or the main crystal
// (@xoscHz; 0: none on the board, it never gets ready) behind MAINCK, PLLA
// (G55: PLLA and PLLB multiplying SLCK), the UTMI PLL's 480 MHz, the host
// clock path (PMC_MCKR CSS, PRES, MDIV; the G55 has no MDIV), the
// programmable clocks and the peripheral clock gates (PMC_PCSR0/1, PMC_PCR).
// Oscillators and PLLs are ready at once. SLCK is the 32 kHz RC until SUPC
// moves it to the 32.768 kHz crystal (SlowXtal, @xosc32kHz).
//
// Models ask Hz() and PeripheralClock() (IPP_SamPmc); every change is told
// to the IPP_SamClockUser peripherals, before and after. The NVIC's SysTick
// runs at HCLK. Renode's NVIC ignores SYST_CSR.CLKSOURCE: firmware that
// picks the external reference (HCLK / 2, G55 MCK / 8: pp-qemu's
// "systick" clock) sees SysTick run 2 (G55: 8) times too fast; a sysbus
// write hook on the NVIC does not see the CPU's stores, so this is left
// as Renode's limit.
// Not modelled (as in pp-qemu): the clock failure detector, the 32 kHz
// monitor, Wait mode, write protection (PMC_WPMR just stores).
//

using System;
using System.Collections.Generic;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.IRQControllers;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_SamPmc : PP_SamBlock, IPP_SamPmc
    {
        public PP_SamPmc(IMachine machine, string table, long size = 0x400,
            int pid = -1, long xoscHz = 0, long xosc32kHz = 0, bool g55 = false)
            : base(machine, table, size)
        {
            this.xoscHz = (ulong)xoscHz;
            this.xosc32kHz = (ulong)xosc32kHz;
            this.g55 = g55;
            UpdateSr();
        }

        private const ulong SlckRcHz = 32000;         // ATDF CHIP_FREQ_SLCK_RC
        private const ulong UpllFixedHz = 480000000;       // DS 30.7
        private const uint MorKey = 0x37;             // DS 31.20.8
        private const uint SrFixed = 0x01000000;      // bit 24 of the reset value
        private const int Pids = 128;
        private const uint G55Lockb = 1u << 2;

        // -- IPP_SamPmc ----------------------------------------------------------

        public ulong Hz(string clock)
        {
            switch(clock)
            {
                case "slck": return cSlck;
                case "mainck": return cMain;
                case "hclk": return cHclk;
                case "mck": return cMck;
                case "systick": return g55 ? cMck / 8 : cHclk / 2;
            }
            if(clock.Length == 4 && clock.StartsWith("pck", StringComparison.Ordinal) &&
               clock[3] >= '0' && clock[3] <= '7')
            {
                return cPck[clock[3] - '0'];
            }
            return 0;
        }

        public bool PeripheralClock(int id)
        {
            if(id < 0 || id >= Pids) return false;
            // PMC_PCSR0 at 0x18, PMC_PCSR1 at 0x108 (DS 31.20)
            if(id < 64) return ((Peek(id < 32 ? 0x18 : 0x108, 4) >> (id % 32)) & 1) != 0;
            return (pcr[id] & Mask("PMC_PCR", "EN")) != 0;
        }

        // SUPC_CR.XTALSEL: SLCK from the 32.768 kHz crystal, for good
        public void SlowXtal()
        {
            Notify(true);
            slowXtal = true;
            UpdateSr();
            Notify(false);
            UpdateIrq();
        }

        // -- the clock tree ------------------------------------------------------

        private uint F(string reg, string field) => Field(reg, field);

        private bool Bit(string reg, string field) => (Reg32(reg) & Mask(reg, field)) != 0;

        private ulong SlckHz() => slowXtal ? xosc32kHz : SlckRcHz;

        private bool XtalReady() =>
            (Bit("CKGR_MOR", "MOSCXTEN") || Bit("CKGR_MOR", "MOSCXTBY")) && xoscHz != 0;

        private ulong RcHz()
        {
            var f = F("CKGR_MOR", "MOSCRCF");
            if(!Bit("CKGR_MOR", "MOSCRCEN") || f >= 3) return 0;
            return (g55 ? new ulong[] { 8, 16, 24 } : new ulong[] { 4, 8, 12 })[f] * 1000000;
        }

        private ulong MainHz()
        {
            if(Bit("CKGR_MOR", "MOSCSEL")) return XtalReady() ? xoscHz : 0;
            return RcHz();
        }

        // PLLACK: MAINCK / DIVA * (MULA + 1); G55: SLCK * (MULA + 1), PLLAEN
        private ulong PllaHz()
        {
            if(g55)
            {
                return F("CKGR_PLLAR", "PLLAEN") != 0 && F("CKGR_PLLAR", "MULA") != 0
                    ? SlckHz() * (F("CKGR_PLLAR", "MULA") + 1) : 0;
            }
            var mula = F("CKGR_PLLAR", "MULA");
            var diva = F("CKGR_PLLAR", "DIVA");
            return mula != 0 && diva != 0 ? MainHz() / diva * (mula + 1) : 0;
        }

        private ulong G55PllbHz()
        {
            return F("CKGR_PLLBR", "PLLBEN") != 0 && F("CKGR_PLLBR", "MULB") != 0
                ? SlckHz() * (F("CKGR_PLLBR", "MULB") + 1) : 0;
        }

        private bool UpllOn() => !g55 && Bit("CKGR_UCKR", "UPLLEN");

        private ulong UpllHz()
        {
            var hz = UpllOn() ? UpllFixedHz : 0;
            if(Bit("PMC_MCKR", "UPLLDIV2")) hz /= 2;
            return hz;
        }

        // PMC_MCKR.CSS, PMC_PCKx.CSS: 3 is UPLLCKDIV, on a G55 PLLBCK
        private ulong SourceHz(uint css)
        {
            switch(css)
            {
                case 0: return SlckHz();
                case 1: return MainHz();
                case 2: return PllaHz() >> (g55 && Bit("PMC_MCKR", "PLLADIV2") ? 1 : 0);
                case 3:
                    if(g55) return G55PllbHz() >> (Bit("PMC_MCKR", "PLLBDIV2") ? 1 : 0);
                    return UpllHz();
            }
            return 0;
        }

        // FCLK, and HCLK with it
        private ulong FclkHz()
        {
            ulong[] pres = { 1, 2, 4, 8, 16, 32, 64, 3 };
            return SourceHz(F("PMC_MCKR", "CSS")) / pres[F("PMC_MCKR", "PRES") & 7];
        }

        private ulong MckHzOwn()
        {
            if(g55) return FclkHz();
            ulong[] mdiv = { 1, 2, 4, 3 };
            return FclkHz() / mdiv[F("PMC_MCKR", "MDIV") & 3];
        }

        // PMC_PCKx.CSS: 0 SLCK, 1 MAINCK, 2 PLLACK, 3 UPLLCKDIV, 4 MCK
        private ulong PckHz(int n)
        {
            if(((Reg32("PMC_SCSR") >> (8 + n)) & 1) == 0) return 0;
            var pck = Value("PMC_PCK", n);
            var css = pck & Mask("PMC_PCK", "CSS");
            var pres = (pck & Mask("PMC_PCK", "PRES")) >> (int)Ctz(Mask("PMC_PCK", "PRES"));
            var hz = css == 4 ? MckHzOwn() : SourceHz(css);
            return hz / (pres + 1);
        }

        // The clocks the models ask for, computed at each change
        private void Recalc()
        {
            cSlck = SlckHz();
            cMain = MainHz();
            cHclk = FclkHz();
            cMck = MckHzOwn();
            for(var n = 0; n < 8; n++) cPck[n] = PckHz(n);
        }

        // PMC_SR from the clock tree (DS 31.20.16)
        private void UpdateSr()
        {
            Recalc();
            uint sr = g55 ? 0 : SrFixed;
            if(XtalReady()) sr |= Mask("PMC_SR", "MOSCXTS");
            if(PllaHz() != 0) sr |= Mask("PMC_SR", "LOCKA");
            if(MckHzOwn() != 0) sr |= Mask("PMC_SR", "MCKRDY");
            if(UpllOn()) sr |= Mask("PMC_SR", "LOCKU");
            if(g55 && G55PllbHz() != 0) sr |= G55Lockb;
            if(slowXtal) sr |= Mask("PMC_SR", "OSCSELS");
            if(Bit("CKGR_MOR", "MOSCRCEN")) sr |= Mask("PMC_SR", "MOSCRCS");
            if(MainHz() != 0) sr |= Mask("PMC_SR", "MOSCSELS");
            for(var n = 0; n < 8; n++)
            {
                if(PckHz(n) != 0) sr |= 1u << (8 + n);
            }
            SetReg32("PMC_SR", sr);
        }

        // The users of the clocks, told before and after a change; SysTick
        // follows HCLK
        private void Notify(bool pre)
        {
            if(!pre)
            {
                var nvic = Peer<IPeripheral>("nvic") as NVIC;
                var hclk = FclkHz();
                if(nvic != null && hclk != 0 && nvic.Frequency != hclk) nvic.Frequency = hclk;
            }
            foreach(var u in machine.GetPeripheralsOfType<IPP_SamClockUser>().ToList())
            {
                if(!ReferenceEquals(u, this)) u.SamClocks(pre);
            }
        }

        // -- registers -----------------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            return Reg32("PMC_SR");
        }

        // A clock register is about to change: users catch up at the old rates
        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            // The register already holds @written: put the old value back
            // while the users catch up, then the new one
            var target = Storage(r);
            var now = Get(target, idx);
            Set(target, idx, oldValue);
            Notify(true);
            Set(target, idx, now);
            switch(r.Name)
            {
                case "CKGR_MOR":
                    if(((written & Mask("CKGR_MOR", "KEY")) >> (int)Ctz(Mask("CKGR_MOR", "KEY"))) != MorKey)
                    {
                        // A write without the key is ignored
                        Set(target, idx, oldValue);
                        break;
                    }
                    Set(target, idx, now & ~(Mask("CKGR_MOR", "KEY") | Mask("CKGR_MOR", "WAITMODE")));
                    break;
                case "CKGR_MCFR":
                    if((written & Mask("CKGR_MCFR", "RCMEAS")) != 0)
                    {
                        var ccss = Mask("CKGR_MCFR", "CCSS");
                        var xtal = ccss != 0 && (written & ccss) != 0;
                        var slck = SlckHz();
                        var hz = xtal ? (XtalReady() ? xoscHz : 0) : RcHz();
                        var v = written & ccss;
                        if(hz != 0 && slck != 0)
                        {
                            v |= Mask("CKGR_MCFR", "MAINFRDY") | (uint)Math.Min(hz * 16 / slck, 0xFFFF);
                        }
                        Set(target, idx, v);
                    }
                    break;
                case "PMC_PCR":
                    if(!g55) WritePcr(written);
                    break;
            }
            UpdateSr();
            Notify(false);
        }

        // PMC_PCR: write mode stores and gates, read mode shows PID's settings
        private void WritePcr(uint value)
        {
            var id = (int)(value & Mask("PMC_PCR", "PID"));
            var en = (value & Mask("PMC_PCR", "EN")) != 0;
            var cmd = Mask("PMC_PCR", "CMD");
            if((value & cmd) != 0)
            {
                pcr[id] = value & ~cmd;
                if(id < 64)
                {
                    var reg = id < 32 ? "PMC_PCSR0" : "PMC_PCSR1";
                    var bit = 1u << (id % 32);
                    SetReg32(reg, en ? Reg32(reg) | bit : Reg32(reg) & ~bit);
                }
            }
            SetReg32("PMC_PCR", pcr[id] | (uint)id);
        }

        protected override bool IrqPending() => (Reg32("PMC_SR") & Reg32("PMC_IMR")) != 0;

        protected override void ResetHold()
        {
            if(pcr == null) return;         // the base constructor's call
            Array.Clear(pcr, 0, pcr.Length);
        }

        protected override void ResetExit()
        {
            UpdateSr();
            Notify(false);
        }

        private readonly ulong xoscHz, xosc32kHz;
        private readonly bool g55;
        private readonly uint[] pcr = new uint[Pids];
        private readonly ulong[] cPck = new ulong[8];
        private ulong cSlck, cMain, cHclk, cMck;
        private bool slowXtal;
    }
}
