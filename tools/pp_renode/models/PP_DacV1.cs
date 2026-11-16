//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DAC (U2214 1.x) for Renode: a port of pp-qemu's hw/misc/mchp_dac_v1.c,
// the DAC of the SAM D2x/D1x/DA1/HA1 (DS40001882H chapter 35). One 10-bit
// channel converting at once: a DATA write sets the output code (DATA[9:0],
// or DATA[15:6] with CTRLB.LEFTADJ). The output is code / 1023 of
// CTRLB.REFSEL: INT1V 1.0 V, AVCC VDDANA (@vddMv) or VREFP (@vrefaMv,
// VDDANA unless set). With CTRLB.EOEN it drives VOUT (VoutMv, -1 while it
// does not), with IOEN it feeds the ADC and the AC (InternalMv), and tells
// the AC of changes (Listen). A START event moves DATABUF into DATA; EMPTY
// and UNDERRUN as on 2.x (PP_Dac). Synchronization is instant. Not
// modelled, as in pp-qemu: the conversion time, VPD, BDWP, INTFLAG.SYNCRDY.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_DacV1 : PP_RegBlock, IPP_DacOutput
    {
        public PP_DacV1(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, int vddMv = 3300, int vrefaMv = -1)
            : base(machine, table, size, gclkChannel)
        {
            this.vddMv = vddMv;
            this.vrefaMv = vrefaMv;
        }

        public int VoutMv()
        {
            if(!Enabled() || Field("CTRLB", "EOEN") == 0) return -1;
            return OutMv();
        }

        public int InternalMv() => Enabled() ? OutMv() : 0;

        // DS 35.8.2
        private int RefMv()
        {
            switch(Field("CTRLB", "REFSEL"))
            {
                case 0: return 1000;
                case 2: return vrefaMv >= 0 ? vrefaMv : vddMv;
                default: return vddMv;
            }
        }

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        // A DATA or DATABUF value in sixteenths of a code
        private ushort Value16(ushort v)
        {
            var left = Field("CTRLB", "LEFTADJ") != 0;
            return (ushort)((left ? v >> 6 : v & 0x3FF) << 4);
        }

        private int OutMv() => (int)((long)code16 * RefMv() / (1023 * 16));

        private void Flags(uint set, uint clear)
        {
            SetReg32("INTFLAG", (Reg32("INTFLAG") & ~clear) | set);
            UpdateIrq();
        }

        // DATABUF can take new data: the flag, the event and the DMA request
        private void Empty()
        {
            Flags(Mask("INTFLAG", "EMPTY"), 0);
            if(Field("EVCTRL", "EMPTYEO") != 0) EventPulse("EMPTY", 0);
            DmaKick();
        }

        private void Start()
        {
            if(full)
            {
                code16 = Value16(databuf);
                full = false;
                Tell();
            }
            else
            {
                Flags(Mask("INTFLAG", "UNDERRUN"), 0);
            }
            Empty();
        }

        // The START event, on its rising edge
        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal != "START") return;
            var edge = !startLevel && level;
            startLevel = level;
            if(edge && Enabled() && Field("EVCTRL", "STARTEI") != 0) Start();
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var v = (ushort)(written & we);
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & CtrlSwrst) == 0 && (oldValue & CtrlEnable) == 0 && Enabled())
                    {
                        Empty();                    // DATABUF counts as empty
                    }
                    break;
                case "DATA":
                    if(full) break;                 // dropped: DATA synchronizes
                    code16 = Value16(v);
                    Flags(0, Mask("INTFLAG", "EMPTY"));
                    break;
                case "DATABUF":
                    if(full) break;                 // dropped: DATABUF synchronizes
                    databuf = v;
                    full = true;
                    Flags(0, Mask("INTFLAG", "EMPTY"));
                    break;
            }
            Tell();                                 // DATA, CTRLA, CTRLB
        }

        protected override void ResetHold()
        {
            code16 = 0;
            databuf = 0;
            full = false;
            Tell();
        }

        private readonly int vddMv, vrefaMv;
        private ushort code16, databuf;
        private bool full, startLevel;
    }
}
