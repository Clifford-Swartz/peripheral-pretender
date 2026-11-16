//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// TC (6082) of the classic SAMs for Renode: a port of pp-qemu's
// hw/timer/mchp_sam_tc.c (DS60001527J 49; Atmel-11289F 24 for the G55).
// Three 16-bit channels in one instance, each with its PMC gate (PID @pid +
// channel) and its NVIC line (IRQ, IRQ1, IRQ2). The counter advances in
// virtual time on the clock TCCLKS picks (PCK6, MCK/8, MCK/32, MCK/128,
// SLCK; EMR.NODIVCLK: the peripheral clock; @g55: MCK/2, MCK/8, MCK/32,
// MCK/128, PCK3), a timer firing at the next count of interest. Waveform
// mode: WAVSEL's four shapes, the compare flags, TIOA and TIOB actions on
// compare and software trigger (driven on their pads through the PIO),
// CPCSTOP, CPCDIS. Capture mode: RA and RB loads on TIOA edges (the pad's
// level while muxed to TIOA, PadIn) with the load order of 49.6.8, LOVRS,
// LDBSTOP, LDBDIS, CPCTRG, the external trigger on TIOA or TIOB. SYNC
// through TC_BCR. Not modelled (as in pp-qemu): XC0-2, waveform-mode
// external events, burst gating, CLKI, TC_RAB, SBSMPLR, the quadrature
// decoder, the stepper mode, fault outputs, DMA; PCK7 for TC0 channel 0.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_SamTc : PP_SamBlock
    {
        public PP_SamTc(IMachine machine, string table, long size = 0x400, int pid = -1,
            int pids = 3, bool g55 = false)
            : base(machine, table, size, pid, pids)
        {
            this.g55 = g55;
            IRQ1 = new GPIO();
            IRQ2 = new GPIO();
            ch = new Channel[N];
            for(var n = 0; n < N; n++)
            {
                var k = n;
                ch[n] = new Channel { N = n };
                ch[n].Timer = new VTimer(this, "tc" + n, _ => Expired(ch[k]));
            }
            ResetHold();
        }

        public GPIO IRQ1 { get; }
        public GPIO IRQ2 { get; }

        private const int N = 3, Stride = 0x40;
        private const int Ccr = 0x00, Cmr = 0x04, Cv = 0x10, Ra = 0x14, Rb = 0x18, Rc = 0x1C;
        private const int Sr = 0x20, Imr = 0x2C, Emr = 0x30, Bcr = 0xC0;
        private const uint Max = 0xFFFF;
        private const uint SrCovfs = 1u << 0, SrLovrs = 1u << 1, SrCpas = 1u << 2, SrCpbs = 1u << 3;
        private const uint SrCpcs = 1u << 4, SrLdras = 1u << 5, SrLdrbs = 1u << 6, SrEtrgs = 1u << 7;
        private const uint SrClksta = 1u << 16, SrMtioa = 1u << 17, SrMtiob = 1u << 18;
        private const uint CmrWave = 1u << 15, CmrCpctrg = 1u << 14, CmrCpcstop = 1u << 6;
        private const uint CmrCpcdis = 1u << 7, CmrLdbstop = 1u << 6, CmrLdbdis = 1u << 7;
        private const uint CmrAbetrg = 1u << 10, EmrNodivclk = 1u << 8;
        private const int ActSet = 1, ActClear = 2, ActToggle = 3;

        private class Channel
        {
            public int N;
            public VTimer Timer;
            public long T0;
            public uint CvVal;
            public int Dir = 1;
            public uint Sr;
            public bool Enabled, Started, Tioa, Tiob, InA, InB, RaOk = true, RbOk, RaNew, RbNew;
        }

        private uint R(Channel c, int reg) => Peek(c.N * Stride + reg, 4);

        private uint CmrOf(Channel c) => R(c, Cmr);

        private bool Wave(Channel c) => (CmrOf(c) & CmrWave) != 0;

        private uint Wavsel(Channel c) => (CmrOf(c) >> 13) & 3;

        private static uint Bits(uint v, int shift, int width) => (v >> shift) & ((1u << width) - 1);

        // The counter clock in Hz; 0: none we model
        private ulong ClockHz(Channel c)
        {
            var mck = MckHz();
            if(!Pclk(c.N)) return 0;
            if(!g55 && (R(c, Emr) & EmrNodivclk) != 0) return mck;
            switch(CmrOf(c) & 7)
            {
                case 0: return g55 ? mck / 2 : Hz("pck6");
                case 1: return mck / 8;
                case 2: return mck / 32;
                case 3: return mck / 128;
                case 4: return Hz(g55 ? "pck3" : "slck");
                default: return 0;
            }
        }

        private void Output(Channel c)
        {
            var cmr = CmrOf(c);
            var wave = Wave(c);
            // DS 49.6.5: TIOB is an output unless it is the external event
            var tiobOut = wave && Bits(cmr, 10, 2) != 0;
            DrivePad("TIOA", c.N, wave ? (c.Tioa ? 1 : 0) : PadRelease);
            DrivePad("TIOB", c.N, tiobOut ? (c.Tiob ? 1 : 0) : PadRelease);
        }

        private static void Act(ref bool pin, uint action)
        {
            switch(action)
            {
                case ActSet: pin = true; break;
                case ActClear: pin = false; break;
                case ActToggle: pin = !pin; break;
            }
        }

        private uint Top(Channel c)
        {
            var atRc = Wave(c) ? (Wavsel(c) & 2) != 0 : (CmrOf(c) & CmrCpctrg) != 0;
            return atRc ? R(c, Rc) & Max : Max;
        }

        private bool UpDown(Channel c) => Wave(c) && (Wavsel(c) & 1) != 0;

        // Ticks from CV to the next count where something happens
        private uint Distance(Channel c)
        {
            uint top = Top(c), dist = 0x10000;
            uint[] values = { R(c, Rc) & Max, R(c, Ra) & Max, R(c, Rb) & Max };
            var n = Wave(c) ? 3 : 1;
            for(var i = 0; i < n; i++)
            {
                var v = values[i];
                if(c.Dir > 0 && v > c.CvVal && v - c.CvVal < dist) dist = v - c.CvVal;
                else if(c.Dir < 0 && v < c.CvVal && c.CvVal - v < dist) dist = c.CvVal - v;
            }
            if(c.Dir > 0) dist = Math.Min(dist, c.CvVal >= top ? 1 : top - c.CvVal);
            else dist = Math.Min(dist, c.CvVal != 0 ? c.CvVal : 1);
            return dist;
        }

        // What the count just reached does
        private void Compare(Channel c)
        {
            var cmr = CmrOf(c);
            var wave = Wave(c);
            var tiobOut = Bits(cmr, 10, 2) != 0;
            if(wave && c.CvVal == (R(c, Ra) & Max))
            {
                c.Sr |= SrCpas;
                Act(ref c.Tioa, Bits(cmr, 16, 2));
            }
            if(wave && c.CvVal == (R(c, Rb) & Max))
            {
                c.Sr |= SrCpbs;
                if(tiobOut) Act(ref c.Tiob, Bits(cmr, 24, 2));
            }
            if(c.CvVal == (R(c, Rc) & Max))
            {
                c.Sr |= SrCpcs;
                if(wave)
                {
                    Act(ref c.Tioa, Bits(cmr, 18, 2));
                    if(tiobOut) Act(ref c.Tiob, Bits(cmr, 26, 2));
                    if((cmr & CmrCpcdis) != 0)
                    {
                        c.Enabled = false;
                        c.Started = false;
                    }
                    else if((cmr & CmrCpcstop) != 0)
                    {
                        c.Started = false;
                    }
                }
            }
        }

        // Count @ticks forward, through every event on the way
        private void Walk(Channel c, ulong ticks)
        {
            bool a = c.Tioa, b = c.Tiob;
            while(ticks != 0 && c.Started)
            {
                var dist = Distance(c);
                var top = Top(c);
                if(dist > ticks)
                {
                    c.CvVal = (uint)(c.CvVal + c.Dir * (long)ticks);
                    break;
                }
                ticks -= dist;
                if(c.Dir > 0 && c.CvVal >= top)
                {
                    // One tick past the top
                    if(UpDown(c))
                    {
                        c.Dir = -1;
                        c.CvVal = top - 1;
                    }
                    else
                    {
                        if(top == Max) c.Sr |= SrCovfs;
                        c.CvVal = 0;
                    }
                }
                else if(c.Dir < 0 && c.CvVal == 0)
                {
                    c.Dir = 1;
                    c.CvVal = 1;
                }
                else
                {
                    c.CvVal = (uint)(c.CvVal + c.Dir * (long)dist);
                }
                Compare(c);
            }
            if(a != c.Tioa || b != c.Tiob) Output(c);
        }

        // Bring CV to the present
        private void Advance(Channel c)
        {
            var now = NowNs();
            var hz = ClockHz(c);
            if(c.Started && hz != 0 && now > c.T0)
            {
                var ticks = (ulong)((decimal)(now - c.T0) * hz / 1000000000m);
                if(ticks != 0)
                {
                    c.T0 += (long)((decimal)ticks * 1000000000m / hz);
                    Walk(c, ticks);
                }
            }
            else
            {
                c.T0 = now;
            }
        }

        // Wake at the next count of interest
        private void Arm(Channel c)
        {
            var hz = ClockHz(c);
            if(!c.Started || hz == 0)
            {
                c.Timer.Del();
                return;
            }
            c.Timer.Mod(c.T0 + (long)((decimal)Distance(c) * 1000000000m / hz) + 1);
        }

        private void Lines()
        {
            UpdateIrq();
            IRQ1.Set(Pending(ch[1]));
            IRQ2.Set(Pending(ch[2]));
        }

        private bool Pending(Channel c) => (c.Sr & R(c, Imr)) != 0;

        private void UpdateCh(Channel c)
        {
            Arm(c);
            Lines();
        }

        private void Expired(Channel c)
        {
            Advance(c);
            UpdateCh(c);
        }

        // A trigger resets the counter and starts the clock (DS 49.6.6)
        private void Trigger(Channel c)
        {
            c.CvVal = 0;
            c.Dir = 1;
            c.T0 = NowNs();
            c.RaOk = true;
            c.RbOk = false;
            if(c.Enabled) c.Started = true;
        }

        private void SoftwareTrigger(Channel c)
        {
            var cmr = CmrOf(c);
            Trigger(c);
            if(!Wave(c)) return;
            bool a = c.Tioa, b = c.Tiob;
            Act(ref c.Tioa, Bits(cmr, 22, 2));
            Act(ref c.Tiob, Bits(cmr, 30, 2));
            if(a != c.Tioa || b != c.Tiob) Output(c);
        }

        private void WriteCcr(Channel c, uint v)
        {
            if(!Pclk(c.N)) return;      // its peripheral clock off: ignored
            Advance(c);
            if((v & 1) != 0) c.Enabled = true;
            if((v & 2) != 0)
            {
                c.Enabled = false;      // CLKDIS wins over CLKEN
                c.Started = false;
            }
            if((v & 4) != 0) SoftwareTrigger(c);
        }

        protected override bool ReadsHaveEffects => true;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Offset == Bcr)
            {
                if((written & 1) != 0)
                {
                    foreach(var k in ch)
                    {
                        Advance(k);
                        SoftwareTrigger(k);
                        UpdateCh(k);
                    }
                }
                return;
            }
            var n = r.Offset / Stride;
            if(n >= N) return;
            var c = ch[n];
            switch(r.Offset % Stride)
            {
                case Ccr: WriteCcr(c, written); break;
                case Cmr:
                    Advance(c);
                    Output(c);
                    break;
                case Ra:
                case Rb:
                case Rc:
                    Advance(c);
                    break;
            }
            UpdateCh(c);
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var n = r.Offset / Stride;
            if(n >= N) return stored;
            var c = ch[n];
            switch(r.Offset % Stride)
            {
                case Cv:
                    if(sideEffects)
                    {
                        Advance(c);
                        UpdateCh(c);
                    }
                    return c.CvVal;
                case Sr:
                    if(sideEffects) Advance(c);
                    var v = c.Sr | (c.Enabled ? SrClksta : 0) |
                            ((Wave(c) ? c.Tioa : c.InA) ? SrMtioa : 0) |
                            ((Wave(c) ? c.Tiob : c.InB) ? SrMtiob : 0);
                    if(sideEffects)
                    {
                        c.Sr = 0;
                        UpdateCh(c);
                    }
                    return v;
                case Ra:
                    if(sideEffects) c.RaNew = false;
                    return stored;
                case Rb:
                    if(sideEffects) c.RbNew = false;
                    return stored;
            }
            return stored;
        }

        private static bool EdgeMatches(uint sel, bool rising) => (sel & (rising ? 1u : 2u)) != 0;

        // An edge on TIOA or TIOB of a channel in capture mode
        private void CaptureEdge(Channel c, bool onTioa, bool rising)
        {
            var cmr = CmrOf(c);
            var abetrg = (cmr & CmrAbetrg) != 0;
            Advance(c);
            if(onTioa && c.Started)
            {
                var b = c.N * Stride;
                if(c.RaOk && EdgeMatches(Bits(cmr, 16, 2), rising))
                {
                    Poke(b + Ra, 4, c.CvVal);
                    c.Sr |= SrLdras | (c.RaNew ? SrLovrs : 0);
                    c.RaNew = true;
                    c.RaOk = false;
                    c.RbOk = true;
                }
                else if(c.RbOk && EdgeMatches(Bits(cmr, 18, 2), rising))
                {
                    Poke(b + Rb, 4, c.CvVal);
                    c.Sr |= SrLdrbs | (c.RbNew ? SrLovrs : 0);
                    c.RbNew = true;
                    c.RbOk = false;
                    c.RaOk = true;
                    if((cmr & CmrLdbdis) != 0)
                    {
                        c.Enabled = false;
                        c.Started = false;
                    }
                    else if((cmr & CmrLdbstop) != 0)
                    {
                        c.Started = false;
                    }
                }
            }
            if(onTioa == abetrg && EdgeMatches(Bits(cmr, 8, 2), rising))
            {
                c.Sr |= SrEtrgs;
                Trigger(c);
            }
            UpdateCh(c);
        }

        // A pad muxed to TIOA or TIOB of channel @index (PP_SamPioBank's PadIn)
        protected override void OnPadIn(string group, int index, bool level)
        {
            if(index < 0 || index >= N) return;
            var c = ch[index];
            if(group == "TIOA")
            {
                if(level == c.InA) return;
                c.InA = level;
                if(!Wave(c)) CaptureEdge(c, true, level);
            }
            else if(group == "TIOB")
            {
                if(level == c.InB) return;
                c.InB = level;
                if(!Wave(c)) CaptureEdge(c, false, level);
            }
        }

        protected override void OnPclk(int k, bool on)
        {
            var c = ch[k];
            c.T0 = NowNs();
            UpdateCh(c);
        }

        protected override void OnClockPre()
        {
            foreach(var c in ch) Advance(c);
        }

        protected override void OnClockChange()
        {
            foreach(var c in ch) Arm(c);
        }

        protected override bool IrqPending() => ch != null && Pending(ch[0]);

        protected override void ResetHold()
        {
            if(ch == null) return;          // the base constructor's call
            foreach(var c in ch)
            {
                c.Timer.Del();
                c.CvVal = 0;
                c.Dir = 1;
                c.Sr = 0;
                c.Enabled = c.Started = false;
                c.Tioa = c.Tiob = false;
                c.RaOk = true;
                c.RbOk = false;
                c.RaNew = c.RbNew = false;
            }
        }

        protected override void ResetExit()
        {
            foreach(var c in ch) Output(c);
            Lines();
        }

        private readonly bool g55;
        private readonly Channel[] ch;
    }
}
