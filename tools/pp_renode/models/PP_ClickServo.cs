//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Servo Click: PCA9685 16-channel PWM and LTC2497 current sense, with
// servos on its headers, for Renode: a port of pp-qemu's
// hw/misc/click_servo.c.
//
// Servo Click (MikroElektronika, schematic v100): a PCA9685 (NXP, rev 4)
// at 0x40 (A0-A2 jumpers on GND, EXTCLK tied low) drives sixteen servo
// headers; OE# is the socket's CS with a 4.7k pull-up, so the outputs
// stay off until firmware drives CS low. Each servo returns its current
// through a 0.1 Ohm shunt that an LTC2497 at 0x14 (address pins low)
// measures against a 2.048 V reference (MAX6106).
//
// PCA9685: MODE1 (reset 0x11: SLEEP, ALLCALL), MODE2 (0x04), SUBADR1-3,
// ALLCALLADR, LEDn_ON/OFF_L/H at 0x06 + 4n (full on and full off in bit 4
// of the high bytes; full off at reset), ALL_LED at 0xFA-0xFD (write
// only), PRE_SCALE at 0xFE (0x1E, written only while SLEEP is set, at
// least 3). The pointer auto-increments with MODE1.AI, rolling over from
// 0x45 and from 0xFF to 0. Writing RESTART 1 clears it. EXTCLK is set
// only by writing it while SLEEP already is, and then, with the pin tied
// low, no PWM runs (MikroElektronika's driver writes 0xF1 from awake,
// which leaves it clear). The general call (0x00) with 0x06 resets the
// chip. A channel's pulse is ((OFF - ON) mod 4096) of the
// (PRE_SCALE + 1) * 4096 / 25 MHz period; full off, full on, INVRT,
// SLEEP and OE# high (outputs off, OUTNE 0) as the data sheet says. The
// output phase, OCH (outputs change at once) and open-drain levels are
// not modelled.
//
// LTC2497 (minimal): a write selects the channel (101 SGL ODD A2 A1 A0);
// when a transfer ends a 150 ms conversion starts, during which the chip
// does not acknowledge; a read returns the previous result as 24 bits
// (SIG, MSB, 16 data bits, six zeros), single-ended against COM, full
// scale 1.024 V. A servo with a pulse draws LoadMa through its shunt.
//
// The servos: an angle from the pulse width by the servo law (MinUs at
// 0 degrees, MaxUs at 180, clamped). The default law is the one
// MikroElektronika's driver assumes at its 30 Hz (OFF count = degrees x
// 330 / 180 + 10: 81 us at 0, 2761 us at 180), so the page shows the
// angles its firmware means; a typical servo is 500/2500. No physical
// Click checked it.
//
// On a SERCOM's I2C bus, one device answering for both chips
// (IPP_I2CMultiAddress): "ext1_servo: Miscellaneous.PP_ClickServo @
// sercom2 0x40" and a PP_I2CAlias at each other address it is to answer:
// the LTC2497's 0x14 and, as pp-qemu's model matches them at START, the
// PCA9685's All Call address (ALLCALLADR, 0x70 at reset, while
// MODE1.ALLCALL, which reset sets), its sub-addresses (SUBADR1-3: 0x71,
// 0x72, 0x74 at reset, while MODE1.SUB1-3) and the general call 0x00
// (software reset). Pad (PP_PadDevice): @oePin, the PCA9685's OE# (the
// socket's CS); not connected, the outputs stay off, as with R18's
// pull-up. Read-only: PeriodUs, Pulses (the 16 channels' pulse widths in
// microseconds) and Angles (the servos' angles in degrees, -1 without a
// pulse); settable: MinUs/MaxUs (the servo law) and LoadMa (the current a
// servo with a pulse draws, 150).
//

