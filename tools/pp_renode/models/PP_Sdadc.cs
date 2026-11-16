//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// SDADC (U2260, PIC32CM MC00) for Renode: a port of pp-qemu's
// hw/adc/mchp_sdadc_u2260.c, checked on PIC32CM MC00 silicon (firmware/
// hello APP=sdadc). Conversions complete at once: a start (SWTRIG.START, a
// CTRLC or CTRLA write with FREERUN, or each RESULT read in free-running
// mode) converts the differential pair of INPUTCTRL.MUXSEL (INPn minus
// INNn) against REFCTRL.REFSEL into a signed 24-bit code, +-VREF over
// +-2^23, then RESULT = (code + OFFSETCORR) * GAINCORR >> SHIFTCORR,
// saturated to 24 bits signed. The window (WINCTRL.WINMODE) sets WINMON;
// reading RESULT clears RESRDY; OVERRUN when a result replaces an unread
// one; RESRDY is a DMA request. Inputs: Ain ("channel=millivolts,...":
// 2n is INNn, 2n + 1 INPn), unset ones 0 mV. References: INTREF (the
// SUPC's VREF), AREFB (@arefbMv; VDDANA unless set), DAC (the DAC's
// output), INTVCC (VDDANA). Not modelled: the sequencer, SKPCNT and the
// conversion time, event inputs, the chopper, noise.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Sdadc : PP_RegBlock
    {
        public PP_Sdadc(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, int vddMv = 3300, int arefbMv = -1)
            : base(machine, table, size, gclkChannel)
        {
            this.vddMv = vddMv;
            this.arefbMv = arefbMv;
            for(var i = 0; i < Nain; i++) ainMv[i] = -1;
        }

        // The bench's voltages: "channel=millivolts,..." (2n: INNn, 2n+1: INPn)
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
                    if(ch < 0 || ch >= Nain) throw new ArgumentException("ain channel 0-5");
                    ainMv[ch] = mv < 0 ? -1 : mv;
                }
            }
        }

        private const int Nain = 6;                 // INN0, INP0, ... INN2, INP2
        private const long Max = 0x7FFFFF;

        private static int Sext24(uint v) => ((int)(v << 8)) >> 8;

        private void Flag(string name) => SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", name));

        // INTREF: the SUPC's VREF.SEL level (1.024 V at reset)
        private int IntrefMv()
        {
            var sel = Peer<PP_RegBlock>("supc")?.Field("VREF", "SEL") ?? 0;
            return sel == 2 ? 2048 : sel == 3 ? 4096 : 1024;
        }

        private int RefMv()
        {
            var sel = Field("REFCTRL", "REFSEL");
            if(sel == EnumOf("REFCTRL", "REFSEL", "INTREF")) return IntrefMv();
            if(sel == EnumOf("REFCTRL", "REFSEL", "AREFB")) return arefbMv >= 0 ? arefbMv : vddMv;
            if(sel == EnumOf("REFCTRL", "REFSEL", "DAC"))
            {
                var dac = Peer<IPP_DacOutput>("dac");
                return dac != null ? dac.InternalMv() : vddMv;
            }
            return vddMv;                           // INTVCC
        }

        private int InputMv(int ch) => ainMv[ch] >= 0 ? ainMv[ch] : 0;

        // INTFLAG.WINMON: RESULT against WINLT/WINUT as WINCTRL.WINMODE says
        private void Window(long code)
        {
            long lt = Sext24(Reg32("WINLT")), ut = Sext24(Reg32("WINUT"));
            bool hit;
            switch(Field("WINCTRL", "WINMODE"))
            {
                case 1: hit = code > lt; break;
                case 2: hit = code < ut; break;
                case 3: hit = code > lt && code < ut; break;
                case 4: hit = !(code >= lt && code <= ut); break;
                default: return;
            }
            if(hit) Flag("WINMON");
        }

        private void Convert()
        {
            if(Field("CTRLA", "ENABLE") == 0) return;
            var mux = Field("INPUTCTRL", "MUXSEL");
            long off = Sext24(Reg32("OFFSETCORR"));
            long gain = Reg32("GAINCORR") & 0x3FFF;
            var shift = (int)(Reg32("SHIFTCORR") & 0xF);
            long vref = RefMv(), diff, code;
            diff = mux > 2 ? 0 : InputMv((int)(2 * mux + 1)) - InputMv((int)(2 * mux));
            // +-VREF over +-2^23 - 1, rounded to nearest
            code = vref != 0 ? (diff * Max * 2 + (diff < 0 ? -vref : vref)) / (2 * vref) : 0;
            code = Math.Min(Math.Max(code, -Max - 1), Max);
            code = (code + off) * gain >> shift;
            code = Math.Min(Math.Max(code, -Max - 1), Max);
            Window(code);
            if(unread) Flag("OVERRUN");
            SetReg32("RESULT", (uint)code & 0xFFFFFF);
            Flag("RESRDY");
            DmaKick();                              // RESRDY is a DMA request
            unread = true;
            UpdateIrq();
        }

        private bool Freerun() => Field("CTRLC", "FREERUN") != 0;

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "RESULT" && sideEffects)
            {
                unread = false;
                SetReg32("INTFLAG", Reg32("INTFLAG") & ~Mask("INTFLAG", "RESRDY"));
                UpdateIrq();
                if(Freerun()) Convert();            // the next conversion is ready
            }
            return stored;                          // SYNCBUSY: idle
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "SWTRIG")
            {
                if((written & we & Mask("SWTRIG", "FLUSH")) != 0) unread = false;
                SetReg32("SWTRIG", 0);
                if((written & we & Mask("SWTRIG", "START")) != 0) Convert();
            }
            else if((r.Name == "CTRLC" || r.Name == "CTRLA") && Freerun())
            {
                Convert();                          // free-running (and enabled)
            }
        }

        protected override void ResetHold() => unread = false;

        private readonly int vddMv, arefbMv;
        private readonly int[] ainMv = new int[Nain];
        private bool unread;
    }
}
