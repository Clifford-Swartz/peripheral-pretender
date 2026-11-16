//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// AC (U2205) for Renode: a port of pp-qemu's hw/misc/mchp_ac_u2205.c, the
// analog comparators of the SAM D2x/D1x/DA1/R21/HA1 (DS40001882H chapter
// 34). Comparator n compares MUXPOS (AIN0-3 of its pair) with MUXNEG
// (AIN0-3, GND, VSCALE, BANDGAP, DAC); STATE is 1 while the positive input
// is the higher. Inputs: AINx the pad's level while the MCU drives it
// (@ainPads), else Ain ("channel=millivolts,..."), else AinDefault;
// VSCALE VDDANA * (SCALERn + 1) / 64; BANDGAP 1.1 V; DAC the DAC's internal
// output. The count of comparators comes from COMPCTRL's element count.
//
// A comparator is ready at once. Continuous comparators compare again at
// every AC access and when the DAC changes; a single shot (CTRLB.STARTn or
// the SOC event with COMPEIn) completes at once. COMPCTRL.INTSEL flags a
// toggle, a rising or a falling edge, or the end of a comparison. Window:
// WSTATE ABOVE, INSIDE or BELOW from a pair's STATEs, WINx per WINTSEL. The
// COMP event follows STATE (COMPEOn), the CMP pad too (OUT). Not modelled,
// as in pp-qemu: comparison times, hysteresis, the filter, sleep. A pad's
// change reaches the AC at its next access.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_AcU2205 : PP_RegBlock
    {
        public PP_AcU2205(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, string ainPads = "", int vddMv = 3300)
            : base(machine, table, size, gclkChannel)
        {
            this.vddMv = vddMv;
            for(var i = 0; i < Nain; i++)
            {
                ainMv[i] = -1;
                ainPad[i] = -1;
            }
            for(var i = 0; i < MaxComp; i++) padLevel[i] = -1;
            var pads = ainPads.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
            for(var i = 0; i < pads.Length && i < Nain; i++) ainPad[i] = int.Parse(pads[i]);
            var cc = Find("COMPCTRL");
            ncomp = cc != null ? Math.Min(cc.Count, MaxComp) : 2;
        }

        // The bench's voltages: "channel=millivolts,..." (a channel=-1 unsets it)
        public string Ain
        {
            get
            {
                var parts = new System.Collections.Generic.List<string>();
                for(var i = 0; i < Nain; i++)
                {
                    if(ainMv[i] >= 0) parts.Add($"{i}={ainMv[i]}");
                }
                return string.Join(",", parts);
            }
            set
            {
                foreach(var item in value.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    var kv = item.Split('=');
                    var ch = int.Parse(kv[0]);
                    var mv = int.Parse(kv[1]);
                    if(ch < 0 || ch >= Nain) throw new ArgumentException("ain channel 0-3");
                    ainMv[ch] = mv < 0 ? -1 : mv;
                }
            }
        }

        public int AinDefault { get; set; }

        private const int MaxComp = 4, Nain = 4, BandgapMv = 1100;
        private const uint NegGnd = 4, NegVscale = 5, NegBandgap = 6, NegDac = 7;
        private const uint IntToggle = 0, IntRising = 1, IntFalling = 2, IntEoc = 3;

        private uint F(string reg, string field, uint v)
        {
            var m = Mask(reg, field);
            return m == 0 ? 0 : (v & m) >> (int)Ctz(m);
        }

        private uint Ctrl(int n) => Value("COMPCTRL", n);

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        private IPP_Port Port => port ?? (port = Peer<IPP_Port>("port"));

        private int AinMv(int ch)
        {
            if(ainPad[ch] >= 0 && Port != null && Port.PadDriven(ainPad[ch], out var level))
            {
                return level ? vddMv : 0;
            }
            // a source off the chip on the pad (IPP_AnalogPads: a Click's AN)
            var pad = ainPad[ch] >= 0 ? (Port as IPP_AnalogPads)?.PadMv(ainPad[ch]) ?? -1 : -1;
            if(pad >= 0) return pad;
            return ainMv[ch] >= 0 ? ainMv[ch] : AinDefault;
        }

        private int VscaleMv(int n) => vddMv * ((int)F("SCALER", "VALUE", Value("SCALER", n)) + 1) / 64;

        private IPP_DacOutput Dac
        {
            get
            {
                if(!dacLooked)
                {
                    dac = Peer<IPP_DacOutput>("dac");
                    dacLooked = true;
                    dac?.Listen(() => Compare(0));
                }
                return dac;
            }
        }

        private int PosMv(int n, uint ctrl) => AinMv((n & ~1) + (int)F("COMPCTRL", "MUXPOS", ctrl));

        private int NegMv(int n, uint ctrl)
        {
            var neg = F("COMPCTRL", "MUXNEG", ctrl);
            switch(neg)
            {
                case NegGnd: return 0;
                case NegVscale: return VscaleMv(n);
                case NegBandgap: return BandgapMv;
                case NegDac: return Dac?.InternalMv() ?? 0;
                default: return AinMv((n & ~1) + (int)(neg & 3));
            }
        }

        // ABOVE, INSIDE, BELOW
        private static uint Wstate(uint st, int pair)
        {
            bool a = ((st >> (2 * pair)) & 1) != 0, b = ((st >> (2 * pair + 1)) & 1) != 0;
            return a && b ? 0u : (!a && !b ? 2u : 1u);
        }

        // Publish STATEx: STATUSA, STATUSC, STATUSB, the pads
        private void Publish()
        {
            uint sa = 0, ready = 0;
            for(var n = 0; n < ncomp; n++)
            {
                var ctrl = Ctrl(n);
                var bit = ((state >> n) & 1) != 0;
                var outv = F("COMPCTRL", "OUT", ctrl) != 0 && bit ? 1 : 0;
                if(bit) sa |= 1u << n;
                if(Enabled() && F("COMPCTRL", "ENABLE", ctrl) != 0) ready |= 1u << n;
                if(outv != padLevel[n])
                {
                    padLevel[n] = outv;
                    DrivePad("CMP", n, outv);
                }
            }
            var ws = Mask("STATUSA", "WSTATE0");
            for(var p = 0; p < ncomp / 2; p++) sa |= Wstate(state, p) << ((int)Ctz(ws) + 4 * p);
            SetReg32("STATUSA", sa);
            SetReg32("STATUSC", sa);
            SetReg32("STATUSB", ready);
        }

        // Compare again; @shots: comparators whose single shot ends now
        private void Compare(uint shots)
        {
            uint flags = 0;
            var ev = Reg32("EVCTRL");
            var old = state;
            var win = Reg32("WINCTRL");
            if(!Enabled()) return;
            for(var n = 0; n < ncomp; n++)
            {
                var ctrl = Ctrl(n);
                var on = F("COMPCTRL", "ENABLE", ctrl) != 0;
                var single = F("COMPCTRL", "SINGLE", ctrl) != 0;
                var was = ((old >> n) & 1) != 0;
                var first = ((valid >> n) & 1) == 0;
                var shot = ((shots >> n) & 1) != 0;
                if(!on || (single && !shot)) continue;
                var now = PosMv(n, ctrl) > NegMv(n, ctrl);
                state = now ? state | (1u << n) : state & ~(1u << n);
                valid |= 1u << n;
                var intsel = F("COMPCTRL", "INTSEL", ctrl);
                bool hit;
                switch(intsel)
                {
                    case IntRising: hit = !was && now; break;
                    case IntFalling: hit = was && !now; break;
                    case IntEoc: hit = single || first; break;
                    default: hit = was != now; break;
                }
                if(hit && (!first || single || intsel == IntEoc)) flags |= 1u << n;
                if(was != now && (ev & (1u << n)) != 0) EventOut("COMP", n, now);
            }
            for(var p = 0; p < ncomp / 2; p++)
            {
                var wen = ((win >> (4 * p)) & 1) != 0;
                var sel = (win >> (4 * p + 1)) & 3;
                uint w0 = Wstate(old, p), w1 = Wstate(state, p);
                bool inside;
                // WINTSEL ABOVE, INSIDE, BELOW, OUTSIDE (DS 34.8.10)
                switch(sel)
                {
                    case 0: inside = w1 == 0; break;
                    case 1: inside = w1 == 1; break;
                    case 2: inside = w1 == 2; break;
                    default: inside = w1 != 1; break;
                }
                if(wen && w0 != w1 && inside)
                {
                    flags |= Mask("INTFLAG", "WIN0") << p;
                    if((ev & (Mask("EVCTRL", "WINEO0") << p)) != 0) EventPulse("WIN", p);
                }
            }
            SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
            Publish();
            UpdateIrq();
        }

        // The SOC event inputs, on their rising edge
        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal != "SOC" || index < 0 || index >= MaxComp) return;
            var rose = level && ((evLevel >> index) & 1) == 0;
            evLevel = level ? evLevel | (1u << index) : evLevel & ~(1u << index);
            if(rose && (Reg32("EVCTRL") & (Mask("EVCTRL", "COMPEI0") << index)) != 0)
            {
                Compare(1u << index);
            }
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(!sideEffects) return stored;
            _ = Dac;                        // listen to the DAC from now on
            Compare(0);
            return Get(r, idx) | r.Ready;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            _ = Dac;
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & CtrlSwrst) != 0) return;   // the block resets next
                    valid = 0;
                    break;
                case "COMPCTRL":
                    if(F("COMPCTRL", "ENABLE", Get(r, idx)) == 0) valid &= ~(1u << idx);
                    break;
                case "CTRLB":
                    Compare(written & we);
                    SetReg32("CTRLB", 0);
                    return;
            }
            Compare(0);
            Publish();
        }

        protected override void ResetHold()
        {
            state = 0;
            valid = 0;
        }

        private readonly int[] ainMv = new int[Nain];
        private readonly int[] ainPad = new int[Nain];
        private readonly int[] padLevel = new int[MaxComp];
        private readonly int vddMv, ncomp;
        private IPP_Port port;
        private IPP_DacOutput dac;
        private bool dacLooked;
        private uint state, valid, evLevel;
    }
}
