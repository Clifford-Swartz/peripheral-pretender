//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// RTT (6081), RTC (6056) and TRNG (6334) of the classic SAMs for Renode: a
// port of pp-qemu's hw/misc/mchp_sam_timekeep.c (DS60001527J 27, 28, 55).
// PP_SamRtt: a 32-bit counter on SLCK / RTPRES (or the RTC's 1 Hz, RTC1HZ),
//   the increment and alarm flags cleared by reading RTT_SR.
// PP_SamRtc: the BCD time and calendar on a 1 Hz tick of virtual time:
//   update requests granted at the next second (ACKUPD), the second, time,
//   calendar and alarm events, the 24- and 12-hour modes, RTC_VER's
//   validity bits checked on each write. Not modelled: the Persian
//   calendar, the crystal correction, RTCOUT, tamper.
//   RTT and RTC live in the backup domain: a system reset leaves them running.
// PP_SamTrng: a word whenever the key enabled it (and its clock runs); the
//   host's random numbers.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_SamRtt : PP_SamBlock
    {
        public PP_SamRtt(IMachine machine, string table, long size = 0x400, int pid = -1)
            : base(machine, table, size, pid)
        {
            timer = new VTimer(this, "rtt", _ => Tick());
            Arm();              // counting from power-on, as the RTC
        }

        private const uint MrRtpres = 0xFFFF, MrAlmien = 1u << 16, MrRttincien = 1u << 17;
        private const uint MrRttrst = 1u << 18, MrRttdis = 1u << 20, MrRtc1hz = 1u << 24;
        private const uint SrAlms = 1u << 0, SrRttinc = 1u << 1;

        protected override bool PorOnly => true;

        // Virtual nanoseconds between increments, 0 while it does not count
        private long PeriodNs()
        {
            var mr = Reg32("RTT_MR");
            var hz = Hz("slck");
            var pres = (mr & MrRtpres) != 0 ? mr & MrRtpres : 0x10000u;
            if((mr & MrRttdis) != 0) return 0;
            if((mr & MrRtc1hz) != 0) return 1000000000L;
            return hz == 0 ? 0 : (long)(pres * 1000000000UL / hz);
        }

        private void Arm()
        {
            var ns = PeriodNs();
            if(ns != 0) timer.Mod(NowNs() + ns);
            else timer.Del();
        }

        private void Tick()
        {
            count++;
            sr |= SrRttinc;
            // DS 28.4: the alarm comes when the counter passes RTT_AR
            if(count == Reg32("RTT_AR") + 1) sr |= SrAlms;
            UpdateIrq();
            Arm();
        }

        protected override bool ReadsHaveEffects => true;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name != "RTT_MR") return;
            if((written & MrRttrst) != 0) count = 0;
            SetReg32("RTT_MR", written & ~MrRttrst);
            if(((oldValue ^ written) & ~MrRttrst) != 0 || (written & MrRttrst) != 0 || !timer.Armed)
            {
                Arm();
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "RTT_VR") return count;
            var v = sr;
            if(sideEffects) sr = 0;
            return v;
        }

        protected override bool IrqPending()
        {
            var mr = Reg32("RTT_MR");
            return ((mr & MrAlmien) != 0 && (sr & SrAlms) != 0) ||
                   ((mr & MrRttincien) != 0 && (sr & SrRttinc) != 0);
        }

        protected override void ResetHold()
        {
            count = 0;
            sr = 0;
        }

        protected override void ResetExit() => Arm();

        private readonly VTimer timer;
        private uint count, sr;
    }

    public class PP_SamRtc : PP_SamBlock
    {
        public PP_SamRtc(IMachine machine, string table, long size = 0x400, int pid = -1)
            : base(machine, table, size, pid)
        {
            timer = new VTimer(this, "rtc", _ => Tick());
            // Running from power-on: Renode resets peripherals only on a
            // machine reset, so the first second starts here
            ResetExit();
        }

        private const long Second = 1000000000L;
        private const uint SrAckupd = 1u << 0, SrAlarm = 1u << 1, SrSec = 1u << 2;
        private const uint SrTimev = 1u << 3, SrCalev = 1u << 4;
        private const uint SrAll = SrAckupd | SrAlarm | SrSec | SrTimev | SrCalev;

        protected override bool PorOnly => true;

        private static uint FromBcd(uint v) => (v >> 4) * 10 + (v & 15);

        private static uint ToBcd(uint v) => ((v / 10) << 4) | (v % 10);

        private static bool BcdOk(uint v) => (v & 15) < 10 && (v >> 4) < 10;

        private static uint MonthDays(uint year, uint month)
        {
            uint[] days = { 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31 };
            if(month == 2 && year % 4 == 0 && (year % 100 != 0 || year % 400 == 0)) return 29;
            return month >= 1 && month <= 12 ? days[month - 1] : 31;
        }

        private uint Get(uint value, string reg, string field)
        {
            var m = Mask(reg, field);
            return m == 0 ? 0 : (value & m) >> (int)Ctz(m);
        }

        private uint Put(uint value, string reg, string field, uint v)
        {
            var m = Mask(reg, field);
            return (value & ~m) | ((v << (int)Ctz(m)) & m);
        }

        private uint T(uint v, string f) => Get(v, "RTC_TIMR", f);
        private uint C(uint v, string f) => Get(v, "RTC_CALR", f);

        private bool Hr12 => (Reg32("RTC_MR") & Mask("RTC_MR", "HRMOD")) != 0;

        // One day forward in RTC_CALR
        private uint NextDay(uint calr)
        {
            var cent = FromBcd(C(calr, "CENT"));
            var year = FromBcd(C(calr, "YEAR"));
            var month = FromBcd(C(calr, "MONTH"));
            var day = C(calr, "DAY");
            var date = FromBcd(C(calr, "DATE"));
            day = day % 7 + 1;
            if(++date > MonthDays(cent * 100 + year, month))
            {
                date = 1;
                if(++month > 12)
                {
                    month = 1;
                    if(++year > 99)
                    {
                        year = 0;
                        cent++;
                    }
                }
            }
            calr = Put(calr, "RTC_CALR", "CENT", ToBcd(cent));
            calr = Put(calr, "RTC_CALR", "YEAR", ToBcd(year));
            calr = Put(calr, "RTC_CALR", "MONTH", ToBcd(month));
            calr = Put(calr, "RTC_CALR", "DAY", day);
            return Put(calr, "RTC_CALR", "DATE", ToBcd(date));
        }

        // The hour of RTC_TIMR as 0..23, whatever HRMOD says
        private uint Hour24(uint timr)
        {
            var hour = FromBcd(T(timr, "HOUR"));
            if(Hr12)
            {
                hour %= 12;
                if(T(timr, "AMPM") != 0) hour += 12;
            }
            return hour;
        }

        private uint PutHour(uint timr, uint hour)
        {
            var pm = hour >= 12;
            if(Hr12)
            {
                hour = hour % 12 != 0 ? hour % 12 : 12;
                timr = Put(timr, "RTC_TIMR", "AMPM", pm ? 1u : 0u);
            }
            return Put(timr, "RTC_TIMR", "HOUR", ToBcd(hour));
        }

        private bool AlarmMatches()
        {
            var t = Reg32("RTC_TIMR");
            var c = Reg32("RTC_CALR");
            var ta = Reg32("RTC_TIMALR");
            var ca = Reg32("RTC_CALALR");
            uint A(string f) => Get(ta, "RTC_TIMALR", f);
            uint B(string f) => Get(ca, "RTC_CALALR", f);
            var any = A("SECEN") != 0 || A("MINEN") != 0 || A("HOUREN") != 0 ||
                      B("MTHEN") != 0 || B("DATEEN") != 0;
            if(A("SECEN") != 0 && A("SEC") != T(t, "SEC")) return false;
            if(A("MINEN") != 0 && A("MIN") != T(t, "MIN")) return false;
            if(A("HOUREN") != 0 && (A("HOUR") != T(t, "HOUR") || A("AMPM") != T(t, "AMPM"))) return false;
            if(B("MTHEN") != 0 && B("MONTH") != C(c, "MONTH")) return false;
            if(B("DATEEN") != 0 && B("DATE") != C(c, "DATE")) return false;
            return any;
        }

        // One second on: the events of DS 27.5
        private void Advance()
        {
            var cr = Reg32("RTC_CR");
            var timr = Reg32("RTC_TIMR");
            var calr = Reg32("RTC_CALR");
            var sec = FromBcd(T(timr, "SEC"));
            var min = FromBcd(T(timr, "MIN"));
            var hour = Hour24(timr);
            var timev = Get(cr, "RTC_CR", "TIMEVSEL");
            var calev = Get(cr, "RTC_CR", "CALEVSEL");
            bool newMin = false, newHour = false, newDay = false;
            if(++sec == 60)
            {
                sec = 0;
                newMin = true;
                if(++min == 60)
                {
                    min = 0;
                    newHour = true;
                    if(++hour == 24)
                    {
                        hour = 0;
                        newDay = true;
                    }
                }
            }
            timr = Put(timr, "RTC_TIMR", "SEC", ToBcd(sec));
            timr = Put(timr, "RTC_TIMR", "MIN", ToBcd(min));
            timr = PutHour(timr, hour);
            SetReg32("RTC_TIMR", timr);
            // TIMEVSEL: minute, hour, midnight, noon
            if((timev == 0 && newMin) || (timev == 1 && newHour) || (timev == 2 && newDay) ||
               (timev == 3 && newHour && hour == 12))
            {
                sr |= SrTimev;
            }
            if(newDay)
            {
                calr = NextDay(calr);
                SetReg32("RTC_CALR", calr);
                // CALEVSEL: each Monday, the 1st, January the 1st
                if((calev == 0 && C(calr, "DAY") == 1) || (calev == 1 && C(calr, "DATE") == 1) ||
                   (calev == 2 && C(calr, "DATE") == 1 && C(calr, "MONTH") == 1))
                {
                    sr |= SrCalev;
                }
            }
            if(AlarmMatches()) sr |= SrAlarm;
        }

        private void Tick()
        {
            var cr = Reg32("RTC_CR");
            sr |= SrSec;
            if((cr & (Mask("RTC_CR", "UPDTIM") | Mask("RTC_CR", "UPDCAL"))) != 0)
            {
                // Stopped for an update; it runs on when the request goes
                sr |= SrAckupd;
            }
            else
            {
                Advance();
            }
            UpdateIrq();
            next += Second;
            timer.Mod(next);
        }

        // RTC_VER: a time or date that is no time or date (DS 27.6.11)
        private void Check()
        {
            var t = Reg32("RTC_TIMR");
            var c = Reg32("RTC_CALR");
            uint sec = T(t, "SEC"), min = T(t, "MIN"), hour = T(t, "HOUR");
            uint cent = C(c, "CENT"), year = C(c, "YEAR"), month = C(c, "MONTH");
            uint date = C(c, "DATE"), day = C(c, "DAY");
            var badT = !BcdOk(sec) || !BcdOk(min) || !BcdOk(hour) || FromBcd(sec) > 59 ||
                       FromBcd(min) > 59 || FromBcd(hour) > (Hr12 ? 12u : 23u);
            var badC = !BcdOk(cent) || !BcdOk(year) || !BcdOk(month) || !BcdOk(date) ||
                       day == 0 || day > 7 || FromBcd(month) == 0 || FromBcd(month) > 12 ||
                       FromBcd(date) == 0 ||
                       FromBcd(date) > MonthDays(FromBcd(cent) * 100 + FromBcd(year), FromBcd(month));
            SetReg32("RTC_VER", (badT ? Mask("RTC_VER", "NVTIM") : 0) | (badC ? Mask("RTC_VER", "NVCAL") : 0));
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            switch(r.Name)
            {
                case "RTC_SCCR":
                    sr &= ~(written & SrAll);
                    break;
                case "RTC_TIMR":
                case "RTC_CALR":
                case "RTC_CR":
                    Check();
                    break;
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) => sr;

        protected override bool IrqPending() => (sr & Reg32("RTC_IMR")) != 0;

        protected override void ResetHold() => sr = 0;

        protected override void ResetExit()
        {
            if(timer.Armed) return;
            next = NowNs() + Second;
            timer.Mod(next);
        }

        private readonly VTimer timer;
        private long next;
        private uint sr;
    }

    public class PP_SamTrng : PP_SamBlock
    {
        public PP_SamTrng(IMachine machine, string table, long size = 0x400, int pid = -1)
            : base(machine, table, size, pid)
        {
        }

        private const uint TrngKey = 0x524E47;      // DS 55: TRNG_CR.KEY
        private const uint IsrDatrdy = 1u << 0;

        private bool Ready() => enabled && Pclk();

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if((written >> 8) == TrngKey) enabled = (written & 1) != 0;
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "TRNG_ISR") return Ready() ? IsrDatrdy : 0;
            if(!Ready()) return 0;
            var b = new byte[4];
            rng.NextBytes(b);
            return BitConverter.ToUInt32(b, 0);
        }

        protected override bool IrqPending() => Ready() && (Reg32("TRNG_IMR") & IsrDatrdy) != 0;

        protected override void OnPclk(int k, bool on) => UpdateIrq();

        protected override void ResetHold() => enabled = false;

        private readonly Random rng = new Random();
        private bool enabled;
    }
}
