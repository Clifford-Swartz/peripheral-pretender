//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The PIC18 system on chip for Renode, as pp-qemu has it (hw/pic18/
// pic18_soc.c, pic18_periph.c): data memory's SFR file with the models
// that hook it, on PP_Pic18Cpu. Facts from the PIC18F27/47/57Q43 data
// sheet (DS40002147H) as pp-qemu cites them per model, and the PIC18F47Q10
// one (DS40002043F) for the legacy core. tools/pp_renode/pic18.py writes
// the platform from the chip's devices/<chip>.json.
//
// PP_Pic18Soc, at data address 0 (0x800000 on the bus), the whole data
// space but the GPRs:
// - the SFRs of @table ("sfr addr name por mclr keep impl wmask", from the
//   .PIC): unimplemented locations read 0 (9.4); a write keeps the
//   writable bits; one no model hooks is logged as not modelled (the
//   backlog); the core registers are the CPU's (CoreRead/CoreWrite); the
//   GPRs (ramBase..ramEnd) are read through their RAM at 0xC00000, for
//   debuggers and tools (the CPU goes there itself);
// - interrupts ("irq vector name pir bit pie bit ipr bit"): the vectored
//   interrupt controller (11: IVTBASE, MVECEN, natural order and user
//   priority, IVTLOCK, INTCON1.STAT, the shadow registers) or, on the
//   legacy core, the high/low priority interrupts (DS40002043F 15);
// - the oscillator (12: RSTOSC, NOSC/NDIV, OSCFRQ; a switch completes at
//   once): the CPU runs Fosc/4 (PerformanceInMips, whole MIPS);
// - resets (14: PCON0), PPS and its lock (21.5);
// - I/O ports (19), the UART TX outputs through PPS (21.3);
// - the UARTs of the K42/Q-series and the EUSARTs of the Q10 in their
//   asynchronous 8-bit modes (34; DS40002043F 29): a one-character buffer
//   ahead of the shift register, each character 10 bit times; a two-
//   character receive FIFO. The board's virtual COM port is wired to pads
//   (@vcomTx, @vcomRx): a UART reaches it when PPS routes its TX there (and
//   its RX input from the other); this peripheral is that port (IUART);
// - Timer0 (24): 8-bit with the TMR0H period or 16-bit, Fosc/4, HFINTOSC,
//   LFINTOSC, MFINTOSC and SOSC clocks, the prescaler and postscaler.
//
// The configuration bytes (XINST, STVREN, MVECEN, RSTOSC, CSWEN, PPS1WAY)
// are read from program memory at the CPU's first run (its PowerOn) and at
// every reset after it.
//
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.UART;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pic18Soc : IBytePeripheral, IKnownSize, IUART
    {
        public PP_Pic18Soc(IMachine machine, PP_Pic18Cpu cpu, string table, long size = 0x4000,
                           uint ramBase = 0, uint ramEnd = 0, string uartTxPps = "", string eusartTxPps = "",
                           uint lfintoscHz = 31000, uint mfintoscHz = 500000, uint xoscHz = 0, uint soscHz = 0,
                           string vcomTx = "", string vcomRx = "", string led0 = "", bool led0High = false,
                           string sw0 = "", bool sw0Pullup = false)
        {
            this.machine = machine;
            this.cpu = cpu;
            this.size = size;
            this.ramBase = ramBase;
            this.ramEnd = ramEnd;
            this.lfintoscHz = lfintoscHz;
            this.mfintoscHz = mfintoscHz;
            this.xoscHz = xoscHz;
            this.soscHz = soscHz;
            vcomTxPad = PadNumber(vcomTx);
            vcomRxPad = PadNumber(vcomRx);
            sfr = new byte[size];
            hooks = new Hook[size];
            accHi = (int)cpu.AccessSfr;    // the layout is the CPU's, fixed
            index = new int[size];
            for(var i = 0; i < size; i++) index[i] = -1;
            Load(table);
            uartTxCodes = Codes(uartTxPps);
            eusartTxCodes = Codes(eusartTxPps);

            InitInterrupts();
            InitClockAndResets();
            InitPorts();
            InitUarts();
            InitTmr0();

            // The kit: an LED from VCC pulls its pad high while nothing
            // drives it; the switch's pull-up
            var led = PadNumber(led0);
            if(led >= 0 && !led0High) DrivePadNumber(led, 1);
            sw0Pad = PadNumber(sw0);
            this.sw0Pullup = sw0Pullup;
            UpdateSw0();

            cpu.IrqResolve = Resolve;
            cpu.IrqTaken += Taken;
            cpu.Retfie += OnRetfie;
            cpu.ResetRequested += OnResetRequested;
            cpu.PowerOn += () => ResetHold(true);
            PorValues();
        }

        public long Size => size;

        // -- the bus -----------------------------------------------------------

        public byte ReadByte(long offset)
        {
            var addr = (int)offset;
            if(addr < 0 || addr >= size) return 0;
            var core = CoreReg(addr);
            if(core >= 0) return cpu.CoreRead(core);
            if(addr >= ramBase && addr < ramEnd) return machine.SystemBus.ReadByte(OffsetRam + (ulong)addr);
            if(index[addr] < 0) return 0;               // unimplemented: 0 (9.4)
            var h = hooks[addr];
            if(h != null && h.Read != null) return h.Read(addr);
            return sfr[addr];
        }

        public void WriteByte(long offset, byte value)
        {
            var addr = (int)offset;
            if(addr < 0 || addr >= size) return;
            var core = CoreReg(addr);
            if(core >= 0)
            {
                cpu.CoreWrite(core, value);
                return;
            }
            if(addr >= ramBase && addr < ramEnd)
            {
                machine.SystemBus.WriteByte(OffsetRam + (ulong)addr, value);
                return;
            }
            if(index[addr] < 0) return;
            var r = regs[index[addr]];
            var old = sfr[addr];
            sfr[addr] = (byte)((old & ~r.Wmask) | (value & r.Wmask));
            var h = hooks[addr];
            if(h != null && h.Write != null)
            {
                h.Write(addr, sfr[addr], old);
                return;
            }
            logged.TryGetValue(addr, out var n);
            if(n < LogWrites)
            {
                this.Log(LogLevel.Warning, "sfr.{0}: write 0x{1:X2} (not modelled)", r.Name, value);
            }
            else if(n == LogWrites)
            {
                this.Log(LogLevel.Warning, "sfr.{0}: further writes not logged", r.Name);
            }
            logged[addr] = n + 1;
        }

        public void Reset()
        {
            if(porDone) ResetHold(false);
        }

        // -- the virtual COM port (IUART) --------------------------------------

        public event Action<byte> CharReceived;

        public void WriteChar(byte value)
        {
            inject.Enqueue(value);
            DrainVcom();
        }

        public uint BaudRate => 115200;

        public Bits StopBits => Bits.One;

        public Parity ParityBit => Parity.None;

        // Virtual time (s) of every '\n' sent on the virtual COM port
        public string LineEnds => string.Join(",", lineEnds.Select(t => (t / 1e9).ToString("F6", CultureInfo.InvariantCulture)));

        // -- tools ---------------------------------------------------------------

        // The SFR's address by name, -1 if the chip has none
        public int SfrAddress(string name) => byName.TryGetValue(name, out var a) ? a : -1;

        // Every pad of group @group (0: PORTA), as driven or pulled
        public byte PadLevels(int group) => group < portGroups ? Pads(group) : (byte)0;

        // A level on pad @pad ("RB4") from outside, -1 to release it
        public void DrivePad(string pad, int level)
        {
            var n = PadNumber(pad);
            if(n >= 0) DrivePadNumber(n, level);
        }

        // The bench's port interface (tools/pp_renode/session.py, as
        // PP_Port's): @pin is group * 32 + bit ("RB4" 36)
        public void Drive(int pin, int level)
        {
            int g = pin / 32, b = pin % 32;
            if(g < portGroups && b < Pins) DrivePadNumber(g * Pins + b, level);
        }

        // "DRIVEN PADS PULLS" per group, hex: the pads the chip drives,
        // every pad's level, the weak pull-ups (WPUx)
        public string State()
        {
            var sb = new System.Text.StringBuilder();
            for(var g = 0; g < portGroups; g++)
            {
                sb.AppendFormat("{0:X8} {1:X8} {2:X8}\n", Driven(g), Pads(g), Reg(wpu[g]));
            }
            return sb.ToString();
        }

        public bool Sw0Pressed
        {
            get => sw0Pressed;
            set
            {
                sw0Pressed = value;
                UpdateSw0();
            }
        }

        public ulong FoscHz => fosc;

        // =====================================================================

        private const int LogWrites = 8;
        private const ulong OffsetRam = 0xC00000;

        private class Sfr
        {
            public int Addr;
            public string Name;
            public byte Por, Mclr, Keep, Impl, Wmask;
        }

        private class Irq
        {
            public int Vector;
            public string Name;
            public int Pir, PirBit, Pie, PieBit, Ipr, IprBit;
        }

        private class ConfigField
        {
            public uint Addr;
            public int Shift, Width;
        }

        private class Hook
        {
            public Func<int, byte> Read;
            public Action<int, byte, byte> Write;     // address, stored value, old value
        }

        private static uint Num(string s) =>
            s.StartsWith("0x") ? uint.Parse(s.Substring(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture)
                               : uint.Parse(s, CultureInfo.InvariantCulture);

        private static byte[] Codes(string list) =>
            (list ?? "").Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries).Select(x => (byte)Num(x.Trim())).ToArray();

        private void Load(string table)
        {
            foreach(var raw in File.ReadAllLines(table))
            {
                var f = raw.Split(new[] { ' ', '\t' }, StringSplitOptions.RemoveEmptyEntries);
                if(f.Length == 0 || f[0].StartsWith("#")) continue;
                switch(f[0])
                {
                case "sfr":
                    var r = new Sfr { Addr = (int)Num(f[1]), Name = f[2], Por = (byte)Num(f[3]), Mclr = (byte)Num(f[4]),
                                      Keep = (byte)Num(f[5]), Impl = (byte)Num(f[6]), Wmask = (byte)Num(f[7]) };
                    if(r.Addr >= size) break;
                    index[r.Addr] = regs.Count;
                    regs.Add(r);
                    byName[r.Name] = r.Addr;
                    break;
                case "irq":
                    irqs.Add(new Irq { Vector = (int)Num(f[1]), Name = f[2], Pir = (int)Num(f[3]), PirBit = (int)Num(f[4]),
                                       Pie = (int)Num(f[5]), PieBit = (int)Num(f[6]), Ipr = (int)Num(f[7]),
                                       IprBit = (int)Num(f[8]) });
                    break;
                case "cfg":
                    config[f[2]] = new ConfigField { Addr = Num(f[1]), Shift = (int)Num(f[3]), Width = (int)Num(f[4]) };
                    break;
                }
            }
        }

        private int Addr(string name) => byName.TryGetValue(name, out var a) ? a : -1;

        private int Addr0(string name) => Math.Max(Addr(name), 0);

        private void HookSfr(int addr, Func<int, byte> read, Action<int, byte, byte> write)
        {
            if(addr >= 0 && addr < size) hooks[addr] = new Hook { Read = read, Write = write };
        }

        private void HookSfr(string name, Func<int, byte> read, Action<int, byte, byte> write) =>
            HookSfr(Addr(name), read, write);

        private int CoreReg(int addr)
        {
            var off = addr - accHi;
            if(off >= 0xD8 && off <= 0xFF && !(off >= 0xF0 && off <= 0xF2)) return off;
            return -1;
        }

        private byte Reg(int a) => a > 0 ? sfr[a] : (byte)0;

        // A configuration field by name, from program memory; -1 if none
        private int ConfigField_(string name)
        {
            if(!config.TryGetValue(name, out var f)) return -1;
            var b = machine.SystemBus.ReadByte(f.Addr);
            return (b >> f.Shift) & ((1 << f.Width) - 1);
        }

        private long NowNs()
        {
            if(machine.SystemBus.TryGetCurrentCPU(out var c) && c is TranslationCPU t)
            {
                t.SyncTime();
            }
            return (long)machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;
        }

        // -- resets (14) -------------------------------------------------------

        private const byte Pcon0Stkovf = 0x80, Pcon0Stkunf = 0x40, Pcon0Rmclr = 0x08, Pcon0Ri = 0x04;

        private void PorValues()
        {
            foreach(var r in regs) sfr[r.Addr] = r.Por;
        }

        private void OnResetRequested(int cause)
        {
            resetPending = true;
            resetCause = cause;
            machine.RequestReset();
        }

        // pp-qemu's pic18_soc_reset_hold(): @por the first, power-on reset
        private void ResetHold(bool por)
        {
            var xinst = ConfigField_("XINST");
            var stvren = ConfigField_("STVREN");
            // XINST = 1 leaves the extended instruction set off (8.5)
            cpu.Xinst = xinst == 0;
            cpu.Stvren = stvren != 0;
            mvecen = ConfigField_("MVECEN") != 0;

            foreach(var r in regs)
            {
                sfr[r.Addr] = por ? r.Por : (byte)((sfr[r.Addr] & r.Keep) | (r.Mclr & ~r.Keep));
            }
            ivtlockSeq = 0;
            ppslockSeq = 0;
            if(por)
            {
                cpu.StackOverflow = cpu.StackUnderflow = false;
                cpu.TimeOut = cpu.PowerDown = true;
            }
            else if(aPcon0 > 0)
            {
                if(!resetPending) sfr[aPcon0] &= unchecked((byte)~Pcon0Rmclr);    // MCLR: the reset button
                else if(resetCause == PP_Pic18Cpu.ResetInstruction) sfr[aPcon0] &= unchecked((byte)~Pcon0Ri);
                else if(resetCause == PP_Pic18Cpu.ResetStackOverflow) cpu.StackOverflow = true;
                else cpu.StackUnderflow = true;
            }
            resetPending = false;
            porDone = true;

            OscReset();
            foreach(var u in uarts) UartReset(u);
            Tmr0Reset();
            PortUpdate();
            IrqUpdate();
        }

        private byte Pcon0Read(int a) =>
            (byte)((sfr[a] & 0x3F) | (cpu.StackOverflow ? Pcon0Stkovf : 0) | (cpu.StackUnderflow ? Pcon0Stkunf : 0));

        private void Pcon0Write(int a, byte v, byte old)
        {
            cpu.StackOverflow = (v & Pcon0Stkovf) != 0;
            cpu.StackUnderflow = (v & Pcon0Stkunf) != 0;
        }

        // -- interrupts (11; DS40002043F 15) -----------------------------------

        private const byte Gie = 0x80, Giel = 0x40, Ipen = 0x20;

        private void InitInterrupts()
        {
            Action<int, byte, byte> update = (a, v, o) => IrqUpdate();
            vectored = cpu.Vectored;
            foreach(var r in regs)
            {
                if(r.Name.StartsWith("PIR") || r.Name.StartsWith("PIE") || r.Name.StartsWith("IPR"))
                {
                    HookSfr(r.Addr, null, update);
                }
            }
            if(vectored)
            {
                aIntcon0 = Addr("INTCON0");
                aIvtbase = Addr("IVTBASEL");
                aIvtad = Addr("IVTADL");
                aIvtlock = Addr("IVTLOCK");
                aShadcon = Addr0("SHADCON");
                HookSfr("INTCON0", null, update);
                HookSfr("INTCON1", a => (byte)(cpu.Stat << 6), null);
                HookSfr("IVTLOCK", null, IvtlockWrite);
                foreach(var n in new[] { "IVTBASEL", "IVTBASEH", "IVTBASEU" }) HookSfr(n, null, IvtbaseWrite);
                foreach(var n in new[] { "IVTADL", "IVTADH", "IVTADU", "SHADCON" }) HookSfr(n, null, Ignore);
                for(var i = 0; i < ShadNames.Length; i++)
                {
                    var reg = i;
                    HookSfr(ShadNames[i], a => cpu.ShadowRead(Shadlo(), reg), (a, v, o) => cpu.ShadowWrite(Shadlo(), reg, v));
                }
                HookSfr("STATUS_CSHAD", a => (byte)cpu.CallShadowStatus, (a, v, o) => cpu.CallShadowStatus = (uint)(v & 0x1F));
                HookSfr("WREG_CSHAD", a => (byte)cpu.CallShadowWreg, (a, v, o) => cpu.CallShadowWreg = v);
                HookSfr("BSR_CSHAD", a => (byte)cpu.CallShadowBsr, (a, v, o) => cpu.CallShadowBsr = v);
            }
            else
            {
                aIntcon0 = Addr0("INTCON");
                aPir0 = Addr0("PIR0");
                HookSfr("INTCON", null, update);
            }
        }

        private static readonly string[] ShadNames = {
            "STATUS_SHAD", "WREG_SHAD", "BSR_SHAD", "PCLATH_SHAD", "PCLATU_SHAD", "FSR0L_SHAD", "FSR0H_SHAD",
            "FSR1L_SHAD", "FSR1H_SHAD", "FSR2L_SHAD", "FSR2H_SHAD", "PRODL_SHAD", "PRODH_SHAD",
        };

        private int Shadlo() => aShadcon > 0 ? sfr[aShadcon] & 1 : 0;

        private bool Active(Irq q) => ((sfr[q.Pir] >> q.PirBit) & 1) != 0 && ((sfr[q.Pie] >> q.PieBit) & 1) != 0;

        public void SetIrqFlag(int irq, bool level)
        {
            if(irq < 0) return;
            var q = irqs[irq];
            sfr[q.Pir] = (byte)(level ? sfr[q.Pir] | (1 << q.PirBit) : sfr[q.Pir] & ~(1 << q.PirBit));
            IrqUpdate();
        }

        private int IrqIndex(string name) => irqs.FindIndex(q => q.Name == name);

        private void IrqUpdate()
        {
            var pending = false;
            for(var i = 0; i < irqs.Count && !pending; i++) pending = Active(irqs[i]);
            if(pending != line)
            {
                line = pending;
                cpu.OnGPIO(0, pending);
            }
            if(pending)
            {
                // GIE or a priority may have changed with the line high
                cpu.IrqRecheck();
            }
        }

        private static uint Take(int prio, int vector, uint addr) =>
            (addr & 0x1FFFFF) | ((uint)prio << 21) | ((uint)(vector & 0xFF) << 23);

        private uint Resolve(int stat)
        {
            return vectored ? VicResolve(stat) : LegacyResolve(stat);
        }

        // Which interrupt to take (11.4): a user priority (IPRx, when IPEN)
        // first, then the natural order of the vector numbers. A high
        // priority interrupt preempts a low priority handler; nothing
        // preempts a high one.
        private uint VicResolve(int stat)
        {
            var intcon0 = sfr[aIntcon0];
            var ipen = (intcon0 & Ipen) != 0;
            Irq high = null, low = null;
            int prio;

            if((intcon0 & Gie) == 0 || stat == 2 || stat == 3) return 0;
            foreach(var q in irqs)
            {
                if(!Active(q)) continue;
                var hp = !ipen || q.Ipr == 0 || ((sfr[q.Ipr] >> q.IprBit) & 1) != 0;
                if(hp && high == null) high = q;
                else if(!hp && low == null) low = q;
            }
            Irq t;
            if(high != null)
            {
                t = high;
                prio = 2;
            }
            else if(low != null && stat == 0 && (intcon0 & Giel) != 0)
            {
                t = low;
                prio = 1;
            }
            else
            {
                return 0;
            }
            var b = (uint)(sfr[aIvtbase] | (sfr[aIvtbase + 1] << 8) | (sfr[aIvtbase + 2] << 16));
            uint addr;
            if(mvecen)
            {
                // The table entry is the handler address >> 2 (11.3.2)
                var entry = b + 2 * (uint)t.Vector;
                addr = (uint)machine.SystemBus.ReadWord(entry) << 2;
                sfr[aIvtad] = (byte)entry;
                sfr[aIvtad + 1] = (byte)(entry >> 8);
                sfr[aIvtad + 2] = (byte)((entry >> 16) & 0x1F);
            }
            else
            {
                // High at IVTBASE, low eight words later (11.3.3)
                addr = b + (prio == 1 ? 0x10u : 0);
            }
            return Take(prio, t.Vector, addr);
        }

        // The legacy high/low priority interrupts (PIC18F27/47Q10,
        // DS40002043F chapter 15): with IPEN = 0 everything vectors to 0x08,
        // GIE enables all and PEIE the peripherals (every PIRx but PIR0);
        // with IPEN = 1 GIEH enables the high priority sources (IPRx = 1,
        // vector 0x08) and GIEH with GIEL the low ones (0x18). Taking an
        // interrupt clears GIE/GIEH (GIEL for a low one); RETFIE sets it
        // again. WREG keeps its value.
        private uint LegacyResolve(int stat)
        {
            var intcon = sfr[aIntcon0];
            var ipen = (intcon & Ipen) != 0;
            var gieh = (intcon & Gie) != 0;
            var giel = (intcon & Giel) != 0;
            Irq low = null;

            if(!gieh) return 0;
            foreach(var q in irqs)
            {
                if(!Active(q)) continue;
                bool hp;
                if(!ipen)
                {
                    if(q.Pir != aPir0 && !giel) continue;       // a peripheral needs PEIE
                    hp = true;
                }
                else
                {
                    hp = q.Ipr == 0 || ((sfr[q.Ipr] >> q.IprBit) & 1) != 0;
                }
                if(hp) return Take(2, q.Vector, 0x08);
                if(low == null && giel) low = q;
            }
            return low != null ? Take(1, low.Vector, 0x18) : 0;
        }

        private void Taken(int prio, int vector)
        {
            if(vectored) return;
            var ipen = (sfr[aIntcon0] & Ipen) != 0;
            sfr[aIntcon0] &= (byte)~(prio == 1 && ipen ? Giel : Gie);
        }

        private void OnRetfie(int prio)
        {
            if(!vectored)
            {
                var ipen = (sfr[aIntcon0] & Ipen) != 0;
                sfr[aIntcon0] |= (prio == 1 && ipen ? Giel : Gie);
            }
            IrqUpdate();
        }

        // IVTLOCK: 0x55, 0xAA, then IVTLOCKED may change (11.3.4)
        private void IvtlockWrite(int a, byte v, byte old)
        {
            sfr[a] = old;       // the unlock bytes are not stored
            if(ivtlockSeq == 2)
            {
                sfr[a] = (byte)(v & 1);
                ivtlockSeq = 0;
                return;
            }
            ivtlockSeq = ivtlockSeq == 0 && v == 0x55 ? 1 : ivtlockSeq == 1 && v == 0xAA ? 2 : 0;
        }

        private void IvtbaseWrite(int a, byte v, byte old)
        {
            if(aIvtlock > 0 && (sfr[aIvtlock] & 1) != 0) sfr[a] = old;     // locked
        }

        // Writes the model has nothing to do with (read-only bits, tuning)
        private static void Ignore(int a, byte v, byte old)
        {
        }

        // -- clock (12), PPS lock (21.5) ---------------------------------------

        private static readonly uint[] FrqMhz = { 1, 2, 4, 8, 12, 16, 32, 48, 64, 0, 0, 0, 0, 0, 0, 0 };

        private void InitClockAndResets()
        {
            aOsccon1 = Addr("OSCCON1");
            aOsccon2 = Addr("OSCCON2");
            aOscfrq = Addr("OSCFRQ");
            HookSfr("OSCCON1", null, Osccon1Write);
            HookSfr("OSCFRQ", null, (a, v, o) => OscUpdate());
            HookSfr("OSCSTAT", OscstatRead, Ignore);
            HookSfr("OSCCON3", a => (byte)((sfr[a] & 0xC0) | 0x10), Ignore);
            HookSfr("OSCCON2", null, Ignore);
            HookSfr("OSCEN", null, Ignore);
            HookSfr("OSCTUNE", null, Ignore);
            HookSfr("PPSLOCK", null, PpslockWrite);
            foreach(var r in regs)
            {
                if(r.Name.Length > 3 && r.Name.EndsWith("PPS")) HookSfr(r.Addr, null, PpsWrite);
            }
            aPpslock = Addr0("PPSLOCK");
            aPcon0 = Addr0("PCON0");
            if(aPcon0 > 0) HookSfr(aPcon0, Pcon0Read, Pcon0Write);
        }

        private void OscUpdate()
        {
            if(aOsccon2 < 0 || aOscfrq < 0) return;
            var con2 = sfr[aOsccon2];
            var frq = sfr[aOscfrq] & 0xF;
            ulong src;
            switch((con2 >> 4) & 7)
            {
            case 7: src = xoscHz; break;
            case 6: src = FrqMhz[frq] * 1000000UL; break;
            case 5: src = lfintoscHz; break;
            case 4: src = soscHz; break;
            case 2: src = (ulong)xoscHz * 4; break;
            default: src = 0; break;
            }
            fosc = src >> Math.Min(con2 & 0xF, 9);
            // The core runs an instruction cycle in four clocks (7.1)
            cpu.PerformanceInMips = (uint)Math.Max(1UL, fosc / 4 / 1000000);
            ClockChanged();
        }

        private void Osccon1Write(int a, byte v, byte old)
        {
            var nosc = (v >> 4) & 7;
            // A reserved NOSC is ignored, NOSC and NDIV both (12.5.2 note 2)
            if(nosc == 0 || nosc == 1 || nosc == 3 || ConfigField_("CSWEN") == 0)
            {
                sfr[a] = old;
                return;
            }
            sfr[aOsccon2] = (byte)(v & 0x7F);
            OscUpdate();
        }

        // Every enabled oscillator is ready at once
        private byte OscstatRead(int a)
        {
            var v = 0x40 | 0x20 | 0x10 | 0x04 | 0x02;       // HF, MF, LF, ADC, SF
            if(xoscHz != 0) v |= 0x81;
            if(soscHz != 0) v |= 0x08;
            return (byte)v;
        }

        // The reset values of OSCCON1/2 and OSCFRQ come from RSTOSC (Table 12-1)
        private void OscReset()
        {
            if(aOsccon1 < 0 || aOsccon2 < 0 || aOscfrq < 0) return;
            byte con = 0x70, frq = 0x02;
            switch(ConfigField_("RSTOSC"))
            {
            case 6: con = 0x62; break;      // HFINTOSC, 4:1
            case 5: con = 0x50; break;
            case 4: con = 0x40; break;
            case 2: con = 0x20; break;
            case 0:
                con = 0x60;                 // HFINTOSC 64 MHz, 1:1
                frq = 0x08;
                break;
            }
            sfr[aOsccon1] = con;
            sfr[aOsccon2] = con;
            sfr[aOscfrq] = frq;
            OscUpdate();
        }

        private void PpslockWrite(int a, byte v, byte old)
        {
            sfr[a] = old;
            if(ppslockSeq == 2)
            {
                if((old & 1) == 0 || ConfigField_("PPS1WAY") == 0) sfr[a] = (byte)(v & 1);
                ppslockSeq = 0;
                return;
            }
            ppslockSeq = ppslockSeq == 0 && v == 0x55 ? 1 : ppslockSeq == 1 && v == 0xAA ? 2 : 0;
        }

        private void PpsWrite(int a, byte v, byte old)
        {
            if(aPpslock > 0 && (sfr[aPpslock] & 1) != 0) sfr[a] = old;
            PortUpdate();
        }

        // -- I/O ports (19) ----------------------------------------------------

        private const int Ports = 6, Pins = 8;

        private void InitPorts()
        {
            for(var pad = 0; pad < Ports * Pins; pad++)
            {
                pps[pad] = Addr0($"R{(char)('A' + pad / 8)}{pad % 8}PPS");
            }
            string[] names = { "LAT", "TRIS", "ANSEL", "WPU", "ODCON", "SLRCON", "INLVL" };
            for(var g = 0; g < Ports; g++)
            {
                var a = Addr($"PORT{(char)('A' + g)}");
                if(a < 0) continue;
                portGroups = g + 1;
                port[g] = a;
                HookSfr(a, PortRead, PortWrite);
                for(var r = 0; r < names.Length; r++)
                {
                    var ra = Addr($"{names[r]}{(char)('A' + g)}");
                    if(ra < 0) continue;
                    HookSfr(ra, null, (x, v, o) => PortUpdate());
                    switch(r)
                    {
                    case 0: lat[g] = ra; break;
                    case 1: tris[g] = ra; break;
                    case 2: ansel[g] = ra; break;
                    case 3: wpu[g] = ra; break;
                    case 4: odcon[g] = ra; break;
                    }
                }
            }
        }

        // Pads of group @g a peripheral output drives through PPS
        private void PortPeriph(int g, out byte mask, out byte level)
        {
            mask = level = 0;
            foreach(var u in uarts)
            {
                if(u.TxCode == 0) continue;
                for(var pad = g * 8; pad < g * 8 + 8; pad++)
                {
                    var a = pps[pad];
                    if(a > 0 && sfr[a] == u.TxCode && UartTxOn(u))
                    {
                        // An idle transmitter holds TX at its idle level
                        mask |= (byte)(1 << (pad % 8));
                        if(UartIdleLevel(u)) level |= (byte)(1 << (pad % 8));
                    }
                }
            }
        }

        private byte Pads(int g)
        {
            byte trisv = Reg(tris[g]), latv = Reg(lat[g]), od = Reg(odcon[g]), wpuv = Reg(wpu[g]);
            PortPeriph(g, out var pmask, out var plevel);
            var outv = (latv & ~pmask) | (plevel & pmask);
            var drive = ~trisv | pmask;
            drive &= ~(od & outv);                 // open drain: a 1 does not drive
            var ext = extMask[g] & ~drive;
            return (byte)((outv & drive) | (extLevel[g] & ext) | (wpuv & ~drive & ~ext));
        }

        // The pads the chip drives in group @g (pp-qemu's pic18_port_driven())
        private byte Driven(int g)
        {
            byte trisv = Reg(tris[g]), latv = Reg(lat[g]), od = Reg(odcon[g]);
            PortPeriph(g, out var pmask, out var plevel);
            var outv = (latv & ~pmask) | (plevel & pmask);
            return (byte)((~trisv | pmask) & ~(od & outv));
        }

        private byte PortRead(int a)
        {
            for(var g = 0; g < portGroups; g++)
            {
                if(port[g] == a) return (byte)(Pads(g) & ~Reg(ansel[g]));
            }
            return 0;
        }

        // A PORTx write goes to LATx (19.2)
        private void PortWrite(int a, byte v, byte old)
        {
            for(var g = 0; g < portGroups; g++)
            {
                if(port[g] == a && lat[g] > 0) sfr[lat[g]] = v;
            }
            PortUpdate();
        }

        private void PortUpdate()
        {
            for(var g = 0; g < portGroups; g++) padCache[g] = Pads(g);
        }

        private void DrivePadNumber(int pad, int level)
        {
            var g = pad / 8;
            var bit = (byte)(1 << (pad % 8));
            if(level < 0)
            {
                extMask[g] &= (byte)~bit;
            }
            else
            {
                extMask[g] |= bit;
                extLevel[g] = (byte)(level != 0 ? extLevel[g] | bit : extLevel[g] & ~bit);
            }
            PortUpdate();
        }

        private void UpdateSw0()
        {
            if(sw0Pad >= 0) DrivePadNumber(sw0Pad, sw0Pressed ? 0 : sw0Pullup ? 1 : -1);
        }

        public static int PadNumber(string name)
        {
            if(string.IsNullOrEmpty(name) || name.Length < 3 || (name[0] != 'R' && name[0] != 'P') ||
               name[1] < 'A' || name[1] >= 'A' + Ports)
            {
                return -1;
            }
            if(!int.TryParse(name.Substring(2), out var bit) || bit < 0 || bit >= Pins) return -1;
            return (name[1] - 'A') * Pins + bit;
        }

        // -- UART and EUSART (34; DS40002043F 29) ------------------------------

        private class Uart
        {
            public int Index;
            public bool Eusart;
            public byte TxCode;
            public int Con0, Con1, Con2, Brgl, Brgh, Fifo, Uir, Errir, Errie, Rxb, Txb, Rxpps;
            public int IrqRx = -1, IrqTx = -1, IrqE = -1;
            public bool TsrBusy, TxbFull;
            public byte TxbValue;
            public readonly byte[] RxFifo = new byte[2];
            public int RxCount;
            public Timer Timer;
        }

        private const byte Ucon0Txen = 0x20, Ucon0Rxen = 0x10, Ucon0Brgs = 0x80, Ucon1On = 0x80, Ucon2Txpol = 0x04;
        private const byte UfifoTxwre = 0x80, UfifoTxbe = 0x20, UfifoTxbf = 0x10, UfifoRxidl = 0x08,
                           UfifoRxbe = 0x02, UfifoRxbf = 0x01;
        private const byte UerrTxmtif = 0x80, UerrRxfoif = 0x02;
        private const byte TxstaTxen = 0x20, TxstaBrgh = 0x04, TxstaTrmt = 0x02;
        private const byte RcstaSpen = 0x80, RcstaCren = 0x10, RcstaOerr = 0x02;
        private const byte BaudconSckp = 0x10, BaudconBrg16 = 0x08;

        private void InitUarts()
        {
            for(var n = 1; n <= 5; n++)
            {
                if(Addr($"U{n}CON0") < 0) continue;
                var u = new Uart {
                    Index = n, TxCode = n - 1 < uartTxCodes.Length ? uartTxCodes[n - 1] : (byte)0,
                    Con0 = Addr0($"U{n}CON0"), Con1 = Addr0($"U{n}CON1"), Con2 = Addr0($"U{n}CON2"),
                    Brgl = Addr0($"U{n}BRGL"), Brgh = Addr0($"U{n}BRGH"), Fifo = Addr0($"U{n}FIFO"),
                    Uir = Addr0($"U{n}UIR"), Errir = Addr0($"U{n}ERRIR"), Errie = Addr0($"U{n}ERRIE"),
                    Rxb = Addr0($"U{n}RXB"), Txb = Addr0($"U{n}TXB"), Rxpps = Addr0($"U{n}RXPPS"),
                    IrqRx = IrqIndex($"U{n}RX"), IrqTx = IrqIndex($"U{n}TX"), IrqE = IrqIndex($"U{n}E"),
                };
                uarts.Add(u);
            }
            for(var n = 1; n <= 2; n++)
            {
                if(Addr($"TX{n}REG") < 0) continue;
                var u = new Uart {
                    Index = n, Eusart = true, TxCode = n - 1 < eusartTxCodes.Length ? eusartTxCodes[n - 1] : (byte)0,
                    Con0 = Addr0($"TX{n}STA"), Con1 = Addr0($"RC{n}STA"), Con2 = Addr0($"BAUD{n}CON"),
                    Brgl = Addr0($"SP{n}BRGL"), Brgh = Addr0($"SP{n}BRGH"), Rxb = Addr0($"RC{n}REG"),
                    Txb = Addr0($"TX{n}REG"), Rxpps = Addr0($"RX{n}PPS"),
                    IrqTx = IrqIndex($"TX{n}"), IrqRx = IrqIndex($"RC{n}"),
                };
                if(n == 1 && u.IrqTx < 0)
                {
                    u.IrqTx = IrqIndex("TX");
                    u.IrqRx = IrqIndex("RC");
                }
                uarts.Add(u);
            }
            foreach(var u in uarts)
            {
                var x = u;
                u.Timer = new Timer(this, $"uart{u.Index}", () => UartTxDone(x));
                HookSfr(u.Txb, null, (a, v, o) => UartTxbWrite(x, v));
                HookSfr(u.Rxb, a => UartRxbRead(x), null);
                foreach(var a in new[] { u.Con0, u.Con1, u.Con2, u.Brgl, u.Brgh })
                {
                    HookSfr(a, null, (ad, v, o) => UartCtrlWrite(x, ad, v));
                }
                if(!u.Eusart)
                {
                    HookSfr(u.Fifo, null, (a, v, o) => UartFifoWrite(x, v));
                    foreach(var a in new[] { u.Errir, u.Errie, u.Uir }) HookSfr(a, null, (ad, v, o) => UartFlags(x));
                }
            }
        }

        private bool UartTxOn(Uart u) => u.Eusart
            ? (sfr[u.Con1] & RcstaSpen) != 0 && (sfr[u.Con0] & TxstaTxen) != 0
            : (sfr[u.Con1] & Ucon1On) != 0 && (sfr[u.Con0] & Ucon0Txen) != 0;

        private bool UartRxOn(Uart u) => u.Eusart
            ? (sfr[u.Con1] & RcstaSpen) != 0 && (sfr[u.Con1] & RcstaCren) != 0
            : (sfr[u.Con1] & Ucon1On) != 0 && (sfr[u.Con0] & Ucon0Rxen) != 0;

        // TX idles high unless inverted (TXPOL, SCKP)
        private bool UartIdleLevel(Uart u) => u.Eusart ? (sfr[u.Con2] & BaudconSckp) == 0 : (sfr[u.Con2] & Ucon2Txpol) == 0;

        // A character's time on the wire: start, eight data bits, stop
        private long UartCharNs(Uart u)
        {
            if(fosc == 0) return 0;
            var brg = (uint)(sfr[u.Brgl] | (sfr[u.Brgh] << 8));
            uint div;
            if(u.Eusart)
            {
                var brgh = (sfr[u.Con0] & TxstaBrgh) != 0;
                var brg16 = (sfr[u.Con2] & BaudconBrg16) != 0;
                div = brgh && brg16 ? 4u : brgh || brg16 ? 16u : 64u;
                if(!brg16) brg &= 0xFF;
            }
            else
            {
                div = (sfr[u.Con0] & Ucon0Brgs) != 0 ? 4u : 16u;
            }
            return (long)(10m * div * (brg + 1) * 1000000000m / fosc);
        }

        private void UartFlags(Uart u)
        {
            if(u.Eusart)
            {
                sfr[u.Con0] = (byte)((sfr[u.Con0] & ~TxstaTrmt) | (u.TsrBusy ? 0 : TxstaTrmt));
            }
            else
            {
                var err = (byte)((sfr[u.Errir] & ~UerrTxmtif) | (u.TsrBusy ? 0 : UerrTxmtif));
                sfr[u.Errir] = err;
                var fifo = sfr[u.Fifo] & ~(UfifoTxbe | UfifoTxbf | UfifoRxbe | UfifoRxbf);
                fifo |= u.TxbFull ? UfifoTxbf : UfifoTxbe;
                fifo |= u.RxCount != 0 ? 0 : UfifoRxbe;
                fifo |= u.RxCount == 2 ? UfifoRxbf : 0;
                fifo |= UfifoRxidl;
                sfr[u.Fifo] = (byte)fifo;
                SetIrqFlag(u.IrqE, (err & sfr[u.Errie]) != 0);
            }
            SetIrqFlag(u.IrqTx, UartTxOn(u) && !u.TxbFull);
            SetIrqFlag(u.IrqRx, UartRxOn(u) && u.RxCount > 0);
        }

        // The pad @pad selects this UART's TX through PPS
        private bool UartRouted(Uart u, int pad) => pad >= 0 && pps[pad] > 0 && u.TxCode != 0 && sfr[pps[pad]] == u.TxCode;

        private void UartShift(Uart u, byte c)
        {
            if(UartRouted(u, vcomTxPad))
            {
                if(c == (byte)'\n') lineEnds.Add(NowNs());
                CharReceived?.Invoke(c);
            }
            u.TsrBusy = true;
            u.Timer.Mod(NowNs() + UartCharNs(u));
        }

        private void UartTxDone(Uart u)
        {
            u.TsrBusy = false;
            if(u.TxbFull && UartTxOn(u))
            {
                u.TxbFull = false;
                UartShift(u, u.TxbValue);
            }
            UartFlags(u);
        }

        private void UartTxbWrite(Uart u, byte v)
        {
            if(u.TxbFull)
            {
                if(!u.Eusart) sfr[u.Fifo] |= UfifoTxwre;
            }
            else if(!UartTxOn(u) || u.TsrBusy)
            {
                u.TxbValue = v;
                u.TxbFull = true;
            }
            else
            {
                UartShift(u, v);
            }
            UartFlags(u);
        }

        private byte UartRxbRead(Uart u)
        {
            byte c = 0;
            if(u.RxCount > 0)
            {
                c = u.RxFifo[0];
                u.RxFifo[0] = u.RxFifo[1];
                u.RxCount--;
                UartFlags(u);
                DrainVcom();
            }
            return c;
        }

        private void UartCtrlWrite(Uart u, int a, byte v)
        {
            var off = u.Eusart ? (sfr[u.Con1] & RcstaSpen) == 0 : (sfr[u.Con1] & Ucon1On) == 0;
            if(a == u.Con1 && off)
            {
                // Held in reset: the buffers empty
                u.TxbFull = false;
                u.RxCount = 0;
            }
            if(u.Eusart && a == u.Con1 && (v & RcstaCren) == 0)
            {
                sfr[u.Con1] &= unchecked((byte)~RcstaOerr);     // clearing CREN clears an overrun (29.1.2.5)
            }
            if(a == u.Con0 || a == u.Con1)
            {
                if(u.TxbFull && !u.TsrBusy && UartTxOn(u))
                {
                    u.TxbFull = false;
                    UartShift(u, u.TxbValue);
                }
                PortUpdate();
            }
            UartFlags(u);
            DrainVcom();
        }

        // UxFIFO: setting TXBE or RXBE empties that buffer (34.20.7)
        private void UartFifoWrite(Uart u, byte v)
        {
            if((v & UfifoTxbe) != 0) u.TxbFull = false;
            if((v & UfifoRxbe) != 0) u.RxCount = 0;
            UartFlags(u);
        }

        private void UartReset(Uart u)
        {
            u.Timer.Del();
            u.TsrBusy = false;
            u.TxbFull = false;
            u.RxCount = 0;
            UartFlags(u);
        }

        // The UART whose RX input PPS takes from the virtual COM port's pad
        private Uart VcomRxUart()
        {
            if(vcomRxPad < 0) return null;
            var code = ((vcomRxPad / 8) << 3) | (vcomRxPad % 8);
            return uarts.FirstOrDefault(u => u.Rxpps > 0 && sfr[u.Rxpps] == code && UartRxOn(u));
        }

        private void DrainVcom()
        {
            var u = VcomRxUart();
            if(u == null) return;
            var any = false;
            while(inject.Count > 0 && u.RxCount < 2)
            {
                u.RxFifo[u.RxCount++] = inject.Dequeue();
                any = true;
            }
            if(any) UartFlags(u);
        }

        // -- Timer0 (24) -------------------------------------------------------

        private const byte T0con0En = 0x80, T0con0Out = 0x20, T0con0Md16 = 0x10;

        private void InitTmr0()
        {
            int l = Addr("TMR0L"), h = Addr("TMR0H"), c0 = Addr("T0CON0"), c1 = Addr("T0CON1");
            tmr0Present = l > 0 && h > 0 && c0 > 0 && c1 > 0;
            if(!tmr0Present) return;
            t0L = l;
            t0H = h;
            t0Con0 = c0;
            t0Con1 = c1;
            t0Irq = IrqIndex("TMR0");
            t0Timer = new Timer(this, "tmr0", Tmr0Event);
            HookSfr(l, Tmr0Read, Tmr0Write);
            HookSfr(h, Tmr0Read, Tmr0Write);
            HookSfr(c0, null, Tmr0Write);
            HookSfr(c1, null, Tmr0Write);
        }

        private ulong Tmr0ClockHz()
        {
            switch(sfr[t0Con1] >> 5)
            {
            case 2: return fosc / 4;
            case 3: return aOscfrq > 0 ? FrqMhz[sfr[aOscfrq] & 0xF] * 1000000UL : 0;
            case 4: return lfintoscHz;
            case 5: return mfintoscHz;
            case 6: return soscHz;
            default: return 0;          // T0CKI pin, CLC1: no edges here
            }
        }

        private bool Tmr0Running() => (sfr[t0Con0] & T0con0En) != 0 && t0Hz != 0;

        // Counts per match (8-bit: TMR0H + 1) or rollover (16-bit)
        private uint Tmr0Span() => (sfr[t0Con0] & T0con0Md16) != 0 ? 0x10000u : sfr[t0H] + 1u;

        private uint Tmr0Now()
        {
            if(!Tmr0Running()) return t0Count;
            var ticks = (ulong)((NowNs() - t0BaseNs) * (decimal)t0Hz / (1000000000m * t0Prescale));
            return (uint)((t0Count + ticks) % Tmr0Span());
        }

        private long Tmr0Ns(ulong n) => (long)(n * t0Prescale * 1000000000m / t0Hz);

        private void Tmr0Schedule()
        {
            var span = Tmr0Span();
            t0Timer.Del();
            if(!Tmr0Running()) return;
            if(t0Count >= span) t0Count %= span;
            t0Timer.Mod(t0BaseNs + Tmr0Ns(span - t0Count));
        }

        // Freeze the count at now, then restart from it with the current setup
        private void Tmr0Resync(bool wasRunning)
        {
            if(wasRunning) t0Count = Tmr0Now();
            t0Hz = Tmr0ClockHz();
            t0Prescale = 1UL << (sfr[t0Con1] & 0xF);
            t0BaseNs = NowNs();
            Tmr0Schedule();
        }

        private void Tmr0Event()
        {
            var outps = (sfr[t0Con0] & 0xF) + 1;
            t0BaseNs += Tmr0Ns(Tmr0Span() - t0Count);
            t0Count = 0;
            if(++t0Postscale >= outps)
            {
                t0Postscale = 0;
                sfr[t0Con0] ^= T0con0Out;
                SetIrqFlag(t0Irq, true);
            }
            Tmr0Schedule();
        }

        private byte Tmr0Read(int a)
        {
            var c = Tmr0Now();
            if(a == t0L)
            {
                // 16-bit mode: reading TMR0L latches the high byte (24.1.2)
                if((sfr[t0Con0] & T0con0Md16) != 0) t0HBuf = (byte)(c >> 8);
                return (byte)c;
            }
            return (sfr[t0Con0] & T0con0Md16) != 0 ? t0HBuf : sfr[t0H];
        }

        private void Tmr0Write(int a, byte v, byte old)
        {
            var md16 = (sfr[t0Con0] & T0con0Md16) != 0;
            var running = Tmr0Running();
            if(a == t0H)
            {
                if(md16)
                {
                    t0HBuf = v;
                    return;
                }
                Tmr0Resync(running);        // 8-bit: the period
                return;
            }
            if(a == t0L)
            {
                // Writing TMR0L clears the prescaler and the postscaler
                t0Count = md16 ? (uint)((t0HBuf << 8) | v) : v;
                t0Postscale = 0;
                Tmr0Resync(false);
                return;
            }
            // T0CON0, T0CON1: the prescaler and postscaler counters clear
            t0Postscale = 0;
            if(running) t0Count = Tmr0Now();
            if(a == t0Con0) sfr[a] = (byte)((sfr[a] & ~T0con0Out) | (old & T0con0Out));
            Tmr0Resync(false);
        }

        private void Tmr0Reset()
        {
            if(!tmr0Present) return;
            t0Timer.Del();
            t0Count = 0;
            t0Postscale = 0;
            t0HBuf = 0;
            t0Hz = 0;
        }

        private void ClockChanged()
        {
            if(tmr0Present && t0Timer != null) Tmr0Resync(Tmr0Running());
        }

        // -- virtual time --------------------------------------------------------

        private sealed class Timer
        {
            public Timer(PP_Pic18Soc owner, string name, Action fire)
            {
                this.owner = owner;
                this.name = name;
                this.fire = fire;
                handler = OnTime;
            }

            public void Mod(long atNs)
            {
                var now = owner.NowNs();
                var delay = (ulong)Math.Max(1, atNs - now);
                armed = true;
                var entry = new ClockEntry(delay, 1000000000, handler, owner, name, true,
                                           Direction.Ascending, WorkMode.OneShot, 1);
                owner.machine.ClockSource.ExchangeClockEntryWith(handler, _ => entry, () => entry);
            }

            public void Del()
            {
                if(!armed) return;
                armed = false;
                owner.machine.ClockSource.TryRemoveClockEntry(handler);
            }

            private void OnTime()
            {
                if(!armed) return;
                armed = false;
                fire();
            }

            private readonly PP_Pic18Soc owner;
            private readonly string name;
            private readonly Action fire;
            private readonly Action handler;
            private bool armed;
        }

        // -- state ---------------------------------------------------------------

        private readonly IMachine machine;
        private readonly PP_Pic18Cpu cpu;
        private readonly long size;
        private readonly uint ramBase, ramEnd;
        private readonly uint lfintoscHz, mfintoscHz, xoscHz, soscHz;
        private readonly byte[] uartTxCodes, eusartTxCodes;
        private readonly int vcomTxPad, vcomRxPad;
        private readonly byte[] sfr;
        private readonly int[] index;
        private readonly List<Sfr> regs = new List<Sfr>();
        private readonly Dictionary<string, int> byName = new Dictionary<string, int>();
        private readonly List<Irq> irqs = new List<Irq>();
        private readonly Dictionary<string, ConfigField> config = new Dictionary<string, ConfigField>();
        private readonly Hook[] hooks;
        private readonly int accHi;
        private readonly Dictionary<int, int> logged = new Dictionary<int, int>();
        private readonly Queue<byte> inject = new Queue<byte>();
        private readonly List<long> lineEnds = new List<long>();

        private bool porDone, resetPending;
        private int resetCause;
        private bool vectored, mvecen, line;
        private int aIntcon0, aIvtbase, aIvtad, aIvtlock, aShadcon, aPir0;
        private int ivtlockSeq, ppslockSeq;
        private int aOsccon1, aOsccon2, aOscfrq, aPpslock, aPcon0;
        private ulong fosc;

        private int portGroups;
        private readonly int[] port = new int[Ports], lat = new int[Ports], tris = new int[Ports],
                               ansel = new int[Ports], wpu = new int[Ports], odcon = new int[Ports];
        private readonly int[] pps = new int[Ports * Pins];
        private readonly byte[] extMask = new byte[Ports], extLevel = new byte[Ports], padCache = new byte[Ports];
        private int sw0Pad = -1;
        private bool sw0Pullup, sw0Pressed;

        private readonly List<Uart> uarts = new List<Uart>();

        private bool tmr0Present;
        private int t0L, t0H, t0Con0, t0Con1, t0Irq = -1;
        private Timer t0Timer;
        private long t0BaseNs;
        private ulong t0Hz, t0Prescale = 1;
        private uint t0Count, t0Postscale;
        private byte t0HBuf;
    }
}
