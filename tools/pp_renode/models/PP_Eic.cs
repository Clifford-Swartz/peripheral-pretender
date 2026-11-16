//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// EIC (U2254) for Renode: a port of pp-qemu's hw/misc/mchp_eic.c, which
// follows DS60001638E chapter 25 (PIC32CM MC00) and DS60001632H chapter 24
// (PIC32CM JH01) and was checked on MC00 silicon (firmware/hello APP=eic).
// Inputs 0-15 are the EXTINT lines and 16 the NMI, each the level of the
// pads PORT has on function A (PP_Port's numbered outputs). Edge detection
// needs the EIC clock (its GCLK channel, or CLK_ULP32K with CTRLA.CKSEL)
// unless the line is asynchronous; level detection does not. A change of
// CTRLA.ENABLE made while the configuration needs the EIC clock and the
// clock is off keeps SYNCBUSY.ENABLE set until the clock runs (silicon).
// Filtering and debouncing take effect at once. NMI drives the NMI GPIO.
// With EVCTRL.EXTINTEOn the event output (PP_Evsys) pulses per detected
// edge, and follows the detector for the level senses.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Eic : PP_RegBlock, IGPIOReceiver
    {
        public PP_Eic(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
            NMI = new GPIO();
        }

        public GPIO NMI { get; }

        public void OnGPIO(int number, bool value)
        {
            if(number < Lines)
            {
                var old = level;
                level = value ? level | (1u << number) : level & ~(1u << number);
                if(level != old) Detect(old, 1u << number);
            }
            else if(number == Lines)
            {
                var old = nmiLevel;
                nmiLevel = value;
                if(nmiLevel != old) DetectNmi(old);
            }
        }

        private const int Lines = 16;
        private const uint SenseRise = 1, SenseFall = 2, SenseBoth = 3, SenseHigh = 4, SenseLow = 5;
        private const uint CtrlaCksel = 1u << 4;
        private const uint NmiFilten = 1u << 3, NmiAsynch = 1u << 4;

        private bool Enabled() => (Reg32("CTRLA") & CtrlEnable) != 0;

        // The clock that synchronous edge detection and filtering sample with
        private bool Clocked() => (Reg32("CTRLA") & CtrlaCksel) != 0 || GclkOn();

        private uint ConfigWord(int line)
        {
            var r = Find(line < 8 ? "CONFIG0" : "CONFIG1");
            return r != null ? Get(r, 0) : Get(Find("CONFIG"), line / 8);
        }

        private uint Sense(int line) => (ConfigWord(line) >> ((line % 8) * 4)) & 7;

        private static bool IsLevel(uint sense) => sense == SenseHigh || sense == SenseLow;

        private static bool Match(uint sense, bool old, bool now)
        {
            switch(sense)
            {
                case SenseRise: return !old && now;
                case SenseFall: return old && !now;
                case SenseBoth: return old != now;
                case SenseHigh: return now;
                case SenseLow: return !now;
                default: return false;
            }
        }

        // Whether the configuration makes the EIC request its clock (DS
        // 25.6.3): synchronous edge detection or filtering on a line, or NMI
        private bool NeedsClock()
        {
            var asynch = Reg32("ASYNCH");
            var nmi = Reg32("NMICTRL");
            var nmisense = nmi & 7;
            for(var line = 0; line < Lines; line++)
            {
                var sense = Sense(line);
                if(((ConfigWord(line) >> ((line % 8) * 4 + 3)) & 1) != 0 ||
                   (sense != 0 && !IsLevel(sense) && ((asynch >> line) & 1) == 0))
                {
                    return true;
                }
            }
            return (nmi & NmiFilten) != 0 ||
                   (nmisense != 0 && !IsLevel(nmisense) && (nmi & NmiAsynch) == 0);
        }

        // Event outputs of the level-sensitive lines follow their detectors
        private void UpdateEvents()
        {
            var evctrl = Reg32("EVCTRL");
            for(var line = 0; line < Lines; line++)
            {
                var sense = Sense(line);
                var on = Enabled() && ((evctrl >> line) & 1) != 0 && IsLevel(sense) &&
                         Match(sense, false, ((level >> line) & 1) != 0);
                if((((evLevel >> line) & 1) != 0) != on)
                {
                    evLevel = on ? evLevel | (1u << line) : evLevel & ~(1u << line);
                    EventOut("EXTINT", line, on);
                }
            }
        }

        // Evaluate the lines in @lines after their inputs changed from @old
        // (edges), or re-evaluate the level-sensitive ones (@old == level)
        private void Detect(uint old, uint lines)
        {
            UpdateEvents();
            if(!Enabled()) return;
            var evctrl = Reg32("EVCTRL");
            var flags = Reg32("INTFLAG");
            var asynch = Reg32("ASYNCH");
            var clocked = Clocked();
            for(var line = 0; line < Lines; line++)
            {
                var sense = Sense(line);
                bool was = ((old >> line) & 1) != 0, now = ((level >> line) & 1) != 0;
                if(((lines >> line) & 1) == 0 || !Match(sense, was, now)) continue;
                if(!IsLevel(sense) && ((asynch >> line) & 1) == 0 && !clocked)
                {
                    continue;           // synchronous edges need the EIC clock
                }
                if((((flags >> line) & 1) == 0 || !IsLevel(sense)) &&
                   ((evctrl >> line) & 1) != 0 && !IsLevel(sense))
                {
                    EventPulse("EXTINT", line);
                }
                flags |= 1u << line;
            }
            SetReg32("INTFLAG", flags);
            UpdateIrq();
        }

        // NMI detection only depends on NMICTRL.NMISENSE (DS 25.6.4.1)
        private void DetectNmi(bool old)
        {
            var ctrl = Reg32("NMICTRL");
            var sense = ctrl & 7;
            var flag = (Reg32("NMIFLAG") & 1) != 0;
            if(Match(sense, old, nmiLevel) &&
               (IsLevel(sense) || (ctrl & NmiAsynch) != 0 || Clocked()))
            {
                flag = true;
                SetReg32("NMIFLAG", 1);
            }
            NMI.Set(flag);
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "PINSTATE") return level;     // debouncing is instant
            if(r.Name == "SYNCBUSY")
            {
                // Synchronization is instant, but needs the EIC clock (silicon)
                if(Clocked()) syncPending = 0;
                return syncPending;
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & CtrlSwrst) != 0) return;   // the block resets next
                    if((written & we & CtrlEnable) != (oldValue & we & CtrlEnable) &&
                       NeedsClock() && !Clocked())
                    {
                        syncPending |= CtrlEnable;          // SYNCBUSY.ENABLE
                    }
                    // Enabling starts level detection
                    Detect(level, uint.MaxValue);
                    break;
                case "INTFLAG":
                    // A cleared level flag is set again while the level persists
                    Detect(level, uint.MaxValue);
                    break;
                case "NMICTRL":
                case "NMIFLAG":
                    DetectNmi(nmiLevel);
                    break;
            }
        }

        protected override void ResetExit()
        {
            syncPending = 0;
            NMI?.Unset();
            UpdateEvents();
        }

        private uint level, syncPending, evLevel;
        private bool nmiLevel;
    }
}
