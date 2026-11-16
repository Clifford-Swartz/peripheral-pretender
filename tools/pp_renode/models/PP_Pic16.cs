//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The enhanced mid-range PIC16 device for Renode, as pp-qemu has it
// (hw/pic16/pic16_soc.c, pic16_periph.c, pic16_port.c, pic16_kit.c), on
// PP_Pic16Cpu (tlib's PIC16 core). Behaviour from the PIC16(L)F18426/46
// data sheet, DS40001985B, as pp-qemu cites it per model; the device's
// facts from its descriptor (devices/<device>.json and profiles/, written
// into a table by tools/pp_renode/pic16.py). Loaded after PP_Pic16Cpu.cs.
//
// - PP_Pic16Soc: the 13-bit data space at 0x10000. GPRs and SFRs share
//   one array with the CPU (PP_Pic16Cpu.SetMemory): the CPU reads and
//   writes GPRs there itself, SFRs come here. An SFR stores what its
//   writable bits take; a model claims it by name (Hook) and sees the
//   write, or gives the value read; an unimplemented bit whose POR value is
//   1 reads 1; an SFR without a model logs its first accesses ("sfr.NAME
//   ... not modelled"). The core registers (x00h-x0Bh of every bank) are
//   the CPU's. Modelled: the stack and shadow registers (STKPTR, TOSL/H,
//   *_SHAD), PIRn/PIEn into the CPU's two inputs (output 0: PIR0 & PIE0,
//   output 1: any other), PCON0's reset flags, the clock (RSTOSC, OSCCON1
//   switching at once, OSCFRQ, OSCSTAT; the CPU runs at Fosc/4 MIPS, whole
//   MIPS, at least 1), NVM (NVMREG reads, the unlock sequence, EEPROM and
//   flash row writes at once, NVMIF), Timer0 (8- and 16-bit, prescaler,
//   postscaler, TMR0IF, T0OUT, in virtual time). PPS and PMD are stored.
//   LoadFirmware reads an XC8 ELF (program addresses in words) or an Intel
//   hex file (bytes) into the flash, the configuration words, the user ID
//   and the EEPROM, then resets as at power-on.
// - PP_Pic16Port (GPIOPort): the ports' registers (PORTx, LATx, TRISx,
//   ANSELx, WPUx, ODCONx, SLRCONx, INLVLx, IOCxP/N/F), the pads with an
//   external driver (Drive) over the pull-ups, IOCIF, a peripheral
//   output PPS routes (SetPeriph); State() for the bench, Stats() (each
//   pad's time driven high and low), the event recorder (Record,
//   Levels, TakeRecords: every pad edge in virtual time) and Probe (the
//   pads a logic analyzer watches). Registered at a bus address the CPU
//   never reaches.
// - PP_Pic16Eusart (UART): asynchronous transmit with pp-qemu's timing
//   (TXnREG ahead of the shift register, ten bit times at Fosc / (64, 16 or
//   4 (SPnBRG + 1)), TXnIF, TRMT), each character to Renode's UART as it
//   starts (TakeSent: with its time); receive into RCnREG with RCnIF. TX
//   drives the pads whose RxyPPS names its code ("pps" lines of the table:
//   the EDC's ppsval) at its idle level, and, while a pad is probed, each
//   frame bit by bit there (pp-qemu's PpWire).
//

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.GPIOPort;
using Antmicro.Renode.Peripherals.UART;
using Antmicro.Renode.Time;
using Antmicro.Renode.Utilities;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // A one-shot event in virtual time (PP_RegBlock's VTimer, standalone)
    public sealed class PP_Pic16Timer
    {
        public PP_Pic16Timer(IMachine machine, IPeripheral owner, string name, Action fire)
        {
            this.machine = machine;
            this.owner = owner;
            this.name = name;
            this.fire = fire;
            handler = OnTime;
        }

        public static long NowNs(IMachine machine)
        {
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu) && cpu is TranslationCPU tcpu)
            {
                tcpu.SyncTime();
            }
            return (long)machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;
        }

        public void Mod(long atNs)
        {
            var now = NowNs(machine);
            var delay = (ulong)Math.Max(1, atNs - now);
            Armed = true;
            At = now + (long)delay;
            var entry = new ClockEntry(delay, 1000000000, handler, owner, name, true,
                                       Direction.Ascending, WorkMode.OneShot, 1);
            machine.ClockSource.ExchangeClockEntryWith(handler, _ => entry, () => entry);
        }

        public void Del()
        {
            if(!Armed) return;
            Armed = false;
            machine.ClockSource.TryRemoveClockEntry(handler);
        }

        public bool Armed { get; private set; }

        // The instant it is set for (while Armed, and in its handler)
        public long At { get; private set; }

        private void OnTime()
        {
            if(!Armed) return;
            Armed = false;
            fire();
        }

        private readonly IMachine machine;
        private readonly IPeripheral owner;
        private readonly string name;
        private readonly Action fire;
        private readonly Action handler;
    }

    [AllowedTranslations(AllowedTranslation.WordToByte | AllowedTranslation.DoubleWordToByte)]
    public class PP_Pic16Soc : IBytePeripheral, IKnownSize, INumberedGPIOOutput
    {
        public PP_Pic16Soc(IMachine machine, string table, long xtalHz = 0)
        {
            this.machine = machine;
            this.xtalHz = xtalHz;
            mem = Marshal.AllocHGlobal(DataSize);
            kind = Marshal.AllocHGlobal(DataSize);
            for(var a = 0; a < DataSize; a++)
            {
                Marshal.WriteByte(mem, a, 0);
                Marshal.WriteByte(kind, a, 0);
            }
            Connections = new Dictionary<int, IGPIO> { { 0, new GPIO() }, { 1, new GPIO() } };
            Load(table);
            Realize();
            // Erased configuration words until the firmware comes: quiet
            loading = true;
            Reset();
            loading = false;
        }

        public long Size => DataSize;

        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        // -- the bus -----------------------------------------------------------

        public byte ReadByte(long offset)
        {
            var addr = (int)(offset & (DataSize - 1));
            EnsureCpu();
            if((addr & 0x7f) < CoreRegs)
            {
                return cpu?.CoreRead((uint)(addr & 0x7f)) ?? 0;
            }
            switch(Kind(addr))
            {
            case MemGpr:
                return Mem(addr);
            case MemSfr:
                var sfr = sfrs[sfrIndex[addr]];
                if(hooks.TryGetValue(addr, out var hook) && hook.Read != null)
                {
                    return (byte)((hook.Read(addr) & sfr.Impl) | (sfr.Por & ~sfr.Impl));
                }
                var val = (byte)(Mem(addr) & ~sfr.Wonly);
                if(hook == null) LogUnmodelled(addr, false, val);
                return val;
            default:
                this.Log(LogLevel.Warning, "read of data address 0x{0:X4}, nothing there", addr);
                return 0;
            }
        }

        public void WriteByte(long offset, byte value)
        {
            var addr = (int)(offset & (DataSize - 1));
            EnsureCpu();
            if((addr & 0x7f) < CoreRegs)
            {
                cpu?.CoreWrite((uint)(addr & 0x7f), value);
                return;
            }
            switch(Kind(addr))
            {
            case MemGpr:
                SetMem(addr, value);
                return;
            case MemSfr:
                var sfr = sfrs[sfrIndex[addr]];
                SetMem(addr, (byte)((Mem(addr) & ~sfr.Wmask) | (value & sfr.Wmask)));
                if(hooks.TryGetValue(addr, out var hook))
                {
                    hook.Write?.Invoke(addr, value);
                }
                else
                {
                    LogUnmodelled(addr, true, value);
                }
                return;
            default:
                this.Log(LogLevel.Warning, "write of 0x{0:X2} to data address 0x{1:X4}, nothing there", value, addr);
                return;
            }
        }

        // -- reset -------------------------------------------------------------

        public void Reset()
        {
            var pcon = SfrAddr("PCON0");
            var pconVal = pcon >= 0 ? Mem(pcon) : (byte)0;

            // Last to first: of SFRs that share an address, the first one's POR
            for(var i = sfrs.Count - 1; i >= 0; i--)
            {
                SetMem(sfrs[i].Addr, sfrs[i].Por);
            }
            if(!powered)
            {
                // GPRs are unknown after a POR; 0 here. Kept over other resets.
                for(var a = 0; a < DataSize; a++)
                {
                    if(Kind(a) == MemGpr) SetMem(a, 0);
                }
                powered = true;
            }
            else if(pcon >= 0)
            {
                if(pconSet == 0 && pconClear == 0)
                {
                    // A reset nothing inside asked for: the MCLR pin
                    pconClear = Pcon0Nrmclr;
                }
                SetMem(pcon, (byte)((pconVal | pconSet) & ~pconClear));
            }
            pconSet = pconClear = 0;
            logged.Clear();
            EnsureCpu();
            if(cpu != null) cpu.Stvren = ConfigField("STVREN") != 0;
            Port?.ResetGroups(this);
            PeriphReset();
            IrqUpdate();
        }

        // -- firmware ------------------------------------------------------------

        // An XC8 ELF (program addresses in words) or an Intel hex file
        // (bytes): flash, user ID, configuration words, EEPROM; then a
        // power-on reset
        public void LoadFirmware(ReadFilePath path)
        {
            var data = File.ReadAllBytes(path);
            Erase();
            if(data.Length >= 4 && data[0] == 0x7f && data[1] == (byte)'E' && data[2] == (byte)'L' && data[3] == (byte)'F')
            {
                LoadElf(data, path);
            }
            else if(data.Length > 0 && data[0] == (byte)':')
            {
                LoadHex(Encoding.ASCII.GetString(data), path);
            }
            else
            {
                throw new RecoverableException($"{path}: neither an ELF nor an Intel hex file");
            }
            powered = false;
            Reset();
        }

        // The flash, the configuration words, user ID and EEPROM erased
        public void Erase()
        {
            var buf = new byte[flashWords * 2];
            for(var w = 0; w < flashWords; w++)
            {
                buf[w * 2] = 0xff;
                buf[w * 2 + 1] = 0x3f;
            }
            machine.SystemBus.WriteBytes(buf, OffsetCode);
            Array.Copy(configDefault, config, configDefault.Length);
            for(var i = 0; i < userid.Length; i++) userid[i] = 0xff;
            for(var i = 0; i < eeprom.Length; i++) eeprom[i] = 0xff;
        }

        // -- what models use ---------------------------------------------------

        public int SfrAddr(string name) => sfrByName.TryGetValue(name, out var a) ? a : -1;

        public byte Get(string name)
        {
            var a = SfrAddr(name);
            return a < 0 ? (byte)0 : Mem(a);
        }

        public void Set(string name, byte value)
        {
            var a = SfrAddr(name);
            if(a >= 0) SetMem(a, value);
        }

        public byte Mem(int addr) => Marshal.ReadByte(mem, addr);

        public void SetMem(int addr, byte value) => Marshal.WriteByte(mem, addr, value);

        // PIRn bit of interrupt flag @name ("TMR0IF"): its address, or -1
        public int Flag(string name, out int bit)
        {
            if(flags.TryGetValue(name, out var f))
            {
                bit = f.Item2;
                return f.Item1;
            }
            bit = 0;
            return -1;
        }

        public void SetFlag(int addr, int bit, bool on)
        {
            if(addr < 0) return;
            SetMem(addr, (byte)(on ? Mem(addr) | (1 << bit) : Mem(addr) & ~(1 << bit)));
            IrqUpdate();
        }

        // The CPU's two requests: PIR0 & PIE0 (not gated by PEIE), and any
        // other PIRn & PIEn
        public void IrqUpdate()
        {
            bool core = false, periph = false;
            foreach(var p in pirPie)
            {
                if((Mem(p.Item2) & Mem(p.Item3)) != 0)
                {
                    if(p.Item1 == 0) core = true;
                    else periph = true;
                }
            }
            Connections[0].Set(core);
            Connections[1].Set(periph);
        }

        // Configuration word field @name as programmed, or -1
        public int ConfigField(string name)
        {
            foreach(var f in configFields)
            {
                if(f.Name == name) return (int)((config[f.Word] >> f.Shift) & ((1u << f.Width) - 1));
            }
            return -1;
        }

        public uint FoscHz => fosc;

        public uint HfintoscHz()
        {
            var frq = Get("OSCFRQ") & 7;
            return frqKhz != null ? frqKhz[frq] * 1000 : HffrqMhz[frq] * 1000000;
        }

        public event Action ClockChanged;

        public void Hook(string name, Func<int, byte> read, Action<int, byte> write)
        {
            var a = SfrAddr(name);
            if(a >= 0) hooks[a] = new SfrHook { Read = read, Write = write };
        }

        // -- the device table ----------------------------------------------------

        private void Load(string table)
        {
            foreach(var raw in File.ReadAllLines(table))
            {
                var line = raw.Trim();
                if(line.Length == 0 || line[0] == '#') continue;
                var p = line.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                switch(p[0])
                {
                case "device":
                    flashWords = (int)Num(p[1]);
                    eepromSize = (int)Num(p[2]);
                    devid = (ushort)Num(p[3]);
                    revid = (ushort)Num(p[4]);
                    configAddr = (int)Num(p[5]);
                    break;
                case "config":
                    configList.Add((ushort)Num(p[2]));
                    break;
                case "cfield":
                    configFields.Add(new ConfigFieldInfo { Word = (int)Num(p[1]), Shift = (int)Num(p[2]), Width = (int)Num(p[3]), Name = p[4] });
                    break;
                case "sfr":
                    sfrs.Add(new SfrInfo { Addr = (int)Num(p[1]), Name = p[2], Por = (byte)Num(p[3]), Impl = (byte)Num(p[4]), Wmask = (byte)Num(p[5]), Wonly = (byte)Num(p[6]) });
                    break;
                case "flag":
                    if(!flags.ContainsKey(p[3])) flags[p[3]] = Tuple.Create((int)Num(p[1]), (int)Num(p[2]));
                    break;
                case "gpr":
                    gprs.Add(Tuple.Create((int)Num(p[1]), (int)Num(p[2])));
                    break;
                case "frq":
                    frqKhz = p.Skip(1).Select(x => (uint)Num(x)).ToArray();
                    break;
                case "rstosc":
                    if(rstosc == null) rstosc = new ResetOsc[8];
                    rstosc[Num(p[1])] = new ResetOsc { Source = (int)Num(p[2]), Frq = (byte)Num(p[3]), Div = (int)Num(p[4]) };
                    break;
                case "pps":
                    // "pps TX1 0x0f": an output's RxyPPS code (the .PIC's ppsval)
                    if(p[1] == "TX1" || p[1] == "TX2") txPps[p[1][2] - '1'] = (byte)Num(p[2]);
                    break;
                default:
                    throw new RecoverableException($"{table}: unknown line '{line}'");
                }
            }
            configDefault = configList.ToArray();
            config = (ushort[])configDefault.Clone();
            eeprom = new byte[eepromSize];
        }

        private static long Num(string s) =>
            s.StartsWith("0x") ? long.Parse(s.Substring(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture)
                               : long.Parse(s, CultureInfo.InvariantCulture);

        private void Realize()
        {
            for(var a = 0; a < DataSize; a++) sfrIndex[a] = -1;
            for(var i = 0; i < sfrs.Count; i++)
            {
                var a = sfrs[i].Addr;
                if(!sfrByName.ContainsKey(sfrs[i].Name)) sfrByName[sfrs[i].Name] = a;
                // Of SFRs that share an address, the first
                if((a & 0x7f) >= CoreRegs && sfrIndex[a] < 0)
                {
                    Marshal.WriteByte(kind, a, 0);
                    kinds[a] = MemSfr;
                    sfrIndex[a] = i;
                }
            }
            foreach(var g in gprs)
            {
                for(var a = g.Item1; a < g.Item2; a++)
                {
                    kinds[a] = MemGpr;
                    Marshal.WriteByte(kind, a, 1);
                }
            }
            for(var n = 0; n < 16; n++)
            {
                int pir = SfrAddr($"PIR{n}"), pie = SfrAddr($"PIE{n}");
                if(pir >= 0 && pie >= 0) pirPie.Add(Tuple.Create(n, pir, pie));
            }

            // Core SFRs: the stack and the shadow registers
            Hook("STKPTR", _ => (byte)(CpuReg(PP_Pic16Cpu.Pic16Registers.STKPTR)),
                 (_, v) => SetCpuReg(PP_Pic16Cpu.Pic16Registers.STKPTR, v & 0x1fu));
            Hook("TOSL", _ => (byte)(CpuReg(PP_Pic16Cpu.Pic16Registers.TOS) & 0xff),
                 (_, v) => SetCpuReg(PP_Pic16Cpu.Pic16Registers.TOS, (CpuReg(PP_Pic16Cpu.Pic16Registers.TOS) & 0x7f00) | v));
            Hook("TOSH", _ => (byte)(CpuReg(PP_Pic16Cpu.Pic16Registers.TOS) >> 8),
                 (_, v) => SetCpuReg(PP_Pic16Cpu.Pic16Registers.TOS, (CpuReg(PP_Pic16Cpu.Pic16Registers.TOS) & 0x00ff) | (uint)(v & 0x7f) << 8));
            Shadow("STATUS_SHAD", PP_Pic16Cpu.Pic16Registers.SHAD_STATUS, 0);
            Shadow("WREG_SHAD", PP_Pic16Cpu.Pic16Registers.SHAD_W, 0);
            Shadow("BSR_SHAD", PP_Pic16Cpu.Pic16Registers.SHAD_BSR, 0);
            Shadow("PCLATH_SHAD", PP_Pic16Cpu.Pic16Registers.SHAD_PCLATH, 0);
            Shadow("FSR0L_SHAD", PP_Pic16Cpu.Pic16Registers.SHAD_FSR0, 0);
            Shadow("FSR0H_SHAD", PP_Pic16Cpu.Pic16Registers.SHAD_FSR0, 8);
            Shadow("FSR1L_SHAD", PP_Pic16Cpu.Pic16Registers.SHAD_FSR1, 0);
            Shadow("FSR1H_SHAD", PP_Pic16Cpu.Pic16Registers.SHAD_FSR1, 8);
            // PIRn, PIEn, PCON0: stored; the CPU's requests recomputed
            Hook("PCON0", null, (_, v) => IrqUpdate());
            for(var n = 0; n < 16; n++)
            {
                Hook($"PIR{n}", null, (_, v) => IrqUpdate());
                Hook($"PIE{n}", null, (_, v) => IrqUpdate());
            }
            PortRealize();
            PeriphRealize();
        }

        private void Shadow(string name, PP_Pic16Cpu.Pic16Registers reg, int shift)
        {
            Hook(name, _ => (byte)(CpuReg(reg) >> shift),
                 (_, v) => SetCpuReg(reg, shift == 0 && reg != PP_Pic16Cpu.Pic16Registers.SHAD_FSR0 &&
                                          reg != PP_Pic16Cpu.Pic16Registers.SHAD_FSR1
                                     ? v : (CpuReg(reg) & ~(0xffu << shift)) | (uint)v << shift));
        }

        private uint CpuReg(PP_Pic16Cpu.Pic16Registers r)
        {
            EnsureCpu();
            return cpu == null ? 0 : (uint)cpu.GetRegister((int)r).RawValue;
        }

        private void SetCpuReg(PP_Pic16Cpu.Pic16Registers r, uint v)
        {
            EnsureCpu();
            cpu?.SetRegister((int)r, RegisterValue.Create(v, 32));
        }

        private void EnsureCpu()
        {
            if(cpu != null) return;
            cpu = machine.SystemBus.GetCPUs().OfType<PP_Pic16Cpu>().FirstOrDefault();
            if(cpu == null) return;
            cpu.SetMemory(mem, kind);
            cpu.FlashWords = (uint)flashWords;
            cpu.EepromSize = (uint)eepromSize;
            var tris = SfrAddr("TRISA");
            cpu.TrisBase = (uint)(tris < 0 ? 0 : tris);
            var intcon = sfrByName.ContainsKey("INTCON") ? sfrs.First(s => s.Name == "INTCON").Impl : 0xc1;
            cpu.IntconImpl = (uint)intcon;
            cpu.Stvren = ConfigField("STVREN") != 0;
            cpu.ResetCause += OnResetCause;
            cpu.EepromRead = a => a < eeprom.Length ? eeprom[a] : (byte)0;
        }

        // The CPU's requests: reset causes for PCON0 (pp-qemu's
        // pic16_reset_cause), and the reset itself
        private void OnResetCause(int cause, bool reset)
        {
            byte set = 0, clear = 0;
            switch(cause)
            {
            case 0: clear = Pcon0Nri; break;
            case 1: set = Pcon0Stkovf; break;
            case 2: set = Pcon0Stkunf; break;
            }
            var pcon = SfrAddr("PCON0");
            if(reset)
            {
                pconSet |= set;
                pconClear |= clear;
                machine.RequestReset();
            }
            else if(pcon >= 0)
            {
                SetMem(pcon, (byte)((Mem(pcon) | set) & ~clear));
            }
        }

        private byte Kind(int addr) => kinds[addr];

        private void LogUnmodelled(int addr, bool write, byte val)
        {
            var name = sfrs[sfrIndex[addr]].Name;
            logged.TryGetValue(addr, out var n);
            if(!write)
            {
                if((n & 0x80) == 0)
                {
                    logged[addr] = n | 0x80;
                    this.Log(LogLevel.Warning, "sfr.{0}: read 0x{1:X2}, not modelled", name, val);
                }
                return;
            }
            var count = n & 0x7f;
            if(count < UnmodelledWrites)
            {
                this.Log(LogLevel.Warning, "sfr.{0}: write 0x{1:X2}, not modelled (stored)", name, val);
            }
            else if(count == UnmodelledWrites)
            {
                this.Log(LogLevel.Warning, "sfr.{0}: further writes not logged", name);
            }
            if(count <= UnmodelledWrites) logged[addr] = (n & 0x80) | (count + 1);
        }

        // -- firmware loading (pp-qemu's pic16_load_firmware) ---------------------

        private void StoreWord(uint word, ushort val)
        {
            val &= 0x3fff;
            if(word < flashWords)
            {
                machine.SystemBus.WriteWord(OffsetCode + word * 2, val);
            }
            else if(word >= UserId && word < UserId + 4)
            {
                userid[word - UserId] = val;
            }
            else if(word >= configAddr && word < configAddr + config.Length)
            {
                config[word - configAddr] = val;
            }
            else if(word >= EepromAddr && word < EepromAddr + eepromSize)
            {
                eeprom[word - EepromAddr] = (byte)val;
            }
            else
            {
                this.Log(LogLevel.Warning, "image word at 0x{0:X4} is outside the device", word);
            }
        }

        private void LoadElf(byte[] d, string path)
        {
            if(d.Length < 52 || d[4] != 1 || d[5] != 1)
            {
                throw new RecoverableException($"{path}: not a 32-bit little-endian ELF");
            }
            if(BitConverter.ToUInt16(d, 18) != EmPic16Xc8)
            {
                throw new RecoverableException($"{path}: not a Microchip PIC ELF (e_machine {BitConverter.ToUInt16(d, 18)})");
            }
            var phoff = BitConverter.ToUInt32(d, 28);
            int phentsize = BitConverter.ToUInt16(d, 42), phnum = BitConverter.ToUInt16(d, 44);
            for(var i = 0; i < phnum; i++)
            {
                var ph = (int)phoff + i * phentsize;
                if(ph + 32 > d.Length)
                {
                    throw new RecoverableException($"{path}: truncated program headers");
                }
                uint type = BitConverter.ToUInt32(d, ph), off = BitConverter.ToUInt32(d, ph + 4);
                uint word = BitConverter.ToUInt32(d, ph + 8), filesz = BitConverter.ToUInt32(d, ph + 16);
                // Data space segments carry no bytes (the start-up code clears
                // and copies them); program space ones are in words
                if(type != 1 || filesz == 0) continue;
                if(off + filesz > d.Length)
                {
                    throw new RecoverableException($"{path}: segment beyond the file");
                }
                for(uint b = 0; b + 1 < filesz; b += 2)
                {
                    StoreWord(word + b / 2, BitConverter.ToUInt16(d, (int)(off + b)));
                }
            }
        }

        private void LoadHex(string text, string path)
        {
            uint upper = 0;
            foreach(var raw in text.Split('\n'))
            {
                var line = raw.Trim();
                if(line.Length == 0) continue;
                if(line[0] != ':' || (line.Length - 1) % 2 != 0)
                {
                    throw new RecoverableException($"{path}: bad hex record: {line}");
                }
                var rec = new byte[(line.Length - 1) / 2];
                for(var n = 0; n < rec.Length; n++)
                {
                    rec[n] = byte.Parse(line.Substring(1 + 2 * n, 2), NumberStyles.HexNumber);
                }
                if(rec.Length < 5 || rec[0] + 5 != rec.Length)
                {
                    throw new RecoverableException($"{path}: bad hex record length: {line}");
                }
                switch(rec[3])
                {
                case 0x00:
                    var addr = upper | (uint)rec[1] << 8 | rec[2];
                    for(uint b = 0; b + 1 < rec[0]; b += 2)
                    {
                        StoreWord((addr + b) / 2, (ushort)(rec[4 + b] | rec[5 + b] << 8));
                    }
                    break;
                case 0x01:
                    return;
                case 0x04:
                    upper = (uint)(rec[4] << 8 | rec[5]) << 16;
                    break;
                }
            }
        }

        // -- ports ---------------------------------------------------------------

        private static readonly string[] PortRegs = {
            "PORT{0}", "LAT{0}", "TRIS{0}", "ANSEL{0}", "WPU{0}", "ODCON{0}",
            "SLRCON{0}", "INLVL{0}", "IOC{0}P", "IOC{0}N", "IOC{0}F",
        };

        internal PP_Pic16Port Port
        {
            get
            {
                if(port == null && machine.TryGetByName<IPeripheral>("sysbus.port", out var p))
                {
                    port = p as PP_Pic16Port;
                    port?.Attach(this);
                }
                return port;
            }
        }

        private void PortRealize()
        {
            for(var g = 0; g < PP_Pic16Port.Ports; g++)
            {
                var letter = (char)('A' + g);
                var pa = SfrAddr($"PORT{letter}");
                if(pa < 0) continue;
                portImpl[g] = sfrs[sfrIndex[pa]].Impl;
                for(var r = 0; r < PortRegs.Length; r++)
                {
                    int grp = g, reg = r;
                    var name = string.Format(PortRegs[r], letter);
                    Hook(name, _ => Port?.Read(grp, reg) ?? 0, (a, v) => PortWrite(grp, reg, a, v));
                }
            }
        }

        // The port's implemented pads, group @g
        internal byte PortImpl(int g) => portImpl[g];

        // POR values of a group's registers (LATx onwards) from the descriptor
        internal int PortPor(int g, int reg)
        {
            var a = SfrAddr(string.Format(PortRegs[reg], (char)('A' + g)));
            return a < 0 ? -1 : sfrs[sfrIndex[a]].Por;
        }

        private void PortWrite(int g, int reg, int addr, byte val)
        {
            if(Port == null) return;
            var sfr = sfrs[sfrIndex[addr]];
            var cur = Port.Read(g, reg);
            if(reg == PP_Pic16Port.RegPort)
            {
                var lat = SfrAddr($"LAT{(char)('A' + g)}");
                if(lat >= 0) sfr = sfrs[sfrIndex[lat]];
                cur = Port.Read(g, PP_Pic16Port.RegLat);
            }
            Port.Write(g, reg, (byte)((cur & ~sfr.Wmask) | (val & sfr.Wmask)));
        }

        // IOCIF follows the port's IOCxF bits
        internal void IocChanged(bool any)
        {
            var a = Flag("IOCIF", out var bit);
            SetFlag(a, bit, any);
        }

        // -- clock (pp-qemu's pic16_periph.c) ------------------------------------

        private static readonly uint[] HffrqMhz = { 1, 2, 4, 8, 12, 16, 32, 32 };
        private const int ClkNone = 0, ClkExtosc = 1, ClkHfintosc = 2, ClkLfintosc = 3, ClkSosc = 4,
                          ClkExtosc4x = 5, ClkHfintosc2x = 6;
        private static readonly int[] NoscSource = { ClkNone, ClkHfintosc2x, ClkExtosc4x, ClkNone, ClkSosc,
                                                     ClkLfintosc, ClkHfintosc, ClkExtosc };
        // CONFIG1.RSTOSC of the PIC16F18446 (DS40001985B 4.7.1)
        private static readonly ResetOsc[] Rstosc18446 = {
            new ResetOsc { Source = ClkHfintosc, Frq = 6, Div = 0 },
            new ResetOsc { Source = ClkHfintosc2x, Frq = 5, Div = 0 },
            new ResetOsc { Source = ClkExtosc4x, Frq = 2, Div = 0 },
            new ResetOsc { Source = ClkNone },
            new ResetOsc { Source = ClkSosc, Frq = 2, Div = 0 },
            new ResetOsc { Source = ClkLfintosc, Frq = 2, Div = 0 },
            new ResetOsc { Source = ClkHfintosc, Frq = 2, Div = 2 },
            new ResetOsc { Source = ClkExtosc, Frq = 2, Div = 0 },
        };

        private void ClockUpdate()
        {
            ulong hz;
            switch(clkSrc)
            {
            case ClkHfintosc2x: hz = 2UL * HfintoscHz(); break;
            case ClkLfintosc: hz = 31000; break;
            case ClkSosc: hz = 32768; break;
            case ClkExtosc:
            case ClkExtosc4x:
                hz = xtalHz != 0 ? (ulong)xtalHz : 1000000;
                if(xtalHz == 0 && !loading)
                {
                    this.Log(LogLevel.Warning, "EXTOSC selected but the board has none; 1 MHz assumed");
                }
                if(clkSrc == ClkExtosc4x) hz *= 4;
                break;
            default: hz = HfintoscHz(); break;
            }
            fosc = (uint)(hz >> Math.Min(clkDiv, 9));
            // The CPU runs an instruction a cycle of Fosc/4 (whole MIPS)
            EnsureCpu();
            if(cpu != null)
            {
                cpu.PerformanceInMips = (uint)Math.Max(1, (fosc / 4 + 500000) / 1000000);
            }
            ClockChanged?.Invoke();
        }

        private void ClockReset()
        {
            var table = rstosc ?? Rstosc18446;
            var value = ConfigField("RSTOSC");
            var start = table[value < 0 ? 0 : value & 7];
            if(start == null || start.Source == ClkNone)
            {
                this.Log(LogLevel.Warning, "CONFIG1.RSTOSC {0} is reserved; HFINTOSC assumed", value);
                start = new ResetOsc { Source = ClkHfintosc, Frq = 0, Div = 0 };
            }
            var cosc = 6;
            for(var n = 0; n < 8; n++) if(NoscSource[n] == start.Source) cosc = n;
            clkSrc = start.Source;
            clkDiv = start.Div;
            Set("OSCFRQ", start.Frq);
            if(SfrAddr("OSCCON1") >= 0)
            {
                Set("OSCCON1", (byte)(cosc << 4 | start.Div));
                Set("OSCCON2", (byte)(cosc << 4 | start.Div));
            }
            ClockUpdate();
        }

        private void Osccon1Write(int addr, byte val)
        {
            var src = NoscSource[(val >> 4) & 7];
            if(ConfigField("CSWEN") == 0 || src == ClkNone)
            {
                // Read only without CSWEN; a reserved NOSC is not written (8.6.1)
                Set("OSCCON1", Get("OSCCON2"));
                return;
            }
            // The new oscillator is ready at once: switch now (8.3)
            Set("OSCCON2", (byte)(Mem(addr) & 0x7f));
            Set("OSCCON3", (byte)((Get("OSCCON3") | 0x10) & ~0x08));
            clkSrc = src;
            clkDiv = val & 0xf;
            ClockUpdate();
        }

        // OSCSTAT: the current source ready (PLLR with the PLL), and every
        // oscillator OSCEN enables (8.6.4, 8.6.5)
        private byte OscstatRead(int addr)
        {
            byte ready = 0;
            switch(clkSrc)
            {
            case ClkExtosc: ready = 0x80; break;
            case ClkHfintosc: ready = 0x40; break;
            case ClkLfintosc: ready = 0x10; break;
            case ClkSosc: ready = 0x08; break;
            case ClkExtosc4x: ready = 0x81; break;
            case ClkHfintosc2x: ready = 0x41; break;
            }
            return (byte)(ready | (Get("OSCEN") & 0xfc));
        }

        // -- NVM -----------------------------------------------------------------

        private const byte Nvmcon1Rd = 0x01, Nvmcon1Wr = 0x02, Nvmcon1Wren = 0x04, Nvmcon1Free = 0x10,
                           Nvmcon1Lwlo = 0x20, Nvmcon1Nvmregs = 0x40;
        private const int NvmRowWords = 32;

        private uint NvmAddr()
        {
            var a = (uint)(Get("NVMADRH") & 0x7f) << 8 | Get("NVMADRL");
            return (Get("NVMCON1") & Nvmcon1Nvmregs) != 0 ? 0x8000 | a : a;
        }

        private ushort NvmReadWord(uint a)
        {
            if(a < 0x8000)
            {
                a %= (uint)flashWords;
                return machine.SystemBus.ReadWord(OffsetCode + a * 2);
            }
            if(a < 0x8004) return userid[a - 0x8000];
            if(a == 0x8005) return revid;
            if(a == 0x8006) return devid;
            if(a >= configAddr && a < configAddr + config.Length) return config[a - configAddr];
            if(a >= EepromAddr && a < EepromAddr + eepromSize) return eeprom[a - EepromAddr];
            return 0x3fff;
        }

        private void NvmFlashWrite(uint word, ushort val)
        {
            machine.SystemBus.WriteWord(OffsetCode + word * 2, (ushort)(val & 0x3fff));
        }

        private void NvmWrite()
        {
            var con1 = Get("NVMCON1");
            var a = NvmAddr();
            var data = (ushort)((Get("NVMDATH") & 0x3f) << 8 | Get("NVMDATL"));
            var nvmif = Flag("NVMIF", out var bit);
            if(a >= EepromAddr && a < EepromAddr + eepromSize)
            {
                eeprom[a - EepromAddr] = (con1 & Nvmcon1Free) != 0 ? (byte)0xff : (byte)data;
            }
            else if(a < 0x8000)
            {
                var row = (a % (uint)flashWords) & ~(uint)(NvmRowWords - 1);
                if((con1 & Nvmcon1Free) != 0)
                {
                    for(uint i = 0; i < NvmRowWords; i++) NvmFlashWrite(row + i, 0x3fff);
                }
                else
                {
                    nvmLatch[a % NvmRowWords] = data;
                    nvmLatched |= 1u << (int)(a % NvmRowWords);
                    if((con1 & Nvmcon1Lwlo) == 0)
                    {
                        for(var i = 0; i < NvmRowWords; i++)
                        {
                            if((nvmLatched & (1u << i)) != 0) NvmFlashWrite(row + (uint)i, nvmLatch[i]);
                        }
                        nvmLatched = 0;
                    }
                }
            }
            else
            {
                this.Log(LogLevel.Warning, "sfr.NVMCON1: write to NVM address 0x{0:X4} not modelled", a);
            }
            SetFlag(nvmif, bit, true);
        }

        private void Nvmcon1Write(int addr, byte val)
        {
            if((val & Nvmcon1Rd) != 0)
            {
                var w = NvmReadWord(NvmAddr());
                Set("NVMDATL", (byte)(w & 0xff));
                Set("NVMDATH", (byte)(w >> 8));
            }
            if((val & Nvmcon1Wr) != 0 && (val & Nvmcon1Wren) != 0 && nvmUnlock == 2)
            {
                NvmWrite();
            }
            nvmUnlock = 0;
            // RD and WR clear when the operation is done: at once here
            SetMem(addr, (byte)(Mem(addr) & ~(Nvmcon1Rd | Nvmcon1Wr)));
        }

        // NVMCON2: 55h then AAh unlocks the next WR (6.4.2)
        private void Nvmcon2Write(int addr, byte val)
        {
            if(val == 0x55) nvmUnlock = 1;
            else if(val == 0xaa && nvmUnlock == 1) nvmUnlock = 2;
            else nvmUnlock = 0;
        }

        // -- Timer0 --------------------------------------------------------------

        private const byte T0con0En = 0x80, T0con0Out = 0x20, T0con0Md16 = 0x10;

        private void Tmr0Sync()
        {
            var now = PP_Pic16Timer.NowNs(machine);
            if(t0TickNs == 0)
            {
                t0BaseNs = now;
                return;
            }
            var ticks = (ulong)((now - t0BaseNs) / t0TickNs);
            t0BaseNs += (long)ticks * t0TickNs;
            var count = t0BaseCount + ticks;
            if(t0BaseCount >= t0Period)
            {
                // 8-bit: TMR0L above TMR0H counts on to the roll-over first
                if(count < 256)
                {
                    t0BaseCount = (uint)count;
                    return;
                }
                count -= 256;
            }
            var events = count / t0Period;
            t0BaseCount = (uint)(count % t0Period);
            if(events == 0) return;
            // TMR0_out toggles every T0OUTPS + 1 events, setting TMR0IF (18.3)
            events += t0Post;
            var outs = events / (ulong)(t0Outps + 1);
            t0Post = (byte)(events % (ulong)(t0Outps + 1));
            if(outs != 0)
            {
                var con0 = SfrAddr("T0CON0");
                if(con0 >= 0 && (outs & 1) != 0) SetMem(con0, (byte)(Mem(con0) ^ T0con0Out));
                var tmr0if = Flag("TMR0IF", out var bit);
                SetFlag(tmr0if, bit, true);
            }
        }

        private void Tmr0Schedule()
        {
            if(t0TickNs == 0)
            {
                t0Timer.Del();
                return;
            }
            var left = t0BaseCount < t0Period ? t0Period - t0BaseCount : 256 - t0BaseCount + t0Period;
            t0Timer.Mod(t0BaseNs + (long)left * t0TickNs);
        }

        private void Tmr0Config()
        {
            byte con0 = Get("T0CON0"), con1 = Get("T0CON1");
            ulong hz = 0;
            t0Md16 = (con0 & T0con0Md16) != 0;
            t0Outps = (byte)(con0 & 0xf);
            t0Period = t0Md16 ? 0x10000u : (uint)Get("TMR0H") + 1;
            switch(con1 >> 5)
            {
            case 2: hz = fosc / 4; break;
            case 3: hz = HfintoscHz(); break;
            case 4: hz = 31000; break;
            case 5: hz = 500000; break;
            case 6: hz = 32768; break;
            default:
                if((con0 & T0con0En) != 0)
                {
                    this.Log(LogLevel.Warning, "sfr.T0CON1: clock source {0} (T0CKI pin or CLC) does not count", con1 >> 5);
                }
                break;
            }
            t0TickNs = (con0 & T0con0En) != 0 && hz != 0 ? (long)(1000000000UL * (1UL << (con1 & 0xf)) / hz) : 0;
            if(t0TickNs == 0 && (con0 & T0con0En) != 0 && hz != 0) t0TickNs = 1;
            t0BaseNs = PP_Pic16Timer.NowNs(machine);
            Tmr0Schedule();
        }

        private byte Tmr0lRead(int addr)
        {
            Tmr0Sync();
            t0HighLatch = (byte)(t0BaseCount >> 8);
            return (byte)(t0BaseCount & 0xff);
        }

        private byte Tmr0hRead(int addr) => t0Md16 ? t0HighLatch : Mem(addr);

        private void Tmr0lWrite(int addr, byte val)
        {
            Tmr0Sync();
            t0BaseCount = t0Md16 ? (uint)(t0HighBuf << 8 | val) : val;
            t0Post = 0;
            Tmr0Config();
        }

        private void Tmr0hWrite(int addr, byte val)
        {
            Tmr0Sync();
            if(t0Md16) t0HighBuf = val;
            Tmr0Config();
        }

        private void T0conWrite(int addr, byte val)
        {
            var was16 = t0Md16;
            Tmr0Sync();
            t0Post = 0;
            Tmr0Config();
            if(was16 != t0Md16 && !t0Md16) t0BaseCount &= 0xff;
            Tmr0Schedule();
        }

        // -- EUSARTs -------------------------------------------------------------

        private PP_Pic16Eusart Eusart(int n)
        {
            if(eusarts[n] == null && machine.TryGetByName<IPeripheral>($"sysbus.eusart{n + 1}", out var p))
            {
                eusarts[n] = p as PP_Pic16Eusart;
                eusarts[n]?.Attach(this, n + 1);
            }
            return eusarts[n];
        }

        private void EusartRealize(int n)
        {
            var id = n + 1;
            if(SfrAddr($"TX{id}REG") < 0 || SfrAddr($"RC{id}REG") < 0 || SfrAddr($"TX{id}STA") < 0 ||
               SfrAddr($"RC{id}STA") < 0)
            {
                return;
            }
            Hook($"TX{id}REG", null, (a, v) => Eusart(n)?.TxregWrite(v));
            Hook($"RC{id}REG", a => Eusart(n)?.RcregRead() ?? 0, null);
            Hook($"TX{id}STA", null, (a, v) => Eusart(n)?.CtrlWrite());
            Hook($"RC{id}STA", null, (a, v) => Eusart(n)?.CtrlWrite());
            Hook($"BAUD{id}CON", null, (a, v) => Eusart(n)?.CtrlWrite());
            Hook($"SP{id}BRGL", null, null);
            Hook($"SP{id}BRGH", null, null);
        }

        // The pads PPS gives each transmitter: the frame's level there, or
        // the idle level; the port takes them over LATx (@t: when, -1: now)
        internal void EusartPads(long t)
        {
            for(var pad = 0; pad < ppsAddr.Length; pad++)
            {
                var level = -1;
                for(var n = 0; n < 2 && ppsAddr[pad] >= 0; n++)
                {
                    var u = Eusart(n);
                    if(u != null && txPps[n] != 0 && Mem(ppsAddr[pad]) == txPps[n] && u.TxOn())
                    {
                        level = u.WireLevel >= 0 ? u.WireLevel : u.IdleLevel();
                    }
                }
                if(level != ppsDrive[pad])
                {
                    ppsDrive[pad] = level;
                    Port?.SetPeriph(pad, level, t);
                }
            }
        }

        // -- set-up and reset (pic16_periph_realize, pic16_periph_reset) --------

        private void PeriphRealize()
        {
            Hook("OSCCON1", null, Osccon1Write);
            Hook("OSCSTAT", OscstatRead, null);
            Hook("OSCFRQ", null, (a, v) => ClockUpdate());
            Hook("NVMCON1", null, Nvmcon1Write);
            Hook("NVMCON2", null, Nvmcon2Write);
            foreach(var name in new[] { "OSCTUNE", "OSCEN", "OSCCON2", "OSCCON3", "NVMADRL", "NVMADRH",
                                        "NVMDATL", "NVMDATH" })
            {
                Hook(name, null, null);
            }
            // PPS and module disables: stored
            foreach(var s in sfrs)
            {
                var name = s.Name;
                if((name.Length > 3 && name.EndsWith("PPS")) || (name.Length == 4 && name.StartsWith("PMD")) ||
                   name == "PPSLOCK")
                {
                    Hook(name, null, null);
                }
            }
            for(var n = 0; n < 2; n++) EusartRealize(n);
            // PPS: each pad's RxyPPS; a TX output reaches the pads that name
            // its code (pp-qemu's eusart_pads)
            for(var pad = 0; pad < ppsAddr.Length; pad++)
            {
                ppsAddr[pad] = SfrAddr($"R{(char)('A' + pad / 8)}{pad % 8}PPS");
                ppsDrive[pad] = -1;
                if(ppsAddr[pad] >= 0) Hook($"R{(char)('A' + pad / 8)}{pad % 8}PPS", null, (a, v) => EusartPads(-1));
            }
            t0Timer = new PP_Pic16Timer(machine, this, "tmr0", () => { Tmr0Sync(); Tmr0Schedule(); });
            Hook("TMR0L", Tmr0lRead, Tmr0lWrite);
            Hook("TMR0H", Tmr0hRead, Tmr0hWrite);
            Hook("T0CON0", null, T0conWrite);
            Hook("T0CON1", null, T0conWrite);
        }

        private void PeriphReset()
        {
            ClockReset();
            nvmUnlock = 0;
            nvmLatched = 0;
            for(var n = 0; n < 2; n++) Eusart(n)?.ResetState();
            EusartPads(-1);
            t0BaseCount = 0;
            t0Post = 0;
            t0HighBuf = t0HighLatch = 0;
            Tmr0Config();
        }

        // -- state ---------------------------------------------------------------

        private class SfrInfo
        {
            public int Addr;
            public string Name;
            public byte Por, Impl, Wmask, Wonly;
        }

        private class SfrHook
        {
            public Func<int, byte> Read;
            public Action<int, byte> Write;
        }

        private class ConfigFieldInfo
        {
            public int Word, Shift, Width;
            public string Name;
        }

        private class ResetOsc
        {
            public int Source;
            public byte Frq;
            public int Div;
        }

        public const int DataSize = 0x2000;
        public const uint OffsetCode = 0x0;
        private const int CoreRegs = 0x0c;
        private const byte MemNone = 0, MemGpr = 1, MemSfr = 2;
        private const int UnmodelledWrites = 8;
        private const uint UserId = 0x8000, EepromAddr = 0xf000;
        private const int EmPic16Xc8 = 204;
        private const byte Pcon0Nri = 0x04, Pcon0Nrmclr = 0x08, Pcon0Stkunf = 0x40, Pcon0Stkovf = 0x80;

        private readonly IMachine machine;
        private readonly long xtalHz;
        private readonly IntPtr mem, kind;
        private readonly byte[] kinds = new byte[DataSize];
        private readonly int[] sfrIndex = new int[DataSize];
        private readonly List<SfrInfo> sfrs = new List<SfrInfo>();
        private readonly Dictionary<string, int> sfrByName = new Dictionary<string, int>();
        private readonly Dictionary<int, SfrHook> hooks = new Dictionary<int, SfrHook>();
        private readonly Dictionary<int, int> logged = new Dictionary<int, int>();
        private readonly Dictionary<string, Tuple<int, int>> flags = new Dictionary<string, Tuple<int, int>>();
        private readonly List<Tuple<int, int>> gprs = new List<Tuple<int, int>>();
        private readonly List<Tuple<int, int, int>> pirPie = new List<Tuple<int, int, int>>();
        private readonly List<ushort> configList = new List<ushort>();
        private readonly List<ConfigFieldInfo> configFields = new List<ConfigFieldInfo>();
        private readonly byte[] portImpl = new byte[PP_Pic16Port.Ports];
        private readonly PP_Pic16Eusart[] eusarts = new PP_Pic16Eusart[2];
        private readonly int[] ppsAddr = new int[PP_Pic16Port.Ports * PP_Pic16Port.Pins];
        private readonly int[] ppsDrive = new int[PP_Pic16Port.Ports * PP_Pic16Port.Pins];
        private readonly byte[] txPps = new byte[2];
        private readonly ushort[] userid = new ushort[4];
        private readonly ushort[] nvmLatch = new ushort[32];
        private ushort[] config, configDefault;
        private byte[] eeprom;
        private uint[] frqKhz;
        private ResetOsc[] rstosc;
        private int flashWords, eepromSize, configAddr;
        private ushort devid, revid;
        private PP_Pic16Cpu cpu;
        private PP_Pic16Port port;
        private bool powered, loading;
        private byte pconSet, pconClear;
        private uint fosc;
        private int clkSrc, clkDiv;
        private byte nvmUnlock;
        private uint nvmLatched;
        private PP_Pic16Timer t0Timer;
        private long t0BaseNs, t0TickNs;
        private uint t0BaseCount, t0Period;
        private byte t0Outps, t0Post, t0HighBuf, t0HighLatch;
        private bool t0Md16;
    }
}

