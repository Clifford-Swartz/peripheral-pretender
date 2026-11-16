//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Maxim MAX7219 serially interfaced 8-digit LED display driver (the 8x8
// G/R/Y/B Clicks' matrix driver) for Renode: a port of pp-qemu's
// hw/ssi/max7219.c.
//
// MAX7219/MAX7221 data sheet (19-4452, rev 4): 16-bit frames D15..D0 shift
// in on DIN, MSB first, and out on DOUT 16 clocks later, so @length devices
// form a daisy chain; the rising edge of LOAD latches each device's last
// 16 bits. D11..D8 address No-Op (0), Digit 0-7 (1-8), Decode Mode (9),
// Intensity (A), Scan Limit (B), Shutdown (C) and Display Test (F); D7..D0
// are the data. At power-up the device is in shutdown with every register
// 0. Code B decoding follows Table 5; DP is D7.
//
// Here the chain sits on a SERCOM's SPI bus (SPI mode 0, 8 bits a
// transfer). It has no chip select: it shifts every character on the bus,
// and @loadPin (LOAD, a pad) latches. "Display": per device the eight digit
// outputs as hex bytes "d0 d1 ... d7" (segment DP..G in bits 7..0, what the
// LEDs show: blank in shutdown, all on in display test, digits past the
// scan limit off), devices separated by "/"; "Intensity" of device 0 (0-15,
// the PWM duty in 32nds is 2 * intensity + 1).
//

using System;
using System.Text;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Max7219 : PP_PadDevice, IPP_SpiDevice
    {
        public PP_Max7219(IMachine machine, int length = 1, int loadPin = -1,
            string port = "port") : base(machine, port)
        {
            if(length < 1 || length > MaxChain)
            {
                throw new ArgumentException($"length must be 1 to {MaxChain}");
            }
            this.length = length;
            this.loadPin = loadPin;
            regs = new byte[MaxChain, RegCount];
        }

        public string Display
        {
            get
            {
                var str = new StringBuilder();
                for(var d = 0; d < length; d++)
                {
                    for(var digit = 0; digit < Digits; digit++)
                    {
                        str.Append(digit != 0 ? " " : (d != 0 ? "/" : ""));
                        str.Append(Digit(d, digit).ToString("x2"));
                    }
                }
                return str.ToString();
            }
        }

        public uint Intensity => (uint)(regs[0, RegIntensity] & 0xF);

        // Power-up: shutdown, every register 0. LOAD keeps its pad's level
        public override void Reset()
        {
            shift = 0;
            Array.Clear(regs, 0, regs.Length);
        }

        public uint SpiTransfer(uint tx)
        {
            var o = (uint)(shift >> (16 * length - 8)) & 0xFF;
            shift = ((shift << 8) | (tx & 0xFF)) & Mask;
            return o;
        }

        protected override void OnConnect()
        {
            Input(loadPin, high =>
            {
                if(high && !load)
                {
                    for(var d = 0; d < length; d++)
                    {
                        var word = (ushort)(shift >> (16 * d));
                        var reg = (word >> 8) & 0xF;
                        if(reg != RegNoop) regs[d, reg] = (byte)word;
                    }
                }
                load = high;
            });
        }

        // What digit @digit of device @d shows
        private byte Digit(int d, int digit)
        {
            var data = regs[d, RegDigit0 + digit];
            if((regs[d, RegTest] & 1) != 0) return 0xFF;
            if((regs[d, RegShutdown] & 1) == 0 || digit > (regs[d, RegScanLimit] & 7)) return 0;
            if((regs[d, RegDecode] & (1 << digit)) != 0)
            {
                return (byte)((data & 0x80) | CodeB[data & 0xF]);
            }
            return data;
        }

        private ulong Mask => length >= 4 ? ulong.MaxValue : (1UL << (16 * length)) - 1;

        private const int MaxChain = 4, Digits = 8, RegCount = 16;
        private const int RegNoop = 0x0, RegDigit0 = 0x1, RegDecode = 0x9, RegIntensity = 0xA,
            RegScanLimit = 0xB, RegShutdown = 0xC, RegTest = 0xF;

        // Code B font (Table 5): 0-9, -, E, H, L, P, blank; segments A-G in 6:0
        private static readonly byte[] CodeB =
        {
            0x7E, 0x30, 0x6D, 0x79, 0x33, 0x5B, 0x5F, 0x70,
            0x7F, 0x7B, 0x01, 0x4F, 0x37, 0x0E, 0x67, 0x00,
        };

        private readonly int length, loadPin;
        private readonly byte[,] regs;
        private ulong shift;                // device 0 (on DIN) in bits 15:0
        private bool load = true;
    }
}
