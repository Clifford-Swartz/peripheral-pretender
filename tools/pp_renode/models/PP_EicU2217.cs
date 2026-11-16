//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// EIC (U2217) for Renode: a port of pp-qemu's hw/misc/mchp_eic_u2217.c, the
// External Interrupt Controller of the SAM D2x/D1x/DA1/R21/HA1
// (DS40001882H chapter 21). Inputs 0-15 are the EXTINT lines and 16 the
// NMI, as PP_Eic's (PP_Port's numbered outputs). Edge detection and
// filtering need GCLK_EIC, level detection without a filter does not
// (21.6.3); with EVCTRL.EXTINTEOn the event output pulses per detected edge
// and follows the detector for the level senses, as the U2254 model does on
// PIC32CM MC00 evidence. Filtering takes effect at once. NMI detection needs
// only NMISENSE, not the EIC enabled; edges and filtering need GCLK_EIC.
// WAKEUP stores and reads back: no clock stops in sleep. The SAM D11 has 8
// lines (one CONFIG register), the others 16.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_EicU2217 : PP_RegBlock, IGPIOReceiver
    {
        public PP_EicU2217(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
            NMI = new GPIO();
            var config = Find("CONFIG");
            lines = (config != null ? config.Count : 2) * PerConfig;
        }

        public GPIO NMI { get; }

        public void OnGPIO(int number, bool value)
        {
            if(number < MaxLines)
            {
                var old = level;
                level = value ? level | (1u << number) : level & ~(1u << number);
                if(level != old) Detect(old, 1u << number);
            }
            else if(number == MaxLines)
            {
                var old = nmiLevel;
                nmiLevel = value;
                if(nmiLevel != old) DetectNmi(old);
            }
        }

        private const int MaxLines = 16, PerConfig = 8;
        private const uint SenseRise = 1, SenseFall = 2, SenseBoth = 3, SenseHigh = 4, SenseLow = 5;

        private bool Enabled() => (Reg32("CTRL") & CtrlEnable) != 0;

        private bool Clocked() => GclkOn();

        private uint ConfigWord(int line) => Get(Find("CONFIG"), line / PerConfig);

        private uint Sense(int line) => (ConfigWord(line) >> ((line % PerConfig) * 4)) & 7;

        private bool Filtered(int line) => ((ConfigWord(line) >> ((line % PerConfig) * 4 + 3)) & 1) != 0;

        private static bool IsLevel(uint sense) => sense == SenseHigh || sense == SenseLow;

        // Does a change from @old to @now (or the level @now) match @sense?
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

        // Event outputs of the level-sensitive lines follow their detectors
        private void UpdateEvents()
        {
            var evctrl = Reg32("EVCTRL");
            for(var line = 0; line < lines; line++)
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

        // Evaluate the lines in @sel after their inputs changed from @old
        // (edges), or re-evaluate the level-sensitive ones (@old == level).
        // DS 21.6.3: edges and filters need GCLK_EIC.
        private void Detect(uint old, uint sel)
        {
            var flags = Reg32("INTFLAG");
            var evctrl = Reg32("EVCTRL");
            var clocked = Clocked();
            UpdateEvents();
            if(!Enabled()) return;
            for(var line = 0; line < lines; line++)
            {
                var sense = Sense(line);
                bool was = ((old >> line) & 1) != 0, now = ((level >> line) & 1) != 0;
                var lvl = IsLevel(sense);
                if(((sel >> line) & 1) == 0 || !Match(sense, was, now) ||
                   ((!lvl || Filtered(line)) && !clocked))
                {
                    continue;
                }
                if(((evctrl >> line) & 1) != 0 && !lvl) EventPulse("EXTINT", line);
                flags |= 1u << line;
            }
            SetReg32("INTFLAG", flags);
            UpdateIrq();
        }

        private void DetectNmi(bool old)
        {
            var ctrl = Reg32("NMICTRL");
            var sense = (ctrl & Mask("NMICTRL", "NMISENSE")) >> (int)Ctz(Mask("NMICTRL", "NMISENSE"));
            var flag = (Reg32("NMIFLAG") & Mask("NMIFLAG", "NMI")) != 0;
            var needsClock = !IsLevel(sense) || (ctrl & Mask("NMICTRL", "NMIFILTEN")) != 0;
            if(Match(sense, old, nmiLevel) && (!needsClock || Clocked()))
            {
                flag = true;
                SetReg32("NMIFLAG", Mask("NMIFLAG", "NMI"));
            }
            SetNmi(flag);
        }

        // The NMI output, a level, as pp-qemu's to the armv7m NVIC: its rise
        // pends the NMI. Renode's NVIC has no NMI line, so the rise sets
        // SCB.ICSR.NMIPENDSET (the NMI GPIO follows the level too)
        private void SetNmi(bool level)
        {
            NMI.Set(level);
            if(level && !nmiOut) machine.SystemBus.WriteDoubleWord(IcsrAddress, NmiPendSet);
            nmiOut = level;
        }

        private const ulong IcsrAddress = 0xE000ED04;
        private const uint NmiPendSet = 1u << 31;
        private bool nmiOut;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            switch(r.Name)
            {
                case "CTRL":
                    if((written & we & CtrlSwrst) != 0) return;   // the block resets next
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
            NMI?.Unset();
            nmiOut = false;
            UpdateEvents();
        }

        private readonly int lines;
        private uint level, evLevel;
        private bool nmiLevel;
    }
}
