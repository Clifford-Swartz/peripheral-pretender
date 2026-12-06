//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The AVR8X system and I/O models for Renode (AVR Ex: the AVR64EA48), as
// pp-qemu has them (hw/avr/avr8x_periph.c, avr8x_soc.c, hw/char/
// avr8x_usart.c, hw/timer/avr8x_tcb.c, hw/gpio/avr8x_port.c), on the
// register files of PP_RegBlock (the generated tables). Behaviour from
// DS40002324 (AVR64EA48) as pp-qemu cites it per model. Loaded after
// PP_AvrCpu.cs and PP_RegBlock.cs; tools/pp_renode/avr.py writes the
// platform.
//
// - PP_Avr8xBlock: the base. Configuration Change Protection (@ccp,
//   "offset:mask:key,...", key 1 IOREG, 2 SPM): a CPU write to protected
//   bits while the CPU's CCP window for that key is closed leaves them
//   unchanged and is logged (pp-qemu's CCP guard, avr8x_soc.c); a write
//   from the monitor is not checked. Enable-protected bits never apply.
// - PP_Avr8xStored (BOD, GPR, PORTMUX, SLPCTRL, VREF): registers that
//   store, without behaviour, and are not a backlog.
// - PP_Avr8xNvmBytes (SIGROW, SYSCFG, USERROW, FUSE, LOCK): @image (hex)
//   at reset.
// - PP_Avr8xClkctrl: CLK_PER from MCLKCTRLA.CLKSEL and MCLKCTRLB.PDIV/PEN;
//   OSCHF @oschfHz (20 MHz); MCLKSTATUS shows the enabled oscillators
//   stable. The CPU runs at CLK_PER (PerformanceInMips, whole MIPS, at
//   least 1); the timers follow it.
// - PP_Avr8xCpuint: the registers are the CPU's (PP_AvrCpu); IVSEL 0 puts
//   the vectors after @bootSize bytes.
// - PP_Avr8xNvmctrl: CTRLB.FLMAP selects the flash section the data-space
//   window shows (PP_Avr8xFlashMap); commands are logged, not modelled.
// - PP_Avr8xRstctrl: SWRR.SWRE resets the machine; RSTFR says why.
// - PP_Avr8xWdt: CTRLA.PERIOD restarts on WDR; expiry resets (WDRF).
// - PP_Avr8xUsart: TX at once on Renode's UART (DREIF stays set, TXCIF
//   follows), a two-character RX FIFO (BUFOVF), interrupts RXC, DRE, TXC
//   on lines 0-2; LineEnds: the virtual time of each '\n' sent.
// - PP_Avr8xTcb: the periodic interrupt mode (CNT 0..CCMP at CLK_PER or
//   CLK_PER/2, CAPT), the 8-bit PWM's period; others logged.
// - PP_Avr8xPort / PP_Avr8xVport (GPIOPort): DIR, OUT with SET/CLR/TGL,
//   IN (a write toggles OUT), PINnCTRL (ISC, PULLUPEN, INVEN), the multi-
//   pin PINCONFIG/PINCTRLUPD/SET/CLR, INTFLAGS; the VPORT view; pads with
//   an external driver (Drive) over the pull-up; State() for the bench.
//

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.UART;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Avr8xBlock : PP_RegBlock, IBytePeripheral
    {
        public PP_Avr8xBlock(IMachine machine, string table, long size = 0x40, string ccp = "")
            : base(machine, table, size)
        {
            foreach(var item in (ccp ?? "").Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var p = item.Split(':');
                guards[int.Parse(p[0], CultureInfo.InvariantCulture)] =
                    Tuple.Create((byte)Hex(p[1]), int.Parse(p[2], CultureInfo.InvariantCulture));
            }
        }

        // The CCP guard runs before the register file sees the write
        public new void WriteByte(long offset, byte value)
        {
            if(guards.TryGetValue((int)offset, out var g) && CpuWrites(out var cpu) &&
               (cpu.CcpStatus & g.Item2) == 0)
            {
                var old = (byte)Peek((int)offset, 1);
                if(((value ^ old) & g.Item1) != 0)
                {
                    this.Log(LogLevel.Warning, "write 0x{0:X2} to {1}.{2} without the CCP {3} signature: " +
                             "protected bits 0x{4:X2} unchanged", value, Name.ToUpperInvariant(),
                             RegName((int)offset), g.Item2 == 2 ? "SPM" : "IOREG", g.Item1);
                }
                if(g.Item1 == 0xFF) return;
                value = (byte)((value & ~g.Item1) | (old & g.Item1));
            }
            base.WriteByte(offset, value);
        }

        protected override bool IsEnabled() => false;

        protected PP_AvrCpu Cpu => cpu ?? (cpu = machine.SystemBus.GetCPUs().OfType<PP_AvrCpu>().FirstOrDefault());

        // Whether the access in progress is the CPU's (not the monitor's)
        protected bool CpuWrites(out PP_AvrCpu c)
        {
            c = null;
            if(!machine.SystemBus.TryGetCurrentCPU(out var current)) return false;
            c = current as PP_AvrCpu;
            return c != null;
        }

        protected string RegName(int offset)
        {
            var r = Lookup(offset, out _);
            return r == null ? $"0x{offset:X2}" : r.Name;
        }

        protected byte Reg8(string name)
        {
            var r = Find(name);
            return r == null ? (byte)0 : (byte)Get(r, 0);
        }

        protected uint Reg16(string name)
        {
            var r = Find(name);
            return r == null ? 0 : Get(r, 0);
        }

        protected void SetReg8(string name, uint value)
        {
            var r = Find(name);
            if(r != null) Set(r, 0, value);
        }

        protected uint FieldMask(string reg, string field)
        {
            var r = Find(reg);
            return r != null && r.Fields.TryGetValue(field, out var m) ? m : 0;
        }

        protected T Peer<T>(string name) where T : class
        {
            if(machine.TryGetByName<IPeripheral>("sysbus." + name, out var p)) return p as T;
            return null;
        }

        protected static uint Hex(string s) =>
            uint.Parse(s.StartsWith("0x") ? s.Substring(2) : s, NumberStyles.HexNumber, CultureInfo.InvariantCulture);

        private PP_AvrCpu cpu;
        private readonly Dictionary<int, Tuple<byte, int>> guards = new Dictionary<int, Tuple<byte, int>>();
    }

    public class PP_Avr8xStored : PP_Avr8xBlock
    {
        public PP_Avr8xStored(IMachine machine, string table, long size = 0x40, string ccp = "")
            : base(machine, table, size, ccp)
        {
        }
    }

    public class PP_Avr8xNvmBytes : PP_Avr8xBlock
    {
        public PP_Avr8xNvmBytes(IMachine machine, string table, long size = 0x40, string ccp = "",
                                string image = "")
            : base(machine, table, size, ccp)
        {
            this.image = new byte[(image ?? "").Length / 2];
            for(var i = 0; i < this.image.Length; i++)
            {
                this.image[i] = byte.Parse(image.Substring(2 * i, 2), NumberStyles.HexNumber);
            }
            ApplyImage();
        }

        protected override void ResetHold() => ApplyImage();

        private void ApplyImage()
        {
            if(image == null) return;       // the base constructor's reset
            for(var i = 0; i < image.Length && i < Size; i++) Poke(i, 1, image[i]);
        }

        private readonly byte[] image;
    }

    // The 32 KB window on the flash in the data space (MAPPED_PROGMEM)
    public class PP_Avr8xFlashMap : IBytePeripheral, IKnownSize
    {
        public PP_Avr8xFlashMap(IMachine machine, long size = 0x8000, long flashSize = 0x10000)
        {
            this.machine = machine;
            Size = size;
            sections = Math.Max(1, (int)(flashSize / size));
            Reset();
        }

        public long Size { get; }

        // NVMCTRL.CTRLB.FLMAP
        public int Section
        {
            get => section;
            set => section = value % sections;
        }

        public byte ReadByte(long offset) => machine.SystemBus.ReadByte((ulong)(section * Size + offset));

        public void WriteByte(long offset, byte value)
        {
            this.Log(LogLevel.Warning, "write 0x{0:X2} to the flash window at 0x{1:X}: flash writes go through NVMCTRL", value, offset);
        }

        public void Reset()
        {
            section = 3 % sections;         // NVMCTRL.CTRLB.FLMAP's reset value
        }

        private readonly IMachine machine;
        private readonly int sections;
        private int section;
    }

    public class PP_Avr8xClkctrl : PP_Avr8xBlock
    {
        public PP_Avr8xClkctrl(IMachine machine, string table, long size = 0x40, string ccp = "",
                               long oschfHz = 20000000, long xoschfHz = 0)
            : base(machine, table, size, ccp)
        {
            this.oschfHz = oschfHz;
            this.xoschfHz = xoschfHz;
        }

        // CLK_PER in Hz; 0: no source on this board
        public long PerHz { get; private set; }

        public event Action ClockChanged;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name != "MCLKSTATUS") return stored;
            var x32 = (Reg8("XOSC32KCTRLA") & 1) != 0;
            var xhf = (Reg8("XOSCHFCTRLA") & 1) != 0 && xoschfHz != 0;
            return FieldMask("MCLKSTATUS", "OSCHFS") | FieldMask("MCLKSTATUS", "OSC20MS") |
                   FieldMask("MCLKSTATUS", "OSC32KS") |
                   (x32 ? FieldMask("MCLKSTATUS", "XOSC32KS") : 0) | (xhf ? FieldMask("MCLKSTATUS", "EXTS") : 0);
        }

        protected override void AfterWrite() => Update();

        protected override void ResetExit() => Update();

        private long MainHz()
        {
            switch(Reg8("MCLKCTRLA") & 7)
            {
            case 0: return oschfHz;
            case 1: return 32768;           // OSC32K
            case 2: return 32768;           // the 32.768 kHz crystal
            case 3: return xoschfHz;
            default: return 0;
            }
        }

        private static readonly int[] Divs = { 2, 4, 8, 16, 32, 64, 0, 0, 6, 10, 12, 24, 48, 0, 0, 0 };

        private void Update()
        {
            var b = Reg8("MCLKCTRLB");
            var div = (b & 1) == 0 ? 1 : Divs[(b >> 1) & 0xF];
            if(div == 0)
            {
                this.Log(LogLevel.Warning, "MCLKCTRLB: reserved PDIV 0x{0:X}", (b >> 1) & 0xF);
                div = 1;
            }
            var hz = MainHz() / div;
            if(hz == PerHz) return;
            PerHz = hz;
            var c = Cpu;
            if(c != null && hz > 0)
            {
                c.PerformanceInMips = (uint)Math.Max(1, (hz + 500000) / 1000000);
            }
            ClockChanged?.Invoke();
        }

        private readonly long oschfHz, xoschfHz;
    }

    public class PP_Avr8xCpuint : PP_Avr8xBlock
    {
        public PP_Avr8xCpuint(IMachine machine, string table, long size = 0x40, string ccp = "",
                              long bootSize = 0)
            : base(machine, table, size, ccp)
        {
            this.bootSize = bootSize;
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var c = Cpu;
            if(c == null) return stored;
            switch(r.Name)
            {
            case "CTRLA": return c.CpuintCtrla;
            case "STATUS": return c.CpuintStatus;
            case "LVL0PRI": return c.CpuintLvl0Pri;
            case "LVL1VEC": return c.CpuintLvl1Vec;
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var c = Cpu;
            if(c == null) return;
            var value = Get(r, idx);
            switch(r.Name)
            {
            case "CTRLA":
                c.CpuintCtrla = value;
                c.VectorBase = (value & FieldMask("CTRLA", "IVSEL")) != 0 ? 0 : (uint)bootSize;
                if((value & FieldMask("CTRLA", "CVT")) != 0)
                {
                    this.Log(LogLevel.Warning, "CTRLA: compact vector table not modelled");
                }
                break;
            case "LVL0PRI": c.CpuintLvl0Pri = value; break;
            case "LVL1VEC": c.CpuintLvl1Vec = value; break;
            }
        }

        // The CPU resets its copy; IVSEL 0 puts the vectors after BOOT
        protected override void ResetExit()
        {
            var c = Cpu;
            if(c != null) c.VectorBase = (uint)bootSize;
        }

        private readonly long bootSize;
    }

    public class PP_Avr8xNvmctrl : PP_Avr8xBlock
    {
        public PP_Avr8xNvmctrl(IMachine machine, string table, long size = 0x40, string ccp = "")
            : base(machine, table, size, ccp)
        {
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "CTRLA" && (written & 0x7F) != 0)
            {
                this.Log(LogLevel.Warning, "CTRLA: command 0x{0:X2} not modelled", written & 0x7F);
            }
            else if(r.Name == "CTRLB")
            {
                if((oldValue & 0x80) != 0)
                {
                    // FLMAP is locked until reset
                    Set(r, idx, (Get(r, idx) & ~0x30u) | (oldValue & 0x30u) | 0x80u);
                }
                if((written & we & 0x0F) != 0)
                {
                    this.Log(LogLevel.Warning, "CTRLB: write protection 0x{0:X2} not modelled", written & 0xFF);
                }
                UpdateMap();
            }
        }

        protected override void ResetExit() => UpdateMap();

        private void UpdateMap()
        {
            var map = Peer<PP_Avr8xFlashMap>("flashmap");
            if(map != null) map.Section = (Reg8("CTRLB") >> 4) & 3;
        }
    }

    public class PP_Avr8xRstctrl : PP_Avr8xBlock
    {
        public PP_Avr8xRstctrl(IMachine machine, string table, long size = 0x40, string ccp = "")
            : base(machine, table, size, ccp)
        {
        }

        public const byte Porf = 0x01, Wdrf = 0x08, Swrf = 0x10;

        // A reset for @cause (RSTFR bit), as pp-qemu's avr8x_rstctrl_request()
        public void Request(byte cause)
        {
            this.cause = cause;
            machine.RequestReset();
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "SWRR" && (written & 1) != 0) Request(Swrf);
        }

        protected override void ResetHold()
        {
            Poke(0, 1, cause != 0 ? cause : Porf);
            cause = 0;
        }

        private byte cause;
    }

    public class PP_Avr8xWdt : PP_Avr8xBlock
    {
        public PP_Avr8xWdt(IMachine machine, string table, long size = 0x40, string ccp = "")
            : base(machine, table, size, ccp)
        {
            timer = new VTimer(this, "wdt", _ => Peer<PP_Avr8xRstctrl>("rstctrl")?.Request(PP_Avr8xRstctrl.Wdrf));
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name != "CTRLA") return;
            if((written & 0xF0) != 0)
            {
                this.Log(LogLevel.Warning, "CTRLA: window mode not modelled");
            }
            Kick();
        }

        protected override void ResetHold() => timer?.Del();

        // CTRLA.PERIOD: 0 off, 1 8 cycles .. 0xB 8K cycles of 1.024 kHz
        private void Kick()
        {
            if(!subscribed && Cpu != null)
            {
                subscribed = true;
                Cpu.WatchdogRestart += Kick;
            }
            var period = Peek(0, 1) & 0xF;
            if(period == 0)
            {
                timer.Del();
                return;
            }
            timer.Mod(NowNs() + (long)((4UL << (int)period) * 1000000000UL / 1024));
        }

        private readonly VTimer timer;
        private bool subscribed;
    }

    public class PP_Avr8xUsart : PP_Avr8xBlock, IUART
    {
        public PP_Avr8xUsart(IMachine machine, string table, long size = 0x40, string ccp = "")
            : base(machine, table, size, ccp)
        {
        }

        // -- IUART -------------------------------------------------------------

        public event Action<byte> CharReceived;

        // A character from the host: into the FIFO when the receiver takes it
        public void WriteChar(byte value)
        {
            inject.Enqueue(value);
            Drain();
            UpdateIrq();
        }

        public uint BaudRate => 115200;

        public Bits StopBits => (Reg8("CTRLC") & 0x08) != 0 ? Bits.Two : Bits.One;

        public Parity ParityBit => Parity.None;

        // Virtual time (s) of every '\n' sent, for checks of line timing
        public string LineEnds => string.Join(",", lineEnds.Select(t => (t / 1e9).ToString("F6", CultureInfo.InvariantCulture)));

        // -- registers ---------------------------------------------------------

        private const byte Rxcif = 0x80, Txcif = 0x40, Dreif = 0x20;    // STATUS, CTRLA
        private const byte Rxen = 0x80, Txen = 0x40;                    // CTRLB

        protected override bool ReadsHaveEffects => true;

        private byte Status()
        {
            var status = (byte)(Reg8("STATUS") & ~(Dreif | Rxcif));
            if(!txBufFull) status |= Dreif;
            if(rxCount > 0) status |= Rxcif;
            return status;
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var head = rxCount > 0 ? rx[0] : 0;
            switch(r.Name)
            {
            case "RXDATAL":
                if(sideEffects && rxCount > 0)
                {
                    rx[0] = rx[1];
                    rxCount--;
                    Drain();
                }
                return (uint)(head & 0xFF);
            case "RXDATAH":
                return (uint)((rxCount > 0 ? Rxcif : 0) | ((head >> 8) & 1) | ((head & 0x8000) != 0 ? 0x40 : 0));
            case "STATUS":
                return Status();
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var ctrlb = Reg8("CTRLB");
            switch(r.Name)
            {
            case "TXDATAL":
                if((ctrlb & Txen) == 0)
                {
                    this.Log(LogLevel.Warning, "TXDATAL: write while TXEN is 0; character dropped");
                    return;
                }
                // Sent at once (pp-qemu without pace-tx): the buffer and the
                // shift register empty, TXCIF set
                var ch = (byte)(written & 0xFF);
                if(ch == (byte)'\n') lineEnds.Add(NowNs());
                CharReceived?.Invoke(ch);
                SetReg8("STATUS", (uint)(Reg8("STATUS") | Txcif));
                break;
            case "CTRLA":
                if((written & we & 0x1D) != 0)
                {
                    this.Log(LogLevel.Warning, "CTRLA: write 0x{0:X2} not modelled", written & 0x1D);
                }
                break;
            case "CTRLB":
                if((written & we & 0x3F) != 0)
                {
                    this.Log(LogLevel.Warning, "CTRLB: write 0x{0:X2} not modelled", written & 0x3F);
                }
                if((ctrlb & Rxen) == 0) rxCount = 0;    // disabling RX flushes the FIFO
                else if((oldValue & Rxen) == 0) Drain();
                break;
            }
        }

        protected override bool IrqPending() => (Status() & Reg8("CTRLA") & Rxcif) != 0;

        // RXC, DRE, TXC: the instance's vectors in order
        protected override uint IrqLines(int n)
        {
            var on = Status() & Reg8("CTRLA");
            return ((on & Rxcif) != 0 ? 1u : 0) | ((on & Dreif) != 0 ? 2u : 0) | ((on & Txcif) != 0 ? 4u : 0);
        }

        protected override void ResetHold()
        {
            txBufFull = false;
            rxCount = 0;
            rxOverflow = false;
        }

        private void Drain()
        {
            while(inject.Count > 0 && (Reg8("CTRLB") & Rxen) != 0)
            {
                var b = inject.Dequeue();
                if(rxCount == rx.Length)
                {
                    rxOverflow = true;
                    continue;
                }
                rx[rxCount++] = (ushort)(b | (rxOverflow ? 0x8000 : 0));
                rxOverflow = false;
                if(rxCount == rx.Length) break;
            }
        }

        private readonly Queue<byte> inject = new Queue<byte>();
        private readonly ushort[] rx = new ushort[2];
        private readonly List<long> lineEnds = new List<long>();
        private int rxCount;
        private bool rxOverflow, txBufFull;
    }

    public class PP_Avr8xTcb : PP_Avr8xBlock
    {
        public PP_Avr8xTcb(IMachine machine, string table, long size = 0x40, string ccp = "")
            : base(machine, table, size, ccp)
        {
            timer = new VTimer(this, "tcb", _ => Expire());
        }

        private const byte CntmodeInt = 0, CntmodePwm8 = 7;

        private PP_Avr8xClkctrl Clock
        {
            get
            {
                if(clock == null)
                {
                    clock = Peer<PP_Avr8xClkctrl>("clkctrl");
                    if(clock != null) clock.ClockChanged += OnClk;
                }
                return clock;
            }
        }

        // Counter clock in Hz, 0 when it does not run in a modelled way
        private long Hz()
        {
            var ctrla = Reg8("CTRLA");
            var mode = Reg8("CTRLB") & 7;
            if((ctrla & 1) == 0) return 0;
            if(mode != CntmodeInt && mode != CntmodePwm8)
            {
                this.Log(LogLevel.Warning, "CTRLB: counter mode {0} not modelled", mode);
                return 0;
            }
            var per = Clock?.PerHz ?? 0;
            switch((ctrla >> 1) & 7)
            {
            case 0: return per;
            case 1: return per / 2;
            default:
                this.Log(LogLevel.Warning, "CTRLA: clock source {0} not modelled", (ctrla >> 1) & 7);
                return 0;
            }
        }

        private bool Pwm => (Reg8("CTRLB") & 7) == CntmodePwm8;

        private ulong Period() => Pwm ? (Reg16("CCMP") & 0xFF) + 1UL : Reg16("CCMP") + 1UL;

        private ulong Ticks(long hz)
        {
            var now = NowNs();
            return now <= startNs ? 0 : (ulong)((now - startNs) * (decimal)hz / 1000000000m);
        }

        private uint Count()
        {
            var hz = Hz();
            if(!running || hz == 0) return Reg16("CNT");
            return (uint)(Ticks(hz) % Period());
        }

        private void Schedule(long hz)
        {
            var next = (periods + 1) * Period();
            timer.Mod(startNs + (long)(next * (decimal)1000000000 / hz) + 1);
        }

        private void Restart(uint count)
        {
            var hz = Hz();
            running = hz != 0;
            timer.Del();
            if(!running) return;
            startNs = NowNs() - (long)(count * (decimal)1000000000 / hz);
            periods = 0;
            Schedule(hz);
        }

        private void Expire()
        {
            var hz = Hz();
            if(!running || hz == 0) return;
            periods = Ticks(hz) / Period();
            SetReg8("INTFLAGS", (uint)(Reg8("INTFLAGS") | 1));     // CAPT
            UpdateIrq();
            Schedule(hz);
        }

        private void OnClk()
        {
            if(running) SetReg8("CNT", Count());
            Restart(Reg16("CNT"));
        }

        protected override bool IrqPending() => (Reg8("INTFLAGS") & Reg8("INTCTRL")) != 0;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            switch(r.Name)
            {
            case "CNT": return Count();
            case "STATUS": return running ? 1u : 0;
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var count = running ? Count() : 0;
            if(r.Name == "CNT" || (r.Name == "CTRLA" && (oldValue & 1) == 0))
            {
                count = Reg16("CNT");
            }
            if(r.Name == "CTRLA" && (written & 1) == 0 && running)
            {
                Set(Find("CNT"), 0, count);     // disabling stops the count where it is
            }
            Restart(count);
        }

        protected override void ResetHold()
        {
            timer?.Del();
            running = false;
            periods = 0;
        }

        private readonly VTimer timer;
        private PP_Avr8xClkctrl clock;
        private bool running;
        private long startNs;
        private ulong periods;
    }
}

