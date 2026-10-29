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
// - Read-only status bits named ...RDY read 1: oscillators and PLLs are
//   ready at once (pp-qemu's clock models do the same in their own way).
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
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The clock tree (PP_Gclk, compiled after this file): a peripheral
    // channel's period in QEMU's Clock units (2^-32 ns), 0 stopped
    public interface IPP_ClockTree : IPeripheral
    {
        ulong ChannelPeriod(int channel);
    }

    public class PP_RegBlock : IBytePeripheral, IWordPeripheral, IDoubleWordPeripheral,
        IKnownSize
    {
        public PP_RegBlock(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1)
        {
            this.machine = machine;
            this.gclkChannel = gclkChannel;
            Size = size;
            IRQ = new GPIO();
            Load(table);
            storage = new byte[regsSize];
            ResetRegisters();
            ResetHold();
        }

        public GPIO IRQ { get; }

        public long Size { get; }

        public string Name { get; private set; } = "";

        public virtual void Reset()
        {
            ResetRegisters();
            ResetHold();
            ResetExit();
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
        // "view VALUE NAME", "irq FLAG ENABLE", "reg NAME OFFSET SIZE COUNT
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
                    case "ovr": view.Overrides.Add(new[] { Num(f[1]), Num(f[2]), Num(f[3]) }); break;
                    case "fuse":
                        view.Fuses.Add(new[] { Num(f[1]), Num(f[2]), Num(f[3]), Num(f[4]) });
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
                Poke((int)f[0], (int)f[1], (reg & ~f[2]) | (f[3] & f[2]));
            }
            if(hasSelector) viewSel = Selector();
        }

        private void SoftReset()
        {
            ResetRegisters();
            ResetHold();
            ResetExit();
            UpdateIrq();
        }

        // -- hooks for models of behaviour -------------------------------------

        protected virtual uint PreRead(Reg r, int idx, uint stored, bool sideEffects) => stored;

        protected virtual void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) { }

        protected virtual void ResetHold() { }

        protected virtual void ResetExit() { }

        protected virtual bool IsEnabled() => ctrl != null && (Get(ctrl, 0) & CtrlEnable) != 0;

        protected virtual bool IrqPending() => PendingFlags() != 0;

        // The period of the instance's GCLK channel (PP_Gclk, Clock units of
        // 2^-32 ns), 0 when it does not run
        protected ulong GclkPeriod()
        {
            if(gclkChannel < 0) return 0;
            var gclk = Peer<IPP_ClockTree>("gclk");
            return gclk == null ? 0 : gclk.ChannelPeriod(gclkChannel);
        }

        protected bool GclkOn() => GclkPeriod() != 0;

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
                this.name = name;
                this.fire = fire;
                handler = OnTime;
            }

            public bool Armed { get; private set; }

            public void Mod(long atNs)
            {
                var now = owner.NowNs();
                var delay = (ulong)Math.Max(1, atNs - now);
                at = now + (long)delay;
                Armed = true;
                var entry = new ClockEntry(delay, 1000000000, handler, owner, name, true,
                                           Direction.Ascending, WorkMode.OneShot, 1);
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
                fire(at);
            }

            private readonly PP_RegBlock owner;
            private readonly string name;
            private readonly Action<long> fire;
            private readonly Action handler;
            private long at;
        }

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

        public uint Field(string reg, string field, int idx = 0)
        {
            var m = Mask(reg, field);
            return m == 0 ? 0 : (Value(reg, idx) & m) >> (int)Ctz(m);
        }

        // Another peripheral of the platform by its name ("gclk")
        protected T Peer<T>(string name) where T : class, IPeripheral
        {
            return machine.TryGetByName<T>("sysbus." + name, out var p) ? p : null;
        }

        // Whether reads change state (pre_read hooks): the IRQ follows them
        protected virtual bool ReadsHaveEffects => false;

        protected uint PendingFlags()
        {
            if(intflag == null || intenset == null) return 0;
            return Get(intflag, 0) & Get(Storage(intenset), 0);
        }

        public void UpdateIrq() => IRQ.Set(IrqPending());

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
        }

        protected readonly IMachine machine;
        private readonly int gclkChannel;
        private readonly List<View> views = new List<View>();
        private readonly byte[] storage;
        private View active;
        private Reg ctrl, intflag, intenset;
        private int regsSize, selOffset, selShift, selWidth;
        private bool hasSelector;
        private uint viewSel;
    }
}
