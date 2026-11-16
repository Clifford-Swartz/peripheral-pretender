//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DAC (U2502, SAM D5x/E5x and PIC32CX SG) for Renode: a port of pp-qemu's
// hw/misc/mchp_dac.c. Two 12-bit channels as in DS60001507 (DAC chapter),
// converting at once: a write of DATAx sets output x; so does a write of
// DATABUFx, unless EVCTRL.STARTEIx is set, when the buffered value goes out
// at the next START event (EVSYS user START0/1). With DACCTRLx.LEFTADJ the
// code is the top 12 bits of the 16-bit value. STATUS.READYx (and EOCx)
// reads 1 while the DAC and channel x are enabled; RESULTx is the output
// code, as @Value0 and @Value1 for the bench. EMPTYx sets when DATABUF moves
// on or the DAC is enabled and clears at a DATABUF write: the DMA request
// (level and pulse). Not modelled: references (codes, not volts),
// oversampling and the interpolation filter, refresh, the RESRDY flags,
// event outputs, the conversion time, and pp-qemu's "audio" (the page's
// sound of channel 0).
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Dac5x : PP_RegBlock
    {
        public PP_Dac5x(IMachine machine, string table, long size = 0x400, int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
        }

        // The output codes, for the bench (pp-qemu's "value0", "value1")
        public uint Value0 => outCode[0];

        public uint Value1 => outCode[1];

        private const int Nch = 2;

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        private uint DacCtrl(int ch) => Value("DACCTRL", ch);

        private bool ChReady(int ch) => Enabled() && (DacCtrl(ch) & Mask("DACCTRL", "ENABLE")) != 0;

        // The 12-bit code of a DATA/DATABUF value of channel @ch
        private ushort Code(int ch, uint value) =>
            (ushort)((DacCtrl(ch) & Mask("DACCTRL", "LEFTADJ")) != 0 ? (value >> 4) & 0xFFF : value & 0xFFF);

        private void Output(int ch, ushort code)
        {
            if(!ChReady(ch) || outCode[ch] == code) return;
            outCode[ch] = code;
        }

        // DATABUF moved on, or never held anything: EMPTYx, the DMA request
        private void Empty(int ch)
        {
            SetReg32("INTFLAG", Reg32("INTFLAG") | (Mask("INTFLAG", "EMPTY0") << ch));
            UpdateIrq();
            DmaPulse("DMAC_ID_EMPTY" + ch);
            DmaPulse("DMAC_ID_EMPTY_" + ch);
        }

        protected override void OnEventIn(string signal, int index, bool level)
        {
            var ch = signal == "START" ? Math.Max(index, 0) : -1;
            if(!level || ch < 0 || ch >= Nch) return;
            if((Value("EVCTRL") & (Mask("EVCTRL", "STARTEI0") << ch)) == 0) return;
            Output(ch, Code(ch, databuf[ch]));
            Empty(ch);
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            switch(r.Name)
            {
                case "STATUS":
                    uint v = 0;
                    for(var ch = 0; ch < Nch; ch++)
                    {
                        if(ChReady(ch)) v |= (Mask("STATUS", "READY0") | Mask("STATUS", "EOC0")) << ch;
                    }
                    return v;
                case "SYNCBUSY":
                    return 0;
                case "RESULT":
                    return idx < Nch ? outCode[idx] : 0u;
                default:
                    return stored;
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var v = Get(r, idx);
            if(idx >= Nch) return;
            switch(r.Name)
            {
                case "DATA":
                    Output(idx, Code(idx, v));
                    break;
                case "CTRLA":
                    if((v & Mask("CTRLA", "ENABLE")) != 0 && (oldValue & Mask("CTRLA", "ENABLE")) == 0)
                    {
                        for(var ch = 0; ch < Nch; ch++) Empty(ch);
                    }
                    break;
                case "DATABUF":
                    databuf[idx] = v;
                    SetReg32("INTFLAG", Reg32("INTFLAG") & ~(Mask("INTFLAG", "EMPTY0") << idx));
                    UpdateIrq();
                    if((Value("EVCTRL") & (Mask("EVCTRL", "STARTEI0") << idx)) == 0) Output(idx, Code(idx, v));
                    break;
            }
        }

        protected override void ResetHold()
        {
            if(outCode == null) return;
            Array.Clear(outCode, 0, Nch);
            Array.Clear(databuf, 0, Nch);
        }

        private readonly uint[] outCode = new uint[Nch];
        private readonly uint[] databuf = new uint[Nch];
    }
}
