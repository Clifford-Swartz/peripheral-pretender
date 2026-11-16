//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip MCP3204 4-channel 12-bit SPI ADC (the ADC Click), and the
// Thumbstick Click, for Renode: a port of pp-qemu's hw/adc/mchp_mcp3204.c.
//
// PP_Mcp3204. MCP3204/3208 data sheet (DS21298), section 5 and 6.1: with CS
// low, the first 1 on DIN is the start bit; then SGL/DIFF, D2, D1, D0 (D2
// is ignored by the MCP3204). The input is sampled on the next clock, the
// clock after that shifts out a null bit (0), and the following twelve
// shift out the result MSB first. With CS still low, the device then shifts
// out the result again LSB first (B1 to B11), then zeros. CS high ends the
// conversion. DOUT is high impedance outside the result: it reads 0 here.
// The model works bit by bit, so any byte alignment of the command works.
// Result: 4096 * Vin / VREF (@vref, mV), clipped to 0..4095; in
// differential mode Vin is IN+ minus IN- (CH0-CH1, CH1-CH0, CH2-CH3,
// CH3-CH2). Conversion time and sampling errors are not modelled.
//
// The inputs: "In0".."In3" in millivolts (the bench's voltages on the
// Click's terminals). A channel wired to a pad (@in0Pin..@in3Pin, a product
// board's circuit) reads the pad instead while something drives it: VDD or
// 0 from the MCU, or an analog source's millivolts (PP_PadDevice.AnalogMv).
// @csPin is CS# (selected while low; -1: always selected).
//
// PP_ClickThumbstick. Thumbstick Click (MikroElektronika, schematic v101):
// the joystick's vertical potentiometer on CH0, horizontal on CH1, between
// VCC and GND (VREF = VCC = 3.3 V), push switch to ground on INT (R3 10k
// pull-up), CS# pulled up by R2 100k. MikroElektronika's thumbstick driver
// reads CH0 as vertical (more is down) and CH1 as horizontal (more is
// right): "Y" up lowers CH0, "X" right raises CH1 (-1000 to 1000), the
// centre is VREF / 2. "Pressed" drives @buttonPin low; released it is
// @pull (-1 lets go; the platform gives R3's level, 1: a pad has one driver
// from off the chip here). Not checked against a physical Click.
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mcp3204 : PP_PadDevice, IPP_SpiDevice
    {
        public PP_Mcp3204(IMachine machine, int csPin = -1, int vref = 3300, int in0Pin = -1,
            int in1Pin = -1, int in2Pin = -1, int in3Pin = -1, string port = "port")
            : base(machine, port)
        {
            this.csPin = csPin;
            this.vref = vref;
            inPin = new[] { in0Pin, in1Pin, in2Pin, in3Pin };
        }

        public uint In0 { get => input[0]; set => input[0] = value; }
        public uint In1 { get => input[1]; set => input[1] = value; }
        public uint In2 { get => input[2]; set => input[2] = value; }
        public uint In3 { get => input[3]; set => input[3] = value; }

        // The inputs keep what the bench set; CS# keeps its pad's level
        public override void Reset()
        {
            started = false;
            clocks = 0;
            cfg = 0;
            result = 0;
        }

        public uint SpiTransfer(uint tx)
        {
            if(!selected) return 0;
            uint o = 0;
            for(var bit = 7; bit >= 0; bit--)
            {
                o = o << 1 | Clock((tx >> bit) & 1);
            }
            return o;
        }

        protected override void OnConnect()
        {
            Input(csPin, high =>
            {
                selected = !high;
                if(high) started = false;   // ends the conversion
            });
        }

        protected int Vref => vref;

        protected void SetInput(int ch, long mv) => input[ch] = (uint)Math.Max(0, mv);

        // A channel's voltage: its pad's while something drives that, else
        // the bench's
        private long InputMv(int ch)
        {
            var pad = AnalogMv(inPin[ch]);
            return pad >= 0 ? pad : input[ch];
        }

        private ushort Convert()
        {
            var ch = cfg & 3;
            var mv = InputMv(ch);
            if((cfg & 8) == 0) mv -= InputMv(ch ^ 1);    // differential: pairs
            if(mv <= 0 || vref == 0) return 0;
            return (ushort)Math.Min(Max, mv * 4096 / vref);
        }

        private uint Clock(uint din)
        {
            if(!started)
            {
                started = din != 0;
                clocks = 0;
                cfg = 0;
                return 0;
            }
            var n = ++clocks;
            if(n <= 4)
            {
                cfg = (cfg << 1 | (int)din) & 0xFF;
                if(n == 4) result = Convert();
                return 0;
            }
            if(n >= 7 && n <= 18) return (uint)(result >> (18 - n)) & 1;    // MSB first
            if(n >= 19 && n <= 29) return (uint)(result >> (n - 18)) & 1;   // then LSB first
            clocks = Math.Min(n, 30);
            return 0;                       // sample, null bit, zeros
        }

        private const int Max = 4095;

        private readonly int csPin, vref;
        private readonly int[] inPin;
        private readonly uint[] input = new uint[4];    // mV
        private bool selected = true;
        private bool started;
        private int clocks;                 // since the start bit
        private int cfg;                    // SGL/DIFF D2 D1 D0
        private ushort result;
    }

    public class PP_ClickThumbstick : PP_Mcp3204
    {
        public PP_ClickThumbstick(IMachine machine, int csPin = -1, int buttonPin = -1,
            int pull = -1, int vref = 3300, string port = "port")
            : base(machine, csPin, vref, port: port)
        {
            this.buttonPin = buttonPin;
            this.pull = pull;
            Update();
        }

        public int X { get => x; set => SetAxis(ref x, value, "x"); }

        public int Y { get => y; set => SetAxis(ref y, value, "y"); }

        public bool Pressed
        {
            get => pressed;
            set
            {
                pressed = value;
                Update();
            }
        }

        public override void Reset()
        {
            base.Reset();
            Update();                       // the stick is held
        }

        protected override void OnConnect()
        {
            base.OnConnect();
            Update();
        }

        private void SetAxis(ref int axis, int value, string name)
        {
            if(value < -1000 || value > 1000)
            {
                throw new RecoverableException($"{name} must be -1000 to 1000");
            }
            axis = value;
            Update();
        }

        // The stick sets CH0 and CH1, the switch INT
        private void Update()
        {
            long half = Vref / 2;
            SetInput(0, half - y * half / 1000);
            SetInput(1, half + x * half / 1000);
            Drive(buttonPin, pressed ? 0 : pull);
        }

        private readonly int buttonPin, pull;
        private int x, y;
        private bool pressed;
    }
}
