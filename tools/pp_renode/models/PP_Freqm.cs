//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// FREQM (U2257) for Renode: a port of pp-qemu's hw/misc/mchp_freqm.c. It
// counts periods of GCLK_FREQM_MSR (@gclkChannel) during REFNUM periods of
// GCLK_FREQM_REF (@refChannel), as the PIC32CM MC00 (rev A1, firmware/
// hello APP=freqmprobe) showed:
//   - VALUE = REFNUM * f_MSR / f_REF, rounded down; REFNUM = 0 counts as
//     512. A count beyond 24 bits keeps its low 24 bits and sets
//     STATUS.OVF, which disabling clears.
//   - A measurement lasts REFNUM + 2.5 reference periods from START; BUSY
//     reads 1 meanwhile and VALUE the count so far; at the end DONE sets.
//   - START while busy or disabled is ignored. Disabling aborts: BUSY and
//     VALUE read 0, no DONE. Without a reference clock the measurement
//     waits for it and then takes the whole window; without a measured
//     clock VALUE is 0.
// Measured-clock divider changes integrate each rate over its active part
// of the window (checked on JH01 C0 by APP=freqmstep). Not modelled: the
// synchronizer's error of a count or two, SYNCBUSY, or reference-rate
// changes during a window. A stopped reference restarts a whole window.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Freqm : PP_RegBlock
    {
        public PP_Freqm(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, int refChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
            this.refChannel = refChannel;
            timer = new VTimer(this, "freqm", _ => Done());
        }

        private const uint ValueMask = 0xFFFFFF;

        private bool On() => Field("CTRLA", "ENABLE") != 0;

        private ulong RefNum()
        {
            var n = Field("CFGA", "REFNUM");
            return n != 0 ? n : 512;            // silicon
        }

        private ulong RefPeriod()
        {
            var gclk = Clocks;
            return gclk == null || refChannel < 0 ? 0 : gclk.ChannelPeriod(refChannel);
        }

        protected override void OnClockChange()
        {
            // The tree already contains the new rate. Account for time at
            // the cached old rate before accepting it, including a gate-off.
            SampleCount((UInt128)(ulong)NowNs() << 32);
            measuredPeriod = GclkPeriod();
            CheckRef();
        }

        private static long TicksToNs(ulong period, ulong ticks)
        {
            var v = ((UInt128)period * ticks) >> 32;
            return v > long.MaxValue ? long.MaxValue : (long)(ulong)v;
        }

        private void SetBusy(bool on)
        {
            busy = on;
            var m = Mask("STATUS", "BUSY");
            SetReg32("STATUS", on ? Reg32("STATUS") | m : Reg32("STATUS") & ~m);
        }

        // Q32 cycles retain sub-cycle contributions across clock changes.
        // The conceptual end keeps fractional ns so static integer ratios
        // remain exact even though the completion timer uses whole ns.
        private void SampleCount(UInt128 now)
        {
            if(!busy || waiting) return;
            if(now > endQ32) now = endQ32;
            if(now <= sampleQ32) return;
            if(measuredPeriod != 0)
            {
                cyclesQ32 += ((now - sampleQ32) << 32) / measuredPeriod;
            }
            sampleQ32 = now;
        }

        // The window from now: counting after 2.5 reference periods, REFNUM long
        private void Arm()
        {
            var r = RefPeriod();
            waiting = r == 0;
            if(waiting) return;
            windowNs = NowNs() + TicksToNs(r, 5) / 2;
            sampleQ32 = (UInt128)(ulong)windowNs << 32;
            endQ32 = sampleQ32 + (UInt128)r * RefNum();
            cyclesQ32 = 0;
            measuredPeriod = GclkPeriod();
            timer.Mod(windowNs + TicksToNs(r, RefNum()));
        }

        private void Done()
        {
            SampleCount(endQ32);
            var count = (ulong)((cyclesQ32 + ((UInt128)1 << 31)) >> 32);
            if(count > ValueMask) SetReg32("STATUS", Reg32("STATUS") | Mask("STATUS", "OVF"));
            SetReg32("VALUE", (uint)(count & ValueMask));
            SetBusy(false);
            SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "DONE"));
            UpdateIrq();
        }

        private void Abort()
        {
            timer.Del();
            waiting = false;
            SetBusy(false);
        }

        // The reference clock started or stopped while measuring
        private void CheckRef()
        {
            if(!busy) return;
            if(RefPeriod() == 0 && !waiting)
            {
                timer.Del();                    // stalls until it runs again
                waiting = true;
            }
            else if(RefPeriod() != 0 && waiting)
            {
                Arm();                          // the whole window from now
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            CheckRef();
            // VALUE: the count so far while measuring
            if(!busy) return stored;
            if(waiting) return 0;
            SampleCount((UInt128)(ulong)NowNs() << 32);
            return (uint)((cyclesQ32 >> 32) & ValueMask);
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            CheckRef();
            switch(r.Name)
            {
                case "CTRLA":
                    if(!On() && (oldValue & Mask("CTRLA", "ENABLE")) != 0)
                    {
                        // Silicon: no DONE, VALUE and OVF cleared
                        Abort();
                        SetReg32("VALUE", 0);
                        SetReg32("STATUS", 0);
                    }
                    break;
                case "CTRLB":
                    if((written & we & Mask("CTRLB", "START")) != 0 && On() && !busy)
                    {
                        SetBusy(true);
                        Arm();
                    }
                    break;
            }
        }

        protected override void ResetHold()
        {
            timer?.Del();
            busy = false;
            waiting = false;
            cyclesQ32 = sampleQ32 = endQ32 = 0;
            measuredPeriod = 0;
        }

        private readonly int refChannel;
        private readonly VTimer timer;
        private bool busy, waiting;
        private long windowNs;
        private ulong measuredPeriod;
        private UInt128 cyclesQ32, sampleQ32, endQ32;
    }
}
