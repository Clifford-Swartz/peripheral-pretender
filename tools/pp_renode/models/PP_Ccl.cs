//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// CCL (U2225) for Renode: a port of pp-qemu's hw/misc/mchp_ccl.c, four LUTs
// and two sequencers as PIC32CM MC00 silicon showed them (firmware/hello
// APP=ccl; cclprobe, cclprobe2):
//   - OUTn = TRUTH[IN2 << 2 | IN1 << 1 | IN0], each input selected by
//     LUTCTRLn.INSELx: MASK 0; FEEDBACK the pair's sequencer output; LINK the
//     output of LUT n + 1 (LUT3: LUT0); EVENT a strobe three GCLK_CCL edges
//     after a rising edge of LUTn's event input (falling with INVEI; LUTEI
//     on); IO the pad of IN[3n + x] while muxed to the CCL (PP_Port's pad
//     inputs); AC comparator n % @acCount; TC the WO[0] of TCn, ALTTC of
//     TC(n + 1); TCC WO[x] of TCC(n % @tccCount) (an instance with fewer
//     outputs repeats them, @tccOutputs); SERCOM reads 1 by default, or
//     PAD0 transmit cells with the exact-C0 sercomCount opt-in. The CCL
//     reads the TC, TCC, AC and observed SERCOM outputs without pads,
//     and while it does the TC or TCC stops coasting over output changes.
//   - FILTSEL SYNCH passes a change at the second GCLK_CCL edge after it,
//     FILTER at the fourth if it held until then; EDGESEL turns a rising
//     edge into a one-cycle pulse.
//   - Sequencer N takes LUT 2N (D, J, S) and LUT 2N + 1 (G, K, R): DFF and
//     JK change at GCLK_CCL edges, LATCH and RS at once; a disabled even LUT
//     clears it. OUT2N is then the sequencer's output.
//   - A disabled LUT or CCL outputs 0 and drives its pad to 0. The LUTOUT
//     event carries OUTn's level while LUTEO.
//   - SEQCTRLx and CTRL.RUNSTDBY take writes only while CTRL.ENABLE is 0
//     (the table); LUTCTRLn's bits but ENABLE only while CTRL.ENABLE is 0
//     and the LUT was disabled before the write.
// Exact JH01 C0 opt-in observedEventInputs adds checked ASYNCEVENT raw
// levels/INVEI (independent of LUTEI) and a one-GCLK EVENT pulse. Other
// targets keep their legacy event behavior. The pulse deadline is based on
// the scheduled activation, never extended by a late CPU observation.
// Not modelled: generic SERCOM TX streams, standby, short SYNCH pulses and exact
// event phase/clock-loss/pressure behavior. ALT2TC remains unresolved: the
// documented TC4..7 routes stayed low in the C0 fast/slow-clock experiment.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Ccl : PP_RegBlock
    {
        public PP_Ccl(IMachine machine, string table, long size = 0x400, int gclkChannel = -1,
            int tccCount = 0, int acCount = 0, string tccOutputs = "", bool localEnableProtection = false, bool observedEventInputs = false,
            bool observedPacAccess = false, int sercomCount = 0)
            : base(machine, table, size, gclkChannel)
        {
            this.tccCount = tccCount;
            this.acCount = acCount;
            this.sercomCount = sercomCount;
            this.localEnableProtection = localEnableProtection;
            this.observedEventInputs = observedEventInputs;
            this.observedPacAccess = observedPacAccess;
            var outs = tccOutputs.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
            tccOuts = new int[outs.Length];
            for(var i = 0; i < outs.Length; i++) tccOuts[i] = int.Parse(outs[i]);
            timer = new VTimer(this, "ccl", at => Eval(Math.Max(at, NowNs())));
            ResetTimes();
        }

        private const int Luts = 4, TapTc = 5, TapTcc = 9, TapAc = 4;
        private const int Passes = 8, SynchEdges = 2, FilterEdges = 4, EventEdges = 3;
        private const int InselMask = 0, InselFeedback = 1, InselLink = 2, InselEvent = 3,
            InselIo = 4, InselAc = 5, InselTc = 6, InselAltTc = 7, InselTcc = 8, InselSercom = 9, InselAsyncEvent = 11;
        private const int SeqDff = 1, SeqJk = 2, SeqLatch = 3, SeqRs = 4;
        private const long Never = long.MaxValue;

        private static int Bit(int v, int n) => (v >> n) & 1;

        // [bz] LUTs of this instance (WBZ45x have 2): one the instance lacks
        // reads as never enabled (pp-qemu's ccl_nluts(), ccl_lut())
        private int NLuts => Math.Min(Luts, Find("LUTCTRL")?.Count ?? 0);

        private uint Lut(int n) => n < NLuts ? Get(Find("LUTCTRL"), n) : 0;

        private uint LutField(uint ctrl, string field)
        {
            var m = Mask("LUTCTRL", field);
            return (ctrl & m) >> (int)Ctz(m);
        }

        private uint SeqSel(int pair) => pair < (Find("SEQCTRL")?.Count ?? 0) ? Field("SEQCTRL", "SEQSEL", pair) : 0;

        private bool On() => Field("CTRL", "ENABLE") != 0;

        private bool LutOn(int n) => On() && LutField(Lut(n), "ENABLE") != 0;

        private static long TicksToNs(ulong period, ulong ticks)
        {
            var v = ((UInt128)period * ticks) >> 32;
            return v > long.MaxValue ? long.MaxValue : (long)(ulong)v;
        }

        // The @k-th GCLK_CCL edge after @t; Never while the clock stops
        private long Edge(long t, int k)
        {
            var period = GclkPeriod();
            if(period == 0) return Never;
            var p = Math.Max(TicksToNs(period, 1), 1);
            return (t / p + k) * p;
        }

        private bool Input(int n, int x)
        {
            var ctrl = Lut(n);
            switch((int)((ctrl >> ((int)Ctz(Mask("LUTCTRL", "INSEL0")) + 4 * x)) & 0xF))
            {
                case InselFeedback:
                    return Bit(seq, n / 2) != 0;
                case InselLink:
                    return Bit(outv, (n + 1) % Math.Max(NLuts, 1)) != 0;    // [bz]
                case InselEvent:
                    return LutField(ctrl, "LUTEI") != 0 && Bit(strobe, n) != 0;
                case InselAsyncEvent:
                    // Exact C0 capture: raw event level, INVEI applies even
                    // with LUTEI clear (the edge detector is bypassed).
                    return observedEventInputs && ((Bit(ev, n) != 0) != (LutField(ctrl, "INVEI") != 0));
                case InselIo:
                    return Bit(io, 3 * n + x) != 0;
                case InselAc:
                    return acCount != 0 && Bit(ac, n % acCount) != 0;
                case InselTc:
                    return Bit(tc, n) != 0;
                case InselAltTc:
                    return Bit(tc, n + 1) != 0;
                case InselTcc:
                    return tccCount != 0 && Bit(tcc, 3 * (n % tccCount) + x) != 0;
                case InselSercom:
                    return sercomCount == 0 || Bit(sercom, n % sercomCount) != 0;
                default:
                    return false;                   // MASK, reserved
            }
        }

        // LUTn after its filter and edge detector
        private bool LutValue(int n)
        {
            var ctrl = Lut(n);
            if(LutField(ctrl, "EDGESEL") != 0) return Bit(pulse, n) != 0;
            return Bit(LutField(ctrl, "FILTSEL") != 0 ? filt : comb, n) != 0;
        }

        private static int Deposit(int v, int n, bool b) => b ? v | (1 << n) : v & ~(1 << n);

        // One step of LUTn's pipeline at @now
        private void StepLut(int n, long now)
        {
            var ctrl = Lut(n);
            var filtsel = LutField(ctrl, "FILTSEL");
            var on = LutOn(n);
            var idx = 0;
            for(var x = 0; x < 3; x++)
            {
                if(Input(n, x)) idx |= 1 << x;
            }
            var c = on && ((LutField(ctrl, "TRUTH") >> idx) & 1) != 0;
            if(c != (Bit(comb, n) != 0))
            {
                comb = Deposit(comb, n, c);
                if(filtsel != 0 && on) filtAt[n] = Edge(now, filtsel == 2 ? FilterEdges : SynchEdges);
            }
            var f = Bit(filt, n) != 0;
            if(filtsel == 0 || !on)
            {
                f = c;
                filtAt[n] = Never;
            }
            else if(filtAt[n] <= now)
            {
                f = c;                              // comb held since it last changed
                filtAt[n] = Never;
            }
            if(f != (Bit(filt, n) != 0))
            {
                filt = Deposit(filt, n, f);
                if(f && on && LutField(ctrl, "EDGESEL") != 0)
                {
                    pulse |= 1 << n;
                    pulseEnd[n] = Edge(now, 1);
                }
            }
            if(Bit(pulse, n) != 0 && (!on || pulseEnd[n] <= now))
            {
                pulse &= ~(1 << n);
                pulseEnd[n] = Never;
            }
        }

        // The clocked sequencer's next state from D/J (@a), G/K (@b) and @q
        private static bool SeqNext(uint mode, bool a, bool b, bool q)
        {
            if(mode == SeqDff) return b ? a : q;
            return a && b ? !q : a ? true : b ? false : q;      // JK
        }

        private void StepSeq(int pair, long now)
        {
            var mode = SeqSel(pair);
            bool a = LutValue(2 * pair), b = LutValue(2 * pair + 1);
            var q = Bit(seq, pair) != 0;
            if(!LutOn(2 * pair) || mode < SeqDff || mode > SeqRs)
            {
                q = false;
                seqAt[pair] = Never;
            }
            else if(mode == SeqLatch)
            {
                q = b ? a : q;
            }
            else if(mode == SeqRs)
            {
                q = a ? true : b ? false : q;
            }
            else
            {
                if(seqAt[pair] <= now)
                {
                    q = SeqNext(mode, a, b, q);     // a clock edge
                    seqAt[pair] = Never;
                }
                if(SeqNext(mode, a, b, q) == q) seqAt[pair] = Never;
                else if(seqAt[pair] == Never) seqAt[pair] = Edge(now, 1);
            }
            seq = Deposit(seq, pair, q);
        }

        private int Outputs()
        {
            var o = 0;
            for(var n = 0; n < Luts; n++)
            {
                bool v;
                if(!LutOn(n)) v = false;
                else if((n & 1) == 0 && SeqSel(n / 2) != 0) v = Bit(seq, n / 2) != 0;
                else v = LutValue(n);
                if(v) o |= 1 << n;
            }
            return o;
        }

        // -- outputs and taps --------------------------------------------------

        private void RefreshTaps()
        {
            int tcWant = 0, tccWant = 0, sercomWant = 0;
            for(var n = 0; n < Luts; n++)
            {
                var ctrl = Lut(n);
                if(!LutOn(n)) continue;
                for(var x = 0; x < 3; x++)
                {
                    switch((int)((ctrl >> ((int)Ctz(Mask("LUTCTRL", "INSEL0")) + 4 * x)) & 0xF))
                    {
                        case InselTc:
                            tcWant |= 1 << n;
                            break;
                        case InselAltTc:
                            tcWant |= 1 << (n + 1);
                            break;
                        case InselTcc:
                            if(tccCount != 0) tccWant |= 1 << (3 * (n % tccCount) + x);
                            break;
                        case InselSercom:
                            if(sercomCount != 0) sercomWant |= 1 << (n % sercomCount);
                            break;
                    }
                }
            }
            // Taps first: a TC or TCC must stop coasting before we read it
            for(var m = 0; m < TapTc; m++)
            {
                if(Bit(tcWant ^ tcSig, m) != 0) TapTcLine(m, Bit(tcWant, m) != 0);
            }
            for(var l = 0; l < TapTcc; l++)
            {
                if(Bit(tccWant ^ tccSig, l) != 0) TapTccLine(l, Bit(tccWant, l) != 0);
            }
            tcSig = tcWant;
            tccSig = tccWant;
            for(var n = 0; n < Luts; n++)
            {
                if(Bit(sercomWant ^ sercomSig, n) == 0) continue;
                var k = n;
                Peer<PP_RegBlock>("sercom" + n)?.Tap("CCLTX", 0, "ccl",
                    Bit(sercomWant, n) != 0 ? (Action<bool>)(level => SetSercom(k, level)) : null);
            }
            sercomSig = sercomWant;
        }

        private void Signal()
        {
            int evo = 0;
            for(var n = 0; n < Luts; n++)
            {
                if(LutField(Lut(n), "LUTEO") != 0) evo |= outv & (1 << n);
                if(outSig < 0 || Bit(outv ^ outSig, n) != 0) DrivePad("OUT", n, Bit(outv, n));
                if(Bit(evo ^ evoSig, n) != 0) EventOut("LUTOUT", n, Bit(evo, n) != 0);
            }
            outSig = outv;
            evoSig = evo;
        }

        // CCL line @m reads TCm's WO[0] (or no longer)
        private void TapTcLine(int m, bool on)
        {
            var k = m;
            Peer<PP_RegBlock>("tc" + m)?.Tap("WO", 0, "ccl", on ? (Action<bool>)(level => SetTc(k, level)) : null);
        }

        // CCL line @l = 3m + x reads TCCm's WO[x], repeated over its outputs
        private void TapTccLine(int l, bool on)
        {
            int m = l / 3, x = l % 3;
            var outs = m < tccOuts.Length && tccOuts[m] > 0 ? tccOuts[m] : 8;
            var k = l;
            Peer<PP_RegBlock>("tcc" + m)?.Tap("WO", x % outs, "ccl" + l,
                on ? (Action<bool>)(level => SetTcc(k, level)) : null);
        }

        // The comparators: read all the time (the AC has no coasting)
        private void Hook()
        {
            if(hooked) return;
            hooked = true;
            var acp = Peer<PP_RegBlock>("ac");
            for(var n = 0; acp != null && n < Math.Min(acCount, TapAc); n++)
            {
                var k = n;
                acp.Tap("CMP", n, "ccl", level => SetAc(k, level));
            }
        }

        private void SetTc(int m, bool level)
        {
            tc = Deposit(tc, m, level);
            Eval(NowNs());
        }

        private void SetTcc(int l, bool level)
        {
            tcc = Deposit(tcc, l, level);
            Eval(NowNs());
        }

        private void SetAc(int n, bool level)
        {
            ac = Deposit(ac, n, level);
            Eval(NowNs());
        }

        private void SetSercom(int n, bool level)
        {
            sercom = Deposit(sercom, n, level);
            Eval(NowNs());
        }

        // -- evaluation ----------------------------------------------------------

        private void Eval(long now)
        {
            if(busy)
            {
                dirty = true;
                return;
            }
            busy = true;
            Hook();
            do
            {
                dirty = false;
                // A newly selected timer may have changed while detached.
                // Its immediate Tap callback must refresh the input before
                // combinatorial logic or an asynchronous latch can consume it.
                RefreshTaps();
                for(var n = 0; n < Luts; n++)
                {
                    if(evAt[n] <= now)
                    {
                        if(observedEventInputs) evEnd[n] = Edge(evAt[n], 1);
                        evAt[n] = Never;
                        strobe |= 1 << n;
                    }
                    if(observedEventInputs && (!LutOn(n) || evEnd[n] <= now))
                    {
                        strobe &= ~(1 << n);
                        evEnd[n] = Never;
                    }
                }
                int pass;
                for(pass = 0; pass < Passes; pass++)
                {
                    var before = comb ^ (filt << 4);
                    for(var n = 0; n < Luts; n++) StepLut(n, now);
                    for(var pair = 0; pair < 2; pair++) StepSeq(pair, now);
                    var o = Outputs();
                    if(o == outv && before == (comb ^ (filt << 4))) break;
                    outv = o;
                }
                Signal();
                if(!observedEventInputs && strobe != 0)
                {
                    strobe = 0;                     // the strobe lasts an instant
                    dirty = true;
                }
            }
            while(dirty);
            var next = Never;
            for(var n = 0; n < Luts; n++)
            {
                next = Math.Min(next, Math.Min(filtAt[n], pulseEnd[n]));
                next = Math.Min(next, Math.Min(evAt[n], evEnd[n]));
            }
            next = Math.Min(next, Math.Min(seqAt[0], seqAt[1]));
            if(next == Never) timer.Del();
            else timer.Mod(Math.Max(next, now));
            busy = false;
        }

        // -- inputs ----------------------------------------------------------------

        protected override void OnPadIn(string group, int index, bool level)
        {
            if(group != "IN" || index < 0 || index >= 12) return;
            io = Deposit(io, index, level);
            Eval(NowNs());
        }

        // LUTIN: an edge (rising, falling with INVEI) strobes later
        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal != "LUTIN" || index < 0 || index >= Luts) return;
            var ctrl = Lut(index);
            var old = Bit(ev, index) != 0;
            ev = Deposit(ev, index, level);
            if(old != level && level != (LutField(ctrl, "INVEI") != 0) &&
               LutField(ctrl, "LUTEI") != 0 && LutOn(index))
            {
                var now = NowNs();
                evAt[index] = Math.Min(evAt[index], Edge(now, EventEdges));
                Eval(now);
            }
            else if(observedEventInputs && old != level) Eval(NowNs());
        }

        protected override void OnClockChange() => Eval(NowNs());

        // MC00 keeps its measured global protection. The tested JH01 part
        // protects LUTn by its own ENABLE and SEQn by the even LUT's ENABLE.
        protected override bool IsEnabled() => !localEnableProtection && base.IsEnabled();

        // Exact C0 acceptance: PAC86 rejects protected register writes at
        // every tested byte/halfword/word lane, without a CPU abort. Reads
        // remain available. Other parts retain their existing behavior.
        protected override bool AllowBusWrite(long offset, int size, uint value)
        {
            if(!observedPacAccess) return true;
            var pac = Peer<PP_Pac>("pac");
            if(pac == null || !pac.IsWriteProtected(86)) return true;
            for(var p = offset; p < offset + size; p++)
            {
                var r = Lookup((int)p, out _);
                if(r != null && (r.Flags & FlagPac) != 0)
                {
                    pac.PeripheralError(86);
                    return false;
                }
            }
            return true;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "CTRL" && (written & we & Mask("CTRL", "SWRST")) != 0) return;   // reset next
            var en = Mask("LUTCTRL", "ENABLE");
            if(localEnableProtection &&
                ((r.Name == "CTRL" && (oldValue & Mask("CTRL", "ENABLE")) != 0) ||
                 (r.Name == "SEQCTRL" && (Lut(2 * idx) & en) != 0)))
            {
                // Measured C0: every protected SEQ register write reports
                // PAC86, including equal-value and reserved-only changes.
                // CTRL and LUT-local masked changes are quiet on this part.
                if(observedPacAccess && r.Name == "SEQCTRL" &&
                    (we & r.Enprot) != 0)
                {
                    Peer<PP_Pac>("pac")?.PeripheralError(86);
                }
                Set(r, idx, (Get(r, idx) & ~r.Enprot) | (oldValue & r.Enprot));
            }
            if(r.Name == "LUTCTRL" && ((!localEnableProtection && On()) || (oldValue & en) != 0))
            {
                // Only ENABLE takes (silicon)
                Set(r, idx, (oldValue & ~en) | (Get(r, idx) & en));
            }
            Eval(NowNs());
        }

        private void ResetTimes()
        {
            for(var n = 0; n < Luts; n++) evAt[n] = evEnd[n] = filtAt[n] = pulseEnd[n] = Never;
            seqAt[0] = seqAt[1] = Never;
        }

        protected override void ResetHold()
        {
            strobe = comb = filt = pulse = seq = outv = 0;
            ResetTimes();
            timer?.Del();
            if(timer != null)
            {
                RefreshTaps();
                Signal();
            }
        }

        private readonly int tccCount, acCount, sercomCount;
        private readonly bool localEnableProtection, observedEventInputs, observedPacAccess;
        private readonly int[] tccOuts;
        private readonly VTimer timer;
        private bool busy, dirty, hooked;
        private int io, ev, tc, tcc, ac, sercom, strobe;
        private readonly long[] evAt = new long[Luts], evEnd = new long[Luts], filtAt = new long[Luts], pulseEnd = new long[Luts];
        private int comb, filt, pulse, seq, outv;
        private readonly long[] seqAt = new long[2];
        private int outSig = -1, evoSig, tcSig, tccSig, sercomSig;
    }
}