namespace Antmicro.Renode.Peripherals.GPIOPort
{
    using Antmicro.Renode.Peripherals.Miscellaneous;

    // PORTA.. (0x20 apart) with every pad; the VPORTs (PP_Avr8xVport) are
    // views on it. Output n is group n's interrupt (its PORTx_PORT vector).
    public class PP_Avr8xPort : IBytePeripheral, IKnownSize, INumberedGPIOOutput
    {
        public PP_Avr8xPort(IMachine machine, int groups = 6)
        {
            this.machine = machine;
            g = new Group[groups];
            var lines = new Dictionary<int, IGPIO>();
            for(var i = 0; i < groups; i++)
            {
                g[i] = new Group();
                lines[i] = new GPIO();
            }
            Connections = lines;
            Reset();
        }

        public long Size => g.Length * 0x20;

        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        public void Reset()
        {
            foreach(var x in g) x.Clear();
            for(var i = 0; i < g.Length; i++) Update(i);
        }

        // -- the bench ---------------------------------------------------------

        // Pad @pin (group * 32 + n) driven from outside: 0, 1, or -1 to let go
        public void Drive(int pin, int level)
        {
            int n = pin / 32, b = pin % 32;
            if(n >= g.Length || b >= 8) return;
            if(level < 0) g[n].Ext &= (byte)~(1 << b);
            else
            {
                g[n].Ext |= (byte)(1 << b);
                g[n].ExtLevel = (byte)(level != 0 ? g[n].ExtLevel | (1 << b) : g[n].ExtLevel & ~(1 << b));
            }
            Update(n);
        }