namespace Antmicro.Renode.Peripherals.GPIOPort
{
    using Antmicro.Renode.Peripherals.Miscellaneous;

    // The PIC16 ports A to F (pp-qemu's pic16_port.c). The registers are
    // reached through the device's SFRs (PP_Pic16Soc); this peripheral's
    // own bus window reads 0. A peripheral output PPS gives a pad (an
    // EUSART's TX) replaces LATx there (SetPeriph). The event recorder
    // (Record, TakeRecords) keeps every pad's level changes in virtual time,
    // as pp-qemu's pp_trace_pad does; Stats gives each pad's time driven
    // high and low (pp-qemu's pX-stats); Probe names the pads a logic
    // analyzer watches, on which the EUSARTs draw their frames bit by bit.
    public class PP_Pic16Port : IBytePeripheral, IKnownSize
    {
        public PP_Pic16Port(IMachine machine)
        {
            this.machine = machine;
            for(var i = 0; i < Ports; i++) g[i] = new Group();
        }

        public const int Ports = 6, Pins = 8;
        public const int RegPort = 0, RegLat = 1, RegTris = 2, RegAnsel = 3, RegWpu = 4, RegOdcon = 5,
                         RegSlrcon = 6, RegInlvl = 7, RegIocp = 8, RegIocn = 9, RegIocf = 10, NRegs = 11;

