//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PIO (11004) controllers and their pads for Renode, with the MATRIX's
// CCFG_SYSIO: a port of pp-qemu's hw/gpio/mchp_pio.c (DS60001527J 32 and
// 19.4).
//
// One PP_SamPioBank is the "port" of the platform: it holds a PP_SamPio
// register block per group (@tables, ';'-separated, PIOA first; the
// groups sit @stride bytes apart from its base) and makes the pads, by
// pp-qemu's priorities: a short is not modelled here; the PIO's own drive
// (PIO_PSR & PIO_OSR, a multi-drive line only while low), the peripheral
// function PIO_ABCDSR selects while that peripheral drives it, an external
// driver (Drive: the bench, a button), the pull-up (PIO_PUSR reads 1 while
// off), else 0. PB4-PB7 and PB12 are system pins (JTAG/SWD, ERASE) until
// CCFG_SYSIO gives them to the PIO: the PIO does not drive or read them.
// PIO_PDSR reads the pads, frozen while the group's peripheral clock is off
// (32.5.8); the input change, edge and level interrupts (PIO_ISR cleared on
// read, PIO_AIMMR, PIO_ELSR, PIO_FRLHSR) take the peripheral clock. Input
// filters and Schmitt triggers store; lines change at once. Not modelled:
// parallel capture, the lock bits, write protection.
//
// Peripherals: @signals ("pin:function:instance:group:index,...") says
// which pads carry which signal; a model drives its signal on all of them
// (IPP_Port.DriveSignal), and models that read a pad muxed to them get its
// level (IPP_PadUser.PadIn: pp-qemu's "func-in") for the @inputs groups
// ("instance:group,..."). Numbered outputs 0.. are the groups' IRQ lines.
// The bench reads State() ("DRIVEN PADS PULLS" per group, hex) and drives
// pads with Drive(pin, level), as on PP_Port.
//