        // "DRIVEN PADS PULLS" per group, hex: the pads the PORT drives,
        // every pad's level, the pull-ups
        public string State()
        {
            var sb = new StringBuilder();
            for(var i = 0; i < g.Length; i++)
            {
                sb.AppendFormat("{0:X8} {1:X8} {2:X8}\n", g[i].Dir, Pads(i), PullMask(i));
            }
            return sb.ToString();
        }

        // -- registers ---------------------------------------------------------

        public byte ReadByte(long offset)
        {
            int n = (int)(offset / 0x20), r = (int)(offset % 0x20);
            if(n >= g.Length) return 0;
            var x = g[n];
            switch(r)
            {
            case 0: case 1: case 2: case 3: return x.Dir;
            case 4: case 5: case 6: case 7: return x.Out;
            case 8: return In(n);
            case 9: return x.Intflags;
            case 0x0A: return x.Portctrl;
            case 0x0B: return x.Pinconfig;
            case 0x18: return x.Evgenctrl;
            default:
                if(r >= 0x10 && r < 0x18) return x.Pinctrl[r - 0x10];
                return 0;
            }
        }

        public void WriteByte(long offset, byte value)
        {
            int n = (int)(offset / 0x20), r = (int)(offset % 0x20);
            if(n >= g.Length) return;
            var x = g[n];
            switch(r)
            {
            case 0: x.Dir = value; break;
            case 1: x.Dir |= value; break;
            case 2: x.Dir &= (byte)~value; break;
            case 3: x.Dir ^= value; break;
            case 4: x.Out = value; break;
            case 5: x.Out |= value; break;
            case 6: x.Out &= (byte)~value; break;
            case 7: x.Out ^= value; break;
            case 8: x.Out ^= value; break;          // writing IN toggles OUT
            case 9: x.Intflags &= (byte)~value; break;
            case 0x0A: x.Portctrl = (byte)(value & 1); break;
            case 0x0B: x.Pinconfig = value; break;
            case 0x0C: Pins(x, value, (p, c) => x.Pinconfig); break;
            case 0x0D: Pins(x, value, (p, c) => (byte)(c | x.Pinconfig)); break;
            case 0x0E: Pins(x, value, (p, c) => (byte)(c & ~x.Pinconfig)); break;
            case 0x18: x.Evgenctrl = value; break;
            default:
                if(r >= 0x10 && r < 0x18) x.Pinctrl[r - 0x10] = value;
                break;
            }
            Update(n);
        }

