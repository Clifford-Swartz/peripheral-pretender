//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// ADC (U2500, SAM D5x/E5x and PIC32CX SG) for Renode: a port of pp-qemu's
// hw/adc/mchp_adc.c. Conversions as in DS60001507 (ADC chapter), completed
// at once: a start (SWTRIG.START, the START event, each RESULT read in
// free-running mode) converts INPUTCTRL.MUXPOS (minus MUXNEG in
// differential mode) against REFCTRL.REFSEL into RESULT with the resolution
// of CTRLB.RESSEL, the accumulation and right shift of AVGCTRL and LEFTADJ,
// and sets INTFLAG.RESRDY (cleared by reading RESULT; OVERRUN when a result
// replaces an unread one). Inputs:
//   - AIN0..AIN31: @Ain ("channel=millivolts,..."), unset ones @AinDefault;
//   - SCALEDIOVCC, SCALEDCOREVCC, SCALEDVBAT: Vdd / 4, 1.2 V / 4, Vdd / 4;
//     BANDGAP 1.0 V;
//   - PTAT, CTAT: the die @Temperature (millidegrees C) between the factory
//     points of the TEMP_LOG row (0x00800100).
// References: INTREF 1.0 V, INTVCC0 = VDDANA / 2, the others VDDANA.
// The window monitor compares each RESULT with WINLT and WINUT as
// CTRLB.WINMODE says (WINMON). START and SYNC (flush) events act on their
// rising edge (falling with STARTINV, FLUSHINV); RESRDY and WINMON pulse
// their event outputs. RESRDY is a DMA request (level and pulse). DMA
// sequencing: while DSEQCTRL selects registers, DSEQSTAT.BUSY is set and
// DSEQSTAT holds what is left to refresh; each DSEQDATA word refreshes one
// group, and a new conversion reloads DSEQSTAT from DSEQCTRL when it is
// empty; AUTOSTART converts when the last group arrives. Not modelled: gain
// and offset correction, the conversion time, dual mode.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Adc5x : PP_RegBlock
    {
        public PP_Adc5x(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, string ainPads = "")
            : base(machine, table, size, gclkChannel)
        {
            for(var i = 0; i < Nain; i++) ainMv[i] = -1;
        }

        // The bench's voltages: "channel=millivolts,..." (a channel=-1 unsets it)
        public string Ain
        {
            get
            {
                var parts = new List<string>();
                for(var i = 0; i < Nain; i++) if(ainMv[i] >= 0) parts.Add($"{i}={ainMv[i]}");
                return string.Join(",", parts);
            }
            set
            {
                foreach(var item in value.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    var kv = item.Split('=');
                    var ch = int.Parse(kv[0]);
                    var mv = int.Parse(kv[1]);
                    if(ch < 0 || ch >= Nain) throw new ArgumentException($"ain channel 0-{Nain - 1}");
                    ainMv[ch] = mv < 0 ? -1 : mv;
                }
            }
        }

        public int AinDefault { get; set; }

        public int Vdd { get; set; } = 3300;

        public int Temperature { get; set; } = 25000;

        private const int Nain = 32;
        private const ulong TempLogAddr = 0x00800100;
        private const int BandgapMv = 1000, CoreMv = 1200;
        private const uint DseqRegs = 0x1FF, DseqBusy = 0x80000000;
        private const uint DsInputctrl = 1 << 0, DsCtrlb = 1 << 1, DsRefctrl = 1 << 2,
            DsAvgctrl = 1 << 3, DsSampctrl = 1 << 4, DsWinlt = 1 << 5, DsWinut = 1 << 6,
            DsGaincorr = 1 << 7, DsOffsetcorr = 1 << 8;
        private const int AInputctrl = 0x04, ACtrlb = 0x06, ARefctrl = 0x08, AAvgctrl = 0x0A,
            ASampctrl = 0x0B, AWinlt = 0x0C, AWinut = 0x0E, AGaincorr = 0x10, AOffsetcorr = 0x12;

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        private uint Mux(string name) => EnumOf("INPUTCTRL", "MUXPOS", name);

        // The factory temperature points: TL, TH in tenths of a degree, codes
        private uint TempCode(bool ctat)
        {
            var bus = machine.SystemBus;
            var w0 = bus.ReadDoubleWord(TempLogAddr);
            var w1 = bus.ReadDoubleWord(TempLogAddr + 4);
            var w2 = bus.ReadDoubleWord(TempLogAddr + 8);
            long tl = (w0 & 0xFF) * 10 + ((w0 >> 8) & 0xF);
            long th = ((w0 >> 12) & 0xFF) * 10 + ((w0 >> 20) & 0xF);
            long vpl = (w1 >> 8) & 0xFFF, vph = (w1 >> 20) & 0xFFF;
            long vcl = w2 & 0xFFF, vch = (w2 >> 12) & 0xFFF;
            long t10 = Temperature / 100;
            if(th <= tl) return 2048;               // no calibration: mid scale
            long lo = ctat ? vcl : vpl, hi = ctat ? vch : vph;
            return (uint)Math.Min(Math.Max(lo + (hi - lo) * (t10 - tl) / (th - tl), 0), 4095);
        }

        private int InputMv(uint mux)
        {
            if(mux == Mux("SCALEDCOREVCC")) return CoreMv / 4;
            if(mux == Mux("SCALEDVBAT") || mux == Mux("SCALEDIOVCC")) return Vdd / 4;
            if(mux == Mux("BANDGAP")) return BandgapMv;
            if(mux == Mux("DAC") || mux == Mux("PTC")) return 0;
            if(mux < Nain) return ainMv[mux] >= 0 ? ainMv[mux] : AinDefault;
            return 0;
        }

        private int RefMv()
        {
            var sel = Field("REFCTRL", "REFSEL");
            if(sel == EnumOf("REFCTRL", "REFSEL", "INTREF")) return 1000;
            if(sel == EnumOf("REFCTRL", "REFSEL", "INTVCC0")) return Vdd / 2;
            return Vdd;
        }

        private bool Window(ushort result, bool sign)
        {
            int v = sign ? (short)result : result;
            var lt = (ushort)Peek(AWinlt, 2);
            var ut = (ushort)Peek(AWinut, 2);
            int lo = sign ? (short)lt : lt, hi = sign ? (short)ut : ut;
            switch(Field("CTRLB", "WINMODE"))
            {
                case 1: return v > lo;
                case 2: return v < hi;
                case 3: return v > lo && v < hi;
                case 4: return v < lo || v > hi;
                default: return false;
            }
        }

        // A new sequence: what DSEQCTRL selects, if nothing is left to refresh
        private void DseqReload()
        {
            var ctrl = Value("DSEQCTRL") & DseqRegs;
            var stat = Value("DSEQSTAT");
            if(!Enabled() || ctrl == 0)
            {
                SetReg32("DSEQSTAT", 0);
                return;
            }
            if((stat & DseqRegs) == 0)
            {
                SetReg32("DSEQSTAT", ctrl | DseqBusy);
                DmaKick();
            }
        }

        // A DSEQDATA word: the first group DSEQSTAT still waits for
        private void DseqData(uint v)
        {
            var stat = Value("DSEQSTAT");
            var bytes = DsRefctrl | DsAvgctrl | DsSampctrl;
            uint[] pairs = { DsInputctrl | DsCtrlb, bytes, DsWinlt | DsWinut, DsGaincorr | DsOffsetcorr };
            uint[][] groups =
            {
                new uint[] { DsInputctrl, AInputctrl, 1 }, new uint[] { DsCtrlb, ACtrlb, 0 },
                new uint[] { DsWinlt, AWinlt, 1 }, new uint[] { DsWinut, AWinut, 0 },
                new uint[] { DsGaincorr, AGaincorr, 1 }, new uint[] { DsOffsetcorr, AOffsetcorr, 0 },
            };
            foreach(var pair in pairs)
            {
                if((stat & pair) == 0) continue;
                if(pair == bytes)
                {
                    if((stat & DsRefctrl) != 0) Poke(ARefctrl, 1, v & 0xFF);
                    if((stat & DsAvgctrl) != 0) Poke(AAvgctrl, 1, (v >> 16) & 0xFF);
                    if((stat & DsSampctrl) != 0) Poke(ASampctrl, 1, v >> 24);
                }
                else
                {
                    foreach(var g in groups)
                    {
                        if((g[0] & pair & stat) == 0) continue;
                        Poke((int)g[1], 2, g[2] != 0 ? v & 0xFFFF : v >> 16);
                    }
                }
                stat &= ~pair;
                break;
            }
            SetReg32("DSEQSTAT", stat);
            if((stat & DseqRegs) == 0 && (Value("DSEQCTRL") & 0x80000000) != 0) Convert();
        }

        private void Convert()
        {
            if(!Enabled()) return;
            DseqReload();
            var pos = Field("INPUTCTRL", "MUXPOS");
            var res = Field("CTRLB", "RESSEL");
            var bits = res == 2 ? 10 : res == 3 ? 8 : 12;
            var n = (int)Field("AVGCTRL", "SAMPLENUM");
            var adj = (int)Field("AVGCTRL", "ADJRES");
            var diff = Field("INPUTCTRL", "DIFFMODE") != 0;
            long code, vref = RefMv();
            if(pos == Mux("PTAT") || pos == Mux("CTAT"))
            {
                code = TempCode(pos == Mux("CTAT"));
                code >>= 12 - bits;
            }
            else
            {
                long mv = InputMv(pos);
                long full = (1L << bits) - 1;
                if(diff)
                {
                    mv -= InputMv(Field("INPUTCTRL", "MUXNEG"));
                    code = vref != 0 ? mv * (full / 2) / vref : 0;
                    code = Math.Min(Math.Max(code, -full / 2 - 1), full / 2);
                }
                else
                {
                    code = vref != 0 ? (mv * full + vref / 2) / vref : 0;
                    code = Math.Min(Math.Max(code, 0), full);
                }
            }
            if(res == 1) code = (code << n) >> adj;     // 16-bit: accumulate, shift
            if(Field("CTRLB", "LEFTADJ") != 0) code <<= 16 - (res == 1 ? 16 : bits);
            var flags = Reg32("INTFLAG");
            if(unread) flags |= Mask("INTFLAG", "OVERRUN");
            SetReg32("RESULT", (ushort)code);
            var win = Window((ushort)code, diff);
            flags |= Mask("INTFLAG", "RESRDY") | (win ? Mask("INTFLAG", "WINMON") : 0);
            SetReg32("INTFLAG", flags);
            unread = true;
            DmaPulse("DMAC_ID_RESRDY");
            UpdateIrq();
            if(Field("EVCTRL", "RESRDYEO") != 0) EventPulse("RESRDY", -1);
            if(win && Field("EVCTRL", "WINMONEO") != 0) EventPulse("WINMON", -1);
        }

        // START (0) and SYNC (1, the flush) event inputs
        protected override void OnEventIn(string signal, int index, bool level)
        {
            var n = signal == "START" ? 0 : signal == "SYNC" ? 1 : -1;
            if(n < 0) return;
            bool rose = level && !evLevel[n], fell = !level && evLevel[n];
            evLevel[n] = level;
            if(n == 0 && Field("EVCTRL", "STARTEI") != 0 && (Field("EVCTRL", "STARTINV") != 0 ? fell : rose))
            {
                Convert();
            }
            else if(n == 1 && Field("EVCTRL", "FLUSHEI") != 0 && (Field("EVCTRL", "FLUSHINV") != 0 ? fell : rose))
            {
                unread = false;
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "RESULT" && sideEffects)
            {
                unread = false;
                SetReg32("INTFLAG", Reg32("INTFLAG") & ~Mask("INTFLAG", "RESRDY"));
                UpdateIrq();
                if(Field("CTRLB", "FREERUN") != 0)
                {
                    Convert();                  // the next conversion is ready
                    unread = true;
                }
            }
            return stored;                      // STATUS, SYNCBUSY, DSEQSTAT: as stored
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            switch(r.Name)
            {
                case "DSEQDATA":
                    DseqData(written);
                    DmaKick();
                    break;
                case "CTRLA":
                case "DSEQCTRL":
                    DseqReload();
                    break;
                case "SWTRIG":
                    if((written & we & Mask("SWTRIG", "FLUSH")) != 0) unread = false;
                    if((written & we & Mask("SWTRIG", "START")) != 0) Convert();
                    SetReg32("SWTRIG", 0);
                    break;
                case "CTRLB":
                    if(Field("CTRLB", "FREERUN") != 0) Convert();
                    break;
            }
        }

        // Two lines: 0 = OVERRUN, WINMON; 1 = RESRDY
        protected override uint IrqLines(int n)
        {
            var pend = PendingFlags();
            var resrdy = Mask("INTFLAG", "RESRDY");
            return ((pend & resrdy) != 0 ? 2u : 0) | ((pend & ~resrdy) != 0 ? 1u : 0);
        }

        protected override void ResetHold() => unread = false;

        private readonly int[] ainMv = new int[Nain];
        private readonly bool[] evLevel = new bool[2];
        private bool unread;
    }
}