        public long Size => 0x100;

        public byte ReadByte(long offset) => 0;

        public void WriteByte(long offset, byte value)
        {
        }

        public void Reset()
        {
            if(soc != null) ResetGroups(soc);
        }

        // -- the bench ---------------------------------------------------------

        // Pad @pin (group * 32 + n) driven from outside: 0, 1, or -1 to let go
        public void Drive(int pin, int level)
        {
            int n = pin / 32, b = pin % 32;
            if(n >= Ports || b >= Pins) return;
            var x = g[n];
            if(level < 0)
            {
                x.ExtMask &= (byte)~(1 << b);
            }
            else
            {
                x.ExtMask |= (byte)(1 << b);
                x.ExtLevel = (byte)(level != 0 ? x.ExtLevel | (1 << b) : x.ExtLevel & ~(1 << b));
            }
            Update(n);
        }

        // "DRIVEN PADS PULLS" per group, hex: the pads the port drives, every
        // pad's level, the pull-ups
        public string State()
        {
            var sb = new StringBuilder();
            for(var i = 0; i < Ports; i++)
            {
                var x = g[i];
                var drive = Drive(x, out _);
                var pull = (byte)(x.Reg[RegWpu] & x.Reg[RegTris] & x.Impl);
                sb.AppendFormat("{0:X8} {1:X8} {2:X8}\n", drive, Level(x), pull);
            }
            return sb.ToString();
        }

