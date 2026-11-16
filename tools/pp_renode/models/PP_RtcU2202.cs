//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// RTC (U2202) for Renode: a port of pp-qemu's hw/rtc/mchp_rtc_u2202.c, the
// Real-Time Counter of the SAM D2x/D1x/DA1/R21/HA1 (DS40001882H chapter
// 19), on the engine of PP_Rtc (U2250). GCLK_RTC, a GCLK channel here
// (PP_GclkU2102), feeds a 10-bit prescaler; the counter runs at GCLK_RTC /
// 2^PRESCALER and the PERn events at GCLK_RTC / 2^(n + 3).
//   MODE0  32-bit COUNT, COMP0, MATCHCLR
//   MODE1  16-bit COUNT wrapping at PER, COMP0/1
//   MODE2  CLOCK (seconds .. year 0-63, leap years every 4) with ALARM0,
//          MASK0.SEL and MATCHCLR; 24-hour format only
// Compare and alarm flags are set on the counter tick after the match, as
// is the clearing by MATCHCLR (which also sets OVF). Synchronization is
// instant: STATUS.SYNCBUSY reads 0, and COUNT/CLOCK read the live value, as
// a read-synchronized register does after its bus stall (14.3.1.3), with or
// without READREQ. Only a power reset resets the RTC (Table 16-2). The PERn
// events (this IP has no PER interrupt flags), CMPn and OVF go to the event
// system. Not modelled, as in pp-qemu: FREQCORR, CLKREP (12-hour format),
// INTFLAG.SYNCRDY.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_RtcU2202 : PP_RegBlock
    {
        public PP_RtcU2202(IMachine machine, string table, long size = 0x400, int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
            timer = new VTimer(this, "rtc", at => Advance(Math.Max(at, NowNs())));
        }

        // Offsets and the shared fields are the same in the three modes
        private const int ACtrl = 0x00, AEvctrl = 0x04, AIntflag = 0x08, ACount = 0x10,
            APer = 0x14, AComp = 0x18, AMask = 0x1C;
        private const uint Mode0 = 0, Mode1 = 1, Mode2 = 2;
        private const uint FlagCmp0 = 0x01, FlagOvf = 0x80;
        private const uint CtrlMatchclr = 0x80;
        private const uint EvCmpeo0 = 0x100, EvOvfeo = 0x8000;
        private const int RtcYears = 64;
        private const ulong SecsPerDay = 86400;
        private const int MaxSteps = 64;

        protected override bool PorOnly => true;      // DS Table 16-2

        protected override bool ReadsHaveEffects => true;

        private uint Mode() => (Peek(ACtrl, 2) >> 2) & 3;

        private uint Prescaler() => (Peek(ACtrl, 2) >> 8) & 0xF;

        private ulong ClkPeriod() => GclkPeriod();

        // GCLK_RTC may have changed: reschedule at the new rate
        protected override void OnClockChange() => Advance(NowNs());

        // QEMU's clock_ns_to_ticks() and clock_ticks_to_ns()
        private ulong NsToTicks(ulong ns)
        {
            var p = ClkPeriod();
            return p == 0 ? 0 : (ulong)(((UInt128)ns << 32) / p);
        }

        private ulong TicksToNsU(ulong ticks)
        {
            var v = ((UInt128)ClkPeriod() * ticks) >> 32;
            return v > ulong.MaxValue ? ulong.MaxValue : (ulong)v;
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

        // Event outputs: the PERn in @per, and for the INTFLAG bits @flags
        private void Events(uint per, uint flags)
        {
            var ev = Peek(AEvctrl, 2);
            for(var n = 0; n < 8; n++)
            {
                if((per & ev & (1u << n)) != 0) EventPulse("PER", n);
            }
            for(var n = 0; n < 2; n++)
            {
                if((flags & (FlagCmp0 << n)) != 0 && (ev & (EvCmpeo0 << n)) != 0) EventPulse("CMP", n);
            }
            if((flags & FlagOvf) != 0 && (ev & EvOvfeo) != 0) EventPulse("OVF", 0);
        }

        // The flagging counter tick: apply @flags and move the counter
        private void CountEvent(uint flags)
        {
            var matchclr = Mode() != Mode1 && (Peek(ACtrl, 2) & CtrlMatchclr) != 0;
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
            Poke(AIntflag, 1, Peek(AIntflag, 1) | flags);
            Events(0, flags);
        }

        // The counter after @n plain ticks (no flagging tick among them)
        private ulong Plain(ulong n)
        {
            var top = Top();
            // Quiet jumps may wrap: the counter is periodic over 0..TOP, or
            // over 0..COMP0 when MODE0 clears on match
            if(Mode() == Mode0 && (Peek(ACtrl, 2) & CtrlMatchclr) != 0 && value <= Peek(AComp, 4))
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

        // Earliest OSC tick of a PER edge whose event is enabled (@per: the
        // events it gives), or ulong.MaxValue
        private ulong NextPer(ulong osc, out uint per)
        {
            uint ev = Peek(AEvctrl, 2);
            var best = ulong.MaxValue;
            per = 0;
            if(Prescaler() == 0) return best;           // no periodic events (DS 19.6.9.1)
            for(var n = 0; n < 8; n++)
            {
                if((ev & (1u << n)) == 0) continue;
                var e = NextEdge(osc, n + 2);
                if(e < best) best = e;
            }
            for(var n = 0; n < 8 && best != ulong.MaxValue; n++)
            {
                if((ev & (1u << n)) != 0 && best % (2UL << (n + 2)) == (1UL << (n + 2))) per |= 1u << n;
            }
            return best;
        }

        private ulong OscAt(long now) => osc + NsToTicks((ulong)Math.Max(0, now - tBase));

        // Saturating: 2^32 counts at DIV1024 of a slow clock is past what a
        // nanosecond count can say
        private long TimeOf(ulong o)
        {
            var ns = TicksToNsU(o - osc);
            return ns >= (ulong)(long.MaxValue - tBase) ? long.MaxValue : tBase + (long)ns + 1;
        }

        // Bring the RTC up to @now and schedule the next event that matters
        private void Advance(long now)
        {
            var presc = Prescaler();
            for(var steps = 0; ; steps++)
            {
                uint cflags;
                ulong ticks;
                if(!running || ClkPeriod() == 0)
                {
                    tBase = now;
                    break;
                }
                var o = OscAt(now);
                var div = 1UL << (int)presc;
                var n = NextCountEvent(out cflags);
                var cntE = (osc / div + n) * div;
                var perE = NextPer(osc, out var pflags);
                // A counter event changes something unless its flags are set
                var flagging = (cflags & ~Peek(AIntflag, 1)) != 0 ||
                               (Peek(AEvctrl, 2) & (EvOvfeo | EvCmpeo0 | EvCmpeo0 << 1)) != 0 ||
                               ((cflags & FlagCmp0) != 0 && (Peek(ACtrl, 2) & CtrlMatchclr) != 0 &&
                                Mode() == Mode2);
                var e = Math.Min(flagging ? cntE : ulong.MaxValue, perE);
                if(e == ulong.MaxValue || steps >= MaxSteps)
                {
                    ticks = o / div - osc / div;
                    value = Plain(ticks);
                    tBase += (long)TicksToNsU(o - osc);
                    osc = o;
                    timer.Del();
                    break;
                }
                if(e > o)
                {
                    // Bring the counter up to now (no event on the way), then wait
                    ticks = o / div - osc / div;
                    value = Plain(ticks);
                    tBase += (long)TicksToNsU(o - osc);
                    osc = o;
                    timer.Mod(TimeOf(e));
                    break;
                }
                // Plain counter ticks before e, then the event itself
                ticks = e / div - osc / div;
                if(flagging && e == cntE)
                {
                    value = Plain(ticks - 1);
                    CountEvent(cflags);
                }
                else
                {
                    value = Plain(ticks);
                }
                if(e == perE) Events(pflags, 0);
                tBase = TimeOf(e) - 1;
                osc = e;
            }
            UpdateIrq();
        }

        // COUNT/CLOCK register image of the current value
        private uint Image() => Mode() == Mode2 ? SecsToClock(value) : (uint)value;

        // -- register hooks ----------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(sideEffects) Advance(NowNs());
            return r.Offset == ACount ? Image() : stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var now = NowNs();
            var val = Get(r, idx);
            switch(r.Offset)
            {
                case ACtrl:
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
            running = false;
            value = 0;
            osc = 0;
        }

        private readonly VTimer timer;
        private bool running;
        private ulong value, osc;
        private long tBase;
    }
}
