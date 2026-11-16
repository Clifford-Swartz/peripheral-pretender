//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DC Motor Click: DRV8833 H-bridge behind a 74HC4053, with a motor on it,
// for Renode: a port of pp-qemu's hw/misc/click_dcmotor.c.
//
// DC Motor Click (MikroElektronika, schematic v101): a 74HC4053 routes the
// PWM pin and SELECT1 (RST) to bridge A (AIN1, AIN2) while SELECT2 (CS) is
// low, to bridge B (BIN2, BIN1) while it is high; the two bridges' outputs
// are tied together onto the motor terminals, and the unselected bridge's
// inputs fall to the DRV8833's pull-downs (coast). With the DRV8833 truth
// table (TI SLVSAR1), PWM duty d:
//
//   SEL1 SEL2   OUT1/OUT2        drive
//    0    0     forward, fast    +d       (off time: coast)
//    0    1     reverse, fast    -d
//    1    1     forward, slow    +(1 - d) (off time: brake)
//    1    0     reverse, slow    -(1 - d)
//
// nSLEEP (AN, R3 47k pull-up) low puts the bridges to sleep (coast); they
// drive again 1 ms after it rises. nFAULT (INT, R4 2k2 pull-up, the FAULT
// LED) goes low while "Fault" is set, the bridge off meanwhile;
// overcurrent, thermal and undervoltage protection are not modelled.
//
// The PWM duty is timed on the virtual clock as the Buzz Click's: the last
// full period's high time; a constant level (no edge for two periods plus
// 1 ms) is 0 or 100 %. Every 10 ms the motor's speed moves toward drive
// times "MaxRpm" with a time constant of "TauMs" while driven, 50 ms while
// braking (drive 0 in slow decay) and 1 s while coasting. "Rpm" (signed),
// "Drive" (per mille, signed), "Angle" (degrees) and "State" ("sleep",
// "coast", "brake", "forward", "reverse") are what the bench shows. No
// physical Click or motor checked it.
//
// Pads: @pwmPin, @sel1Pin, @sel2Pin, @nsleepPin in; @nfaultPin out, low
// while faulted and @pull otherwise (-1 lets go; the platform gives R4's
// level, 1: a pad has one driver from off the chip here).
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_ClickDcmotor : PP_PadDevice
    {
        public PP_ClickDcmotor(IMachine machine, int pwmPin = -1, int sel1Pin = -1,
            int sel2Pin = -1, int nsleepPin = -1, int nfaultPin = -1, int pull = -1,
            string port = "port") : base(machine, port)
        {
            this.pwmPin = pwmPin;
            this.sel1Pin = sel1Pin;
            this.sel2Pin = sel2Pin;
            this.nsleepPin = nsleepPin;
            this.nfaultPin = nfaultPin;
            this.pull = pull;
            MaxRpm = 3000;
            TauMs = 150;
            tick = new PadTimer(this, "dcmotor", Tick);
        }

        public uint MaxRpm { get; set; }

        public uint TauMs { get; set; }

        public int Rpm => (int)(rpmMilli / 1000);

        public new int Drive => drive;

        public uint Angle => (uint)(angleMilli / 1000);

        public string State => StateNames[state];

        public bool Fault
        {
            get => fault;
            set
            {
                fault = value;
                DriveFault();
            }
        }

        // The pins keep their pads' levels; the motor stands, the fault clears
        public override void Reset()
        {
            var now = NowNs();
            riseNs = -1;
            edgeNs = 0;
            periodNs = 0;
            highNs = 0;
            pendingHighNs = 0;
            rpmMilli = 0;
            drive = 0;
            state = Sleep;
            lastNs = now;
            fault = false;
            DriveFault();
            if(Connected) tick.After(TickNs);
        }

        protected override void OnConnect()
        {
            Input(pwmPin, SetPwm);
            Input(sel1Pin, high => sel1 = high);
            Input(sel2Pin, high => sel2 = high);
            if(nsleepPin >= 0)
            {
                Input(nsleepPin, high =>
                {
                    if(high && !nsleep) wakeNs = NowNs();
                    nsleep = high;
                });
            }
            DriveFault();
            lastNs = NowNs();
            tick.After(TickNs);
        }

        private void DriveFault() => base.Drive(nfaultPin, fault ? 0 : pull);

        // Per mille high: the last period, or the constant level
        private int PwmDuty(long now)
        {
            if(periodNs > 0 && now - edgeNs <= 2 * periodNs + NsPerMs)
            {
                return (int)Math.Min(1000, (highNs * 1000 + periodNs / 2) / periodNs);
            }
            return pwm ? 1000 : 0;
        }

        private void Evaluate(long now)
        {
            var d = PwmDuty(now);
            var slow = sel1;                // the table above
            var fwd = sel1 == sel2;

            if(!nsleep)
            {
                drive = 0;
                state = Sleep;
                return;
            }
            if(now - wakeNs < WakeNs || fault)
            {
                drive = 0;
                state = Coast;              // waking, or the bridge off
                return;
            }
            if(slow) d = 1000 - d;          // PWM low drives, high brakes
            drive = fwd ? d : -d;
            if(d == 0) state = slow ? Brake : Coast;
            else state = fwd ? Forward : Reverse;
        }

        private void Advance(long now)
        {
            var dt = (now - lastNs) / 1e6;                  // ms
            var tgt = (double)drive * MaxRpm / 1000;
            var rpm = rpmMilli / 1000.0;
            double tau = state == Brake ? TauBrakeMs :
                         drive == 0 ? TauCoastMs : Math.Max(TauMs, 1);

            if(dt <= 0) return;
            var next = tgt + (rpm - tgt) * Math.Exp(-dt / tau);
            // llround(): halves away from zero
            angleMilli += (long)Math.Round((rpm + next) / 2 * 6.0 * dt,
                                           MidpointRounding.AwayFromZero);  // deg/ms
            angleMilli %= 360000;
            if(angleMilli < 0) angleMilli += 360000;
            rpmMilli = (long)Math.Round(next * 1000, MidpointRounding.AwayFromZero);
            if(Math.Abs(rpmMilli) < 500 && drive == 0) rpmMilli = 0;
            lastNs = now;
        }

        private void Tick()
        {
            var now = NowNs();
            Advance(now);
            Evaluate(now);
            DriveFault();
            tick.After(TickNs);
        }

        private void SetPwm(bool high)
        {
            if(high == pwm) return;
            var now = NowNs();
            var last = edgeNs;
            pwm = high;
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
                    periodNs = 0;
                }
                riseNs = now;
            }
            else if(riseNs >= 0)
            {
                pendingHighNs = now - riseNs;
            }
        }

        private const long NsPerMs = 1000000, TickNs = 10 * NsPerMs, WakeNs = NsPerMs;
        private const int TauBrakeMs = 50, TauCoastMs = 1000;
        private const int Sleep = 0, Coast = 1, Brake = 2, Forward = 3, Reverse = 4;
        private static readonly string[] StateNames = { "sleep", "coast", "brake", "forward", "reverse" };

        private readonly int pwmPin, sel1Pin, sel2Pin, nsleepPin, nfaultPin, pull;
        private readonly PadTimer tick;

        // Pins
        private bool pwm, sel1, sel2;
        private bool nsleep = true;         // R3 pulls it up
        private long wakeNs;                // nSLEEP rose

        // PWM timing, as the Buzz Click
        private long riseNs = -1, edgeNs, periodNs, highNs, pendingHighNs;

        // The motor
        private bool fault;
        private int drive;                  // per mille, signed
        private int state;
        private long rpmMilli;              // signed
        private long angleMilli;            // millidegrees, 0..360000
        private long lastNs;
    }
}
