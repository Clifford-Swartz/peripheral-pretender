//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// WDT (U2251) for Renode: a port of the WDT of pp-qemu's
// hw/misc/mchp_sysctrl.c. It counts CLK_WDT_OSC, the 1.024 kHz output of
// OSCULP32K, with its edges at whole multiples of 1/1024 s of virtual time,
// in edge numbers. Timings are the PIC32CM MC00's (firmware/hello
// APP=wdtprobe):
//   - a write that changes CTRLA.ENABLE, WEN or ALWAYSON synchronizes until
//     the first edge at least 3 T - T/32 after it, a CLEAR write until the
//     third edge after it; SYNCBUSY meanwhile;
//   - the count starts one edge before an enable completes, and restarts
//     when a CLEAR with the key completes;
//   - early warning after EWOFFSET clocks, only when below PER (normal
//     mode), or after WINDOW clocks (window mode); the reset after PER
//     (normal) or WINDOW + PER clocks (window);
//   - a CLEAR with another value resets when it completes, one edge later
//     while the WDT is disabled; so does the key in the closed window;
//   - reserved PER, WINDOW and EWOFFSET values count as 0xB (16384);
//   - ALWAYSON holds until power-on: it survives system resets, keeps
//     ENABLE, and leaves WEN writable.
// The reset goes through the RSTC (PP_Rstc: RCAUSE.WDT).
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Wdt : PP_RegBlock
    {
        public PP_Wdt(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
            timer = new VTimer(this, "wdt", _ => Update());
            ctrlaDone = clearDone = resetAt = None;
            // A WDT the user row enables counts from power-on: PP_RegBlock's
            // power-on reset runs ResetExit when the machine starts
        }

        private const long Hz = 1024;
        private const long None = long.MaxValue;

        private uint On => Mask("CTRLA", "ENABLE") | Mask("CTRLA", "ALWAYSON");

        private uint Synced => On | Mask("CTRLA", "WEN");

        protected override bool IsEnabled() => (Reg32("CTRLA") & On) != 0;

        private static long EdgeNs(long n) => (long)((UInt128)(ulong)n * 1000000000UL / (ulong)Hz);

        // The first edge at or after @ns
        private static long EdgeFrom(long ns)
        {
            var n = (long)((UInt128)(ulong)ns * (ulong)Hz / 1000000000UL);
            return EdgeNs(n) < ns ? n + 1 : n;
        }

        private static uint Cycles(uint field) => 8u << (int)Math.Min(field, 0xB);

        private uint Config(bool window) => Cycles(Field("CONFIG", window ? "WINDOW" : "PER"));

        // The edges of this period's early warning and time-out
        private void Deadlines(out long ew, out long timeout)
        {
            var ewo = Cycles(Field("EWCTRL", "EWOFFSET"));
            var per = Config(false);
            var win = Config(true);
            ew = timeout = None;
            if(!running) return;
            if(window)
            {
                ew = origin + win;
                timeout = origin + win + per;
            }
            else
            {
                ew = ewo < per ? origin + ewo : None;
                timeout = origin + per;
            }
            if(!ewArmed) ew = None;
        }

        private void CtrlaDone(long n)
        {
            var ctrla = Reg32("CTRLA");
            var run = (ctrla & On) != 0;
            ctrlaDone = None;
            ctrlaBusy = 0;
            if(run && !running)
            {
                origin = n - 1;
                ewArmed = true;
            }
            running = run;
            window = (ctrla & Mask("CTRLA", "WEN")) != 0;
        }

        private void ClearDone(long n)
        {
            clearDone = None;
            if(clearValue != EnumOf("CLEAR", "CLEAR", "KEY"))
            {
                resetAt = running ? n : n + 1;      // wrong key: system reset
            }
            else if(running && window && n < origin + Config(true))
            {
                resetAt = n;                        // cleared in the closed window
            }
            else if(running)
            {
                origin = n;
                ewArmed = true;
            }
        }

        // Run every event due by now, then arm the timer for the next one
        private void Update()
        {
            var now = NowNs();
            for(;;)
            {
                Deadlines(out var ew, out var timeout);
                var next = Math.Min(Math.Min(ctrlaDone, clearDone), Math.Min(Math.Min(ew, timeout), resetAt));
                if(next == None)
                {
                    timer.Del();
                    return;
                }
                if(EdgeNs(next) > now)
                {
                    timer.Mod(EdgeNs(next));
                    return;
                }
                if(next == ctrlaDone) CtrlaDone(next);
                else if(next == clearDone) ClearDone(next);
                else if(next == ew)
                {
                    SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "EW"));
                    ewArmed = false;
                    UpdateIrq();
                }
                else
                {
                    // The time-out, or a reset that a CLEAR asked for
                    running = false;
                    ctrlaDone = clearDone = resetAt = None;
                    timer.Del();
                    Peer<IPP_ResetController>("rstc")?.SystemReset("WDT");
                    return;
                }
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name != "SYNCBUSY") return stored;
            var now = NowNs();
            uint busy = 0;
            if(ctrlaDone != None && EdgeNs(ctrlaDone) > now) busy |= ctrlaBusy;
            if(clearDone != None && EdgeNs(clearDone) > now) busy |= Mask("SYNCBUSY", "CLEAR");
            return busy;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var now = NowNs();
            var t = EdgeNs(1);
            var val = Get(r, idx);
            switch(r.Name)
            {
                case "CTRLA":
                {
                    var alwaysOn = Mask("CTRLA", "ALWAYSON");
                    var wen = Mask("CTRLA", "WEN");
                    if((oldValue & alwaysOn) != 0)
                    {
                        val = (oldValue & ~wen) | (written & wen);
                        Set(r, idx, val);
                    }
                    if((val & alwaysOn) != 0) alwaysOnLatched = true;
                    var changed = (oldValue ^ val) & Synced;
                    if(changed == 0) break;
                    ctrlaBusy |= changed & (Mask("CTRLA", "ENABLE") | wen);
                    if((changed & alwaysOn) != 0) ctrlaBusy |= Mask("SYNCBUSY", "ALWAYSON");
                    ctrlaDone = EdgeFrom(now + 3 * t - t / 32);
                    Update();
                    break;
                }
                case "CLEAR":
                {
                    // Write-only; a write while one is synchronizing is dropped
                    Set(r, idx, 0);
                    if(clearDone != None) break;
                    var n = EdgeFrom(now);
                    if(EdgeNs(n) == now) n++;
                    var cm = Mask("CLEAR", "CLEAR");
                    clearValue = (written & cm) >> (int)Ctz(cm);
                    clearDone = n + 2;
                    Update();
                    break;
                }
            }
        }

        protected override void ResetHold()
        {
            timer?.Del();
            running = window = ewArmed = false;
            ctrlaBusy = clearValue = 0;
            origin = 0;
            ctrlaDone = clearDone = resetAt = None;
            if(alwaysOnLatched) SetReg32("CTRLA", Reg32("CTRLA") | Mask("CTRLA", "ALWAYSON"));
        }

        // Enabled by the user row (or ALWAYSON): counting from the reset
        protected override void ResetExit()
        {
            var ctrla = Reg32("CTRLA");
            if((ctrla & On) == 0) return;
            alwaysOnLatched |= (ctrla & Mask("CTRLA", "ALWAYSON")) != 0;
            running = true;
            window = (ctrla & Mask("CTRLA", "WEN")) != 0;
            ewArmed = true;
            origin = EdgeFrom(NowNs());
            Update();
        }

        private readonly VTimer timer;
        private bool alwaysOnLatched, running, window, ewArmed;
        private uint ctrlaBusy, clearValue;
        private long origin, ctrlaDone, clearDone, resetAt;
    }
}