        // The VPORT view: DIR, OUT, IN, INTFLAGS of group @n
        public byte VportRead(int n, int r)
        {
            if(n >= g.Length) return 0;
            return r == 0 ? g[n].Dir : r == 1 ? g[n].Out : r == 2 ? In(n) : g[n].Intflags;
        }

        public void VportWrite(int n, int r, byte value)
        {
            if(n >= g.Length) return;
            switch(r)
            {
            case 0: g[n].Dir = value; break;
            case 1: g[n].Out = value; break;
            case 2: g[n].Out ^= value; break;
            case 3: g[n].Intflags &= (byte)~value; break;
            }
            Update(n);
        }

        private void Pins(Group x, byte mask, Func<int, byte, byte> f)
        {
            for(var p = 0; p < 8; p++) if((mask & (1 << p)) != 0) x.Pinctrl[p] = f(p, x.Pinctrl[p]);
        }

        private byte Mask(int n, Func<byte, bool> bit)
        {
            byte m = 0;
            for(var p = 0; p < 8; p++) if(bit(g[n].Pinctrl[p])) m |= (byte)(1 << p);
            return m;
        }

        private byte PullMask(int n) => Mask(n, c => (c & 0x08) != 0);

        // Each pad's level: the PORT where DIR drives it (OUT, inverted by
        // INVEN), else an external driver, else the pull-up, else 0
        private byte Pads(int n)
        {
            var x = g[n];
            var inven = Mask(n, c => (c & 0x80) != 0);
            var drive = (byte)(x.Out ^ inven);
            var ext = (byte)(x.Ext & ~x.Dir);
            var pull = (byte)(PullMask(n) & ~x.Dir & ~x.Ext);
            return (byte)((drive & x.Dir) | (x.ExtLevel & ext) | pull);
        }