        // Group @n's pad levels
        public byte Pads(int n) => n < Ports ? Level(g[n]) : (byte)0;

        // pp-qemu's "pX-stats" of group @n: the time accounted to (ns), then
        // each pad's time driven high and driven low (ns), pad 0 first
        public string Stats(int n)
        {
            if(n < 0 || n >= Ports) return "";
            var x = g[n];
            Account(x, Now());
            var sb = new StringBuilder(x.AccTime.ToString(CultureInfo.InvariantCulture));
            for(var pin = 0; pin < Pins; pin++)
            {
                sb.Append(' ').Append(x.High[pin].ToString(CultureInfo.InvariantCulture))
                  .Append(' ').Append(x.Low[pin].ToString(CultureInfo.InvariantCulture));
            }
            return sb.ToString();
        }

        // The pads a logic analyzer watches ("RB4,RD0"; "" none): serial
        // models draw their frames on their pads while any is probed
        public void Probe(string pads)
        {
            probed.Clear();
            foreach(var name in (pads ?? "").Split(new[] { ',', ' ' }, StringSplitOptions.RemoveEmptyEntries))
            {
                probed.Add(PadNumber(name));
            }
        }

        public bool Probing => probed.Count > 0;

        public bool Recording => recording;

        // The event recorder: from now on keep every pad's level changes
        public void Record(bool on)
        {
            recording = on;
            if(!on) records.Clear();
        }

