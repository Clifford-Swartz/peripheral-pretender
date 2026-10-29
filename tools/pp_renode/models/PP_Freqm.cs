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
// Not modelled: the synchronizer's error of a count or two, SYNCBUSY,
// clock changes during a window. A reference clock that starts or stops is
// seen at the FREQM's next access.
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

        protected override void OnClockChange() => CheckRef();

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

        // Periods of the measured clock in @len of the reference clock's
        // periods, to nearest (whole ratios on silicon stay whole)
        private ulong Count(ulong len)
        {
            var msr = GclkPeriod();
            if(msr == 0) return 0;
            return (ulong)(((UInt128)len * RefPeriod() + msr / 2) / msr);
        }

        // The window from now: counting after 2.5 reference periods, REFNUM long
        private void Arm()
        {
            var r = RefPeriod();
            waiting = r == 0;
            if(waiting) return;
            windowNs = NowNs() + TicksToNs(r, 5) / 2;
            timer.Mod(windowNs + TicksToNs(r, RefNum()));
        }

        private void Done()
        {
            var count = Count(RefNum());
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
            var now = NowNs();
            var msr = GclkPeriod();
            if(waiting || now < windowNs || msr == 0) return 0;
            return (uint)((((UInt128)(ulong)(now - windowNs) << 32) / msr) & ValueMask);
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
        }

        private readonly int refChannel;
        private readonly VTimer timer;
        private bool busy, waiting;
        private long windowNs;
    }
}