using System;
using System.Text;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_ClickServo : PP_PadDevice, IPP_I2CMultiAddress
    {
        public PP_ClickServo(IMachine machine, int address = 0x40, int oePin = -1,
            int minUs = 81, int maxUs = 2761, int loadMa = 150, string port = "port")
            : base(machine, port)
        {
            I2CAddress = address;
            this.oePin = oePin;
            MinUs = (uint)minUs;                // MikroElektronika's law
            MaxUs = (uint)maxUs;
            LoadMa = (uint)loadMa;
            adcTimer = new PadTimer(this, "click-servo-adc", AdcDone);
            Reset();
        }

        public int I2CAddress { get; }

        // The servo law: the pulse at 0 and at 180 degrees
        public uint MinUs { get; set; }
        public uint MaxUs { get; set; }

        // What a servo with a pulse draws
        public uint LoadMa { get; set; }

        public uint PeriodUs => (uint)(PeriodNs() / 1000);

        public string Pulses
        {
            get
            {
                var g = new StringBuilder();

                for(var n = 0; n < Nch; n++)
                {
                    if(n != 0) g.Append(' ');
                    g.Append((uint)(PulseNs(n) / 1000));
                }
                return g.ToString();
            }
        }

        public string Angles
        {
            get
            {
                var g = new StringBuilder();
                var span = Math.Max((int)MaxUs - (int)MinUs, 1);

                for(var n = 0; n < Nch; n++)
                {
                    var us = (int)(PulseNs(n) / 1000);
                    var deg = -1;

                    if(us > 0 && (ulong)us * 1000 < PeriodNs())
                    {
                        deg = ((us - (int)MinUs) * 180 + span / 2) / span;
                        deg = Math.Max(0, Math.Min(180, deg));
                    }
                    if(n != 0) g.Append(' ');
                    g.Append(deg);
                }
                return g.ToString();
            }
        }

        // OE# keeps its pad's level; the servo law and the load stay as set
        public override void Reset()
        {
            ResetRegs();
            ptr = 0;
            ptrSet = false;
            selected = false;
            adcSel = 0xB0;
            adcResult = 1u << 23;
            adcBusy = false;
            adcTimer.Del();
        }

        protected override void OnConnect()
        {
            Input(oePin, level => oeHigh = level);
        }

        // -- I2C ---------------------------------------------------------------

        public bool I2CStart(bool read) => I2CStartAt(I2CAddress, read);

        // pp-qemu's match_and_add, then the START event. A repeated start
        // stays with the transfer's device (QEMU's current_devs), and a START
        // it does not answer brings it no STOP
        public bool I2CStartAt(int address, bool read)
        {
            if(!selected)
            {
                var m1 = regs[RegMode1];

                if(address == 0)
                {
                    target = TgtGencall;
                }
                else if(address == I2CAddress ||
                        ((m1 & M1Allcall) != 0 && address == regs[RegAllcalladr] >> 1) ||
                        ((m1 & M1Sub1) != 0 && address == regs[RegSubadr1] >> 1) ||
                        ((m1 & (M1Sub1 >> 1)) != 0 && address == regs[RegSubadr1 + 1] >> 1) ||
                        ((m1 & (M1Sub1 >> 2)) != 0 && address == regs[RegSubadr1 + 2] >> 1))
                {
                    target = TgtPca;
                }
                else if(address == AdcAddress && !adcBusy)
                {
                    target = TgtAdc;
                }
                else
                {
                    return false;
                }
                selected = true;
            }
            if(read) adcNread = 0;
            else ptrSet = false;
            return true;
        }

        public bool I2CSend(byte data)
        {
            switch(target)
            {
                case TgtGencall:
                    if(data == 0x06) ResetRegs();           // SWRST
                    break;
                case TgtAdc:
                    if((data & 0xE0) == 0xA0) adcSel = data;
                    break;
                default:
                    if(!ptrSet)
                    {
                        ptr = data;
                        ptrSet = true;
                    }
                    else
                    {
                        PcaWrite(ptr, data);
                        PcaAdvance();
                    }
                    break;
            }
            return true;
        }

        public byte I2CRecv()
        {
            byte v;

            if(target == TgtAdc)
            {
                v = (byte)(adcNread < 3 ? adcResult >> (16 - 8 * adcNread) : 0);
                adcNread++;
                return v;
            }
            if(target != TgtPca) return 0xFF;
            v = PcaRead(ptr);
            PcaAdvance();
            return v;
        }

        public void I2CNack() { }

        public void I2CStop()
        {
            if(!selected) return;
            selected = false;
            if(target == TgtAdc) AdcStart();
        }

        // -- PCA9685 -----------------------------------------------------------

        private void ResetRegs()
        {
            Array.Clear(regs, 0, regs.Length);
            regs[RegMode1] = M1Sleep | M1Allcall;
            regs[RegMode2] = 0x04;
            regs[RegSubadr1] = 0xE2;
            regs[RegSubadr1 + 1] = 0xE4;
            regs[RegSubadr1 + 2] = 0xE8;
            regs[RegAllcalladr] = 0xE0;
            for(var n = 0; n < Nch; n++)
            {
                regs[RegLed0 + 4 * n + 3] = Full;           // full off
            }
            regs[RegPrescale] = 0x1E;
        }

        // Period in nanoseconds
        private ulong PeriodNs() => (ulong)(regs[RegPrescale] + 1) * 4096 * 1000000000UL / OscHz;

        // Channel @n's high time in nanoseconds
        private ulong PulseNs(int n)
        {
            var r = RegLed0 + 4 * n;
            ulong period = PeriodNs(), hi;
            var on = (regs[r + 1] & 0xF) << 8 | regs[r];
            var off = (regs[r + 3] & 0xF) << 8 | regs[r + 2];

            if(oeHigh || (regs[RegMode1] & (M1Sleep | M1Extclk)) != 0)
            {
                return 0;                       // OUTNE 0: low
            }
            if((regs[r + 3] & Full) != 0) hi = 0;
            else if((regs[r + 1] & Full) != 0) hi = period;
            else hi = period * (ulong)((off - on) & 0xFFF) / 4096;
            if((regs[RegMode2] & M2Invrt) != 0) hi = period - hi;
            return hi;
        }

        private void PcaWrite(byte reg, byte val)
        {
            int v = val;

            if(reg == RegMode1)
            {
                int old = regs[reg];

                v = (v & ~M1Restart) | (old & M1Restart & ~v);
                if((old & M1Sleep) == 0 || (v & M1Sleep) == 0)
                {
                    v = (v & ~M1Extclk) | (old & M1Extclk);     // sticky, guarded
                }
                if((v & M1Sleep) != 0 && (old & M1Sleep) == 0)
                {
                    for(var n = 0; n < Nch; n++)
                    {
                        if((regs[RegLed0 + 4 * n + 3] & Full) == 0)
                        {
                            v |= M1Restart;     // PWM was running
                            break;
                        }
                    }
                }
                regs[reg] = (byte)v;
            }
            else if(reg == RegPrescale)
            {
                if((regs[RegMode1] & M1Sleep) != 0) regs[reg] = (byte)Math.Max(v, 3);
            }
            else if(reg >= RegAllLed && reg <= RegAllLed + 3)
            {
                for(var n = 0; n < Nch; n++)
                {
                    regs[RegLed0 + 4 * n + reg - RegAllLed] = (byte)((reg & 1) != 0 ? v & 0x1F : v);
                }
            }
            else if(reg == RegMode2)
            {
                regs[reg] = (byte)(v & 0x1F);
            }
            else if(reg >= RegSubadr1 && reg <= RegAllcalladr)
            {
                regs[reg] = (byte)(v & 0xFE);
            }
            else if(reg >= RegLed0 && reg <= RegLastLed)
            {
                regs[reg] = (byte)(((reg - RegLed0) & 1) != 0 ? v & 0x1F : v);
            }
            // the rest is reserved
        }

        private byte PcaRead(byte reg)
        {
            if(reg >= RegAllLed && reg < RegPrescale) return 0;     // write only
            return regs[reg];
        }

        private void PcaAdvance()
        {
            if((regs[RegMode1] & M1Ai) == 0) return;
            ptr = (byte)(ptr == RegLastLed ? 0 : ptr + 1);          // 0xFF wraps too
        }

        // -- LTC2497 -----------------------------------------------------------

        private uint AdcConvert()
        {
            var ch = ((adcSel & 0x8) != 0 ? 1 : 0) | (adcSel & 7) << 1;
            ulong uv = 0, code;

            if(ch < Nch && PulseNs(ch) != 0)
            {
                uv = (ulong)LoadMa * ShuntMohm;             // mA x mOhm = uV
            }
            if(uv >= AdcFsUv) return 3u << 22;              // over range: SIG, MSB
            code = uv * 65536 / AdcFsUv;
            return 1u << 23 | (uint)code << 6;
        }

        private void AdcDone()
        {
            adcResult = adcNext;
            adcBusy = false;
        }

        private void AdcStart()
        {
            adcNext = AdcConvert();
            adcBusy = true;
            adcTimer.After(AdcConvNs);
        }

        private const int RegMode1 = 0x00, RegMode2 = 0x01, RegSubadr1 = 0x02, RegAllcalladr = 0x05,
            RegLed0 = 0x06, RegLastLed = 0x45, RegAllLed = 0xFA, RegPrescale = 0xFE;
        private const byte M1Restart = 1 << 7, M1Extclk = 1 << 6, M1Ai = 1 << 5, M1Sleep = 1 << 4,
            M1Sub1 = 1 << 3, M1Allcall = 1 << 0, M2Invrt = 1 << 4;
        private const byte Full = 1 << 4;       // in ON_H, OFF_H
        private const int Nch = 16;
        private const ulong OscHz = 25000000;
        private const long AdcConvNs = 150 * 1000000L;
        private const uint ShuntMohm = 100;
        private const ulong AdcFsUv = 1024000;
        private const int AdcAddress = 0x14;
        private const int TgtPca = 0, TgtAdc = 1, TgtGencall = 2;

        private readonly int oePin;
        private readonly byte[] regs = new byte[256];
        private readonly PadTimer adcTimer;
        private byte ptr;
        private bool ptrSet;
        private int target;
        private bool selected;              // in a transfer it answered
        private bool oeHigh = true;         // OE#: outputs off (R18 pulls it up)
        // LTC2497
        private byte adcSel;                // the channel select byte
        private uint adcResult;             // 24 bits, the last conversion
        private uint adcNext;               // converting now
        private int adcNread;
        private bool adcBusy;
    }
}