        private byte In(int n) => (byte)(Pads(n) ^ Mask(n, c => (c & 0x80) != 0));

        // Input sense: a pin's flag on its edge or level (ISC 1 both, 2
        // rising, 3 falling, 5 low level); the group's interrupt is any flag
        // with its sense on
        private void Update(int n)
        {
            var x = g[n];
            var input = In(n);
            for(var p = 0; p < 8; p++)
            {
                var isc = x.Pinctrl[p] & 7;
                bool was = (x.LastIn & (1 << p)) != 0, now = (input & (1 << p)) != 0;
                if((isc == 1 && was != now) || (isc == 2 && !was && now) || (isc == 3 && was && !now) ||
                   (isc == 5 && !now))
                {
                    x.Intflags |= (byte)(1 << p);
                }
            }
            x.LastIn = input;
            byte armed = 0;
            for(var p = 0; p < 8; p++)
            {
                var isc = x.Pinctrl[p] & 7;
                if(isc == 1 || isc == 2 || isc == 3 || isc == 5) armed |= (byte)(1 << p);
            }
            Connections[n].Set((x.Intflags & armed) != 0);
        }

        private class Group
        {
            public byte Dir, Out, Intflags, Portctrl, Pinconfig, Evgenctrl, Ext, ExtLevel, LastIn;
            public byte[] Pinctrl = new byte[8];

            public void Clear()
            {
                Dir = Out = Intflags = Portctrl = Pinconfig = Evgenctrl = LastIn = 0;
                Pinctrl = new byte[8];
            }
        }

        private readonly IMachine machine;
        private readonly Group[] g;
    }

    public class PP_Avr8xVport : IBytePeripheral, IKnownSize
    {
        public PP_Avr8xVport(IMachine machine, int groups = 6)
        {
            this.machine = machine;
            this.groups = groups;
        }

        public long Size => groups * 4;

        public void Reset()
        {
        }

        public byte ReadByte(long offset) => Port?.VportRead((int)(offset / 4), (int)(offset % 4)) ?? 0;

        public void WriteByte(long offset, byte value) => Port?.VportWrite((int)(offset / 4), (int)(offset % 4), value);

        private PP_Avr8xPort Port
        {
            get
            {
                if(port == null && machine.TryGetByName<IPeripheral>("sysbus.port", out var p)) port = p as PP_Avr8xPort;
                return port;
            }
        }

        private readonly IMachine machine;
        private readonly int groups;
        private PP_Avr8xPort port;
    }
}
