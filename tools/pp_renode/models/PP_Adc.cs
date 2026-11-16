//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// ADC (U2247, PIC32CM JH/MC) for Renode: a port of pp-qemu's
// hw/adc/mchp_adc_u2247.c, checked on PIC32CM MC00 silicon (firmware/hello
// APP=adc, adcprobe..adcprobe4). A start (SWTRIG.START, the START event,
// the enable or a CTRLC write with FREERUN) converts INPUTCTRL.MUXPOS
// (minus MUXNEG in differential mode) against REFCTRL.REFSEL into RESULT
// with the resolution of CTRLC.RESSEL, the accumulation and right shift of
// AVGCTRL (16-bit mode), offset and gain correction (CTRLC.CORREN) and
// CTRLC.LEFTADJ, then compares it with the window (CTRLC.WINMODE:
// INTFLAG.WINMON) and sets INTFLAG.RESRDY (cleared by reading RESULT;
// OVERRUN when a result replaces an unread one). Inputs:
//   - AIN0..AIN11: the circuit simulated alongside when one is on the pad
//     (IPP_CircuitPads, below), else VDDANA or 0 while the MCU drives the
//     pad (a GPIO output; silicon), else what a source off the chip puts
//     on the pad
//     (IPP_AnalogPads: a Click's AN output, pp-qemu's MIKROBUS_AN), else Ain
//     ("channel=millivolts,...", the board's voltages), else 0 mV;
//     @ainPads names each AIN's PORT pin. AIN0 of
//     ADC0 reads the DAC's VOUT while the DAC drives it (silicon: APP=dac);
//   - INTREF: the SUPC's VREF (VREF.SEL: 1.024, 2.048 or 4.096 V); only
//     with VREF.VREFOE, and without it a conversion of INTREF never
//     completes (SWTRIG.START stays set, no RESRDY);
//   - SCALEDVDDCORE: 1.2 V / 4; SCALEDVDDANA: VDDANA / 4.
// References: INTREF, INTVCC0 = VDDANA / 1.6 (the DFP and silicon; the data
// sheet's table says 1 / 1.48), INTVCC1 = VDDANA / 2, INTVCC2 = VDDANA,
// VREFA (@vrefaMv; VDDANA unless set), DAC (the DAC's output).
//
// Timing as on a PIC32CM MC00: CLK_ADC is GCLK_ADC / 2^(1 + CTRLB.
// PRESCALER). A conversion takes (SAMPCTRL.SAMPLEN + 1, or 4 with OFFCOMP)
// + the resolution's bits CLK_ADC cycles, 2^SAMPLENUM times when
// averaging; a start adds 36 GCLK_ADC cycles and one CLK_ADC, and none
// starts before 10 us after the enable. SWTRIG.START reads 1 until the
// conversion starts. Free running and sequences (SEQCTRL, SEQSTATUS)
// convert back to back. The START and SYNC (flush) events act on their
// rising edge (falling with STARTINV/FLUSHINV). RESRDY and WINMON pulse
// their events. ADC1 with CTRLA.SLAVEEN is ADC0's client: ADC0's enable,
// starts and prescaler drive it, both converting at once (CTRLC.DUALSEL
// BOTH) or in turn (INTERLEAVE). Not modelled: the analog clock limits,
// sleep. A circuit simulated alongside (renode/cosim: PP_Cosim on the PORT)
// answers for the AIN pads it is on, at the end of the sampling phase, as
// pp-qemu's pp_cosim_sample() does; it comes before every other input.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Adc : PP_RegBlock
    {
        public PP_Adc(IMachine machine, string table, long size = 0x400,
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
                    if(ch < 0 || ch >= Nain) throw new ArgumentException("ain channel 0-11");
                    ainMv[ch] = mv < 0 ? -1 : mv;
                }
            }
        }

        private const int Nain = 12;
        private const int CoreMv = 1200;
        private const int StartGclk = 36;
        private const long StartupNs = 10000;

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        private bool IsClient() => Field("CTRLA", "SLAVEEN") != 0;

        private bool Freerun() => Field("CTRLC", "FREERUN") != 0;

        private void Flag(string name) => SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", name));

        // ADC0 and ADC1, the host and its client
        private PP_Adc Host => Name == "adc1" ? Peer<PP_Adc>("adc0") : null;

        private PP_Adc ClientPeer => Name == "adc0" ? Peer<PP_Adc>("adc1") : null;

        // The ADC whose enable, prescaler and starts drive this one
        private PP_Adc Driver => IsClient() && Host != null ? Host : this;

        // ADC0's client, when ADC1 has SLAVEEN set
        private PP_Adc Client
        {
            get
            {
                var c = ClientPeer;
                return c != null && c.IsClient() ? c : null;
            }
        }

        private PP_RegBlock Supc => Peer<PP_RegBlock>("supc");

        // INTREF: VREF.SEL's level (1.024 V at reset)
        private int IntrefMv()
        {
            var sel = Supc?.Field("VREF", "SEL") ?? 0;
            return sel == 2 ? 2048 : sel == 3 ? 4096 : 1024;
        }

        private IPP_DacOutput Dac => Peer<IPP_DacOutput>("dac");

        // The DAC's VOUT pin is ADC0's AIN0 on the JH01 and MC00
        private int DacVoutMv(uint mux)
        {
            if(mux != 0 || Name != "adc0") return -1;
            return Dac?.VoutMv() ?? -1;
        }

        private int InputMv(uint mux)
        {
            var vout = DacVoutMv(mux);
            if(vout >= 0) return vout;
            if(mux == EnumOf("INPUTCTRL", "MUXPOS", "INTREF")) return IntrefMv();
            if(mux == EnumOf("INPUTCTRL", "MUXPOS", "SCALEDVDDCORE")) return CoreMv / 4;
            if(mux == EnumOf("INPUTCTRL", "MUXPOS", "SCALEDVDDANA") ||
               mux == EnumOf("INPUTCTRL", "MUXPOS", "SCALEDAVDD")) return vddMv / 4;
            if(mux < Nain)
            {
                var port = Peer<IPP_Port>("port");
                if(port != null && ainPad[mux] >= 0 && port.PadDriven(ainPad[mux], out var level))
                {
                    return level ? vddMv : 0;
                }
                // a source off the chip on the pad (a Click's AN output)
                var pad = ainPad[mux] >= 0 ? (port as IPP_AnalogPads)?.PadMv(ainPad[mux]) ?? -1 : -1;
                if(pad >= 0) return pad;
                return ainMv[mux] >= 0 ? ainMv[mux] : 0;
            }
            return 0;                       // GND, unused codes
        }

        // Input @mux in microvolts, sampled the resolution's CLK_ADC cycles
        // before now: from the circuit on the board when one is simulated
        // alongside (renode/cosim)
        private long InputUv(uint mux)
        {
            if(mux < Nain && ainPad[mux] >= 0 && Peer<IPP_Port>("port") is IPP_CircuitPads pads &&
               pads.PadVoltage(ainPad[mux], NowNs() - TicksToNs((ulong)Bits() * Div()), out var uv))
            {
                return uv;
            }
            return InputMv(mux) * 1000L;
        }

        // The reference in microvolts (INTVCC0 is a non-integer ratio)
        private long RefUv()
        {
            long vdd = vddMv * 1000L;
            var sel = Field("REFCTRL", "REFSEL");
            if(sel == EnumOf("REFCTRL", "REFSEL", "INTREF")) return IntrefMv() * 1000L;
            if(sel == EnumOf("REFCTRL", "REFSEL", "INTVCC0")) return vdd * 10 / 16;
            if(sel == EnumOf("REFCTRL", "REFSEL", "INTVCC1")) return vdd / 2;
            if(sel == EnumOf("REFCTRL", "REFSEL", "VREFA")) return vrefaMv >= 0 ? vrefaMv * 1000L : vdd;
            if(sel == EnumOf("REFCTRL", "REFSEL", "DAC")) return Dac != null ? Dac.InternalMv() * 1000L : vdd;
            return vdd;                     // INTVCC2
        }

        // INTFLAG.WINMON: RESULT against WINLT/WINUT as CTRLC.WINMODE says
        private bool Window(long code, bool diff)
        {
            long lt = Reg32("WINLT") & 0xFFFF, ut = Reg32("WINUT") & 0xFFFF;
            if(diff)
            {
                lt = (short)lt;
                ut = (short)ut;
            }
            switch(Field("CTRLC", "WINMODE"))
            {
                case 1: return code > lt;
                case 2: return code < ut;
                case 3: return code > lt && code < ut;
                case 4: return !(code >= lt && code <= ut);
                default: return false;
            }
        }

        // INTREF is not routed to the input without VREF.VREFOE
        private bool CanConvert(uint mux) =>
            mux != EnumOf("INPUTCTRL", "MUXPOS", "INTREF") ||
            (Supc != null && Supc.Field("VREF", "VREFOE") != 0);

        private int Bits()
        {
            var res = Field("CTRLC", "RESSEL");
            return res == 2 ? 10 : res == 3 ? 8 : 12;
        }

        // The result of converting @mux: RESULT, RESRDY, OVERRUN, WINMON, events
        private void Result(uint mux)
        {
            var res = Field("CTRLC", "RESSEL");
            var bits = Bits();
            var n = (int)Field("AVGCTRL", "SAMPLENUM");
            var adj = (int)Field("AVGCTRL", "ADJRES");
            var diff = Field("CTRLC", "DIFFMODE") != 0;
            long full = (1L << bits) - 1, vref = RefUv();
            long uv = InputUv(mux), code;
            if(diff)
            {
                var neg = Field("INPUTCTRL", "MUXNEG");
                uv -= neg == EnumOf("INPUTCTRL", "MUXNEG", "GND") ? 0 : InputUv(neg);
                code = vref != 0 ? uv * (full / 2) / vref : 0;
                code = Math.Min(Math.Max(code, -full / 2 - 1), full / 2);
            }
            else
            {
                code = vref != 0 ? (uv * full + vref / 2) / vref : 0;
                code = Math.Min(Math.Max(code, 0), full);
            }
            if(res == 1) code = (code << n) >> adj;     // 16-bit: accumulate, shift
            if(Field("CTRLC", "CORREN") != 0)
            {
                var off = ((int)(Reg32("OFFSETCORR") & 0xFFF) << 20) >> 20;
                var gain = Reg32("GAINCORR") & 0xFFF;
                code = (code - off) * gain / 2048;
                code = diff ? Math.Min(Math.Max(code, -32768), 32767) : Math.Min(Math.Max(code, 0), 65535);
            }
            var win = Window(code, diff);
            if(win) Flag("WINMON");
            if(Field("CTRLC", "LEFTADJ") != 0) code <<= 16 - (res == 1 ? 16 : bits);
            if(unread) Flag("OVERRUN");
            SetReg32("RESULT", (ushort)code);
            Flag("RESRDY");
            unread = true;
            DmaKick();                              // RESRDY is a DMA request
            if(Field("EVCTRL", "RESRDYEO") != 0) EventPulse("RESRDY", 0);
            if(win && Field("EVCTRL", "WINMONEO") != 0) EventPulse("WINMON", 0);
            UpdateIrq();
        }

        // CLK_ADC: the driving ADC's GCLK_ADC / 2^(1 + PRESCALER)
        private ulong Gclk() => Driver.GclkPeriod();

        private ulong Div() => 2UL << (int)Driver.Field("CTRLB", "PRESCALER");

        private long TicksToNs(ulong ticks)
        {
            var v = ((UInt128)Gclk() * ticks) >> 32;
            return v > long.MaxValue ? long.MaxValue : (long)(ulong)v;
        }

        // CLK_ADC cycles of one conversion: sampling and bits, times averaging
        private ulong ConvClocks()
        {
            var res = Field("CTRLC", "RESSEL");
            var n = res == 1 ? (int)Field("AVGCTRL", "SAMPLENUM") : 0;
            var sampling = Field("SAMPCTRL", "OFFCOMP") != 0 ? 4u : Field("SAMPCTRL", "SAMPLEN") + 1;
            return (ulong)(sampling + Bits()) << Math.Min(n, 10);
        }

        // The input to convert next: MUXPOS, or the sequence's lowest left
        private uint NextMux() =>
            seqLeft != 0 ? Ctz(seqLeft) : Field("INPUTCTRL", "MUXPOS");

        // Convert, ending @clocks CLK_ADC cycles after @t (ns)
        private void Schedule(long t, ulong clocks)
        {
            mux = NextMux();
            if(!CanConvert(mux) || Gclk() == 0)
            {
                // Never starts: START stays set (silicon)
                converting = false;
                startClearAt = long.MaxValue;
                return;
            }
            converting = true;
            timer.Mod(t + TicksToNs(clocks * Div()));
        }

        // A start at @now (SWTRIG.START, an event, free running's first)
        private void StartOne(long now)
        {
            if(converting || !Driver.Enabled()) return;     // START while converting: no effect
            if(seqLeft == 0) seqLeft = Reg32("SEQCTRL");
            var t = Math.Max(now + TicksToNs(StartGclk), Driver.readyAt);
            startClearAt = t + TicksToNs(Div());
            if(seqLeft != 0)
            {
                SetReg32("SEQSTATUS", (Reg32("SEQSTATUS") & Mask("SEQSTATUS", "SEQSTATE")) |
                                      Mask("SEQSTATUS", "SEQBUSY"));
            }
            Schedule(t, 1 + ConvClocks());
        }

        // A start of the host: itself and its client (BOTH) or in turn
        private void Start(long now)
        {
            var client = Client;
            if(IsClient()) return;                  // the host starts a client
            if(client != null && Field("CTRLC", "DUALSEL") == EnumOf("CTRLC", "DUALSEL", "INTERLEAVE"))
            {
                if(turnClient) client.StartOne(now);
                else StartOne(now);
                turnClient = !turnClient;
                return;
            }
            StartOne(now);
            client?.StartOne(now);
        }

        // The conversion in progress ended
        private void TimerDone()
        {
            var now = NowNs();
            var seq = seqLeft != 0;
            converting = false;
            if(!Driver.Enabled()) return;
            Result(mux);
            if(seq)
            {
                seqLeft &= ~(1u << (int)mux);
                if(seqLeft == 0 && Freerun()) seqLeft = Reg32("SEQCTRL");
                SetReg32("SEQSTATUS", mux | (seqLeft != 0 ? Mask("SEQSTATUS", "SEQBUSY") : 0));
            }
            // Free running or the sequence's next: back to back
            if(seqLeft != 0 || (Freerun() && !IsClient()))
            {
                var client = Client;
                Schedule(now, ConvClocks());
                // A free-running host takes its client along (BOTH)
                if(!seq && client != null && !client.converting &&
                   Field("CTRLC", "DUALSEL") == EnumOf("CTRLC", "DUALSEL", "BOTH"))
                {
                    client.Schedule(now, client.ConvClocks());
                }
            }
        }

        // FLUSH: drop the conversion in progress; free running or a sequence go on
        private void Flush(long now)
        {
            var again = converting && (Freerun() || seqLeft != 0);
            timer.Del();
            converting = false;
            unread = false;
            startClearAt = 0;
            if(again) StartOne(now);
        }

        // Stop: disabled, reset, or no clock
        private void Stop()
        {
            timer?.Del();
            converting = false;
            startClearAt = 0;
            seqLeft = 0;
            turnClient = false;
            SetReg32("SEQSTATUS", 0);
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var now = NowNs();
            if(r.Name == "SWTRIG")
            {
                // START reads 1 until the conversion starts (silicon)
                return now < startClearAt ? Mask("SWTRIG", "START") : 0;
            }
            if(r.Name == "RESULT" && sideEffects)
            {
                unread = false;
                SetReg32("INTFLAG", Reg32("INTFLAG") & ~Mask("INTFLAG", "RESRDY"));
                UpdateIrq();
            }
            return stored;                          // SYNCBUSY: idle
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var now = NowNs();
            switch(r.Name)
            {
                case "SWTRIG":
                {
                    SetReg32("SWTRIG", 0);
                    if(IsClient()) break;           // a client's SWTRIG does nothing
                    if((written & we & Mask("SWTRIG", "FLUSH")) != 0)
                    {
                        Flush(now);
                        Client?.Flush(now);
                    }
                    if((written & we & Mask("SWTRIG", "START")) != 0) Start(now);
                    break;
                }
                case "CTRLC":
                    if(Freerun() && Enabled()) Start(now);  // free running needs no trigger
                    break;
                case "CTRLA":
                {
                    var client = Client;
                    if(!Enabled())
                    {
                        Stop();
                        client?.Stop();
                    }
                    else if((oldValue & CtrlEnable) == 0)
                    {
                        readyAt = now + StartupNs;
                        if(Freerun()) Start(now);   // enabled in free-running mode
                    }
                    break;
                }
            }
        }

        // The START (0) and SYNC (1, the flush) event inputs
        protected override void OnEventIn(string signal, int index, bool level)
        {
            var n = signal == "START" ? 0 : signal == "SYNC" ? 1 : -1;
            if(n < 0) return;
            var now = NowNs();
            var inv = Field("EVCTRL", n == 1 ? "FLUSHINV" : "STARTINV") != 0;
            var on = Field("EVCTRL", n == 1 ? "FLUSHEI" : "STARTEI") != 0;
            var was = evLevel[n] ^ inv;
            evLevel[n] = level;
            if(!on || IsClient() || !Enabled() || was || !(evLevel[n] ^ inv)) return;
            if(n == 1)
            {
                Flush(now);
                Client?.Flush(now);
            }
            else
            {
                Start(now);
            }
        }

        protected override void ResetHold()
        {
            unread = false;
            Stop();
            // The event inputs are lines, not registers: a reset keeps them
        }

        private readonly int vddMv, vrefaMv;
        private readonly int[] ainMv = new int[Nain];
        private readonly int[] ainPad = new int[Nain];
        private readonly bool[] evLevel = new bool[2];
        private readonly VTimer timer;
        private bool unread, converting, turnClient;
        private long startClearAt, readyAt;
        private uint mux, seqLeft;
    }
}