using System;
using System.Collections.Generic;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Miscellaneous;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // One PIO controller: its registers, its event detector
    public class PP_SamPio : PP_SamBlock
    {
        public PP_SamPio(IMachine machine, string table, long size, int pid,
            PP_SamPioBank bank, int group)
            : base(machine, table, size, pid)
        {
            this.bank = bank;
            this.group = group;
        }

        // The registers by name, at their offsets (DS 32.6): the bank reads
        // them at every pad update, too often for a lookup by name
        private static readonly Dictionary<string, int> Off = new Dictionary<string, int>
        {
            { "PIO_PSR", 0x08 }, { "PIO_OSR", 0x18 }, { "PIO_ODSR", 0x38 }, { "PIO_PDSR", 0x3C },
            { "PIO_IMR", 0x48 }, { "PIO_ISR", 0x4C }, { "PIO_MDSR", 0x58 }, { "PIO_PUSR", 0x68 },
            { "PIO_ABCDSR0", 0x70 }, { "PIO_ABCDSR1", 0x74 }, { "PIO_PPDSR", 0x98 },
            { "PIO_OWSR", 0xA8 }, { "PIO_AIMMR", 0xB8 }, { "PIO_ELSR", 0xC8 }, { "PIO_FRLHSR", 0xD8 },
        };

        public uint R(string name) => Peek(Off[name], 4);

        private void W(string name, uint value) => Poke(Off[name], 4, value);

        public bool ClockOn => Pclk();

        // The lines as the PIO reads them: a system pin is not its line
        private uint In() => bank.Pads(group) & ~bank.SystemMask(group);

        // The event detector of DS Figure 32-6, over the lines that changed
        public void Detect(uint inv)
        {
            var changed = inv ^ inLast;
            var aim = R("PIO_AIMMR");
            var level = R("PIO_ELSR");
            var high = R("PIO_FRLHSR");
            var rise = changed & inv;
            var fall = changed & ~inv;
            inLast = inv;
            if(!Pclk()) return;
            isr |= changed & ~aim;
            isr |= aim & ~level & ((rise & high) | (fall & ~high));
            // A level holds its flag for as long as it lasts
            isr |= aim & level & ~(inv ^ high);
            UpdateIrq();
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Offset == 0x3C) return Pclk() ? In() : frozen;
            var v = isr;                // PIO_ISR
            if(sideEffects)
            {
                isr = 0;
                // A level that lasts sets its flag again
                inLast = In();
                if(Pclk())
                {
                    isr |= R("PIO_AIMMR") & R("PIO_ELSR") & ~(inLast ^ R("PIO_FRLHSR"));
                }
            }
            return v;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            switch(r.Name)
            {
                case "PIO_ODSR":
                    // A direct write reaches only the lines PIO_OWSR lets through
                    var ows = R("PIO_OWSR");
                    W("PIO_ODSR", (oldValue & ~ows) | (written & ows));
                    break;
                case "PIO_PUER":
                    // DS 32.5.1: the pull-up and the pull-down exclude each
                    // other: a line with its pull-down on keeps its pull-up off
                    W("PIO_PUSR", R("PIO_PUSR") | (oldValue & ~R("PIO_PPDSR")));
                    break;
                case "PIO_PPDER":
                    W("PIO_PPDSR", R("PIO_PPDSR") | (oldValue & ~R("PIO_PUSR")));
                    break;
            }
            // A write that changed nothing changes no pad (the polling loops
            // of Harmony's examples write the LED's level again and again)
            if(Get(Storage(r), idx) == oldValue) return;
            bank?.Update(group);
        }

        protected override bool IrqPending() => Pclk() && (isr & R("PIO_IMR")) != 0;

        protected override void OnPclk(int k, bool on)
        {
            if(on)
            {
                inLast = In();
            }
            UpdateIrq();
        }

        // Before a gate changes: what PDSR freezes at
        protected override void OnClockPre()
        {
            if(Pclk()) frozen = In();
        }

        protected override void ResetHold()
        {
            isr = 0;
            frozen = 0;
        }

        protected override void ResetExit()
        {
            if(bank == null) return;
            inLast = In();
            bank.Update(group);
        }

        private readonly PP_SamPioBank bank;
        private readonly int group;
        private uint isr, inLast, frozen;
    }

    // The MATRIX: CCFG_SYSIO gives the system pins to the PIO
    public class PP_SamMatrix : PP_SamBlock
    {
        public PP_SamMatrix(IMachine machine, string table, long size = 0x400, int pid = -1)
            : base(machine, table, size, pid)
        {
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) => Tell();

        protected override void ResetExit() => Tell();
    }

    public class PP_SamPioBank : IBytePeripheral, IWordPeripheral, IDoubleWordPeripheral,
        IKnownSize, INumberedGPIOOutput, IPP_Port, IPP_SamClockUser
    {
        public PP_SamPioBank(IMachine machine, string tables, string pids, long stride = 0x200,
            long slot = 0x168, string signals = "", string inputs = "", string matrix = "")
        {
            this.machine = machine;
            this.stride = stride;
            var t = tables.Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries);
            var p = pids.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries).Select(int.Parse).ToArray();
            groups = t.Length;
            extMask = new uint[groups];
            extLevel = new uint[groups];
            fnMask = new uint[groups, Funcs];
            fnLevel = new uint[groups, Funcs];
            padMask = new uint[groups];
            padLevel = new uint[groups];
            sysMask = new uint[groups];
            finSel = new int[groups * 32];
            finKey = new uint[groups][];
            padsNow = new uint[groups];
            var outs = new Dictionary<int, IGPIO>();
            pio = new PP_SamPio[groups];
            for(var g = 0; g < groups; g++)
            {
                pio[g] = new PP_SamPio(machine, t[g], slot, g < p.Length ? p[g] : -1, this, g);
                outs[g] = pio[g].IRQ;
            }
            Connections = outs;
            foreach(var item in Items(signals))
            {
                var f = item.Split(':');
                var pin = int.Parse(f[0]);
                var fn = int.Parse(f[1]);
                var key = Key(f[2], f[3], int.Parse(f[4]));
                if(!sigPins.TryGetValue(key, out var list)) sigPins[key] = list = new List<int[]>();
                list.Add(new[] { pin, fn });
                sigOwner[key] = new[] { f[2], f[3], f[4] };
                if(!sigAt.TryGetValue(pin * Funcs + fn, out var keys)) sigAt[pin * Funcs + fn] = keys = new List<string>();
                keys.Add(key);
            }
            var takes = new HashSet<string>(Items(inputs));
            foreach(var kv in sigOwner)
            {
                if(takes.Contains(kv.Value[0] + ":" + kv.Value[1])) inKeys.Add(kv.Key);
            }
            this.matrix = matrix;
        }

        private const int Funcs = 4;
        private const uint SysioPins = (1u << 4) | (1u << 5) | (1u << 6) | (1u << 7) | (1u << 12);
        private const int SysioGroup = 1;           // PIOB

        public long Size => groups * stride;

        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        public void Reset()
        {
            Array.Clear(finSel, 0, finSel.Length);
            started = true;
            Array.Clear(finKey, 0, finKey.Length);
            for(var g = 0; g < groups; g++) pio[g].Reset();
            UpdateSysio();
        }

        public void SamClocks(bool pre)
        {
            foreach(var p in pio) p.SamClocks(pre);
        }

        // -- the pads ------------------------------------------------------------

        public uint SystemMask(int g) => sysMask[g];

        // Lines of group @g under the peripheral selected, not the PIO
        private uint Periph(int g, out uint level)
        {
            var psr = pio[g].R("PIO_PSR");
            var sr0 = pio[g].R("PIO_ABCDSR0");
            var sr1 = pio[g].R("PIO_ABCDSR1");
            uint mask = 0;
            level = 0;
            for(var f = 0; f < Funcs; f++)
            {
                var sel = ~psr & ((f & 1) != 0 ? sr0 : ~sr0) & ((f & 2) != 0 ? sr1 : ~sr1);
                mask |= sel & fnMask[g, f];
                level |= sel & fnLevel[g, f];
            }
            return mask;
        }

        // Lines the PIO drives: outputs, multi-drive ones only while low
        private uint Drive(int g)
        {
            var p = pio[g];
            return p.R("PIO_PSR") & p.R("PIO_OSR") & ~(p.R("PIO_MDSR") & p.R("PIO_ODSR")) & ~sysMask[g];
        }

        private uint Pullup(int g) => ~pio[g].R("PIO_PUSR");

        private uint Pulldown(int g) => ~pio[g].R("PIO_PPDSR");

        // The level of every pad of group @g, as the last update left it
        // (every change of a pad's drivers updates its group)
        public uint Pads(int g) => padsNow[g];

        private uint ComputePads(int g)
        {
            var odsr = pio[g].R("PIO_ODSR");
            var drive = Drive(g);
            var periph = Periph(g, out var plevel) & ~drive;
            var ext = extMask[g] & ~drive & ~periph;
            var up = Pullup(g) & ~drive & ~periph & ~ext;
            return (odsr & drive) | (plevel & periph) | (extLevel[g] & ext) | up;
        }

        private uint Driven(int g) => Drive(g) | Periph(g, out _);

        private uint Pulls(int g)
        {
            var free = ~Drive(g) & ~Periph(g, out _);
            return (Pullup(g) | Pulldown(g)) & free;
        }

        // Pin @pin of group @g: the function it is handed to, or -1 for the PIO
        private int Function(int g, int pin)
        {
            var p = pio[g];
            if(((p.R("PIO_PSR") >> pin) & 1) != 0) return -1;
            return (int)(((p.R("PIO_ABCDSR0") >> pin) & 1) | (((p.R("PIO_ABCDSR1") >> pin) & 1) << 1));
        }

        public void Update(int g)
        {
            if(g >= groups) return;
            var pads = padsNow[g] = ComputePads(g);
            var driven = Driven(g);
            padMask[g] = driven;
            padLevel[g] = pads & driven;
            // "func-in": a pad's level to the function it is muxed to (only
            // when a pad, PIO_PSR or PIO_ABCDSR changed, and someone listens)
            var key = new[] { pads, pio[g].R("PIO_PSR"), pio[g].R("PIO_ABCDSR0"), pio[g].R("PIO_ABCDSR1") };
            var muxChanged = inKeys.Count != 0 &&
                (finKey[g] == null || !System.Linq.Enumerable.SequenceEqual(key, finKey[g]));
            finKey[g] = key;
            for(var pin = 0; muxChanged && pin < 32; pin++)
            {
                var n = g * 32 + pin;
                var f = Function(g, pin);
                var fin = f >= 0 && ((pads >> pin) & 1) != 0 ? f + 1 : 0;
                if(fin == finSel[n]) continue;
                if(finSel[n] != 0) FuncIn(n, finSel[n] - 1, false);
                finSel[n] = fin;
                if(fin != 0) FuncIn(n, fin - 1, true);
            }
            pio[g].Detect(pads & ~sysMask[g]);
            CheckWatches();
        }

        private void UpdateAll()
        {
            for(var g = 0; g < groups; g++) Update(g);
        }

        private void FuncIn(int pin, int fn, bool level)
        {
            if(!sigAt.TryGetValue(pin * Funcs + fn, out var keys)) return;
            foreach(var key in keys)
            {
                if(!inKeys.Contains(key)) continue;
                var o = sigOwner[key];
                if(machine.TryGetByName<IPeripheral>("sysbus." + o[0], out var p) && p is IPP_PadUser u)
                {
                    u.PadIn(o[1], int.Parse(o[2]), level);
                }
            }
        }

        // CCFG_SYSIO (DS 19.4): PB4-PB7, PB12 are system pins until given
        public void UpdateSysio()
        {
            matrixHooked = true;
            if(groups <= SysioGroup) return;
            uint sysio = 0;
            if(matrix != "" && machine.TryGetByName<IPeripheral>("sysbus." + matrix, out var m) &&
               m is PP_RegBlock rb)
            {
                rb.Listen(UpdateSysio);         // once: Listen keeps one of each
                sysio = rb.Value("CCFG_SYSIO");
            }
            sysMask[SysioGroup] = SysioPins & ~sysio;
            Update(SysioGroup);
        }

        // -- the bench -----------------------------------------------------------

        public void Drive(int pin, int level)
        {
            int g = pin / 32, n = pin % 32;
            if(g >= groups) return;
            var bit = 1u << n;
            if(level < 0)
            {
                extMask[g] &= ~bit;
            }
            else
            {
                extMask[g] |= bit;
                extLevel[g] = level != 0 ? extLevel[g] | bit : extLevel[g] & ~bit;
            }
            Update(g);
        }

        public string State()
        {
            HookMatrix();
            return string.Join(" ", Enumerable.Range(0, groups).Select(g =>
                $"{Driven(g):X8} {Pads(g):X8} {Pulls(g):X8}"));
        }

        // -- IPP_Port ------------------------------------------------------------

        public void DriveSignal(string instance, string group, int index, int level)
        {
            if(!sigPins.TryGetValue(Key(instance, group, index), out var pins)) return;
            var touched = new HashSet<int>();
            foreach(var p in pins)
            {
                int g = p[0] / 32, bit = p[0] % 32, f = p[1];
                if(g >= groups) continue;
                var m = 1u << bit;
                fnMask[g, f] = level >= 0 ? fnMask[g, f] | m : fnMask[g, f] & ~m;
                fnLevel[g, f] = level > 0 ? fnLevel[g, f] | m : fnLevel[g, f] & ~m;
                touched.Add(g);
            }
            foreach(var g in touched) Update(g);
        }

        public bool SignalActive(string instance, string group, int index)
        {
            if(!sigPins.TryGetValue(Key(instance, group, index), out var pins)) return false;
            return pins.Any(p => p[0] / 32 < groups && Function(p[0] / 32, p[0] % 32) == p[1]);
        }

        public bool PadDriven(int pin, out bool level)
        {
            int g = pin / 32, n = pin % 32;
            level = false;
            if(g >= groups || ((Driven(g) >> n) & 1) == 0) return false;
            level = ((Pads(g) >> n) & 1) != 0;
            return true;
        }

        public void Watch(int pin, Action changed)
        {
            watchPins.Add(pin);
            watchActions.Add(changed);
            watchStates.Add(PadState(pin));
        }

        private int PadState(int pin) => PadDriven(pin, out var level) ? (level ? 2 : 1) : 0;

        private void CheckWatches()
        {
            if(watching) return;
            watching = true;
            try
            {
                for(int pass = 0, changed = 1; changed != 0 && pass < 8; pass++)
                {
                    changed = 0;
                    for(var i = 0; i < watchPins.Count; i++)
                    {
                        var st = PadState(watchPins[i]);
                        if(st == watchStates[i]) continue;
                        watchStates[i] = st;
                        changed++;
                        watchActions[i]();
                    }
                    // integration: IPP_Port.WatchLevel (renode/bz's), as PP_Port
                    for(var i = 0; i < levelPins.Count; i++)
                    {
                        var level = PadLevel(levelPins[i]);
                        if(level == levelStates[i]) continue;
                        levelStates[i] = level;
                        changed++;
                        levelActions[i](level);
                    }
                }
            }
            finally
            {
                watching = false;
            }
        }

        // integration: IPP_Port.WatchLevel, added by renode/bz after renode/sam7
        // branched: pad @pin's level, whoever drives it, now and at each change
        public void WatchLevel(int pin, Action<bool> changed)
        {
            var level = PadLevel(pin);
            levelPins.Add(pin);
            levelActions.Add(changed);
            levelStates.Add(level);
            changed(level);
        }

        private bool PadLevel(int pin) => pin / 32 < groups && ((Pads(pin / 32) >> (pin % 32)) & 1) != 0;

        private readonly List<int> levelPins = new List<int>();
        private readonly List<bool> levelStates = new List<bool>();
        private readonly List<Action<bool>> levelActions = new List<Action<bool>>();

        // -- register accesses ---------------------------------------------------

        // At the first access: the matrix's SYSIO, every group's pads
        private void HookMatrix()
        {
            if(!matrixHooked) UpdateSysio();
            if(started) return;
            started = true;
            UpdateAll();
        }

        private PP_SamPio At(long offset, out long off)
        {
            HookMatrix();
            var g = (int)(offset / stride);
            off = offset % stride;
            return g < groups ? pio[g] : null;
        }

        public byte ReadByte(long offset) => At(offset, out var o)?.ReadByte(o) ?? 0;
        public ushort ReadWord(long offset) => At(offset, out var o)?.ReadWord(o) ?? 0;
        public uint ReadDoubleWord(long offset) => At(offset, out var o)?.ReadDoubleWord(o) ?? 0;
        public void WriteByte(long offset, byte value) => At(offset, out var o)?.WriteByte(o, value);
        public void WriteWord(long offset, ushort value) => At(offset, out var o)?.WriteWord(o, value);
        public void WriteDoubleWord(long offset, uint value) => At(offset, out var o)?.WriteDoubleWord(o, value);

        private static string Key(string instance, string group, int index) => instance + ":" + group + ":" + index;

        private static IEnumerable<string> Items(string s) =>
            s.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);

        private readonly IMachine machine;
        private readonly int groups;
        private readonly long stride;
        private readonly string matrix;
        private bool matrixHooked;
        private readonly PP_SamPio[] pio;
        private readonly uint[] extMask, extLevel, padMask, padLevel, sysMask;
        private readonly uint[,] fnMask, fnLevel;
        private readonly int[] finSel;
        private readonly uint[][] finKey;
        private readonly uint[] padsNow;
        private bool started;
        private readonly Dictionary<string, List<int[]>> sigPins = new Dictionary<string, List<int[]>>();
        private readonly Dictionary<string, string[]> sigOwner = new Dictionary<string, string[]>();
        private readonly Dictionary<int, List<string>> sigAt = new Dictionary<int, List<string>>();
        private readonly HashSet<string> inKeys = new HashSet<string>();
        private readonly List<int> watchPins = new List<int>();
        private readonly List<Action> watchActions = new List<Action>();
        private readonly List<int> watchStates = new List<int>();
        private bool watching;
    }
}
