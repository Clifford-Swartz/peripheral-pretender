//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip MCP4921 12-bit SPI DAC, and the DAC Click, for Renode: a port
// of pp-qemu's hw/misc/mchp_mcp4921.c.
//
// MCP4921/4922 data sheet (DS21897B), section 5: with CS# low, sixteen bits
// shift in MSB first: A/B (the MCP4922's second DAC; writes with it set are
// ignored here), BUF, GA# (1: VOUT = VREF * D / 4096, 0: twice that), SHDN#
// (0: output off) and twelve data bits. CS# rising after exactly sixteen
// clocks loads the input register; before sixteen the write is aborted.
// More than sixteen keeps the last sixteen bits (the shift register; not
// checked). The DAC register follows the input register while LDAC# is low,
// else on its falling edge. The output is limited to VDD (@vdd, mV); shut
// down, it is high impedance and reads 0 V (the DAC Click loads it with 10
// kOhm to ground). The device has no SDO. Settling time, the reference
// buffer and the output's load regulation are not modelled.
//
// DAC Click (MikroElektronika, schematic v100): CS# with R4 100 kOhm
// pull-up, LDAC# tied low (@ldacPin -1), VREF on VCC (J1; 4.096 V from an
// MCP1541 on the other position, vref: 4096), VCC 3.3 V (J2). Not checked
// against a physical Click.
//
// "Vout" (mV), "Code" (the DAC register's twelve bits) and "Readout"
// ("VOUT 1.650 V", "VOUT off") are what the bench shows. VOUT wired to a
// pad (@voutPin, a product board's circuit) is an analog level on it
// (PP_PadDevice.DriveMv): the ADC and AC inputs on that pad read it.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mcp4921 : PP_PadDevice, IPP_SpiDevice
    {
        public PP_Mcp4921(IMachine machine, int csPin = -1, int ldacPin = -1, int voutPin = -1,
            int vref = 3300, int vdd = 3300, string port = "port") : base(machine, port)
        {
            this.csPin = csPin;
            this.ldacPin = ldacPin;
            this.voutPin = voutPin;
            this.vref = vref;
            this.vdd = vdd;
            Reset();
        }

        public uint Vout
        {
            get
            {
                if((dac & Shdn) == 0) return 0;
                var mv = (ulong)vref * (uint)(dac & Data) / 4096;
                if((dac & Ga) == 0) mv *= 2;
                return (uint)Math.Min(mv, (ulong)vdd);
            }
        }

        public uint Code => (uint)(dac & Data);

        public string Readout
        {
            get
            {
                var mv = Vout;
                if((dac & Shdn) == 0) return "VOUT off";
                return $"VOUT {mv / 1000}.{mv % 1000:D3} V";
            }
        }

        // Power-on reset: the DAC holds 0, the output buffer on. CS# and
        // LDAC# keep their pads' levels
        public override void Reset()
        {
            shift = 0;
            bits = 0;
            input = Ga | Shdn;
            Load();
        }

        public uint SpiTransfer(uint tx)
        {
            if(!selected) return 0;
            shift = shift << 8 | (tx & 0xFF);
            bits += 8;
            return 0;                       // no SDO
        }

        protected override void OnConnect()
        {
            Input(csPin, high =>
            {
                var was = selected;
                selected = !high;
                if(selected && !was)
                {
                    shift = 0;
                    bits = 0;
                }
                else if(!selected && was)
                {
                    Deselected();
                }
            });
            Input(ldacPin, high =>
            {
                // Low (and its falling edge) copies the input register
                ldac = high;
                if(!ldac) Load();
            });
            DriveMv(voutPin, (int)Vout);
        }

        // CS# rose: sixteen clocks or more load the input register
        private void Deselected()
        {
            if(bits < 16) return;                       // the write is aborted
            if((shift & Ab) != 0) return;               // a write to DAC B: ignored
            input = (ushort)shift;
            if(!ldac) Load();
        }

        private void Load()
        {
            dac = input;
            DriveMv(voutPin, (int)Vout);
        }

        private const uint Ab = 1u << 15;
        private const ushort Ga = 1 << 13;              // 1: gain 1
        private const ushort Shdn = 1 << 12;            // 0: shut down
        private const ushort Data = 0x0FFF;

        private readonly int csPin, ldacPin, voutPin, vref, vdd;
        private bool selected;                          // CS# low
        private bool ldac;                              // LDAC# level
        private uint shift;                             // bits clocked in since CS# fell
        private uint bits;
        private ushort input;                           // input register: config + data
        private ushort dac;                             // DAC register
    }
}
