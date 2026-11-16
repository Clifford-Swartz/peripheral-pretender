//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// TSENS (U2261, PIC32CM MC00) for Renode: a port of pp-qemu's
// hw/misc/mchp_tsens_u2261.c, checked on PIC32CM MC00 silicon (firmware/
// hello APP=tsensprobe, tsensprobe2). A conversion measures the sensor's
// oscillator in two phases of GAIN GCLK_TSENS periods each and gives VALUE
// = OFFSET + GAIN * D(T) / f_GCLK (DS60001638E 40.5.1), 24-bit two's
// complement. D(T) follows from the part's factory calibration (the NVM
// temperature log at 0x00806030) so that firmware loading it reads
// hundredths of a degree: 2500 at 25 C. Temperature (millidegrees C, the
// bench's "temperature", default 25000) is settable at run time.
//   - A conversion takes (2 * GAIN + 2000) GCLK_TSENS periods; GAIN = 0
//     counts as 2^24. FREERUN converts back to back at that period.
//   - START (CTRLB, or the START event's rising edge, falling with
//     STARTINV, with STARTEI) is ignored while converting and while
//     disabled; with no GCLK_TSENS a conversion waits for the clock and
//     then takes the full time. Disabling aborts a conversion; one that
//     FREERUN started runs again from the start at the next enable.
//   - A result sets RESRDY, and OVERRUN if the previous VALUE was not read;
//     reading VALUE clears RESRDY and WINMON. A result outside 24 bits sets
//     OVF and STATUS.OVF (no RESRDY).
//   - The window monitor compares signed values (ABOVE, BELOW, INSIDE,
//     OUTSIDE, HYST_ABOVE/BELOW); WINMON sets and the WINMON event pulses
//     on every matching result.
//   - SWRST keeps GAIN, OFFSET, CAL and DBGCTRL. RESRDY is a DMA request.
// Not modelled: CAL, sleep, DBGRUN, the reading's noise.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Tsens : PP_RegBlock
    {
        public PP_Tsens(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
            timer = new VTimer(this, "tsens", _ => Done());
        }

        // millidegrees C, -40000 to 150000
        public int Temperature
        {
            get => temperature;
            set
            {
                if(value < -40000 || value > 150000)
                {
                    throw new ArgumentException("temperature outside -40000..150000 mC");
                }
                temperature = value;
            }
        }

        private const ulong TempLogAddr = 0x00806030;
        private const double CalHz = 48000000.0;    // factory calibration clock
        // The desk part's factory GAIN and OFFSET, for an erased log
        private const double NominalGain = 82977, NominalOffset = 9282;
        private const ulong FixedCycles = 2000;
        private const long ValueMax = 0x7FFFFF, ValueMin = -0x800000;

        private bool On() => Field("CTRLA", "ENABLE") != 0;

        private void Flag(uint bits) => SetReg32("INTFLAG", Reg32("INTFLAG") | bits);

        private static int Sext24(uint v) => ((int)(v << 8)) >> 8;

        // GAIN in effect: 0 counts as 2^24 (silicon)
        private ulong Gain()
        {
            var g = Reg32("GAIN") & 0xFFFFFF;
            return g != 0 ? g : 1u << 24;
        }

        // GCLK_TSENS in whole Hz, as QEMU's clock_get_hz()
        private ulong Hz()
        {
            var p = GclkPeriod();
            return p == 0 ? 0 : (ulong)((((UInt128)1000000000UL) << 32) / p);
        }

        // The result at the current temperature: D(T) is the oscillators'
        // frequency difference that the factory calibration maps to T / 10
        private long Result(ulong hz)
        {
            var bus = machine.SystemBus;
            var log0 = bus.ReadDoubleWord(TempLogAddr);
            var log1 = bus.ReadDoubleWord(TempLogAddr + 4);
            double gainNvm = ((log1 & 0xF) << 20) | (log0 >> 12);
            double offsetNvm = Sext24(log1 >> 4);
            if(gainNvm == 0 || gainNvm == 0xFFFFFF)
            {
                gainNvm = NominalGain;
                offsetNvm = NominalOffset;
            }
            var d = (temperature / 10.0 - offsetNvm) * CalHz / gainNvm;
            return Sext24(Reg32("OFFSET")) + (long)Math.Round(Gain() * d / hz, MidpointRounding.AwayFromZero);
        }

        // The window monitor on a result
        private bool Window(int v)
        {
            var lt = Sext24(Reg32("WINLT"));
            var ut = Sext24(Reg32("WINUT"));
            switch(Field("CTRLC", "WINMODE"))
            {
                case 1: return v > lt;
                case 2: return v < ut;
                case 3: return v > lt && v < ut;
                case 4: return v < lt || v > ut;
                case 5:
                    hyst = hyst ? v > lt : v > ut;
                    return hyst;
                case 6:
                    hyst = hyst ? v < ut : v < lt;
                    return hyst;
                default: return false;
            }
        }

        private void Done()
        {
            var hz = Hz();
            var v = Result(hz != 0 ? hz : 1);
            busy = false;
            SetReg32("VALUE", (uint)(v & 0xFFFFFF));
            if(v < ValueMin || v > ValueMax)
            {
                Flag(Mask("INTFLAG", "OVF"));
                SetReg32("STATUS", Mask("STATUS", "OVF"));
            }
            else
            {
                SetReg32("STATUS", 0);
                Flag(Mask("INTFLAG", "RESRDY") | (unread ? Mask("INTFLAG", "OVERRUN") : 0));
                unread = true;
                DmaKick();                      // RESRDY is a DMA request
                if(Window((int)v))
                {
                    Flag(Mask("INTFLAG", "WINMON"));
                    if(Field("EVCTRL", "WINEO") != 0) EventPulse("WINMON", 0);
                }
            }
            if(Field("CTRLC", "FREERUN") != 0 && On()) Begin();
            UpdateIrq();
        }

        // A conversion starts now, or when GCLK_TSENS runs
        private void Begin()
        {
            var hz = Hz();
            var cycles = 2 * Gain() + FixedCycles;
            busy = true;
            byFreerun = Field("CTRLC", "FREERUN") != 0;
            waiting = hz == 0;
            if(hz != 0) timer.Mod(NowNs() + (long)(((UInt128)cycles * 1000000000UL) / hz));
        }

        private void Start()
        {
            if(On() && !busy) Begin();
        }

        private void Stop()
        {
            timer?.Del();
            busy = false;
            waiting = false;
        }

        // GCLK_TSENS started: a conversion waiting for it takes the whole time
        protected override void OnClockChange()
        {
            if(waiting && Hz() != 0) Begin();
        }

        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal != "START") return;
            var inv = Field("EVCTRL", "STARTINV") != 0;
            var was = evLevel ^ inv;
            evLevel = level;
            if(Field("EVCTRL", "STARTEI") != 0 && !was && (evLevel ^ inv)) Start();
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "VALUE" && sideEffects)
            {
                unread = false;
                SetReg32("INTFLAG", Reg32("INTFLAG") & ~(Mask("INTFLAG", "RESRDY") | Mask("INTFLAG", "WINMON")));
                UpdateIrq();
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & CtrlSwrst) != 0)
                    {
                        // The soft reset follows: keep these through it
                        swrst = true;
                        keep[0] = Reg32("GAIN");
                        keep[1] = Reg32("OFFSET");
                        keep[2] = Reg32("CAL");
                        keep[3] = Reg32("DBGCTRL");
                    }
                    else if(On() && (oldValue & CtrlEnable) == 0)
                    {
                        hyst = false;
                        if(resume || Field("CTRLC", "FREERUN") != 0)
                        {
                            resume = false;
                            Begin();
                        }
                    }
                    else if(!On() && (oldValue & CtrlEnable) != 0)
                    {
                        resume = busy && byFreerun;
                        Stop();
                        SetReg32("STATUS", 0);
                    }
                    break;
                case "CTRLB":
                    if((written & we & Mask("CTRLB", "START")) != 0) Start();
                    break;
            }
        }

        protected override void ResetHold()
        {
            Stop();
            resume = false;
            unread = false;
            hyst = false;
            if(swrst)
            {
                swrst = false;
                SetReg32("GAIN", keep[0]);
                SetReg32("OFFSET", keep[1]);
                SetReg32("CAL", keep[2]);
                SetReg32("DBGCTRL", keep[3]);
            }
        }

        private readonly VTimer timer;
        private readonly uint[] keep = new uint[4];
        private int temperature = 25000;
        private bool busy, waiting, byFreerun, resume, unread, hyst, evLevel, swrst;
    }
}
