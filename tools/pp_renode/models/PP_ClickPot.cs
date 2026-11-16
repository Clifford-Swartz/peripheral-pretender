//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// A potentiometer on a Click board, driving the mikroBUS AN pin, for
// Renode: a port of pp-qemu's hw/misc/click_pot.c.
//
// "Position" (per mille of the travel, 0-1000, settable while running;
// 500 at power-on). @anPin carries the wiper voltage in millivolts,
// @bottomMv + position x (@topMv - @bottomMv) / 1000: an analog level on
// the pad (PP_PadDevice.DriveMv), which the ADC and AC inputs on that pad
// read. The defaults are the POT Click's (v101: MCP1501T-20 2.048 V
// reference on the track, jumper OUT SEL on REF; on 3V3 the top is 3.3 V,
// topMv 3300; an OPA344 and an emitter follower buffer the wiper onto AN,
// so the ADC does not load it; turning direction not documented). Not
// modelled: the track's taper and tolerance, wiper noise. No physical Click
// checked it.
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_ClickPot : PP_PadDevice
    {
        public PP_ClickPot(IMachine machine, int anPin = -1, int bottomMv = 0, int topMv = 2048,
            string port = "port") : base(machine, port)
        {
            this.anPin = anPin;
            this.bottomMv = bottomMv;
            this.topMv = topMv;
        }

        public uint Position
        {
            get => position;
            set
            {
                if(value > 1000) throw new RecoverableException("position is per mille: 0-1000");
                position = value;
                Update();
            }
        }

        // The wiper's voltage, in millivolts
        public int Wiper => (int)(bottomMv + (long)(topMv - bottomMv) * position / 1000);

        // The wiper's voltage onto AN again; the knob stays put
        public override void Reset()
        {
            Update();
        }

        protected override void OnConnect()
        {
            Update();
        }

        private void Update() => DriveMv(anPin, Wiper);

        private readonly int anPin, bottomMv, topMv;
        private uint position = 500;
    }
}
