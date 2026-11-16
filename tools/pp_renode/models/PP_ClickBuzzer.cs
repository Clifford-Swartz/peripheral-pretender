//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// A piezo buzzer on a Click board, driven from one header pin, for Renode:
// a port of pp-qemu's hw/misc/click_buzzer.c.
//
// Buzz Click (MikroElektronika, schematic v100): the PWM pin drives the
// base of Q1 (BC846) through R1 10k; Q1 switches the EPT-14A4005P piezo
// transducer (R2 1k across it). The transducer has no oscillator of its
// own: it sounds at the frequency of the drive signal and stays silent
// under a constant level, high or low.
//
// The model times the rising edges of the drive signal (@inPin) on the
// virtual clock: "Frequency" is 1 / (the last full period), rounded to Hz,
// and "Duty" the high time of that period in per mille. The tone has ended
// once no edge has come for two periods (plus 1 ms): both read 0 then, and
// the next rising edge starts a new tone instead of ending a period that
// spans the silence. "Periods" counts the rising edges. Loudness, resonance
// (4 kHz) and the transistor are not modelled. Not checked against a
// physical Click.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_ClickBuzzer : PP_PadDevice
    {
        public PP_ClickBuzzer(IMachine machine, int inPin = -1, string port = "port")
            : base(machine, port)
        {
            this.inPin = inPin;
        }

        public uint Frequency =>
            Sounding() ? (uint)((NsPerSecond + periodNs / 2) / periodNs) : 0;

        public uint Duty =>
            Sounding() ? (uint)Math.Min(1000, (highNs * 1000 + periodNs / 2) / periodNs) : 0;

        public uint Periods => periods;

        // The level stays what the pin drives; the tone starts afresh
        public override void Reset()
        {
            riseNs = -1;
            edgeNs = 0;
            periodNs = 0;
            highNs = 0;
            pendingHighNs = 0;
            periods = 0;
        }

        protected override void OnConnect()
        {
            Input(inPin, SetIn);
        }

        private void SetIn(bool high)
        {
            if(high == level) return;
            var now = NowNs();
            var last = edgeNs;
            level = high;
            edgeNs = now;
            if(high)
            {
                if(riseNs >= 0 && (periodNs == 0 || now - last <= 2 * periodNs + NsPerMs))
                {
                    periodNs = now - riseNs;
                    highNs = pendingHighNs;
                }
                else
                {
                    periodNs = 0;           // after a silence: a new tone
                }
                riseNs = now;
                periods++;
            }
            else if(riseNs >= 0)
            {
                pendingHighNs = now - riseNs;
            }
        }

        // True while the last period is still the current tone
        private bool Sounding() => periodNs > 0 && NowNs() - edgeNs <= 2 * periodNs + NsPerMs;

        private const long NsPerSecond = 1000000000, NsPerMs = 1000000;

        private readonly int inPin;
        private bool level;
        private long riseNs = -1;           // last rising edge, -1: none yet
        private long edgeNs;                // last edge of either kind
        private long periodNs;              // last full period, 0: none
        private long highNs;                // high time in that period
        private long pendingHighNs;         // high time since riseNs
        private uint periods;
    }
}
