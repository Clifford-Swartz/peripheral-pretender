//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DAC (U2214, PIC32CM JH/MC) for Renode: a port of pp-qemu's
// hw/misc/mchp_dac_u2214.c. One 10-bit channel converting at once: a DATA
// write sets the output code (DATA[9:0], or DATA[15:6] with
// CTRLB.LEFTADJ). The output is code / 1023 of the reference CTRLB.REFSEL:
// INTREF (the SUPC's VREF.SEL: 1.024 V at reset), VDDANA (@vddMv) or VREFA
// (@vrefaMv; VDDANA unless the board sets it). With CTRLB.EOEN it drives
// VOUT (VoutMv: the ADC reads it back on its pin); with IOEN it feeds the
// ADC and the AC (InternalMv), and tells the AC of changes (Listen).
// STATUS.READY reads 1 while enabled.
//
// DATABUF and START, as PIC32CM MC00 silicon did (firmware/hello
// APP=dacprobe..dacprobe3):
//   - Every enable sets INTFLAG.EMPTY, whatever DATABUF holds.
//   - A DATABUF write (enabled or not) fills the buffer and clears EMPTY;
//     SYNCBUSY.DATA and DATABUF then read 1 until a START event moves it
//     into DATA, and DATA or DATABUF writes meanwhile are dropped. A DATA
//     write clears EMPTY too.
//   - A START event (EVCTRL.STARTEI; rising edge, falling with INVEI) moves
//     a full DATABUF into DATA. Without dithering every START sets EMPTY,
//     and one finding DATABUF empty sets UNDERRUN as well.
//   - CTRLB.DITHER: DATA[13:0] (DATA[15:2] with LEFTADJ) is the code in
//     sixteenths; the output is their average. EMPTY comes every 16th
//     START from the enable, UNDERRUN only on the START opening a group of
//     16 with DATABUF empty.
//   - Setting EMPTY pulses the EMPTY event (EVCTRL.EMPTYEO).
// Not modelled: silicon's offset of about 15 mV at code 0, the dithered
// output's sub-conversion steps, VPD, the conversion time, standby, the
// bus error of a write dropped during synchronization.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Dac : PP_RegBlock, IPP_DacOutput
    {
        public PP_Dac(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, int vddMv = 3300, int vrefaMv = -1)
            : base(machine, table, size, gclkChannel)
        {
            this.vddMv = vddMv;
            this.vrefaMv = vrefaMv;
        }

        private const int Group = 16;               // dithered sub-conversions

        public int VoutMv()
        {
            if(!Enabled() || Field("CTRLB", "EOEN") == 0) return -1;
            return OutMv();
        }

        public int InternalMv() => Enabled() ? OutMv() : 0;

        // renode/pic32cm: pp-qemu's "vout" property (read-only) for the bench
        // and the acceptance probes: VOUT in mV, -1 while it is not driven
        public int Vout => VoutMv();

        // CTRLB.REFSEL: INTREF 0, VDDANA 1, VREFA 2
        private int RefMv()
        {
            switch(Field("CTRLB", "REFSEL"))
            {
                case 0:
                {
                    // SUPC VREF.SEL: 1.024 V, 2.048 V (2), 4.096 V (3)
                    var supc = Peer<PP_RegBlock>("supc");
                    var sel = supc != null ? supc.Field("VREF", "SEL") : 0;
                    return sel == 2 ? 2048 : sel == 3 ? 4096 : 1024;
                }
                case 2:
                    return vrefaMv >= 0 ? vrefaMv : vddMv;
                default:
                    return vddMv;
            }
        }

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        private bool Dither() => Field("CTRLB", "DITHER") != 0;

        // A DATA or DATABUF value in sixteenths of a code (DS Table 39-1)
        private ushort Value16(ushort v)
        {
            var left = Field("CTRLB", "LEFTADJ") != 0;
            if(Dither()) return (ushort)((left ? v >> 2 : v) & 0x3FFF);
            return (ushort)((left ? v >> 6 : v & 0x3FF) << 4);
        }

        private int OutMv() => (int)((long)code16 * RefMv() / (1023 * Group));

        private void Flags(uint set, uint clear)
        {
            SetReg32("INTFLAG", (Reg32("INTFLAG") & ~clear) | set);
            UpdateIrq();
        }

        // DATABUF can take new data: the flag and the event
        private void Empty()
        {
            Flags(Mask("INTFLAG", "EMPTY"), 0);
            if(Field("EVCTRL", "EMPTYEO") != 0) EventPulse("EMPTY", 0);
            DmaKick();                              // EMPTY is a DMA request
        }

        private void Start()
        {
            var dither = Dither();
            var opens = sub == 0;                   // the first START of a group
            if(full)
            {
                code16 = Value16(databuf);
                full = false;
            }
            else if(!dither || opens)
            {
                Flags(Mask("INTFLAG", "UNDERRUN"), 0);
            }
            if(dither)
            {
                sub = (byte)((sub + 1) % Group);
                if(sub == 0) Empty();               // every 16th START
            }
            else
            {
                Empty();
            }
        }

        // The START event, on the edge EVCTRL.INVEI selects
        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal != "START") return;
            var edge = Field("EVCTRL", "INVEI") != 0 ? startLevel && !level : !startLevel && level;
            startLevel = level;
            if(edge && Enabled() && Field("EVCTRL", "STARTEI") != 0)
            {
                Start();
                Tell();
            }
        }

        // The output may have changed: the AC compares again
        protected override void AfterWrite() => Tell();

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            switch(r.Name)
            {
                case "STATUS":
                    return Enabled() ? Mask("STATUS", "READY") : 0;
                case "SYNCBUSY":
                    return full ? Mask("SYNCBUSY", "DATA") | Mask("SYNCBUSY", "DATABUF") : 0;
                default:
                    return stored;
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var v = (ushort)(written & we);
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & CtrlSwrst) == 0 && (oldValue & CtrlEnable) == 0 && Enabled())
                    {
                        sub = 0;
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
        }

        protected override void ResetHold()
        {
            code16 = 0;
            databuf = 0;
            full = false;
            sub = 0;
        }

        private readonly int vddMv, vrefaMv;
        private ushort code16, databuf;
        private bool full, startLevel;
        private byte sub;
    }
}