        // Every pad's level now, "pad level" a line ("RB4 1"), for a
        // recording's start
        public string Levels()
        {
            var sb = new StringBuilder();
            for(var n = 0; n < Ports; n++)
            {
                if(g[n].Impl == 0) continue;
                var lv = Level(g[n]);
                for(var pin = 0; pin < Pins; pin++)
                {
                    if((g[n].Impl & (1 << pin)) == 0) continue;
                    sb.AppendFormat("R{0}{1} {2}\n", (char)('A' + n), pin, (lv >> pin) & 1);
                }
            }
            return sb.ToString();
        }

        // The changes recorded since the last call, in time order: "t_ns
        // pad level" a line ("123456 RB4 0")
        public string TakeRecords()
        {
            var sb = new StringBuilder();
            foreach(var r in records.Select((r, i) => Tuple.Create(r, i)).OrderBy(x => x.Item1.Item1)
                    .ThenBy(x => x.Item2).Select(x => x.Item1))
            {
                sb.AppendFormat(CultureInfo.InvariantCulture, "{0} R{1}{2} {3}\n", r.Item1,
                                (char)('A' + r.Item2 / Pins), r.Item2 % Pins, r.Item3);
            }
            records.Clear();
            return sb.ToString();
        }

        // -- what the device uses ------------------------------------------------

