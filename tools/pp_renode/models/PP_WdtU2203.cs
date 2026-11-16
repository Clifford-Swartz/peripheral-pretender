//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// WDT (U2203) for Renode: a port of pp-qemu's hw/misc/mchp_wdt_u2203.c, the
// Watchdog Timer of the SAM D2x/D1x/DA1/R21/HA1 (DS40001882H chapter 18).
// The WDT counts GCLK_WDT (PP_GclkU2102's channel), and stands still while
// that clock does. Normal mode: the early warning after EWOFFSET clocks, if
// that is below PER (18.6.4), the reset after PER clocks. Window mode: the
// early warning at the end of the closed window, after WINDOW clocks, the
// reset after WINDOW + PER clocks, and a clear in the closed window resets.
// CLEAR with anything but 0xA5 resets at once. ALWAYSON holds until a power
// reset (Table 16-2) and keeps the WDT running whatever ENABLE says; CONFIG
// and EWCTRL are then read-only. Synchronization is instant: STATUS.SYNCBUSY
// reads 0. CTRL, CONFIG and EWCTRL load from the NVM user row at a reset
// (18.6.2.2, 10.3.1: @userRow, its first 64 bits). The reset goes through
// the PM (PP_PmU2206: RCAUSE.WDT).
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_WdtU2203 : PP_RegBlock
    {
        public PP_WdtU2203(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, long userRow0 = 0xFFFFFFFF, long userRow1 = 0xFFFFFFFF)
            : base(machine, table, size, gclkChannel)
        {
            row = (ulong)(uint)userRow0 | (ulong)(uint)userRow1 << 32;
            timer = new VTimer(this, "wdt", _ => Update());
            ResetExit();        // the user row's configuration from the start
        }

        private const uint ClearKey = 0xA5, MaxField = 0xB;

        private uint On => Mask("CTRL", "ENABLE") | Mask("CTRL", "ALWAYSON");

        protected override bool IsEnabled() => (Reg32("CTRL") & On) != 0;

        private static ulong Cycles(uint field) => 8UL << (int)Math.Min(field, MaxField);

        private bool Window() => Field("CTRL", "WEN") != 0;

        // Clocks from the start of a period to the reset, and to the early warning
        private void Deadlines(out ulong reset, out ulong ew)
        {
            var per = Cycles(Field("CONFIG", "PER"));
            var win = Cycles(Field("CONFIG", "WINDOW"));
            var off = Cycles(Field("EWCTRL", "EWOFFSET"));
            if(Window())
            {
                reset = win + per;
                ew = win;
            }
            else
            {
                reset = per;
                ew = off < per ? off : ulong.MaxValue;
            }
        }

        // -- GCLK_WDT ----------------------------------------------------------

        // A change of GCLK_WDT: count at the old rate up to now
        private void CheckClock()
        {
            var p = GclkPeriod();
            if(p == period) return;
            var now = NowNs();
            if(running && period != 0) nowDone = Elapsed(now);
            tStart = now;
            period = p;
        }

        protected override void OnClockChange()
        {
            CheckClock();
            Update();
        }

        // QEMU's clock_ticks_to_ns() and clock_ns_to_ticks()
        private long Ns(ulong clocks)
        {
            var v = ((UInt128)period * clocks) >> 32;
            return v > long.MaxValue ? long.MaxValue : (long)(ulong)v;
        }

        private ulong Elapsed(long now) =>
            nowDone + (period == 0 || now <= tStart ? 0 : (ulong)(((UInt128)(ulong)(now - tStart) << 32) / period));

        private void ResetSystem()
        {
            timer.Del();
            running = false;
            var pm = Peer<IPP_ResetController>("pm") ?? Peer<IPP_ResetController>("rstc");
            pm?.SystemReset("WDT");
        }

        // Act on what is due by now, then arm the timer for what comes next
        private void Update()
        {
            if(timer == null) return;
            CheckClock();
            var now = NowNs();
            if(!running || period == 0)
            {
                timer.Del();
                return;
            }
            Deadlines(out var reset, out var ew);
            var done = Elapsed(now);
            if(!ewDone && done >= ew)
            {
                ewDone = true;
                SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "EW"));
                UpdateIrq();
            }
            if(done >= reset)
            {
                ResetSystem();
                return;
            }
            var next = !ewDone && ew < reset ? ew : reset;
            var at = Ns(next - nowDone);
            timer.Mod(at >= long.MaxValue - tStart - 1 ? long.MaxValue : tStart + at + 1);
        }

        private void Restart()
        {
            CheckClock();
            tStart = NowNs();
            nowDone = 0;
            ewDone = false;
            Update();
        }

        private void UpdateRunning()
        {
            var on = (Reg32("CTRL") & On) != 0;
            if(on && !running)
            {
                running = true;
                Restart();
            }
            else if(!on)
            {
                running = false;
                timer?.Del();
            }
        }

        // -- register hooks ----------------------------------------------------

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            switch(r.Name)
            {
                case "CTRL":
                    if(alwaysOn) SetReg32("CTRL", Reg32("CTRL") | Mask("CTRL", "ALWAYSON"));
                    alwaysOn = (Reg32("CTRL") & Mask("CTRL", "ALWAYSON")) != 0;
                    UpdateRunning();
                    break;
                case "CLEAR":
                    if(!running) break;             // the data sheet leaves this open
                    if((written & we & 0xFF) != ClearKey)
                    {
                        ResetSystem();
                        break;
                    }
                    if(Window())
                    {
                        Deadlines(out _, out var ew);
                        CheckClock();
                        if(Elapsed(NowNs()) < ew)
                        {
                            ResetSystem();          // in the closed window
                            break;
                        }
                    }
                    Restart();
                    break;
            }
        }

        // Reset values from the NVM user row (DS Table 10-7)
        private void LoadFuses()
        {
            uint ctrl = 0;
            if(((row >> 25) & 1) != 0) ctrl |= Mask("CTRL", "ENABLE");
            if(((row >> 26) & 1) != 0) ctrl |= Mask("CTRL", "ALWAYSON");
            if(((row >> 39) & 1) != 0) ctrl |= Mask("CTRL", "WEN");
            var per = Mask("CONFIG", "PER");
            var win = Mask("CONFIG", "WINDOW");
            var config = (((uint)(row >> 27) & 0xF) << (int)Ctz(per) & per) |
                         (((uint)(row >> 31) & 0xF) << (int)Ctz(win) & win);
            SetReg32("CTRL", ctrl);
            SetReg32("CONFIG", config);
            SetReg32("EWCTRL", (uint)(row >> 35) & 0xF);
        }

        protected override void ResetHold()
        {
            timer?.Del();
            running = false;
            ewDone = false;
            nowDone = 0;
        }

        protected override void ResetExit()
        {
            var keep = configured && alwaysOn;
            LoadFuses();
            if(keep) SetReg32("CTRL", Reg32("CTRL") | Mask("CTRL", "ALWAYSON"));
            alwaysOn = (Reg32("CTRL") & Mask("CTRL", "ALWAYSON")) != 0;
            configured = true;
            UpdateRunning();
        }

        private readonly VTimer timer;
        private readonly ulong row;
        private bool alwaysOn, configured, running, ewDone;
        private long tStart;
        private ulong nowDone, period;
    }
}
