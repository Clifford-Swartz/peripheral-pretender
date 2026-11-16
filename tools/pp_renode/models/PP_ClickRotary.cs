//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// 74HC595 shift registers in a daisy chain, and the Rotary G/R/B/O/Y Click
// built on two of them, for Renode: a port of pp-qemu's hw/ssi/ti_74hc595.c.
//
// PP_Hc595 (TI SN74HC595 data sheet): a chain of @length registers on a
// SERCOM's SPI bus. Each character clocks 8 bits in MSB first, so the first
// byte of a 2-byte transfer ends in the last register; the byte returned is
// what came out of the last Q7S. The chain has no chip select: it shifts
// every character on the bus. @latchPin is STCP (a rising edge copies the
// shift register to the outputs), @mrPin is MR# (low clears the shift
// register, not the outputs); OE# is taken as tied low. "Outputs": the
// latched outputs, register 0 (the first after DS) in bits 7:0.
//
// PP_ClickRotary (Rotary Click v100): the chain with @length 2 (bit n of
// Outputs lights LED n+1) and an EC12D incremental encoder with push
// switch. The encoder has 30 detents and 15 pulses a turn: at each detent
// A = B (both high, then both low, alternating); turning one detent
// clockwise moves A, then B (counter-clockwise B, then A), 1 ms apart, so
// polled firmware sees every edge. @encAPin and @encBPin are driven 0/1;
// @swPin is driven 1 while pressed and let go while released. "Position"
// (detents; the encoder turns to it one detent at a time, clockwise counts
// up) and "Pressed" are the bench's knob. No physical Click checked it.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Hc595 : PP_PadDevice, IPP_SpiDevice
    {
        public PP_Hc595(IMachine machine, int length = 1, int latchPin = -1, int mrPin = -1,
            string port = "port") : base(machine, port)
        {
            if(length < 1 || length > 4) throw new ArgumentException("length must be 1 to 4");
            this.length = length;
            this.latchPin = latchPin;
            this.mrPin = mrPin;
            ChainReset();
        }

        public uint Outputs => outputs;

        public override void Reset()
        {
            ChainReset();
        }

        // Clock 8 bits in: the chain moves one register up, the byte enters at 0
        public uint SpiTransfer(uint tx)
        {
            var o = (shift >> (8 * (length - 1))) & 0xFF;
            if(mr) shift = ((shift << 8) | (tx & 0xFF)) & Mask;
            return o;
        }

        protected override void OnConnect()
        {
            Input(latchPin, high =>
            {
                if(high && !latch) outputs = shift;
                latch = high;
            });
            Input(mrPin, high =>
            {
                mr = high;
                if(!mr) shift = 0;
            });
        }

        // The pins keep their pads' levels: only the registers clear
        protected void ChainReset()
        {
            shift = 0;
            outputs = 0;
        }

        private uint Mask => length >= 4 ? uint.MaxValue : (1u << (8 * length)) - 1;

        private readonly int length, latchPin, mrPin;
        private uint shift, outputs;
        private bool latch;
        private bool mr = true;             // an unconnected MR# is pulled up
    }

    public class PP_ClickRotary : PP_Hc595
    {
        public PP_ClickRotary(IMachine machine, int length = 2, int latchPin = -1, int mrPin = -1,
            int encAPin = -1, int encBPin = -1, int swPin = -1, string port = "port")
            : base(machine, length, latchPin, mrPin, port)
        {
            this.encAPin = encAPin;
            this.encBPin = encBPin;
            this.swPin = swPin;
            timer = new PadTimer(this, "rotary", Step);
        }

        // Where the knob is going, in detents
        public int Position
        {
            get => position;
            set
            {
                position = value;
                if(!timer.Armed) timer.After(EdgeNs);
            }
        }

        public bool Pressed
        {
            get => pressed;
            set
            {
                pressed = value;
                Drive(swPin, value ? 1 : -1);
            }
        }

        // The knob stays where it is: the contacts at its detent
        public override void Reset()
        {
            ChainReset();
            timer?.Del();
            at = position;
            half = false;
            DriveContacts();
            Drive(swPin, pressed ? 1 : -1);
        }

        protected override void OnConnect()
        {
            base.OnConnect();
            DriveContacts();
            Drive(swPin, pressed ? 1 : -1);
        }

        // Contact levels: at even detents both high, at odd ones both low
        private void DriveContacts()
        {
            var rest = (at & 1) == 0;
            var cw = position > at;
            bool a = rest, b = rest;
            if(half)
            {
                // clockwise A has moved, counter-clockwise B
                if(cw) a = !rest;
                else b = !rest;
            }
            Drive(encAPin, a ? 1 : 0);
            Drive(encBPin, b ? 1 : 0);
        }

        private void Step()
        {
            if(at == position)
            {
                half = false;
                return;
            }
            if(!half)
            {
                half = true;                // the leading contact
            }
            else
            {
                half = false;               // the other one: the next detent
                at += position > at ? 1 : -1;
            }
            DriveContacts();
            if(at != position || half) timer.After(EdgeNs);
        }

        private const long EdgeNs = 1000000;

        private readonly int encAPin, encBPin, swPin;
        private readonly PadTimer timer;
        private int position, at;
        private bool half, pressed;
    }
}