        internal void Attach(PP_Pic16Soc s)
        {
            if(soc == s) return;
            soc = s;
            for(var i = 0; i < Ports; i++) g[i].Impl = s.PortImpl(i);
            ResetGroups(s);
        }

        // Inputs, analog, after any reset (DS40001985B 14.5); then the POR
        // values the descriptor gives (pp-qemu's pic16_reset_ports)
        internal void ResetGroups(PP_Pic16Soc s)
        {
            for(var n = 0; n < Ports; n++)
            {
                var x = g[n];
                Array.Clear(x.Reg, 0, NRegs);
                x.Reg[RegTris] = x.Impl;
                x.Reg[RegAnsel] = x.Impl;
                x.Reg[RegInlvl] = x.Impl;
                x.Reg[RegSlrcon] = x.Impl;
                Update(n);
            }
            UpdateIoc();
            for(var n = 0; n < Ports; n++)
            {
                for(var r = RegLat; r < NRegs; r++)
                {
                    var por = s.PortPor(n, r);
                    if(por >= 0) Write(n, r, (byte)por);
                }
            }
        }

        internal byte Read(int grp, int reg)
        {
            var x = g[grp];
            if(reg == RegPort) return (byte)(Level(x) & ~x.Reg[RegAnsel]);
            return x.Reg[reg];
        }

