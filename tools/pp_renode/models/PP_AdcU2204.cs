//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// ADC (U2204) for Renode: a port of pp-qemu's hw/adc/mchp_adc_u2204.c, the
// ADC of the SAM D2x/D1x/DA1/R21/HA1 (DS40001882H chapter 33). A start
// (SWTRIG.START, the START event, or FREERUN at the enable) converts
// INPUTCTRL.MUXPOS (plus INPUTOFFSET when scanning), minus MUXNEG in
// differential mode, with the gain of INPUTCTRL.GAIN against REFCTRL.REFSEL,
// into RESULT with the resolution of CTRLB.RESSEL, the accumulation of
// AVGCTRL, offset and gain correction (CTRLB.CORREN) and LEFTADJ, then
// compares it with the window (WINCTRL.WINMODE) and sets INTFLAG.RESRDY,
// which a read of RESULT clears (OVERRUN when a result replaces an unread
// one). The SYNC event flushes and starts a conversion.
//
// Inputs: AINn, in this order (pp-qemu's): the circuit simulated alongside
// when one is on the pad (IPP_CircuitPads: PP_Cosim on the PORT), else the
// pad's level while the MCU drives it (@ainPads: each AIN's PORT pin), else
// the millivolts a part off the chip puts on the pad (IPP_AnalogPads: a
// Click's AN), else Ain ("channel=millivolts,..."), else AinDefault
// (0 mV); BANDGAP 1.1 V; SCALEDCOREVCC 1.23 V / 4; SCALEDIOVCC VDDANA / 4;
// DAC the DAC's internal output; TEMP AinTemp mV. References: INT1V 1.0 V,
// INTVCC0 VDDANA / 1.48, INTVCC1 VDDANA / 2, VREFA and VREFB @vrefaMv
// (VDDANA unless set).
//
// Timing: CLK_ADC is GCLK_ADC / 2^(2 + CTRLB.PRESCALER); a conversion takes
// (SAMPLEN + 1) / 2 + resolution / 2 + 1 CLK_ADC cycles (33.6.3), 2^SAMPLENUM
// times when accumulating. Synchronization is instant. Not modelled, as in
// pp-qemu: INTFLAG.SYNCRDY, CALIB's effect, the temperature sensor, sleep.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_AdcU2204 : PP_RegBlock
    {
        public PP_AdcU2204(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, string ainPads = "", int vddMv = 3300, int vrefaMv = -1)
            : base(machine, table, size, gclkChannel)
        {
            this.vddMv = vddMv;
            this.vrefaMv = vrefaMv;
            for(var i = 0; i < Nain; i++)
            {
                ainMv[i] = -1;
                ainPad[i] = -1;
            }
            var pads = ainPads.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
            for(var i = 0; i < pads.Length && i < Nain; i++) ainPad[i] = int.Parse(pads[i]);
            timer = new VTimer(this, "adc", _ => TimerDone());
        }

        // The bench's voltages: "channel=millivolts,..." (a channel=-1 unsets it)
        public string Ain
        {
            get
            {
                var parts = new System.Collections.Generic.List<string>();
                for(var i = 0; i < Nain; i++)
                {
                    if(ainMv[i] >= 0) parts.Add($"{i}={ainMv[i]}");
                }
                return string.Join(",", parts);
            }
            set
            {
                foreach(var item in value.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    var kv = item.Split('=');
                    var ch = int.Parse(kv[0]);
                    var mv = int.Parse(kv[1]);
                    if(ch < 0 || ch >= Nain) throw new ArgumentException("ain channel 0-19");
                    ainMv[ch] = mv < 0 ? -1 : mv;
                }
            }
        }

        public int AinDefault { get; set; }

        public int AinTemp { get; set; }

        private const int Nain = 20;
        private const uint MuxTemp = 0x18, MuxBandgap = 0x19, MuxCore = 0x1A, MuxIo = 0x1B, MuxDac = 0x1C;
        private const uint NegGnd = 0x18, NegIognd = 0x19;
        private const int BandgapMv = 1100, CoreMv = 1230;

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        private bool Freerun() => Field("CTRLB", "FREERUN") != 0;

        private void Flag(string name) => SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", name));

        private IPP_DacOutput Dac => Peer<IPP_DacOutput>("dac");

        private int InputMv(uint mux)
        {
            switch(mux)
            {
                case MuxTemp: return AinTemp;
                case MuxBandgap: return BandgapMv;
                case MuxCore: return CoreMv / 4;
                case MuxIo: return vddMv / 4;
                case MuxDac: return Dac?.InternalMv() ?? 0;
            }
            if(mux >= Nain) return 0;
            if(ainPad[mux] >= 0 && Port != null && Port.PadDriven(ainPad[mux], out var level))
            {
                return level ? vddMv : 0;
            }
            // a source off the chip on the pad (IPP_AnalogPads: a Click's AN)
            var pad = ainPad[mux] >= 0 ? (Port as IPP_AnalogPads)?.PadMv(ainPad[mux]) ?? -1 : -1;
            if(pad >= 0) return pad;
            return ainMv[mux] >= 0 ? ainMv[mux] : AinDefault;
        }

        private IPP_Port Port => port ?? (port = Peer<IPP_Port>("port"));

        // Input @mux in microvolts: from the circuit on the board when one
        // is simulated alongside (renode/cosim; pp-qemu's pp_cosim_sample())
        private long InputUv(uint mux)
        {
            if(mux < Nain && ainPad[mux] >= 0 && Port is IPP_CircuitPads pads &&
               pads.PadVoltage(ainPad[mux], NowNs(), out var uv))
            {
                return uv;
            }
            return InputMv(mux) * 1000L;
        }

        // DS 33.8.2
        private long RefUv()
        {
            long vdd = vddMv * 1000L;
            switch(Field("REFCTRL", "REFSEL"))
            {
                case 0: return 1000000;
                case 1: return vdd * 100 / 148;
                case 2: return vdd / 2;
                default: return vrefaMv >= 0 ? vrefaMv * 1000L : vdd;
            }
        }

        // Gain as sixteenths: Table 33-1 1X..16X, DIV2
        private uint Gain16()
        {
            var g = Field("INPUTCTRL", "GAIN");
            return g == 0xF ? 8u : 16u << (int)Math.Min(g, 4u);
        }

        private int Bits()
        {
            int[] bits = { 12, 12, 10, 8 };
            return bits[Field("CTRLB", "RESSEL")];
        }

        private uint MuxNow() => Field("INPUTCTRL", "MUXPOS") + offset;

        // One conversion, as a two's complement code of Bits() bits
        private int Code()
        {
            var neg = Field("INPUTCTRL", "MUXNEG");
            var diff = Field("CTRLB", "DIFFMODE") != 0;
            var bits = Bits();
            long uv = InputUv(MuxNow());
            long refUv = RefUv(), code, max, min;
            if(diff && neg != NegGnd && neg != NegIognd) uv -= InputUv(neg);
            uv = uv * Gain16() / 16;
            if(refUv <= 0) return 0;
            if(diff)
            {
                code = uv * (1L << (bits - 1)) / refUv;
                max = (1 << (bits - 1)) - 1;
                min = -(1 << (bits - 1));
            }
            else
            {
                code = uv * (1L << bits) / refUv;
                max = (1 << bits) - 1;
                min = 0;
            }
            return (int)Math.Min(Math.Max(code, min), max);
        }

        private bool Window(int v)
        {
            var diff = Field("CTRLB", "DIFFMODE") != 0;
            int lo = (int)Reg32("WINLT"), hi = (int)Reg32("WINUT");
            if(diff)
            {
                lo = (short)lo;
                hi = (short)hi;
            }
            switch(Field("WINCTRL", "WINMODE"))
            {
                case 1: return v > lo;
                case 2: return v < hi;
                case 3: return v > lo && v < hi;
                case 4: return v <= lo || v >= hi;
                default: return false;
            }
        }

        // The conversion ended: RESULT, then its flags and events
        private void Result()
        {
            var samples = Field("AVGCTRL", "SAMPLENUM");
            var adjres = Field("AVGCTRL", "ADJRES");
            var accum = Field("CTRLB", "RESSEL") == 1;
            long v = Code();
            var ev = Reg32("EVCTRL");
            if(accum)
            {
                // DS Table 33-2: to 16 bits, then ADJRES
                samples = Math.Min(samples, 0xAu);
                v = (v << (int)samples) >> (int)(samples > 4 ? samples - 4 : 0);
                v >>= (int)adjres;
            }
            if(Field("CTRLB", "CORREN") != 0)
            {
                var off = (int)((Reg32("OFFSETCORR") & 0xFFF) << 20) >> 20;
                v = (v - off) * Reg32("GAINCORR") / 2048;
            }
            if(Field("CTRLB", "LEFTADJ") != 0 && !accum) v <<= 16 - Bits();
            if(unread) Flag("OVERRUN");
            SetReg32("RESULT", (uint)v);
            unread = true;
            Flag("RESRDY");
            if((ev & Mask("EVCTRL", "RESRDYEO")) != 0) EventPulse("RESRDY", 0);
            if(Window((int)v))
            {
                Flag("WINMON");
                if((ev & Mask("EVCTRL", "WINMONEO")) != 0) EventPulse("WINMON", 0);
            }
            UpdateIrq();
            DmaKick();
        }

        // Half CLK_ADC cycles of one conversion, all accumulated samples included
        private ulong HalfClocks()
        {
            var len = Field("SAMPCTRL", "SAMPLEN");
            var accum = Field("CTRLB", "RESSEL") == 1;
            var n = accum ? (int)Math.Min(Field("AVGCTRL", "SAMPLENUM"), 0xAu) : 0;
            return (ulong)(len + 1 + Bits() + 2) << n;
        }

        private void Schedule()
        {
            var period = GclkPeriod();
            var presc = (int)Field("CTRLB", "PRESCALER");
            if(period == 0)
            {
                converting = false;
                return;                 // no conversion without GCLK_ADC
            }
            converting = true;
            var ns = ((UInt128)period * (HalfClocks() << (1 + presc))) >> 32;
            timer.Mod(NowNs() + (long)(ulong)ns);
        }

        private void TimerDone()
        {
            var scan = Field("INPUTCTRL", "INPUTSCAN");
            converting = false;
            Result();
            // DS 33.8.8: INPUTOFFSET steps through INPUTSCAN + 1 inputs
            offset = scan != 0 ? (offset + 1) % (scan + 1) : 0;
            var m = Mask("INPUTCTRL", "INPUTOFFSET");
            SetReg32("INPUTCTRL", (Reg32("INPUTCTRL") & ~m) | ((offset << (int)Ctz(m)) & m));
            if(Enabled() && Freerun()) Schedule();
        }

        private void Stop()
        {
            timer?.Del();
            converting = false;
        }

        private void Start()
        {
            if(Enabled() && !converting) Schedule();
        }

        // -- events ------------------------------------------------------------

        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal == "START")
            {
                var rose = level && !evStart;
                evStart = level;
                if(rose && (Reg32("EVCTRL") & Mask("EVCTRL", "STARTEI")) != 0) Start();
            }
            else if(signal == "SYNC")
            {
                // The SYNC event flushes the ADC and starts a conversion (33.6.13)
                var rose = level && !evSync;
                evSync = level;
                if(rose && (Reg32("EVCTRL") & Mask("EVCTRL", "SYNCEI")) != 0)
                {
                    Stop();
                    offset = 0;
                    Start();
                }
            }
        }

        // -- register hooks ----------------------------------------------------

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "RESULT" && sideEffects)
            {
                unread = false;
                SetReg32("INTFLAG", Reg32("INTFLAG") & ~Mask("INTFLAG", "RESRDY"));
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & CtrlSwrst) != 0) return;   // the block resets next
                    if(Enabled() && Freerun()) Start();
                    else if(!Enabled()) Stop();
                    break;
                case "CTRLB":
                    if(Enabled() && Freerun()) Start();
                    break;
                case "SWTRIG":
                    if((written & we & Mask("SWTRIG", "FLUSH")) != 0)
                    {
                        Stop();
                        offset = 0;
                    }
                    if((written & we & Mask("SWTRIG", "START")) != 0) Start();
                    SetReg32("SWTRIG", 0);
                    break;
                case "INPUTCTRL":
                    offset = Field("INPUTCTRL", "INPUTOFFSET");
                    break;
            }
        }

        protected override void ResetHold()
        {
            Stop();
            unread = false;
            offset = 0;
        }

        private readonly int[] ainMv = new int[Nain];
        private readonly int[] ainPad = new int[Nain];
        private readonly int vddMv, vrefaMv;
        private readonly VTimer timer;
        private IPP_Port port;
        private bool unread, converting, evStart, evSync;
        private uint offset;
    }
}
