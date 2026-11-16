//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// A pushbutton on a Click board, driving one header pin, for Renode: a port
// of pp-qemu's hw/misc/click_button.c (the Button G/R/Y Clicks: the button
// on INT, its LED on PWM, which the MCU drives).
//
// "Pressed" (settable while running). @outPin is driven @pressedLevel
// (default 1) while pressed and @releasedLevel while released: -1 lets go.
// A pad has one driver from off the chip here, so where the Click has a
// pull resistor on the pin (R2/R3 10k to ground on the Button Clicks) the
// platform gives the resistor's level as @releasedLevel instead of pulling
// the pad itself (pp-qemu: the button lets go and the resistor sets the
// pin). The button is held across resets. Contact bounce is not modelled.
//

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_ClickButton : PP_PadDevice
    {
        public PP_ClickButton(IMachine machine, int outPin = -1, int pressedLevel = 1,
            int releasedLevel = -1, string port = "port") : base(machine, port)
        {
            this.outPin = outPin;
            this.pressedLevel = pressedLevel;
            this.releasedLevel = releasedLevel;
        }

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
            Update();                       // held across resets
        }

        protected override void OnConnect()
        {
            Update();
        }

        private void Update() => Drive(outPin, pressed ? pressedLevel : releasedLevel);

        private readonly int outPin, pressedLevel, releasedLevel;
        private bool pressed;
    }
}