        internal void Write(int grp, int reg, byte val)
        {
            if(reg == RegPort) reg = RegLat;
            g[grp].Reg[reg] = val;
            if(reg == RegIocf)
            {
                UpdateIoc();
                return;
            }
            Update(grp);
        }

        // "periph-out": a peripheral output for pad @pad (group * 8 + pin),
        // @level -1: none; at virtual time @t (-1: now)
        internal void SetPeriph(int pad, int level, long t)
        {
            int n = pad / Pins, b = pad % Pins;
            if(n >= Ports) return;
            var x = g[n];
            x.PerMask = (byte)(level >= 0 ? x.PerMask | (1 << b) : x.PerMask & ~(1 << b));
            x.PerLevel = (byte)(level > 0 ? x.PerLevel | (1 << b) : x.PerLevel & ~(1 << b));
            Update(n, t);
        }

        // -- pads ----------------------------------------------------------------

        private static int PadNumber(string name)
        {
            name = name.Trim().ToUpperInvariant();
            if(name.Length != 3 || name[0] != 'R' || name[1] < 'A' || name[1] >= 'A' + Ports ||
               name[2] < '0' || name[2] > '7')
            {
                throw new RecoverableException($"{name} is not a PIC16 pad (RA0..RF7)");
            }
            return (name[1] - 'A') * Pins + (name[2] - '0');
        }

        private long Now() => PP_Pic16Timer.NowNs(machine);

        // The pads this port drives, and the levels it drives them to
        private static byte Drive(Group x, out byte level)
        {
            var output = (byte)(~x.Reg[RegTris] & x.Impl);
            var lat = (byte)((x.Reg[RegLat] & ~x.PerMask) | (x.PerLevel & x.PerMask));
            // Open drain: a latch of 1 lets go of the pad
            output &= (byte)~(x.Reg[RegOdcon] & lat);
            level = (byte)(lat & output);
            return output;
        }

        private static byte Level(Group x)
        {
            var drive = Drive(x, out var level);
            var ext = (byte)(x.ExtMask & ~drive);
            var pull = (byte)(x.Reg[RegWpu] & ~drive & ~ext);
            return (byte)(((level & drive) | (x.ExtLevel & ext) | pull) & x.Impl);
        }

        // Each driven pad's time high and low up to @t
        private static void Account(Group x, long t)
        {
            var dt = t - x.AccTime;
            if(dt <= 0) return;
            for(var pin = 0; pin < Pins; pin++)
            {
                if((x.PadMask & (1 << pin)) == 0) continue;
                if((x.PadLevel & (1 << pin)) != 0) x.High[pin] += dt;
                else x.Low[pin] += dt;
            }
            x.AccTime = t;
        }

        private void UpdateIoc()
        {
            var any = false;
            for(var n = 0; n < Ports; n++) any |= g[n].Reg[RegIocf] != 0;
            soc?.IocChanged(any);
        }

        // The pads' drive and levels changed (at @t, -1: now): account,
        // record, and sense the edges interrupt-on-change wants
        private void Update(int grp, long t = -1)
        {
            var x = g[grp];
            var drive = Drive(x, out var level);
            if(t < 0) t = Now();
            if(drive != x.PadMask || (level & drive) != x.PadLevel)
            {
                Account(x, t);
                x.PadMask = drive;
                x.PadLevel = (byte)(level & drive);
            }
            var input = Level(x);
            var changed = (byte)(input ^ x.TracePads);
            if(recording && changed != 0)
            {
                for(var pin = 0; pin < Pins; pin++)
                {
                    if((changed & (1 << pin)) != 0) records.Add(Tuple.Create(t, grp * Pins + pin, (input >> pin) & 1));
                }
            }
            x.TracePads = input;
            var rise = (byte)(input & ~x.InLast);
            var fall = (byte)(~input & x.InLast);
            var edges = (byte)(((rise & x.Reg[RegIocp]) | (fall & x.Reg[RegIocn])) & x.Impl);
            x.InLast = input;
            if(edges != 0)
            {
                x.Reg[RegIocf] |= edges;
                UpdateIoc();
            }
        }

        private class Group
        {
            public byte[] Reg = new byte[NRegs];
            public byte Impl, ExtMask, ExtLevel, InLast, PerMask, PerLevel, PadMask, PadLevel, TracePads;
            public long AccTime;
            public long[] High = new long[Pins], Low = new long[Pins];
        }

        private readonly IMachine machine;
        private readonly Group[] g = new Group[Ports];
        private readonly HashSet<int> probed = new HashSet<int>();
        private readonly List<Tuple<long, int, int>> records = new List<Tuple<long, int, int>>();
        private bool recording;
        private PP_Pic16Soc soc;
    }
}

namespace Antmicro.Renode.Peripherals.UART
{
    using Antmicro.Renode.Peripherals.GPIOPort;
    using Antmicro.Renode.Peripherals.Miscellaneous;

    // EUSARTn of a PIC16 (pp-qemu's pic16_periph.c): its registers are the
    // device's SFRs (PP_Pic16Soc); this peripheral is the UART Renode
    // connects terminals to, and its own bus window reads 0. While a pad is
    // probed (PP_Pic16Port.Probe) each frame goes on the TX pads PPS selects
    // bit by bit, as pp-qemu's PpWire draws it (hw/misc/pp_wire.c): start, 8
    // data bits LSB first, stop, a bit every Fosc / (64, 16 or 4 (SPnBRG +
    // 1)) ns as an exact fraction, each edge rounded down to the ns from the
    // frame's start; a frame that follows the last within a bit time starts
    // where it ended. TakeSent gives each character with the virtual time
    // it went into the shift register (the recorder's UART_TX).
    public class PP_Pic16Eusart : IBytePeripheral, IKnownSize, IUART
    {
        public PP_Pic16Eusart(IMachine machine)
        {
            this.machine = machine;
            txTimer = new PP_Pic16Timer(machine, this, "eusart-tx", () => TxDone(txTimer.At));
            wireTimer = new PP_Pic16Timer(machine, this, "eusart-wire", () => RunWire(wireTimer.At));
        }

        public long Size => 0x10;

        public byte ReadByte(long offset) => 0;

