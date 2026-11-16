//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// A part off the chip whose pins are on pads: a Click board's device, or a
// part of a product board's circuit. pp-qemu wires such a device's GPIOs to
// the PORT with qdev GPIO lines (hw/misc/mikrobus.c: ClickLine "ins" and
// "outs"); here the device takes pad numbers (PORT group * 32 + pin, -1 for
// a pin that is not connected) and reaches the PORT through IPP_Port:
//
//   an input   Input(pad, changed): the pad's level, whoever drives it (the
//              MCU, a pull the platform put on the pad, another part), now
//              and at each change (QEMU's qemu_irq into the device)
//   an output  Drive(pad, level): 0 or 1, -1 to let go (QEMU's qemu_set_irq
//              with the -1 "not driving" convention of the Click models)
//   an analog  DriveMv(pad, mv): millivolts on the pad, -1 to let go (a
//   output     Click's AN; QEMU's MIKROBUS_AN line into the ADCs' "ain"):
//              the ADC and AC inputs on that pad read them
//   an analog  AnalogMv(pad): what the pad carries in millivolts: VDD or 0
//   input      while the MCU drives it, else an analog source on it, else
//              -1 (nothing: the input keeps what the bench set)
//
// The pads are bound by Connect(), which the platform runs once it is
// loaded ("sysbus.sercom1.ext1_oledc Connect": platform.py click_entries),
// because a device in a .repl is built before the PORT has its name.
// PadTimer is a one-shot timer on virtual time (QEMU's timer_mod).
//

using System;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public abstract class PP_PadDevice : IPeripheral
    {
        protected PP_PadDevice(IMachine machine, string port)
        {
            this.machine = machine;
            portName = port;
        }

        public abstract void Reset();

        // Bind the pins to the PORT's pads; again after a reload is harmless
        public void Connect()
        {
            if(port != null) return;
            if(!machine.TryGetByName<IPeripheral>("sysbus." + portName, out var p)) return;
            port = p as IPP_Port;
            if(port == null) return;
            OnConnect();
        }

        public bool Connected => port != null;

        // Declare the inputs (Input) and put the outputs' levels on the pads
        protected abstract void OnConnect();

        protected void Input(int pad, Action<bool> changed)
        {
            if(pad >= 0 && port != null) port.WatchLevel(pad, changed);
        }

        // An input with no resistor on it, which reads high while nothing
        // drives its pad (pp-qemu's -1 "undriven" on a RESET# input): @low
        // says whether the MCU drives the pad low, now and at each change
        protected void InputDrivenLow(int pad, Action<bool> low)
        {
            if(pad < 0 || port == null) return;
            Action check = () => low(port.PadDriven(pad, out var level) && !level);
            port.Watch(pad, check);
            check();
        }

        protected void Drive(int pad, int level)
        {
            if(pad >= 0 && port != null) port.Drive(pad, level);
        }

        protected void DriveMv(int pad, int mv)
        {
            if(pad >= 0) (port as IPP_AnalogPads)?.DriveMv(pad, mv);
        }

        protected int AnalogMv(int pad, int vddMv = 3300)
        {
            if(pad < 0 || port == null) return -1;
            if(port.PadDriven(pad, out var level)) return level ? vddMv : 0;
            return (port as IPP_AnalogPads)?.PadMv(pad) ?? -1;
        }

        // Text the bench set through the monitor, which takes one line: CR,
        // LF and the backslash come as \r, \n and \\ (session.py
        // monitor_text()); a property that takes free text undoes it
        public static string Unescape(string text)
        {
            if(text == null) return "";
            var sb = new StringBuilder();
            for(var i = 0; i < text.Length; i++)
            {
                var c = text[i];
                if(c == '\\' && i + 1 < text.Length)
                {
                    var n = text[++i];
                    sb.Append(n == 'r' ? '\r' : n == 'n' ? '\n' : n);
                }
                else
                {
                    sb.Append(c);
                }
            }
            return sb.ToString();
        }

        // Virtual time now, in nanoseconds. While a timer's handler changes
        // pads it is the timer's instant (IPP_PadStamp: the edge a PWM
        // makes is timed where the timer was set, as on pp-qemu); the CPU's
        // own time is a few instructions past it
        protected long NowNs()
        {
            var stamp = (port as IPP_PadStamp)?.StampNs ?? -1;
            if(stamp >= 0) return stamp;
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu) && cpu is TranslationCPU tcpu)
            {
                tcpu.SyncTime();
            }
            return (long)machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;
        }

        protected sealed class PadTimer
        {
            public PadTimer(PP_PadDevice owner, string name, Action fire)
            {
                this.owner = owner;
                this.name = name;
                this.fire = fire;
                handler = OnTime;
            }

            public bool Armed { get; private set; }

            public void After(long delayNs)
            {
                Armed = true;
                var entry = new ClockEntry((ulong)Math.Max(1, delayNs), 1000000000, handler, owner,
                                           name, true, Direction.Ascending, WorkMode.OneShot, 1);
                owner.machine.ClockSource.ExchangeClockEntryWith(handler, _ => entry, () => entry);
            }

            public void Del()
            {
                if(!Armed) return;
                Armed = false;
                owner.machine.ClockSource.TryRemoveClockEntry(handler);
            }

            private void OnTime()
            {
                if(!Armed) return;
                Armed = false;
                fire();
            }

            private readonly PP_PadDevice owner;
            private readonly string name;
            private readonly Action fire;
            private readonly Action handler;
        }

        protected readonly IMachine machine;
        private readonly string portName;
        private IPP_Port port;
    }
}
