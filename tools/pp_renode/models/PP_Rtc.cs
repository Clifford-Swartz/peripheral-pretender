//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// RTC (U2250) for Renode: a port of pp-qemu's hw/rtc/mchp_rtc.c, which
// follows DS60001638E chapter 23 (PIC32CM MC00). It counts CLK_RTC_OSC
// (OSC32KCTRL.RTCCTRL, from PP_Gclk). A 10-bit prescaler divides it by
// 2^(PRESCALER-1) into the counter (PRESCALER 0: off); its bits 2-9 rising
// set PER0-7.
//   MODE0  32-bit COUNT, COMP0, MATCHCLR
//   MODE1  16-bit COUNT wrapping at PER, COMP0/1
//   MODE2  CLOCK (seconds .. year 0-63, leap years every 4) with ALARM0,
//          MASK0.SEL and MATCHCLR; 24-hour format only
// Compare and alarm flags are set on the counter tick after the match, as
// is the clearing by MATCHCLR (which also sets OVF). COUNT/CLOCK reads are
// current only with CTRLA.COUNTSYNC/CLOCKSYNC; otherwise they show the last
// synchronized value. Only power-on resets the RTC: it keeps counting
// across system resets (silicon). Synchronized writes without CLK_RTC_OSC
// keep their SYNCBUSY bits until it runs. Events PERn, CMPn and OVF go to
// PP_Evsys. A change of CLK_RTC_OSC is seen at the RTC's next access or
// event. Not modelled: FREQCORR, CLKREP (12-hour format), tamper.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Rtc : PP_RegBlock
    {
        public PP_Rtc(IMachine machine, string table, long size = 0x400, bool observedGpSharing = false)
            : base(machine, table, size)
        {
            this.observedGpSharing = observedGpSharing;
            timer = new VTimer(this, "rtc", at => Advance(Math.Max(at, NowNs())));
            gpTimer = new VTimer(this, "rtc-gp", at => FinishGp(Math.Max(at, NowNs())));
        }

        // Offsets and the shared fields are the same in the three modes
        private const int ACtrla = 0x00, ACtrlb = 0x02, AEvctrl = 0x04, AIntflag = 0x0C, ASyncbusy = 0x10,
            AFreqcorr = 0x14, ACount = 0x18, APer = 0x1C, AComp = 0x20, AMask = 0x24;
        private const uint Mode0 = 0, Mode1 = 1, Mode2 = 2;
        private const uint FlagCmp0 = 0x100, FlagOvf = 0x8000;
        private const uint CtrlaMatchclr = 0x80, CtrlaCountsync = 0x8000;
        private const int RtcYears = 64;
        private const ulong SecsPerDay = 86400;
        private const int MaxSteps = 64;

        protected override bool PorOnly => true;      // keeps running across resets

        protected override bool ReadsHaveEffects => true;

        private uint Mode() => (Peek(ACtrla, 2) >> 2) & 3;

        private uint Prescaler() => (Peek(ACtrla, 2) >> 8) & 0xF;

        private ulong ClkPeriod()
        {
            var gclk = Clocks;
            return gclk == null ? 0 : gclk.RtcPeriod();
        }

        // CLK_RTC_OSC may have changed: reschedule at the new rate
        protected override void OnClockChange()
        {
            Advance(NowNs());
            if(observedGpSharing) FinishGp(NowNs());
        }

        // Exact JH01 C0 observations: GP0EN gates both GP accesses and
        // disables the compare/alarm feature. A GP0 write stages through
        // GP1; GP1 can then be changed independently. No inference is made
        // here about other RTC IP versions/revisions.
        private bool GpEnabled => observedGpSharing && (Peek(ACtrlb, 2) & 1) != 0;
        private const uint GpBusy = 0x30000;

        private void FinishGp(long now)
        {
            if(!gpPending) return;
            if(ClkPeriod() == 0)
            {
                gpTimer?.Del();
                gpDone = long.MaxValue;
                return;
            }
            if(gpDone == long.MaxValue)
            {
                // Nominal asynchronous synchronization, not a measured
                // latency contract. Tests check busy onset and bounded
                // completion; exact phase/latency remains unqualified.
                gpDone = now + TicksToNs(2);
            }
            if(now < gpDone)
            {
                gpTimer.Mod(gpDone);
                return;
            }
            Poke(AGp, 4, gpValue);
            gpPending = false;
            gpTimer.Del();
        }

        // QEMU's clock_ns_to_ticks() and clock_ticks_to_ns()
        private ulong NsToTicks(ulong ns)
        {
            var p = ClkPeriod();
            return p == 0 ? 0 : (ulong)(((UInt128)ns << 32) / p);
        }

        private long TicksToNs(ulong ticks)
        {
            var v = ((UInt128)ClkPeriod() * ticks) >> 32;
            return v > long.MaxValue ? long.MaxValue : (long)(ulong)v;
        }

        // -- MODE2 calendar ----------------------------------------------------

        private static uint DaysInMonth(uint year, uint month)
        {
            uint[] days = { 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31 };
            return month == 2 && year % 4 == 0 ? 29 : days[month - 1];
        }

        private static uint Fld(uint clock, int shift, int width) => (clock >> shift) & ((1u << width) - 1);

        // CLOCK fields: SECOND 5:0, MINUTE 11:6, HOUR 16:12, DAY 21:17,
        // MONTH 25:22, YEAR 31:26
        private static ulong ClockToSecs(uint clock)
        {
            uint year = Fld(clock, 26, 6);
            uint month = Math.Max(1, Math.Min(12, Fld(clock, 22, 4)));
            uint day = Math.Max(1, Fld(clock, 17, 5));
            ulong days = 0;
            for(uint y = 0; y < year; y++) days += y % 4 == 0 ? 366UL : 365UL;
            for(uint m = 1; m < month; m++) days += DaysInMonth(year, m);
            days += day - 1;
            return days * SecsPerDay + Fld(clock, 12, 5) * 3600UL + Fld(clock, 6, 6) * 60UL + Fld(clock, 0, 6);
        }

        private static uint SecsToClock(ulong secs)
        {
            ulong days = secs / SecsPerDay, sod = secs % SecsPerDay;
            uint year = 0, month = 1;
            while(days >= (year % 4 == 0 ? 366UL : 365UL))
            {
                days -= year % 4 == 0 ? 366UL : 365UL;
                year++;
            }
            while(days >= DaysInMonth(year, month))
            {
                days -= DaysInMonth(year, month);
                month++;
            }
            return (year << 26) | (month << 22) | ((uint)(days + 1) << 17) |
                   ((uint)(sod / 3600) << 12) | ((uint)(sod / 60 % 60) << 6) | (uint)(sod % 60);
        }

        // Seconds from year 0 up to and including 23:59:59 December 31st, 63
        private static ulong SecsSpan() =>
            ClockToSecs(((uint)(RtcYears - 1) << 26) | (12u << 22) | (31u << 17)) + SecsPerDay;

        private uint MaskSel() => Peek(AMask, 1) & 7;

        // Seconds from @v to the next second (>= v) matching the alarm, or -1
        private long AlarmDistance(ulong v)
        {
            ulong[] period = { 0, 60, 3600, SecsPerDay };
            var sel = MaskSel();
            var alarm = Peek(AComp, 4);
            ulong tod = Fld(alarm, 12, 5) * 3600UL + Fld(alarm, 6, 6) * 60UL + Fld(alarm, 0, 6);
            if(sel == 0 || sel > 6) return -1;
            if(sel <= 3)
            {
                // Seconds, minutes:seconds or the time of day: periodic
                ulong p = period[sel], want = tod % p;
                return (long)((want + p - v % p) % p);
            }
            // A date part too: the alarm's time of day on a matching day
            for(ulong day = v / SecsPerDay, k = 0; k <= 4 * 366; k++)
            {
                var t = (day + k) * SecsPerDay + tod;
                if(t >= v && AlarmMatch(t)) return (long)(t - v);
            }
            return -1;
        }

        // Does second @secs match ALARM0 under MASK0.SEL?
        private bool AlarmMatch(ulong secs)
        {
            uint[] selMask = { 0, 0x0000003F, 0x00000FFF, 0x0001FFFF, 0x003FFFFF, 0x03FFFFFF, 0xFFFFFFFF };
            var sel = MaskSel();
            var m = sel < selMask.Length ? selMask[sel] : 0;
            return m != 0 && ((SecsToClock(secs) ^ Peek(AComp, 4)) & m) == 0;
        }

        // -- counting ----------------------------------------------------------

        private ulong Top()
        {
            switch(Mode())
            {
                case Mode1: return value > Peek(APer, 2) ? 0xFFFFUL : Peek(APer, 2);
                case Mode2: return SecsSpan() - 1;
                default: return 0xFFFFFFFFUL;
            }
        }

        // Counter ticks until the next flagging tick (the tick after a match,
        // or a wrap), and which flags it sets
        private ulong NextCountEvent(out uint flags)
        {
            ulong top = Top(), v = value, best = top - v + 1;
            var mode = Mode();
            flags = FlagOvf;
            if(GpEnabled) return best;
            if(mode == Mode2)
            {
                var d = AlarmDistance(v);
                if(d >= 0 && (ulong)d + 1 <= best)
                {
                    flags = (ulong)d + 1 == best ? FlagCmp0 | FlagOvf : FlagCmp0;
                    best = (ulong)d + 1;
                }
                return best;
            }
            for(var ch = 0; ch < (mode == Mode1 ? 2 : 1); ch++)
            {
                var size = mode == Mode1 ? 2 : 4;
                ulong cmp = Peek(AComp + ch * size, size);
                if(cmp < v || cmp > top) continue;      // reached only after a wrap
                var n = cmp - v + 1;
                if(n < best)
                {
                    best = n;
                    flags = FlagCmp0 << ch;
                }
                else if(n == best)
                {
                    flags |= FlagCmp0 << ch;
                }
            }
            return best;
        }

        // Event outputs for the INTFLAG bits @flags set: PERn, CMPn (ALARM0 in
        // MODE2) and OVF sit at the same bits in INTFLAG and EVCTRL
        private void Events(uint flags)
        {
            var ev = flags & Peek(AEvctrl, 4);
            for(var n = 0; n < 8; n++)
            {
                if((ev & (1u << n)) != 0) EventPulse("PER", n);
            }
            for(var n = 0; n < 2; n++)
            {
                if((ev & (FlagCmp0 << n)) != 0) EventPulse("CMP", n);
            }
            if((ev & FlagOvf) != 0) EventPulse("OVF", 0);
        }

        // The flagging counter tick: apply @flags and move the counter
        private void CountEvent(uint flags)
        {
            var matchclr = Mode() != Mode1 && (Peek(ACtrla, 2) & CtrlaMatchclr) != 0;
            if((flags & FlagCmp0) != 0 && matchclr)
            {
                flags |= FlagOvf;
                value = 0;
            }
            else if((flags & FlagOvf) != 0)
            {
                value = 0;
            }
            else
            {
                value++;
            }
            Poke(AIntflag, 2, Peek(AIntflag, 2) | flags);
            Events(flags);
        }

        // The counter after @n plain ticks (no flagging tick among them)
        private ulong Plain(ulong n)
        {
            var top = Top();
            // Quiet jumps may wrap: the counter is periodic over 0..TOP, or
            // over 0..COMP0 when MODE0 clears on match
            if(!GpEnabled && Mode() == Mode0 && (Peek(ACtrla, 2) & CtrlaMatchclr) != 0 && value <= Peek(AComp, 4))
            {
                top = Peek(AComp, 4);
            }
            if(value + n <= top) return value + n;
            return (value + n - top - 1) % (top + 1);
        }

        // OSC tick of the next rising edge of prescaler bit @bit after @osc
        private static ulong NextEdge(ulong osc, int bit)
        {
            ulong period = 2UL << bit, phase = 1UL << bit;
            var b = osc - osc % period + phase;
            return b > osc ? b : b + period;
        }

        // Earliest OSC tick of a PER edge whose flag is clear or whose event is
        // enabled (@per: the flags it sets), or ulong.MaxValue
        private ulong NextPer(ulong osc, out uint per)
        {
            uint flags = Peek(AIntflag, 2), ev = Peek(AEvctrl, 4);
            var best = ulong.MaxValue;
            per = 0;
            if(Prescaler() == 0) return best;           // no periodic events (DS 23.5.8.1)
            for(var n = 0; n < 8; n++)
            {
                if((flags & (1u << n)) != 0 && (ev & (1u << n)) == 0) continue;
                var e = NextEdge(osc, n + 2);
                if(e < best) best = e;
            }
            for(var n = 0; n < 8 && best != ulong.MaxValue; n++)
            {
                if(best % (2UL << (n + 2)) == (1UL << (n + 2))) per |= 1u << n;
            }
            return best;
        }

        private ulong OscAt(long now) => osc + NsToTicks((ulong)Math.Max(0, now - tBase));

        private long TimeOf(ulong o) => tBase + TicksToNs(o - osc) + 1;

        // Bring the RTC up to @now and schedule the next event that matters
        private void Advance(long now)
        {
            var presc = Prescaler();
            for(var steps = 0; ; steps++)
            {
                ulong cntE = ulong.MaxValue, ticks;
                uint cflags = 0;
                if(!running || ClkPeriod() == 0)
                {
                    tBase = now;
                    break;
                }
                var o = OscAt(now);
                var div = presc != 0 ? 1UL << (int)(presc - 1) : 0;
                if(div != 0)
                {
                    var n = NextCountEvent(out cflags);
                    cntE = (osc / div + n) * div;
                }
                var perE = NextPer(osc, out var pflags);
                // A counter event changes something unless its flags are set
                var flagging = (cflags & ~Peek(AIntflag, 2)) != 0 ||
                               (Peek(AEvctrl, 4) & 0x8300) != 0 ||
                               ((cflags & FlagCmp0) != 0 && (Peek(ACtrla, 2) & CtrlaMatchclr) != 0 &&
                                Mode() == Mode2);
                var e = Math.Min(flagging ? cntE : ulong.MaxValue, perE);
                if(e == ulong.MaxValue || steps >= MaxSteps)
                {
                    ticks = div != 0 ? o / div - osc / div : 0;
                    value = Plain(ticks);
                    tBase += TicksToNs(o - osc);
                    osc = o;
                    timer.Del();
                    break;
                }
                if(e > o)
                {
                    // Bring the counter up to now (no event on the way), then wait
                    ticks = div != 0 ? o / div - osc / div : 0;
                    value = Plain(ticks);
                    tBase += TicksToNs(o - osc);
                    osc = o;
                    timer.Mod(TimeOf(e));
                    break;
                }
                // Plain counter ticks before e, then the event itself
                ticks = div != 0 ? e / div - osc / div : 0;
                if(flagging && e == cntE)
                {
                    value = Plain(ticks - 1);
                    CountEvent(cflags);
                }
                else
                {
                    value = Plain(ticks);
                }
                if(e == perE)
                {
                    Poke(AIntflag, 2, Peek(AIntflag, 2) | pflags);
                    Events(pflags);
                }
                tBase = TimeOf(e) - 1;
                osc = e;
            }
            UpdateIrq();
        }

        // COUNT/CLOCK register image of the current value
        private uint Image() => Mode() == Mode2 ? SecsToClock(value) : (uint)value;

        // -- [e5x] tamper (SAM D5x/E5x, pp-qemu's rtc_tamper()) -----------------

        // The bench's tamper inputs, a bit each (pp-qemu's "tamper-in"): the
        // edge TAMPCTRL.TAMLVLn selects on input n sets TAMPID.TAMPIDn and
        // INTFLAG.TAMPER when INnACT is WAKE, CAPTURE or ACTL; CAPTURE also
        // takes COUNT/CLOCK into TIMESTAMP unless the last one is still
        // flagged; CTRLA.BKTRST and GPTRST erase BKUP and GP. Not modelled:
        // debouncing, ACTL's active layer, the tamper event.
        public uint TamperIn
        {
            get => tamperIn;
            set
            {
                var old = tamperIn;
                tamperIn = value;
                for(var n = 0; n < NTamper; n++)
                {
                    var rising = ((Peek(ATampctrl, 4) >> (16 + n)) & 1) != 0;
                    if((((old ^ value) >> n) & 1) != 0 && (((value >> n) & 1) != 0) == rising) Tamper(n);
                }
            }
        }

        private const int ATampctrl = 0x60, ATimestamp = 0x64, ATampid = 0x68, AGp = 0x40, ABkup = 0x80;
        private const int NTamper = 5;

        private void Tamper(int n)
        {
            var act = (Peek(ATampctrl, 4) >> (2 * n)) & 3;
            var tamperFlag = Mask("INTFLAG", "TAMPER");
            if(act == 0 || tamperFlag == 0) return;
            Advance(NowNs());
            var flags = Peek(AIntflag, 2);
            if(act == 2 && (flags & tamperFlag) == 0) Poke(ATimestamp, 4, Image());
            Poke(ATampid, 4, Peek(ATampid, 4) | (1u << n));
            var ctrla = Peek(ACtrla, 2);
            var bkup = Find("BKUP");
            var gp = Find("GP");
            if((ctrla & Mask("CTRLA", "BKTRST")) != 0 && bkup != null)
            {
                for(var i = 0; i < bkup.Count; i++) Poke(ABkup + 4 * i, 4, 0);
            }
            if((ctrla & Mask("CTRLA", "GPTRST")) != 0 && gp != null)
            {
                for(var i = 0; i < gp.Count; i++) Poke(AGp + 4 * i, 4, 0);
            }
            Poke(AIntflag, 2, flags | tamperFlag);
            UpdateIrq();
        }

        private uint tamperIn;

        // -- register hooks ----------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var now = NowNs();
            if(sideEffects)
            {
                if(observedGpSharing) FinishGp(now);
                Advance(now);
            }
            if(observedGpSharing)
            {
                if(r.Offset == AGp) return GpEnabled ? Peek(AGp + idx * 4, 4) : 0;
                if(r.Offset == AComp && GpEnabled) return 0;
            }
            switch(r.Offset)
            {
                case ACount:
                    // Valid only with read synchronization on (DS 23.5.2.3)
                    if((Peek(ACtrla, 2) & CtrlaCountsync) != 0) Poke(ACount, r.Size, Image());
                    return Peek(ACount, r.Size);
                case ASyncbusy:
                    if(ClkPeriod() != 0) syncPending = 0;
                    return syncPending | (gpPending ? GpBusy : 0);
                default:
                    return stored;
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var now = NowNs();
            var val = Get(r, idx);
            if(observedGpSharing && r.Offset == AGp)
            {
                if(!GpEnabled)
                {
                    Set(r, idx, oldValue); // disabled GP writes are ignored
                }
                else if(idx == 0)
                {
                    Set(r, idx, oldValue); // read buffer updates after sync
                    Poke(AGp + 4, 4, val);
                    gpValue = val;
                    gpPending = true;
                    gpDone = long.MaxValue;
                    FinishGp(now);
                }
                // GP1 is the unsynchronized independent staging buffer.
                return;
            }
            if(r.Syncbusy != 0 && ClkPeriod() == 0)
            {
                syncPending |= r.Offset == ACtrla ? written & we & r.Syncbusy :
                               r.Syncbusy << (r.Count > 1 ? idx : 0);
            }
            switch(r.Offset)
            {
                case ACtrla:
                    if((written & we & CtrlSwrst) != 0) return;      // the block resets next
                    if((val & ~oldValue & CtrlEnable) != 0)
                    {
                        running = true;
                        osc = 0;            // the prescaler starts with the RTC
                        tBase = now;
                    }
                    else if((oldValue & ~val & CtrlEnable) != 0)
                    {
                        Advance(now);
                        running = false;
                    }
                    break;
                case ACount:
                    Advance(now);
                    value = Mode() == Mode2 ? ClockToSecs(val) : val;
                    break;
            }
            Advance(now);
        }

        protected override void ResetHold()
        {
            timer?.Del();
            gpTimer?.Del();
            running = false;
            value = 0;
            osc = 0;
            syncPending = 0;
            gpPending = false;
            gpValue = 0;
            gpDone = long.MaxValue;
        }

        private readonly VTimer timer;
        private readonly VTimer gpTimer;
        private readonly bool observedGpSharing;
        private bool gpPending;
        private uint gpValue;
        private long gpDone = long.MaxValue;
        private bool running;
        private ulong value, osc;
        private long tBase;
        private uint syncPending;
    }
}