        public void WriteByte(long offset, byte value)
        {
        }

        public void Reset()
        {
            ResetState();
        }

        // -- IUART -------------------------------------------------------------

        public event Action<byte> CharReceived;

        // A character from the host: into RCnREG when the receiver takes it
        public void WriteChar(byte value)
        {
            inject.Enqueue(value);
            Drain();
        }

        public uint BaudRate => 115200;

        public Bits StopBits => Bits.One;

        public Parity ParityBit => Parity.None;

        // Virtual time (s) of every '\n' sent
        public string LineEnds => string.Join(",", lineEnds.Select(t => (t / 1e9).ToString("F6", CultureInfo.InvariantCulture)));

        // The characters sent since the last call: "t_ns byte" a line
        public string TakeSent()
        {
            var sb = new StringBuilder();
            foreach(var s in sent) sb.AppendFormat(CultureInfo.InvariantCulture, "{0} {1}\n", s.Item1, s.Item2);
            sent.Clear();
            return sb.ToString();
        }

        // -- the device's side ---------------------------------------------------

        // The level the frame puts on the TX pads now; -1: none (idle)
        public int WireLevel { get; private set; } = -1;

        internal void Attach(PP_Pic16Soc s, int id)
        {
            soc = s;
            this.id = id;
            txif = s.Flag($"TX{id}IF", out txifBit);
            rcif = s.Flag($"RC{id}IF", out rcifBit);
        }

        internal void ResetState()
        {
            txTimer.Del();
            wireTimer.Del();
            edges.Clear();
            wirePos = 0;
            wireEnd = 0;
            WireLevel = -1;
            tsrBusy = false;
            txregFull = false;
            rxFull = false;
            Update();
        }

        internal void TxregWrite(byte val)
        {
            if(!TxOn())
            {
                this.Log(LogLevel.Warning, "TXREG written with the transmitter off (TXEN, SPEN)");
                return;
            }
            if(txregFull)
            {
                this.Log(LogLevel.Warning, "TXREG written while full (TXIF 0); the character is lost");
            }
            else if(tsrBusy)
            {
                txreg = val;
                txregFull = true;
            }
            else
            {
                Shift(val, PP_Pic16Timer.NowNs(machine));
            }
            Update();
        }

        internal byte RcregRead()
        {
            var val = rx;
            rxFull = false;
            Update();
            Drain();
            return val;
        }

        internal void CtrlWrite()
        {
            if(!TxOn()) txregFull = false;      // TXEN or SPEN off: TXREG empties
            Update();
            soc?.EusartPads(-1);
            Drain();
        }

        internal bool TxOn() => soc != null && (soc.Get($"TX{id}STA") & TxstaTxen) != 0 &&
                                (soc.Get($"RC{id}STA") & RcstaSpen) != 0;

        // TX idles high; BAUDxCON.SCKP inverts it in asynchronous mode
        internal int IdleLevel() => soc != null && (soc.Get($"BAUD{id}CON") & BaudconSckp) != 0 ? 0 : 1;

        private const byte TxstaTrmt = 0x02, TxstaBrgh = 0x04, TxstaTxen = 0x20;
        private const byte RcstaCren = 0x10, RcstaSpen = 0x80;
        private const byte BaudconBrg16 = 0x08, BaudconSckp = 0x10;

        // The bit time as a fraction, @num / @den ns; false while Fosc does
        // not run (pp-qemu's eusart_bit)
        private bool Bit(out ulong num, out ulong den)
        {
            num = den = 0;
            var brgh = (soc.Get($"TX{id}STA") & TxstaBrgh) != 0;
            var brg16 = (soc.Get($"BAUD{id}CON") & BaudconBrg16) != 0;
            var brg = (uint)soc.Get($"SP{id}BRGL") | (brg16 ? (uint)soc.Get($"SP{id}BRGH") << 8 : 0);
            var div = brgh && brg16 ? 4u : brgh || brg16 ? 16u : 64u;
            if(soc.FoscHz == 0) return false;
            num = (ulong)div * (brg + 1) * 1000000000UL;
            den = soc.FoscHz;
            return true;
        }

        // @n bit times in ns, rounded down (pp-qemu's pp_wire_ns)
        private static long WireNs(ulong n, ulong num, ulong den) => (long)(n * num / den);

        private void Update()
        {
            if(soc == null) return;
            var sta = soc.SfrAddr($"TX{id}STA");
            soc.SetMem(sta, (byte)((soc.Mem(sta) & ~TxstaTrmt) | (tsrBusy ? 0 : TxstaTrmt)));
            if(txif >= 0)
            {
                var on = TxOn() && !txregFull;
                soc.SetMem(txif, (byte)(on ? soc.Mem(txif) | (1 << txifBit) : soc.Mem(txif) & ~(1 << txifBit)));
            }
            if(rcif >= 0)
            {
                soc.SetMem(rcif, (byte)(rxFull ? soc.Mem(rcif) | (1 << rcifBit) : soc.Mem(rcif) & ~(1 << rcifBit)));
            }
            soc.IrqUpdate();
        }

        // @c into the shift register at @now: out on the UART, the frame on
        // the pads while probed, its end timed (pp-qemu's eusart_shift)
        private void Shift(byte c, long now)
        {
            var start = now;
            if(c == (byte)'\n') lineEnds.Add(now);
            if(soc.Port?.Recording ?? false) sent.Add(Tuple.Create(now, (int)c));
            CharReceived?.Invoke(c);
            if(!Bit(out var num, out var den)) return;      // no clock: at once
            if(soc.Port?.Probing ?? false)
            {
                // Back to back: on from the last frame's end (pp_wire_send)
                if(wireEnd != 0 && now >= wireEnd && now - wireEnd < WireNs(1, num, den)) start = wireEnd;
                var bits = (uint)c << 1 | 1u << 9;
                if(IdleLevel() == 0) bits ^= 0x3ff;
                Send(bits, num, den, start);
            }
            tsrBusy = true;
            txTimer.Mod(start + WireNs(FrameBits, num, den));
        }

        // A frame's levels from @start, queued behind one still being drawn
        // (pp_wire_send_segs)
        private void Send(uint bits, ulong num, ulong den, long start)
        {
            int last;
            if(wirePos < edges.Count && start >= edges[edges.Count - 1].Item1)
            {
                edges.RemoveRange(0, wirePos);
                wirePos = 0;
                last = edges[edges.Count - 1].Item2;
            }
            else
            {
                edges.Clear();
                wirePos = 0;
                last = -3;
            }
            for(var i = 0; i < FrameBits; i++)
            {
                var level = (int)(bits >> i) & 1;
                if(level != last)
                {
                    last = level;
                    edges.Add(Tuple.Create(start + WireNs((ulong)i, num, den), level));
                }
            }
            wireEnd = start + WireNs(FrameBits, num, den);
            RunWire(PP_Pic16Timer.NowNs(machine));
        }

        // Draw the edges due by @now, each at its own time; wake for the next
        private void RunWire(long now)
        {
            while(wirePos < edges.Count && edges[wirePos].Item1 <= now)
            {
                var e = edges[wirePos++];
                if(e.Item2 != WireLevel)
                {
                    WireLevel = e.Item2;
                    soc?.EusartPads(e.Item1);
                }
            }
            if(wirePos < edges.Count) wireTimer.Mod(edges[wirePos].Item1);
        }

        private void TxDone(long at)
        {
            tsrBusy = false;
            if(txregFull && TxOn())
            {
                txregFull = false;
                Shift(txreg, at);
            }
            else if(WireLevel >= 0)
            {
                // Back to idle (pp_wire_set(-1)), after the stop bit
                RunWire(at);
                wireTimer.Del();
                edges.Clear();
                wirePos = 0;
                WireLevel = -1;
                soc?.EusartPads(at);
            }
            Update();
        }

        private void Drain()
        {
            if(soc == null) return;
            var rcsta = soc.Get($"RC{id}STA");
            while(inject.Count > 0 && (rcsta & (RcstaSpen | RcstaCren)) == (RcstaSpen | RcstaCren) && !rxFull)
            {
                rx = inject.Dequeue();
                rxFull = true;
                Update();
            }
        }

        private const int FrameBits = 10;           // start, 8 data bits, stop

        private readonly IMachine machine;
        private readonly PP_Pic16Timer txTimer, wireTimer;
        private readonly Queue<byte> inject = new Queue<byte>();
        private readonly List<long> lineEnds = new List<long>();
        private readonly List<Tuple<long, int>> sent = new List<Tuple<long, int>>();
        private readonly List<Tuple<long, int>> edges = new List<Tuple<long, int>>();
        private int wirePos;
        private long wireEnd;
        private PP_Pic16Soc soc;
        private int id, txif, rcif, txifBit, rcifBit;
        private bool tsrBusy, txregFull, rxFull;
        private byte txreg, rx;
    }
}
