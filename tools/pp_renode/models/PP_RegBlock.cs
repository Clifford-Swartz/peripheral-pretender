//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// A Microchip peripheral instance as a register file, for Renode: the
// semantics of pp-qemu's register file and generic register block
// (hw/misc/mchp_regfile.c, hw/misc/mchp_regblock.c), from a table that
// tools/pp_renode/platform.py writes per instance from the device
// descriptor (devices/<device>.json: the ATDF plus behaviour overlays).
//
// - An access is split into the register elements it overlaps, byte lane
//   by byte lane, as firmware mixes widths.
// - Each element: implemented bits, writable bits, write-1-to-clear bits,
//   bits that read 0 (strobes, self-clearing), set/clear/toggle aliases,
//   write-only and read-only registers, and enable-protected bits (kept
//   while CTRLA/CTRL.ENABLE is 1).
// - SWRST (a self-clearing bit 0 of the control register at offset 0)
//   resets the instance.
// - A mode selector (SERCOM CTRLA.MODE) switches the register view.
// - Reset values: the table's, its overrides, then fields loaded from the
//   NVM fuses (resolved when the platform is generated).
// - IRQ is INTFLAG & INTENSET of the view.
// - The table's READY bits read 1. platform.py sets them only as a stopgap
//   (ready_stopgap()), on every device: the ...RDY bits of a status
//   register that pp-qemu's model computes, on an instance with no model
//   here yet (an oscillator ready at once). pp-qemu's generic block has no
//   such rule; a model here computes its own ready bits.
//
// Models of a peripheral's behaviour derive from it and override the hooks
// (PreRead, PostWrite, ResetHold, IsEnabled, IrqPending), as pp-qemu's
// models do with MchpRegBlockClass. Loaded with "include @PP_RegBlock.cs".
//

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.IRQControllers;
using Antmicro.Renode.Time;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The clock tree (PP_Gclk, compiled after this file): a peripheral
    // channel's period in QEMU's Clock units (2^-32 ns), 0 stopped
    public interface IPP_ClockTree : IPeripheral
    {
        ulong ChannelPeriod(int channel);

        // CLK_RTC_OSC, as OSC32KCTRL.RTCCTRL selects it
        ulong RtcPeriod();

        // Tell @user after every change of the clock configuration (QEMU's
        // clock callbacks); ClockChanged() is that change
        void Subscribe(IPP_ClockUser user);

        void ClockChanged();

        // Generator @n's period (0 stopped): the MCLK's CPU clock is
        // generator 0's
        ulong GeneratorPeriod(int n);
    }

    // An oscillator controller (OSCCTRL, OSC32KCTRL, SYSCTRL) whose outputs
    // feed the GCLK generators: the frequency of output @name in Hz, 0
    // stopped or absent. The names are pp-qemu's clock outputs and the
    // GCLK's source names: "xosc", "xosc0", "xosc1", "osc8m", "osc16m",
    // "osc48m", "dfllulp", "dfll48m", "fdpll96m", "dpll0", "dpll1",
    // "pll<n>-<output>"; "osculp32k", "osc32k", "xosc32k", and "rtc" for
    // CLK_RTC_OSC. (Until the 2026-11-10 cleanup four interfaces did this:
    // IPP_Oscillators, IPP_ClockOutputs, IPP_Pic32cSources and, by SRC
    // number, IPP_SysctrlOscillators.)
    public interface IPP_ClockSources : IPeripheral
    {
        ulong SourceHz(string name);
    }

    public interface IPP_ClockUser : IPeripheral
    {
        void OnClocksChanged();
    }

    // An autonomous bus master must receive a memory error itself, rather
    // than inherit the CPU context of the register access that started it.
    public interface IPP_MasterMemory : IPeripheral
    {
        bool Contains(ulong address, int size);
        bool ReadForMaster(ulong address, int size, out uint value);
        bool WriteForMaster(ulong address, int size, uint value);
    }

    public class PP_MasterMemoryFault : Exception
    {
        public PP_MasterMemoryFault(ulong address) : base("Peripheral master memory error at 0x" + address.ToString("X")) { }
    }

    // Clock arithmetic in QEMU's Clock units (2^-32 ns), as pp-qemu computes
    // it so that every division stays exact
    public static class PP_Clocks
    {
        // CLOCK_PERIOD_FROM_HZ; 0 stopped
        public static ulong PeriodFromHz(ulong hz) => hz == 0 ? 0 : (1000000000UL << 32) / hz;

        public static ulong HzFromPeriod(ulong period) =>
            period == 0 ? 0 : (ulong)Math.Round(1e9 * 4294967296.0 / period);

        // CLK_RTC_OSC of an OSC32KCTRL with RTCCTRL.RTCSEL (DS60001632H
        // 16.6.6; PP_Gclk's until the 2026-11-10 cleanup, which applied it
        // to U2246 and U2400 alike): the 1.024 kHz or 32.768 kHz output it
        // selects, each needing its oscillator and its EN1K/EN32K bit (an
        // OSCULP32K without enable bits always runs them)
        public static ulong RtcHz(PP_RegBlock o, ulong xosc32kHz)
        {
            const ulong Osc32kHz = 32768;
            var ulpGated = o.Mask("OSCULP32K", "EN1K") != 0 || o.Mask("OSCULP32K", "EN32K") != 0;
            var oscOn = o.Field("OSC32K", "ENABLE") != 0;
            var xoscOn = o.Field("XOSC32K", "ENABLE") != 0 && xosc32kHz != 0;
            switch(o.Field("RTCCTRL", "RTCSEL"))
            {
                case 0: return !ulpGated || o.Field("OSCULP32K", "EN1K") != 0 ? Osc32kHz / 32 : 0;
                case 1: return !ulpGated || o.Field("OSCULP32K", "EN32K") != 0 ? Osc32kHz : 0;
                case 2: return oscOn && o.Field("OSC32K", "EN1K") != 0 ? Osc32kHz / 32 : 0;
                case 3: return oscOn && o.Field("OSC32K", "EN32K") != 0 ? Osc32kHz : 0;
                case 4: return xoscOn && o.Field("XOSC32K", "EN1K") != 0 ? xosc32kHz / 32 : 0;
                case 5: return xoscOn && o.Field("XOSC32K", "EN32K") != 0 ? xosc32kHz : 0;
                default: return 0;
            }
        }
    }

    // The PORT (PP_Port, compiled after this file), for models whose
    // signals are on pads: pp-qemu's PORT "pmux-in" and "pmux-active"
    public interface IPP_Port : IPeripheral
    {
        // Drive signal @group[@index] of @instance on every pad that carries
        // it: 0 or 1, -1 not driving, -2 holding the pad floating, pull off
        void DriveSignal(string instance, string group, int index, int level);

        // Whether a pad that carries it is muxed to it
        bool SignalActive(string instance, string group, int index);

        // Something off the chip drives pad @pin (group * 32 + n): 0 or 1,
        // -1 lets go (a Click's output, the bench)
        void Drive(int pin, int level);

        // Whether the MCU drives pad @pin (its PORT or a peripheral), and
        // the level: what an analog input on it sees (pp-qemu's
        // mchp_port_pad_driven())
        bool PadDriven(int pin, out bool level);

        // Call @changed when PadDriven(@pin) changes (pp-qemu's
        // mchp_port_watch(): the AC compares again)
        void Watch(int pin, Action changed);

        // [bz] Call @changed with pad @pin's level now and at each change,
        // whoever drives it (pp-qemu's mchp_port_watch() as the BZ PPS and
        // GPIO use it: change notification, EXTINT, NMI)
        void WatchLevel(int pin, Action<bool> changed);
    }

    // Analog levels on pads (PP_Port), in millivolts: a part off the chip
    // with an analog pin puts one on its pad (a Click's AN output; pp-qemu's
    // MIKROBUS_AN line into the "ain" of the ADCs behind the socket's AN
    // pad), and a model that reads a pad as an analog input takes it while
    // the MCU does not drive the pad itself (the ADCs and ACs: their
    // @ainPads). The pad's digital level is not changed by it.
    public interface IPP_AnalogPads : IPeripheral
    {
        // Something off the chip puts @mv millivolts on pad @pin (group *
        // 32 + n); -1 lets go
        void DriveMv(int pin, int mv);

        // The millivolts something off the chip puts on pad @pin; -1: nothing
        int PadMv(int pin);

        // Call @changed when PadMv(@pin) changes (the AC compares again)
        void WatchMv(int pin, Action changed);
    }

    // renode/cosim: pads as nodes of a circuit simulated alongside (PP_Cosim;
    // pp-qemu's pp_cosim_sample()). What an analog input on pad @pin (group *
    // 32 + n) reads at virtual time @whenNs (not after now), in microvolts.
    // False: no circuit is on that pad, and the model reads its other
    // inputs. The circuit holds the MCU's own drive of the pad (behind the
    // pad's resistance), so it is asked first, before "the MCU drives the
    // pad", a level a part puts on the pad (a Click's AN) and the model's
    // Ain: pp-qemu's order. The PORT implements it (PP_Port); a model asks
    // with (port as IPP_CircuitPads)?.PadVoltage(...)
    public interface IPP_CircuitPads : IPeripheral
    {
        bool PadVoltage(int pin, long whenNs, out long microvolts);
    }

    // renode/cosim: a PORT that stamps its pads' changes (probes, the pad
    // observer) takes the instant of the ones that follow: a timer's, while
    // its handler runs (PP_RegBlock.VTimer); -1 ends it (the CPU's time).
    // StampNs: the instant in force (-1: none), for a part on a pad that
    // times the edge it is told of (PP_PadDevice.NowNs())
    public interface IPP_PadStamp : IPeripheral
    {
        void At(long ns);

        long StampNs { get; }
    }

    // renode/cosim: a circuit on the PORT's pads, simulated outside Renode
    // (PP_Cosim, registered on the PORT: "cosim: Miscellaneous.PP_Cosim @
    // port"). The PORT hands itself over when the circuit registers, and
    // asks it for the voltage of a pad an analog input samples
    public interface IPP_PadCircuit : IPeripheral
    {
        void Attach(IPP_Port port);

        bool Sample(int pin, long whenNs, out long microvolts);
    }

    // An analog output other models read (PP_Dac: VOUT and the internal
    // input of the ADC and AC), in mV; VOUT -1 while it does not drive it
    public interface IPP_DacOutput : IPeripheral
    {
        int VoutMv();
        int InternalMv();

        // Call @changed when the output may have changed (PP_RegBlock.Listen)
        void Listen(Action changed);
    }

    // The event system (PP_Evsys): generators in, users out, by the names
    // of the descriptor's event table ("TC0_MC_1": instance tc0, signal MC,
    // index 1; an event without a number is index 0)
    public interface IPP_Events : IPeripheral
    {
        void Generate(string instance, string signal, int index, bool level);

        // A user that is not ready loses the events of its channel
        void UserBusy(string instance, string signal, int index, bool busy);
    }

    // The DMAC (PP_Dmac): a level trigger's peripheral set its flag (Kick:
    // run the channels now), or a peripheral pulsed a trigger, by the names
    // of the descriptor's trigger table (instance tc0, DMAC_ID_OVF)
    public interface IPP_Dmac : IPeripheral
    {
        void Kick();
        void Trigger(string instance, string param);
    }

    // A model with pulsed DMAC triggers, told whether a channel waits for
    // one (it then serves every event instead of jumping over them)
    public interface IPP_DmaUser : IPeripheral
    {
        void DmaWanted(string param, bool wanted);
    }

    // The reset controller (PP_Rstc): a system reset for a cause, which
    // RCAUSE shows after it ("WDT", "SYST")
    public interface IPP_ResetController : IPeripheral
    {
        void SystemReset(string cause);
    }

    // [e5x] The reset controller's side of the sleeps past standby (SAM
    // D5x/E5x hibernate, backup, off; pp-qemu's mchp_rstc_arm_sleep_exit()
    // and mchp_rstc_backup_exit()): what the next reset reports (@cause, null:
    // as it comes; @bkupexit: BKUPEXIT), and a wake-up from hibernate or
    // backup, a backup reset
    public interface IPP_SleepExit : IPeripheral
    {
        void ArmSleepExit(string cause, uint bkupexit);
        void BackupExit();
    }

    // A model with event inputs (users)
    public interface IPP_EventUser : IPeripheral
    {
        void EventIn(string signal, int index, bool level);
    }

    // A device on a SERCOM's I2C bus, as QEMU's I2CSlave: the 7-bit address
    // it answers, START (false: NACK), a byte from the host (false: NACK),
    // a byte to the host, the host's NACK of the last byte, and STOP
    public interface IPP_I2CDevice : IPeripheral
    {
        int I2CAddress { get; }
        bool I2CStart(bool read);
        bool I2CSend(byte data);
        byte I2CRecv();
        void I2CNack();
        void I2CStop();
    }

    // A device on a SERCOM's SPI bus, as QEMU's SSIPeripheral: a character
    // in, the reply out; a device its chip select does not select answers 0
    // and takes nothing
    public interface IPP_SpiDevice : IPeripheral
    {
        uint SpiTransfer(uint tx);
    }

    // A device on a UART's lines (a module on a Click), as pp-qemu's chardev
    // between a UART and its module: the UART it is on, a character the MCU
    // sent (as its frame starts: QEMU's chr_write), and the UART can take a
    // character again (QEMU's chr_accept_input)
    public interface IPP_UartDevice : IPeripheral
    {
        void UartAttach(IPP_UartHost host);
        void UartReceive(byte value);
        void UartAcceptInput();
    }

    // The UART such a device is on. UartCanReceive: how many characters it
    // takes now (QEMU's qemu_chr_be_can_write): none while its receiver is
    // off or full, or while a character from a device is on the line.
    // UartSend: a character from the device, which takes one frame at the
    // baud rate the UART is set to before the receiver has it
    public interface IPP_UartHost : IPeripheral
    {
        int UartCanReceive();
        void UartSend(byte value);
    }

    // [e5x] A serial flash on the QSPI bus (PP_Qspi), as pp-qemu's SSI
    // peripherals: chip select (true: selected, the line low), and a byte
    // each way per transfer
    public interface IPP_SerialFlash : IPeripheral
    {
        void Select(bool selected);
        byte Transfer(byte data);
    }

    // A model told when one of its signals gets or loses its pad, and of
    // the level of its pad inputs (pp-qemu's "pad-<group>-in": the pad's
    // level while the pin is muxed to it; PP_Port's @inputs lists them)
    public interface IPP_PadUser : IPeripheral
    {
        void PadActiveChanged(string group, int index, bool active);

        void PadIn(string group, int index, bool level);
    }

    public class PP_RegBlock : IBytePeripheral, IWordPeripheral, IDoubleWordPeripheral,
        IKnownSize, IPP_PadUser, IPP_EventUser, IPP_ClockUser, IPP_DmaUser,
        INumberedGPIOOutput     // [e5x] the lines of a multi-line instance
    {
        public PP_RegBlock(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, bool clockSource = false)
        {
            this.machine = machine;
            this.gclkChannel = gclkChannel;
            this.clockSource = clockSource;
            Size = size;
            IRQ = new GPIO();
            // [e5x] An instance with consecutive NVIC lines (SAM D5x/E5x)
            var lines = new Dictionary<int, IGPIO>();
            for(var k = 0; k < MaxLines; k++) lines[k] = new GPIO();
            Connections = lines;
            Load(table);
            storage = new byte[regsSize];
            ResetRegisters();
            ResetHold();
            // The power-on reset's exit phase, when the machine first starts
            // (QEMU resets every device before it runs; Renode builds them
            // and starts): a WDT the user row enables counts from power-on,
            // MCLK gives SysTick the reset clock. The one power-on path for
            // every model (PP_Wdt no longer calls ResetExit itself)
            machine.StateChanged += (m, e) =>
            {
                if(e.CurrentState != MachineStateChangedEventArgs.State.Started || exited) return;
                exited = true;
                ResetExit();
                UpdateIrq();
            };
        }

        private bool exited;        // ResetExit ran since power-on

        public GPIO IRQ { get; }

        public long Size { get; }

        public string Name { get; private set; } = "";

        public virtual void Reset()
        {
            // Blocks reset only by power-on keep their state on later resets
            if(PorOnly && powered) return;
            powered = true;
            ResetRegisters();
            ResetHold();
            ResetExit();
            exited = true;
            UpdateIrq();
        }

        public byte ReadByte(long offset) => (byte)Read(offset, 1);
        public ushort ReadWord(long offset) => (ushort)Read(offset, 2);
        public uint ReadDoubleWord(long offset) => (uint)Read(offset, 4);
        public void WriteByte(long offset, byte value) => Write(offset, 1, value);
        public void WriteWord(long offset, ushort value) => Write(offset, 2, value);
        public void WriteDoubleWord(long offset, uint value) => Write(offset, 4, value);

        // -- the table -------------------------------------------------------

        public class Reg
        {
            public string Name;
            public int Offset, Size, Count, Stride, AliasOf, Index;
            public uint Reset, Impl, Wmask, W1c, Rdz, Enprot, Syncbusy, Flags, Ready;
            public Dictionary<string, uint> Fields = new Dictionary<string, uint>();
            public Dictionary<string, uint> Values = new Dictionary<string, uint>();   // "FIELD.NAME"
        }

        protected class View
        {
            public uint Value;
            public string Name;
            public List<Reg> Regs = new List<Reg>();
            public List<uint[]> Overrides = new List<uint[]>();   // offset, size, value
            public List<uint[]> Fuses = new List<uint[]>();       // offset, size, mask, value
            public string Flag = "INTFLAG", Enable = "INTENSET";
        }

        public const uint FlagPac = 1u << 0;
        public const uint FlagAliasSet = 1u << 1;
        public const uint FlagAliasClear = 1u << 2;
        public const uint FlagAliasToggle = 1u << 3;
        public const uint FlagDynamic = 1u << 4;
        public const uint FlagHookPreRead = 1u << 5;
        public const uint FlagHookPostWrite = 1u << 6;
        public const uint FlagWriteOnly = 1u << 8;
        public const uint FlagReadOnly = 1u << 9;
        private const uint FlagAliasAny = FlagAliasSet | FlagAliasClear | FlagAliasToggle;

        protected const uint CtrlSwrst = 1u << 0;
        protected const uint CtrlEnable = 1u << 1;

        private static uint Num(string s)
        {
            return s.StartsWith("0x", StringComparison.Ordinal)
                ? uint.Parse(s.Substring(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture)
                : (uint)int.Parse(s, CultureInfo.InvariantCulture);
        }

        // One line per item: "name N", "size N", "selector OFFSET SHIFT WIDTH",
        // "lines MASK...", "view VALUE NAME", "irq FLAG ENABLE", "reg NAME OFFSET SIZE COUNT
        // STRIDE ALIAS RESET IMPL WMASK W1C RDZ ENPROT SYNCBUSY FLAGS READY",
        // "field REG NAME MASK", "ovr OFFSET SIZE VALUE", "fuse OFFSET SIZE
        // MASK VALUE"; the first view is the one at reset
        private void Load(string path)
        {
            View view = null;
            foreach(var raw in File.ReadAllLines(path))
            {
                var line = raw.Trim();
                if(line.Length == 0 || line[0] == '#') continue;
                var f = line.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                switch(f[0])
                {
                    case "name": Name = f[1]; break;
                    case "size": regsSize = (int)Num(f[1]); break;
                    case "lines":
                        // renode/gen: the flags behind each NVIC line, the
                        // generator's irq_masks ("lines MASK0 MASK1 ...")
                        lineMasks = new uint[f.Length - 1];
                        for(var k = 1; k < f.Length; k++) lineMasks[k - 1] = Num(f[k]);
                        break;
                    case "selector":
                        selOffset = (int)Num(f[1]);
                        selShift = (int)Num(f[2]);
                        selWidth = (int)Num(f[3]);
                        hasSelector = true;
                        break;
                    case "view":
                        view = new View { Value = Num(f[1]), Name = f[2] };
                        views.Add(view);
                        break;
                    case "irq": view.Flag = f[1]; view.Enable = f[2]; break;
                    case "reg":
                        view.Regs.Add(new Reg
                        {
                            Name = f[1], Offset = (int)Num(f[2]), Size = (int)Num(f[3]),
                            Count = (int)Num(f[4]), Stride = (int)Num(f[5]),
                            AliasOf = (int)Num(f[6]), Reset = Num(f[7]), Impl = Num(f[8]),
                            Wmask = Num(f[9]), W1c = Num(f[10]), Rdz = Num(f[11]),
                            Enprot = Num(f[12]), Syncbusy = Num(f[13]), Flags = Num(f[14]),
                            Ready = Num(f[15]), Index = view.Regs.Count,
                        });
                        break;
                    case "field":
                        foreach(var r in view.Regs)
                        {
                            if(r.Name == f[1]) r.Fields[f[2]] = Num(f[3]);
                        }
                        break;
                    case "value":
                        foreach(var r in view.Regs)
                        {
                            if(r.Name == f[1]) r.Values[f[2] + "." + f[3]] = Num(f[4]);
                        }
                        break;
                    case "ovr": view.Overrides.Add(new[] { Num(f[1]), Num(f[2]), Num(f[3]) }); break;
                    case "fuse":
                        // [e5x] optionally the fuse's address, mask and invert:
                        // read live once the rows hold the image's words
                        view.Fuses.Add(f.Length >= 8
                            ? new[] { Num(f[1]), Num(f[2]), Num(f[3]), Num(f[4]), Num(f[5]), Num(f[6]), Num(f[7]) }
                            : new[] { Num(f[1]), Num(f[2]), Num(f[3]), Num(f[4]) });
                        if(f.Length >= 8) liveFuses = true;
                        break;
                    default:
                        throw new ArgumentException($"{path}: unknown line '{line}'");
                }
            }
            if(views.Count == 0) throw new ArgumentException($"{path}: no view");
        }

        private void Bind(View v)
        {
            active = v;
            ctrl = null;
            var at0 = Lookup(0, out _);
            if(at0 != null && (at0.Name == "CTRLA" || at0.Name == "CTRL")) ctrl = at0;
            intflag = Find(v.Flag);
            intenset = Find(v.Enable);
        }

        // -- storage -----------------------------------------------------------

        protected static int ElemOffset(Reg r, int idx) => r.Offset + idx * r.Stride;

        public uint Peek(int offset, int size)
        {
            uint v = 0;
            for(var i = 0; i < size; i++) v |= (uint)storage[offset + i] << (8 * i);
            return v;
        }

        public void Poke(int offset, int size, uint value)
        {
            for(var i = 0; i < size; i++) storage[offset + i] = (byte)(value >> (8 * i));
        }

        protected uint Get(Reg r, int idx) => Peek(ElemOffset(r, idx), r.Size);

        protected void Set(Reg r, int idx, uint value) => Poke(ElemOffset(r, idx), r.Size, value);

        protected Reg Storage(Reg r) => r.AliasOf >= 0 ? active.Regs[r.AliasOf] : r;

        protected Reg Find(string name)
        {
            foreach(var r in active.Regs) if(r.Name == name) return r;
            return null;
        }

        protected Reg Lookup(int offset, out int idx)
        {
            foreach(var r in active.Regs)
            {
                var rel = offset - r.Offset;
                if(offset >= r.Offset && rel / r.Stride < r.Count && rel % r.Stride < r.Size)
                {
                    idx = rel / r.Stride;
                    return r;
                }
            }
            idx = 0;
            return null;
        }

        // -- reset -------------------------------------------------------------

        protected void ResetRegisters()
        {
            Bind(views[0]);
            Array.Clear(storage, 0, storage.Length);
            foreach(var r in active.Regs)
            {
                // Set/clear/toggle views have no storage of their own
                if(r.AliasOf >= 0 && r.AliasOf != r.Index) continue;
                for(var idx = 0; idx < r.Count; idx++) Set(r, idx, r.Reset);
            }
            foreach(var o in active.Overrides) Poke((int)o[0], (int)o[1], o[2]);
            foreach(var f in active.Fuses)
            {
                var reg = Peek((int)f[0], (int)f[1]);
                Poke((int)f[0], (int)f[1], (reg & ~f[2]) | (FuseValue(f) & f[2]));
            }
            if(hasSelector) viewSel = Selector();
        }

        // -- [e5x] fuses read live -------------------------------------------------

        // A fuse field's register bits: from the NVM rows once the machine
        // runs (its image loaded them), else as the platform resolved them
        private uint FuseValue(uint[] f)
        {
            if(f.Length < 7 || !busReady) return f[3];
            var word = machine.SystemBus.ReadDoubleWord(f[4]);
            var fmask = f[5];
            var v = (word & fmask) >> (int)Ctz(fmask);
            if(f[6] != 0) v = ~v & (fmask >> (int)Ctz(fmask));
            return (v << (int)Ctz(f[2])) & f[2];
        }

        // The first access: the image is in the rows now; a block whose fuse
        // fields read otherwise starts again from reset with them
        private void FirstAccess()
        {
            busReady = true;
            if(!liveFuses) return;
            var changed = false;
            foreach(var f in views[0].Fuses)
            {
                if(f.Length >= 7 && (FuseValue(f) & f[2]) != (f[3] & f[2])) changed = true;
            }
            if(changed) SoftReset();
        }

        private bool busReady, liveFuses;

        private void SoftReset()
        {
            ResetRegisters();
            ResetHold();
            ResetExit();
            exited = true;
            UpdateIrq();
        }

        // -- hooks for models of behaviour -------------------------------------

        protected virtual uint PreRead(Reg r, int idx, uint stored, bool sideEffects) => stored;

        protected virtual void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) { }

        protected virtual void ResetHold() { }

        // Reset only at power-on (the RTC, the 32 kHz domain)
        protected virtual bool PorOnly => false;

        private bool powered;

        protected virtual void ResetExit() { }

        protected virtual bool IsEnabled() => ctrl != null && (Get(ctrl, 0) & CtrlEnable) != 0;

        protected virtual bool IrqPending() => PendingFlags() != 0;

        // The clock tree (PP_Gclk); asking for it subscribes this model to
        // clock changes (OnClockChange)
        protected IPP_ClockTree Clocks
        {
            get
            {
                // [bz] the PIC32-style parts have a CRU (PP_BzCru) for a GCLK
                if(clocks == null && (clocks = Peer<IPP_ClockTree>("gclk") ?? Peer<IPP_ClockTree>("cru")) != null &&
                   !ReferenceEquals(clocks, this))
                {
                    clocks.Subscribe(this);
                }
                return clocks;
            }
        }

        // The period of the instance's GCLK channel (PP_Gclk, Clock units of
        // 2^-32 ns), 0 when it does not run
        protected ulong GclkPeriod()
        {
            if(gclkChannel < 0) return 0;
            var gclk = Clocks;
            return gclk == null ? 0 : gclk.ChannelPeriod(gclkChannel);
        }

        public void OnClocksChanged() => OnClockChange();

        // The clock configuration changed: a channel may run at a new rate
        protected virtual void OnClockChange() { }

        private IPP_ClockTree clocks;

        protected bool GclkOn() => GclkPeriod() != 0;

        // The CPU clock is @hz (the MCLK's, or the PM's on the older
        // generation): SysTick counts it, as pp-qemu's armv7m cpuclk.
        // Renode's CPU runs at its own MIPS whatever the clock, so the
        // NVIC's frequency follows it; a stopped clock (0) leaves it
        protected void SetCpuClock(ulong hz)
        {
            var nvic = Peer<IPeripheral>("nvic") as NVIC;
            if(nvic != null && hz != 0 && nvic.Frequency != hz) nvic.Frequency = hz;
        }

        // -- virtual time ------------------------------------------------------

        // Virtual time now, in nanoseconds (QEMU_CLOCK_VIRTUAL): the CPU's
        // progress through its current block counted in
        public long NowNs()
        {
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu) && cpu is TranslationCPU tcpu)
            {
                tcpu.SyncTime();
            }
            return (long)machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;
        }

        // A one-shot timer on virtual time, as QEMU's timer_mod/timer_del: a
        // clock entry at 1 GHz, so the CPU stops at its instant; Fire gets
        // the instant it was set for
        protected sealed class VTimer
        {
            public VTimer(PP_RegBlock owner, string name, Action<long> fire)
            {
                this.owner = owner;
                owner.timed = true;
                this.name = name;
                this.fire = fire;
                handler = OnTime;
            }

            public bool Armed { get; private set; }

            // The instant it is set for (while Armed)
            public long At => at;

            public void Mod(long atNs)
            {
                var now = owner.NowNs();
                var delay = (ulong)Math.Max(1, atNs - now);
                at = now + (long)delay;
                Armed = true;
                var entry = new ClockEntry(delay, 1000000000, handler, owner, name, true,
                                           Direction.Ascending, WorkMode.OneShot, 1);
                owner.machine.ClockSource.ExchangeClockEntryWith(handler, _ => entry, () => entry);
                // renode/cosim: the CPU runs on to the nearest clock entry
                // it knew of when it began; set from a register access for
                // an earlier instant, the timer would be served only then
                // (a TCC's first edge after its enable up to a quantum,
                // 100 us, late). Back to its loop, the CPU counts again
                if(owner.machine.SystemBus.TryGetCurrentCPU(out var cpu) && cpu is TranslationCPU tcpu)
                {
                    tcpu.RequestReturn();
                }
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
                // renode/cosim: what the handler does to the pads happens at
                // the timer's instant (QEMU's clock in a timer callback);
                // the CPU's own time is a few instructions past it
                var stamp = owner.PortPeer as IPP_PadStamp;
                stamp?.At(at);
                try
                {
                    fire(at);
                }
                finally
                {
                    stamp?.At(-1);
                }
            }

            private readonly PP_RegBlock owner;
            private readonly string name;
            private readonly Action<long> fire;
            private readonly Action handler;
            private long at;
        }

        // -- pads ----------------------------------------------------------------

        public const int PadRelease = -1, PadHiz = -2;

        // Signal @group[@index] (WO[0]) onto its pads, and to the CCL inputs
        // that tap it
        protected void DrivePad(string group, int index, int level)
        {
            var key = group + ":" + index;
            driven[key] = level;
            PortPeer?.DriveSignal(Name, group, index, level);
            if(taps.TryGetValue(key, out var sinks))
            {
                foreach(var sink in new List<Action<bool>>(sinks.Values)) sink(level > 0);
            }
        }

        // Whether a pad or a tap takes signal @group[@index]
        protected bool PadActive(string group, int index) =>
            (PortPeer != null && PortPeer.SignalActive(Name, group, index)) || Tapped(group, index);

        public void PadActiveChanged(string group, int index, bool active) =>
            OnPadActive(group, index, active || Tapped(group, index));

        // The CCL reads signal @group[@index] without a pad (pp-qemu's taps:
        // TC and TCC waveform outputs, the AC's comparators). Tap @id gives
        // @sink the signal's level, now and at each change, and the signal
        // counts as active meanwhile; a null @sink removes the tap.
        public void Tap(string group, int index, string id, Action<bool> sink)
        {
            var key = group + ":" + index;
            var was = PadActive(group, index);
            if(sink != null)
            {
                if(!taps.TryGetValue(key, out var sinks)) taps[key] = sinks = new Dictionary<string, Action<bool>>();
                sinks[id] = sink;
                sink(driven.TryGetValue(key, out var level) && level > 0);
            }
            else if(taps.TryGetValue(key, out var sinks))
            {
                sinks.Remove(id);
                if(sinks.Count == 0) taps.Remove(key);
            }
            var now = PadActive(group, index);
            if(now != was) OnPadActive(group, index, now);
        }

        private bool Tapped(string group, int index) => taps.ContainsKey(group + ":" + index);

        private readonly Dictionary<string, int> driven = new Dictionary<string, int>();
        private readonly Dictionary<string, Dictionary<string, Action<bool>>> taps =
            new Dictionary<string, Dictionary<string, Action<bool>>>();

        protected virtual void OnPadActive(string group, int index, bool active) { }

        public void PadIn(string group, int index, bool level) => OnPadIn(group, index, level);

        protected virtual void OnPadIn(string group, int index, bool level) { }

        private IPP_Port PortPeer => port ?? (port = Peer<IPP_Port>("port"));

        private IPP_Port port;

        // -- DMA -----------------------------------------------------------------

        // A level trigger's flag was set: the DMAC serves it now
        protected void DmaKick() => DmacPeer?.Kick();

        // A pulsed trigger (DMAC_ID_OVF)
        protected void DmaPulse(string param) => DmacPeer?.Trigger(Name, param);

        public void DmaWanted(string param, bool wanted) => OnDmaWanted(param, wanted);

        protected virtual void OnDmaWanted(string param, bool wanted) { }

        private IPP_Dmac DmacPeer => dmac ?? (dmac = Peer<IPP_Dmac>("dmac"));

        private IPP_Dmac dmac;

        // -- events --------------------------------------------------------------

        // Generator @signal[@index] of this instance at @level, or a pulse
        protected void EventOut(string signal, int index, bool level) =>
            EventsPeer?.Generate(Name, signal, index, level);

        protected void EventPulse(string signal, int index)
        {
            EventOut(signal, index, true);
            EventOut(signal, index, false);
        }

        protected void EventBusy(string signal, int index, bool busy) =>
            EventsPeer?.UserBusy(Name, signal, index, busy);

        public void EventIn(string signal, int index, bool level) => OnEventIn(signal, index, level);

        protected virtual void OnEventIn(string signal, int index, bool level) { }

        private IPP_Events EventsPeer => events ?? (events = Peer<IPP_Events>("evsys"));

        private IPP_Events events;

        // A register's element by name (0 if this view has no such register)
        public uint Value(string name, int idx = 0)
        {
            var r = Find(name);
            return r == null ? 0 : Get(r, idx);
        }

        protected uint Reg32(string name) => Value(name);

        protected void SetReg32(string name, uint value) => Set(Find(name), 0, value);

        // A field by its register's and its own name: "OSC48MDIV", "DIV"
        public static uint Ctz(uint mask)
        {
            uint n = 0;
            while(mask != 0 && (mask & 1) == 0) { mask >>= 1; n++; }
            return n;
        }

        public uint Mask(string reg, string field)
        {
            var r = Find(reg);
            return r != null && r.Fields.TryGetValue(field, out var m) ? m : 0;
        }

        // A field's named value ("INPUTCTRL", "MUXPOS", "INTREF": 0x19 on the
        // PIC32CM MC00), from the ATDF; uint.MaxValue when it has none
        public uint EnumOf(string reg, string field, string name)
        {
            var r = Find(reg);
            return r != null && r.Values.TryGetValue(field + "." + name, out var v) ? v : uint.MaxValue;
        }

        public uint Field(string reg, string field, int idx = 0)
        {
            var m = Mask(reg, field);
            return m == 0 ? 0 : (Value(reg, idx) & m) >> (int)Ctz(m);
        }

        // -- listeners -----------------------------------------------------------

        // Models that hear of this one's output changes (pp-qemu's notifiers:
        // the AC hears of the DAC's); Tell() tells them
        public void Listen(Action changed)
        {
            if(!listeners.Contains(changed)) listeners.Add(changed);
        }

        protected void Tell()
        {
            foreach(var l in listeners.ToArray()) l();
        }

        private readonly List<Action> listeners = new List<Action>();

        // Another peripheral of the platform by its name ("gclk")
        protected T Peer<T>(string name) where T : class, IPeripheral
        {
            // TryGetByName<T> throws for a peripheral that is not a T; off the
            // bus (a Click on a SERCOM's bus) a peripheral has its plain name
            if(machine.TryGetByName<IPeripheral>("sysbus." + name, out var p) ||
               machine.TryGetByName<IPeripheral>(name, out p))
            {
                return p as T;
            }
            return null;
        }

        // Whether reads change state (pre_read hooks): the IRQ follows them
        protected virtual bool ReadsHaveEffects => false;

        protected uint PendingFlags()
        {
            if(intflag == null || intenset == null) return 0;
            return Get(intflag, 0) & Get(Storage(intenset), 0);
        }

        public void UpdateIrq()
        {
            IRQ.Set(IrqPending());
            // [e5x] An instance with several lines (the platform connects
            // [0-n] instead of IRQ): pp-qemu's mchp_regblock_update_irq()
            var n = LineCount();
            if(n > 1)
            {
                var lines = IrqLines(n);
                for(var k = 0; k < n; k++) Connections[k].Set(((lines >> k) & 1) != 0);
            }
        }

        // -- [e5x] multi-line interrupts ----------------------------------------

        // MCHP_REGBLOCK_MAX_LINES (renode/gen: 32, as pp-qemu's since its
        // patch 0116: the PIC32CK and PIC32CM SG00/GC00 EIC have 17 lines)
        public const int MaxLines = 32;

        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        // The lines the platform connected (the instance's nirqs)
        protected int LineCount()
        {
            // Not cached while none is: the platform connects them after the
            // constructor runs
            if(lineCount <= 0)
            {
                lineCount = 0;
                for(var k = 0; k < MaxLines; k++) if(Connections[k].IsConnected) lineCount = k + 1;
            }
            return lineCount;
        }

        private int lineCount = -1;

        // renode/gen: the INTFLAG bits behind each line, from the data
        // sheet's interrupt line mapping (the generator's irq_masks, the
        // table's "lines"); null: none given
        protected uint[] LineMasks => lineMasks;

        private uint[] lineMasks;

        // Each of the @n lines' level, a bit per line (pp-qemu's irq_lines
        // hook); by default line k is raised by the flags of the table's
        // "lines" mask k (mchp_regblock_update_irq() with irq_masks); with
        // no masks INTFLAG bit k is line k and the last line takes the
        // bits above it
        protected virtual uint IrqLines(int n)
        {
            var flags = PendingFlags();
            if(lineMasks != null)
            {
                uint raised = 0;
                for(var k = 0; k < n && k < lineMasks.Length; k++)
                {
                    if((flags & lineMasks[k]) != 0) raised |= 1u << k;
                }
                return raised;
            }
            var lines = flags & ((1u << (n - 1)) - 1);
            if((flags >> (n - 1)) != 0) lines |= 1u << (n - 1);
            return lines;
        }

        // -- views -------------------------------------------------------------

        private uint Selector()
        {
            var r = Lookup(selOffset, out var idx);
            if(r == null) return 0;
            return (Get(r, idx) >> selShift) & ((1u << selWidth) - 1);
        }

        private void SelectView()
        {
            if(!hasSelector) return;
            var sel = Selector();
            if(sel == viewSel) return;
            viewSel = sel;
            foreach(var v in views)
            {
                if(v.Value == sel)
                {
                    Bind(v);
                    return;
                }
            }
        }

        // -- accesses ----------------------------------------------------------

        // A register table alone implements storage, not peripheral behavior.
        // Surface exercised gaps without changing the values seen by firmware.
        private readonly HashSet<string> diagnosticAccesses = new HashSet<string>();
        private void ReportAccess(long addr, int size, bool write)
        {
            var r = Lookup((int)addr, out var idx);
            if(GetType() != typeof(PP_RegBlock) && r != null) return;
            var key = (write ? "write " : "read ") + (r == null ? "offset_" + addr.ToString("X") : r.Name + "[" + idx + "]");
            if(diagnosticAccesses.Count >= 512 || !diagnosticAccesses.Add(key)) return;
            this.Log(LogLevel.Warning, "{0}.{1}: unimplemented {2}, offset 0x{3:X}, size {4}; {5}",
                Name.ToLowerInvariant(), r == null ? "UNMAPPED" : r.Name,
                write ? "write" : "read", addr, size,
                r == null ? "no register model at this offset" : "generic register storage has no behavior model");
        }

        private uint ReadElem(Reg r, int idx, bool sideEffects)
        {
            if((r.Flags & FlagWriteOnly) != 0) return 0;
            var src = Storage(r);
            var val = Get(src, idx) | r.Ready;
            if((r.Flags & (FlagDynamic | FlagHookPreRead)) != 0)
            {
                val = PreRead(r, idx, val, sideEffects);
            }
            return val & ~r.Rdz & r.Impl;
        }

        private ulong Read(long addr, int size)
        {
            if(!busReady) FirstAccess();        // [e5x]
            addr = AccessOffset(addr);
            if(!AllowBusRead(addr, size)) return 0;
            ReportAccess(addr, size, false);
            // A model with timers brings time up to this access first, so
            // that a timer due by now has fired (as QEMU's icount does at
            // an I/O instruction); otherwise it waits for the CPU's block
            if(timed) NowNs();
            ulong data = 0;
            long pos = addr, end = addr + size;
            while(pos < end)
            {
                var r = Lookup((int)pos, out var idx);
                if(r == null)
                {
                    pos++;
                    continue;
                }
                var b = ElemOffset(r, idx);
                var stop = Math.Min(end, b + r.Size);
                var val = ReadElem(r, idx, true);
                for(; pos < stop; pos++)
                {
                    data |= (ulong)((val >> (int)(8 * (pos - b))) & 0xFF) << (int)(8 * (pos - addr));
                }
            }
            if(ReadsHaveEffects) UpdateIrq();
            return data;
        }

        private void WriteAlias(Reg r, int idx, uint val, uint we)
        {
            var target = active.Regs[r.AliasOf];
            var old = Get(target, idx);
            var bits = val & we & r.Wmask;
            uint nv;
            if((r.Flags & FlagAliasSet) != 0) nv = old | bits;
            else if((r.Flags & FlagAliasClear) != 0) nv = old & ~bits;
            else nv = old ^ bits;
            Set(target, idx, nv);
            if(((r.Flags | target.Flags) & FlagHookPostWrite) != 0)
            {
                PostWrite(r, idx, old, val, we);
            }
        }

        private void WriteElem(Reg r, int idx, uint val, uint we)
        {
            if((r.Flags & FlagReadOnly) != 0) return;
            if((r.Flags & FlagAliasAny) != 0)
            {
                WriteAlias(r, idx, val, we);
                return;
            }
            var old = Get(r, idx);
            var writable = r.Wmask & we;
            // A SWRST (self-clearing bit 0 at offset 0) resets the block anyway
            if(((val ^ old) & r.Enprot & we) != 0 &&
               !(r.Offset == 0 && (val & we & r.Rdz & 1) != 0) && IsEnabled())
            {
                writable &= ~r.Enprot;
            }
            var nv = (old & ~writable) | (val & writable);
            nv &= ~(val & we & r.W1c);
            Set(r, idx, nv);
            if((r.Flags & FlagHookPostWrite) != 0) PostWrite(r, idx, old, val, we);
            if(r.Rdz != 0) Set(r, idx, Get(r, idx) & ~r.Rdz);
        }

        private void Write(long addr, int size, uint val)
        {
            if(!busReady) FirstAccess();        // [e5x]
            addr = AccessOffset(addr);
            if(!AllowBusWrite(addr, size, val)) return;
            ReportAccess(addr, size, true);
            if(timed) NowNs();
            long pos = addr, end = addr + size;
            while(pos < end)
            {
                var r = Lookup((int)pos, out var idx);
                if(r == null)
                {
                    pos++;
                    continue;
                }
                var b = ElemOffset(r, idx);
                var stop = Math.Min(end, b + r.Size);
                uint lanes = 0, lval = 0;
                for(; pos < stop; pos++)
                {
                    var lane = (int)(8 * (pos - b));
                    lanes |= 0xFFu << lane;
                    lval |= ((val >> (int)(8 * (pos - addr))) & 0xFF) << lane;
                }
                WriteElem(r, idx, lval, lanes);
            }
            if(addr == 0 && (val & CtrlSwrst) != 0 && ctrl != null && (ctrl.Rdz & CtrlSwrst) != 0)
            {
                SoftReset();
                return;
            }
            SelectView();
            UpdateIrq();
            // An oscillator's controller: the clocks it feeds may have changed
            if(clockSource) Clocks?.ClockChanged();
            AfterWrite();
        }

        // After every register write of the instance
        protected virtual void AfterWrite() { }

        // Opt-in views/protection before register storage or SWRST effects.
        // Default behavior is unchanged for every other peripheral.
        protected virtual long AccessOffset(long offset) => offset;
        protected virtual bool AllowBusRead(long offset, int size) => true;
        protected virtual bool AllowBusWrite(long offset, int size, uint value) => true;

        protected readonly IMachine machine;
        private readonly bool clockSource;
        private readonly int gclkChannel;
        private bool timed;             // owns a VTimer
        private readonly List<View> views = new List<View>();
        private readonly byte[] storage;
        private View active;
        private Reg ctrl, intflag, intenset;
        private int regsSize, selOffset, selShift, selWidth;
        private bool hasSelector;
        private uint viewSel;
    }
}
