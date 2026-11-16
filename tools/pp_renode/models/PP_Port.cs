//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PORT (U2210) for Renode: the PIC32CM / SAM D2x register file per group
// (0x80 apart: DIR, OUT with their CLR/SET/TGL aliases, IN, CTRL, WRCONFIG,
// EVCTRL, PMUX[16], PINCFG[32]) and the pads they make, by the rules of
// pp-qemu's PORT model (hw/gpio/mchp_port.c, checked on PIC32CM MC00
// silicon). A pad is the PORT's output where DIR drives it and no
// peripheral function has it, else the peripheral function the pin is
// muxed to when that peripheral drives it, else an external driver, else
// the pull resistor of an input towards OUT (not while an output
// peripheral holds the pad floating), else 0 floating. IN shows the pads
// whose input buffer (PINCFG.INEN) is on.
//
// Peripherals: @signals ("pin:function:instance:group:index,...", pin =
// group * 32 + n) says which pads carry which peripheral signal, as the
// descriptor's signal table does. A model drives its signal on all of them
// (IPP_Port.DriveSignal: pp-qemu's "pmux-in"), and is told when one of
// them gets or loses that function (IPP_PadUser.PadActiveChanged: the OR
// of "pmux-active"). The peripheral inputs @inputs lists ("instance:group,
// ...") get their pads' level while muxed to them, OR-ed (IPP_PadUser.PadIn:
// pp-qemu's "func-in"). Numbered outputs 0-16 are the EIC's EXTINT0-15 and
// NMI: the pads whose PMUX selects function A, OR-ed per input (pp-qemu's
// pic32cm_connect_eic()), from @extint ("pin:input,...").
//
// The bench drives pads with Drive(pin, level) (level 0, 1, or -1 to let
// go) and reads them with State(): "DRIVEN PADS PULLS" per group, hex.
// Models watch pads they read as analog inputs (Watch: the AC). An analog
// source off the chip puts millivolts on a pad with DriveMv(pin, mv) (-1
// lets go): the ADCs and ACs read them on that pad's AIN (IPP_AnalogPads).
// renode/mips: the bench probes pads (Probe, pp-qemu's pp-trace.probe):
// each change of a probed pad is recorded at its virtual time, and Edges()
// hands the record over. A serial model draws its frames bit by bit while
// a pad it reaches is probed (Probed), stamping each edge with its timer's
// instant (At). DriveFunction(pin, function, level) drives one pad's
// function directly (pp-qemu's "pmux-in" of that pad: the PIC32 PPS).
// @resetValues ("offset:size:value,...") holds the descriptor's reset overrides
// (SWCLK's pin muxed at reset). Loaded with "include @PP_Port.cs", after
// PP_RegBlock.cs.
//
// renode/cosim: a circuit simulated outside Renode registers on the PORT
// ("cosim: Miscellaneous.PP_Cosim @ port"). The PORT tells it of every
// pad's state at its virtual time (Observe: pp-qemu's mchp_port_observe()),
// takes the levels the circuit puts on the pads the MCU does not drive
// (Bench: pp-qemu's "pX-bench", over the other external drivers) and
// answers the analog inputs from it (IPP_CircuitPads.PadVoltage).
//

using System;
using System.Collections.Generic;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.Miscellaneous;

namespace Antmicro.Renode.Peripherals.GPIOPort
{
    public class PP_Port : IBytePeripheral, IWordPeripheral, IDoubleWordPeripheral,
        IKnownSize, INumberedGPIOOutput, IPP_Port, IPP_EventUser, IPP_AnalogPads,
        IPP_CircuitPads, IPP_PadStamp,
        IPeripheralContainer<IPP_PadCircuit, NullRegistrationPoint>
    {
        public PP_Port(IMachine machine, int groups = 2, string extint = "",
            string signals = "", string resetValues = "", string inputs = "")
        {
            this.machine = machine;
            this.groups = groups;
            var outs = new Dictionary<int, IGPIO>();
            for(var i = 0; i < FuncInputs; i++) outs[i] = new GPIO();
            Connections = outs;
            foreach(var item in Items(extint))
            {
                var f = item.Split(':');
                funcA.Add(Tuple.Create(int.Parse(f[0]), int.Parse(f[1])));
            }
            foreach(var item in Items(signals))
            {
                var f = item.Split(':');
                var pin = int.Parse(f[0]);
                var fn = int.Parse(f[1]);
                var key = Key(f[2], f[3], int.Parse(f[4]));
                if(!sigPins.TryGetValue(key, out var list)) sigPins[key] = list = new List<int[]>();
                list.Add(new[] { pin, fn });
                if(!sigAt.TryGetValue(pin * Funcs + fn, out var keys))
                {
                    sigAt[pin * Funcs + fn] = keys = new List<string>();
                }
                keys.Add(key);
                sigOwner[key] = new[] { f[2], f[3], f[4] };
            }
            var takes = new HashSet<string>(Items(inputs));
            foreach(var kv in sigOwner)
            {
                if(takes.Contains(kv.Value[0] + ":" + kv.Value[1])) inKeys.Add(kv.Key);
            }
            foreach(var item in Items(resetValues))
            {
                var f = item.Split(':');
                resetOvr.Add(new[] { int.Parse(f[0]), int.Parse(f[1]), int.Parse(f[2]) });
            }
            dir = new uint[groups];
            outv = new uint[groups];
            ctrl = new uint[groups];
            evctrl = new uint[groups];
            extMask = new uint[groups];
            extLevel = new uint[groups];
            benchMask = new uint[groups];
            benchLevel = new uint[groups];
            statDriven = new uint[groups];          // renode/web
            statPads = new uint[groups];
            highNs = new long[groups, 32];
            lowNs = new long[groups, 32];
            fnMask = new uint[groups, Funcs];
            fnLevel = new uint[groups, Funcs];
            fnHiz = new uint[groups, Funcs];
            pmux = new byte[groups, 16];
            pincfg = new byte[groups, 32];
            sel = new int[groups * 32];
            ResetRegisters();
        }

        public long Size => 0x400;

        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        public void Reset()
        {
            ResetRegisters();
            UpdateFunc();
        }

        // -- the bench ---------------------------------------------------------

        // An external driver on a pad (-1: none)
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
            UpdateFunc();
        }

        // -- analog levels on pads (IPP_AnalogPads) -------------------------------

        // An analog source off the chip on a pad, in millivolts (-1: none):
        // "sysbus.port DriveMv 40 1650" is 1.65 V on PB08. It stays across a
        // reset, as an external driver does
        public void DriveMv(int pin, int mv)
        {
            if(pin < 0 || pin / 32 >= groups || PadMv(pin) == (mv < 0 ? -1 : mv)) return;
            if(mv < 0) padMv.Remove(pin);
            else padMv[pin] = mv;
            for(var i = 0; i < mvPins.Count; i++)
            {
                if(mvPins[i] == pin) mvActions[i]();
            }
        }

        public int PadMv(int pin) => padMv.TryGetValue(pin, out var mv) ? mv : -1;

        public void WatchMv(int pin, Action changed)
        {
            mvPins.Add(pin);
            mvActions.Add(changed);
        }

        private readonly Dictionary<int, int> padMv = new Dictionary<int, int>();
        private readonly List<int> mvPins = new List<int>();
        private readonly List<Action> mvActions = new List<Action>();

        // -- [e5x] pp-qemu's "p<g>-in" and "p<g>-in-mask": a group's external
        // levels (setting them drives every pad of the group) and which pads
        // they drive ------------------------------------------------------------

        private uint GetIn(int g) => g < groups ? extLevel[g] & extMask[g] : 0;

        private void SetIn(int g, uint value)
        {
            if(g >= groups) return;
            extLevel[g] = value;
            extMask[g] = uint.MaxValue;
            UpdateFunc();
        }

        private uint GetInMask(int g) => g < groups ? extMask[g] : 0;

        private void SetInMask(int g, uint value)
        {
            if(g >= groups) return;
            extMask[g] = value;
            UpdateFunc();
        }

        public uint PaIn { get => GetIn(0); set => SetIn(0, value); }
        public uint PbIn { get => GetIn(1); set => SetIn(1, value); }
        public uint PcIn { get => GetIn(2); set => SetIn(2, value); }
        public uint PdIn { get => GetIn(3); set => SetIn(3, value); }
        public uint PaInMask { get => GetInMask(0); set => SetInMask(0, value); }
        public uint PbInMask { get => GetInMask(1); set => SetInMask(1, value); }
        public uint PcInMask { get => GetInMask(2); set => SetInMask(2, value); }
        public uint PdInMask { get => GetInMask(3); set => SetInMask(3, value); }

        public string State()
        {
            return string.Join(" ", Enumerable.Range(0, groups).Select(g =>
                $"{Driven(g):X8} {Pads(g):X8} {Pulls(g):X8}"));
        }

        // -- renode/web: the web workspace's parts bench, as pp-qemu's PORT
        // has it (hw/gpio/mchp_port.c: "pX-bench", "pX-pull", "pX-stats") ------

        // The levels on group @g of what is solved off the chip, the web
        // workspace's parts bench or the circuit simulated alongside
        // (PP_Cosim), one of the two at a time: the pads in @mask at
        // @level, over the other external drivers (Drive); the others let go
        public void Bench(int g, uint mask, uint level)
        {
            if(g < 0 || g >= groups) return;
            level &= mask;
            if(benchMask[g] == mask && benchLevel[g] == level) return;
            benchMask[g] = mask;
            benchLevel[g] = level;
            UpdateFunc();
        }

        // A long value into @file instead of through the monitor's terminal
        // (24 KiB of a panel's picture take it 150 ms): property or method
        // @member of the peripheral @path ("sysbus.sercom1.ext1_oledc",
        // "Frame"), as the monitor would print it
        public void Save(string path, string member, string file)
        {
            if(!machine.TryGetByName<IPeripheral>(path, out var p))
            {
                throw new Antmicro.Renode.Exceptions.RecoverableException($"no peripheral {path}");
            }
            var type = p.GetType();
            var property = type.GetProperty(member);
            var method = property == null ? type.GetMethod(member, Type.EmptyTypes) : null;
            if(property == null && method == null)
            {
                throw new Antmicro.Renode.Exceptions.RecoverableException($"{path} has no {member}");
            }
            var value = property != null ? property.GetValue(p) : method.Invoke(p, null);
            System.IO.File.WriteAllText(file, Convert.ToString(value));
        }

        // "<mask> <up>" in hex: the pads of group @g with a pull resistor on,
        // and those of them it pulls up
        public string Pull(int g)
        {
            if(g < 0 || g >= groups) return "0 0";
            var pull = Pulls(g);
            return $"{pull:X} {pull & outv[g]:X}";
        }

        // "<ns> <high0> <low0> ... <high31> <low31>": virtual time and each
        // pad's total time driven high and driven low by the MCU, in ns; the
        // duty cycle between two reads is the difference of the totals. Kept
        // from the first call on (a run nobody watches pays nothing)
        public string Stats(int g)
        {
            if(g < 0 || g >= groups) return "";
            lock(statLock)                      // the CPU accounts too
            {
                if(!statsOn)
                {
                    statNs = NowNs();
                    StatSnapshot();
                    statsOn = true;
                }
                Account();
                var parts = new List<string> { statNs.ToString() };
                for(var n = 0; n < 32; n++)
                {
                    parts.Add(highNs[g, n].ToString());
                    parts.Add(lowNs[g, n].ToString());
                }
                return string.Join(" ", parts);
            }
        }

        private readonly object statLock = new object();

        // Add the time since the last change to the driven pads' totals
        private void Account()
        {
            var now = NowNs();
            var dt = now - statNs;
            statNs = Math.Max(now, statNs);
            if(dt <= 0) return;
            for(var g = 0; g < groups; g++)
            {
                var driven = statDriven[g];
                for(var n = 0; driven != 0 && n < 32; n++)
                {
                    if(((driven >> n) & 1) == 0) continue;
                    if(((statPads[g] >> n) & 1) != 0) highNs[g, n] += dt;
                    else lowNs[g, n] += dt;
                }
            }
        }

        private void StatSnapshot()
        {
            for(var g = 0; g < groups; g++)
            {
                statDriven[g] = Driven(g);
                statPads[g] = Pads(g);
            }
        }

        private bool statsOn;
        private long statNs;
        // -- end renode/web ----------------------------------------------------

        // -- renode/mips: probed pads -------------------------------------------

        // Record pad @pin's changes from now on
        public void Probe(int pin)
        {
            // renode/web: the monitor probes and reads while the CPU runs
            lock(probeLock)
            {
                if(pin < 0 || pin / 32 >= groups || probed.ContainsKey(pin)) return;
                var level = PadLevel(pin);
                probed[pin] = level;
                var bit = 1u << (pin % 32);
                probeMask[pin / 32] |= bit;
                if(level) probeLevel[pin / 32] |= bit;
            }
        }

        // renode/web: every pad of every group (the timeline's recorder, as
        // pp-qemu's keeps them all)
        public void ProbeAll()
        {
            for(var pin = 0; pin < groups * 32; pin++) Probe(pin);
        }

        public bool Probed(int pin) => probed.ContainsKey(pin);

        // The probed pads' changes since the last call, oldest first: a line
        // "t_ns pin level" each
        public string Edges()
        {
            lock(probeLock)
            {
                var text = string.Join("\n", edges.Select(e => $"{e.Item1} {e.Item2} {e.Item3}"));
                edges.Clear();
                return text;
            }
        }

        // The edges that follow happen at @ns (a timer's instant), until the
        // next At(-1)
        public void At(long ns) => stampNs = ns;

        public long StampNs => stampNs;

        // How exactly an edge made by the CPU is timed: one instruction
        public double EdgeResolutionNs()
        {
            var cpu = machine.SystemBus.GetCPUs().OfType<TranslationCPU>().FirstOrDefault();
            return cpu == null || cpu.PerformanceInMips == 0 ? 1000.0 : 1000.0 / cpu.PerformanceInMips;
        }

        // Pad @pin's function @func at @level (0, 1; -1 not driving)
        public void DriveFunction(int pin, int func, int level)
        {
            int g = pin / 32, bit = pin % 32;
            if(g >= groups || func < 0 || func >= Funcs) return;
            var m = 1u << bit;
            fnMask[g, func] = level >= 0 ? fnMask[g, func] | m : fnMask[g, func] & ~m;
            fnHiz[g, func] &= ~m;
            fnLevel[g, func] = level > 0 ? fnLevel[g, func] | m : fnLevel[g, func] & ~m;
            UpdateFunc();
        }

        private void RecordProbes()
        {
            if(probed.Count == 0) return;
            long t = -1;
            lock(probeLock)
            {
                // renode/web: a group's pads once, whatever number of them
                // is probed (all of them, for the timeline)
                for(var g = 0; g < groups; g++)
                {
                    if(probeMask[g] == 0) continue;
                    var pads = Pads(g);
                    var changed = (pads ^ probeLevel[g]) & probeMask[g];
                    if(changed == 0) continue;
                    probeLevel[g] ^= changed;
                    for(var n = 0; n < 32; n++)
                    {
                        if(((changed >> n) & 1) == 0) continue;
                        var level = ((pads >> n) & 1) != 0;
                        probed[g * 32 + n] = level;
                        if(EdgeLimit > 0 && edges.Count >= EdgeLimit)
                        {
                            LostEdges++;        // nobody reads
                            continue;
                        }
                        if(t < 0) t = stampNs >= 0 ? stampNs : NowNs();
                        edges.Add(Tuple.Create(t, g * 32 + n, level ? 1 : 0));
                    }
                }
            }
        }

        private readonly object probeLock = new object();
        private readonly uint[] probeMask = new uint[MaxGroups];
        private readonly uint[] probeLevel = new uint[MaxGroups];
        private const int MaxGroups = 16;

        // renode/web: at most this many edges wait for Edges() (0: no limit;
        // a pad toggling faster than its reader fetches); the rest are counted
        public int EdgeLimit { get; set; }
        public long LostEdges { get; private set; }

        private readonly Dictionary<int, bool> probed = new Dictionary<int, bool>();
        private readonly List<Tuple<long, int, int>> edges = new List<Tuple<long, int, int>>();
        private long stampNs = -1;

        // -- renode/cosim: a circuit simulated alongside ------------------------

        public void Register(IPP_PadCircuit peripheral, NullRegistrationPoint registrationPoint)
        {
            if(circuit != null) throw new ArgumentException("one circuit on the PORT's pads");
            circuit = peripheral;
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);
            peripheral.Attach(this);
        }

        public void Unregister(IPP_PadCircuit peripheral)
        {
            if(circuit == peripheral)
            {
                circuit = null;
                observer = null;
            }
            machine.UnregisterAsAChildOf(this, peripheral);
        }

        public IEnumerable<NullRegistrationPoint> GetRegistrationPoints(IPP_PadCircuit peripheral) =>
            circuit == peripheral ? new[] { NullRegistrationPoint.Instance } : new NullRegistrationPoint[0];

        public IEnumerable<IRegistered<IPP_PadCircuit, NullRegistrationPoint>> Children
        {
            get
            {
                if(circuit != null)
                {
                    yield return new Registered<IPP_PadCircuit, NullRegistrationPoint>(circuit, NullRegistrationPoint.Instance);
                }
            }
        }

        // What an analog input on pad @pin reads from the circuit
        public bool PadVoltage(int pin, long whenNs, out long microvolts)
        {
            microvolts = 0;
            return circuit != null && circuit.Sample(pin, whenNs, out microvolts);
        }

        public int Groups => groups;

        // Pad @pin's state as pp-qemu's pad observer names it
        // (mchp_port_state()): 'h' or 'l' driven by the MCU, 'u' or 'd' not
        // driven and pulled up or down, 'z' floating
        public char PadChar(int pin)
        {
            int g = pin / 32, n = pin % 32;
            if(g >= groups) return 'z';
            return StateChar(Pads(g), Driven(g), Pulls(g), outv[g], n);
        }

        private static char StateChar(uint pads, uint driven, uint pulls, uint outs, int n)
        {
            if(((driven >> n) & 1) != 0) return ((pads >> n) & 1) != 0 ? 'h' : 'l';
            if(((pulls >> n) & 1) != 0) return ((outs >> n) & 1) != 0 ? 'u' : 'd';
            return 'z';
        }

        // Tell @changed (pin, state, virtual ns) of every pad whose state
        // changes from now on; one observer (null: none)
        public void Observe(Action<int, char, long> changed)
        {
            observed = new char[groups * 32];
            for(var pin = 0; pin < observed.Length; pin++) observed[pin] = PadChar(pin);
            observer = changed;
        }

        private void NotifyObserver()
        {
            if(observer == null) return;
            long t = -1;
            for(var g = 0; g < groups; g++)
            {
                uint pads = Pads(g), driven = Driven(g), pulls = Pulls(g);
                for(var n = 0; n < 32; n++)
                {
                    var st = StateChar(pads, driven, pulls, outv[g], n);
                    if(st == observed[g * 32 + n]) continue;
                    observed[g * 32 + n] = st;
                    if(t < 0) t = stampNs >= 0 ? stampNs : NowNs();
                    observer(g * 32 + n, st, t);
                }
            }
        }

        // The circuit's levels on the pads are Bench(), above: the layer
        // the web workspace's parts bench uses

        private IPP_PadCircuit circuit;
        private Action<int, char, long> observer;
        private char[] observed;

        // -- peripherals (IPP_Port) --------------------------------------------

        public void DriveSignal(string instance, string group, int index, int level)
        {
            if(!sigPins.TryGetValue(Key(instance, group, index), out var pins)) return;
            foreach(var p in pins)
            {
                int g = p[0] / 32, bit = p[0] % 32, f = p[1];
                if(g >= groups) continue;
                var m = 1u << bit;
                fnMask[g, f] = level >= 0 ? fnMask[g, f] | m : fnMask[g, f] & ~m;
                fnHiz[g, f] = level == PP_RegBlock.PadHiz ? fnHiz[g, f] | m : fnHiz[g, f] & ~m;
                fnLevel[g, f] = level > 0 ? fnLevel[g, f] | m : fnLevel[g, f] & ~m;
            }
            UpdateFunc();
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

        // [bz] A pad's level, whoever drives it: now, then at each change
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
        // [bz] end

        // 0 not driven, 1 driven low, 2 driven high
        private int PadState(int pin) => PadDriven(pin, out var level) ? (level ? 2 : 1) : 0;

        // Tell the watchers of the pads that changed; a watcher that drives
        // pads in turn comes round again (a few passes at most)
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
                    // [bz] pad level watchers (each group's pads once a pass)
                    var padsNow = levelPins.Count == 0 ? null : new uint?[groups];
                    for(var i = 0; i < levelPins.Count; i++)
                    {
                        var pg = levelPins[i] / 32;
                        if(pg >= groups) continue;
                        var gp = padsNow[pg] ?? (padsNow[pg] = Pads(pg)).Value;
                        var level = ((gp >> (levelPins[i] % 32)) & 1) != 0;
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

        public bool SignalActive(string instance, string group, int index)
        {
            if(!sigPins.TryGetValue(Key(instance, group, index), out var pins)) return false;
            return pins.Any(p => p[0] / 32 < groups && Sel(p[0] / 32, p[0] % 32) == p[1]);
        }

        // -- events (PP_Evsys users PORT_EV_n) -----------------------------------

        // Event input @n acts on the pin each group's EVCTRL names: OUT, SET,
        // CLR or TGL; an OUT action with a pulse leaves OUT as it was
        // (PIC32CM MC00 silicon), a held level drives OUT
        public void EventIn(string signal, int n, bool rising)
        {
            if(signal != "EV" || n < 0 || n >= Events) return;
            var now = NowNs();
            if(((evLevel >> n) & 1) != 0 == rising) return;
            evLevel = rising ? evLevel | (1u << n) : evLevel & ~(1u << n);
            for(var g = 0; g < groups; g++)
            {
                var ev = (evctrl[g] >> (8 * n)) & 0xFF;
                var pin = (int)(ev & 0x1F);
                var bit = ((outv[g] >> pin) & 1) != 0;
                if((ev & 0x80) == 0) continue;              // PORTEIn
                switch((ev >> 5) & 3)                       // EVACTn
                {
                    case 0:                                 // OUT
                        if(rising)
                        {
                            evSaved[n] = bit ? evSaved[n] | (1u << g) : evSaved[n] & ~(1u << g);
                            bit = true;
                        }
                        else
                        {
                            bit = evRise[n] == now && ((evSaved[n] >> g) & 1) != 0;
                        }
                        break;
                    case 1: bit |= rising; break;           // SET
                    case 2: bit &= !rising; break;          // CLR
                    case 3: bit ^= rising; break;           // TGL
                }
                outv[g] = bit ? outv[g] | (1u << pin) : outv[g] & ~(1u << pin);
            }
            if(rising) evRise[n] = now;
            UpdateFunc();
        }

        private long NowNs()
        {
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu) && cpu is Antmicro.Renode.Peripherals.CPU.TranslationCPU t)
            {
                t.SyncTime();
            }
            return (long)machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;
        }

        // -- register accesses -------------------------------------------------

        public byte ReadByte(long offset) => (byte)ReadLanes(offset, 1);
        public ushort ReadWord(long offset) => (ushort)ReadLanes(offset, 2);
        public uint ReadDoubleWord(long offset) => ReadLanes(offset, 4);

        // A write that leaves every register as it was has nothing to tell:
        // UpdateFunc() only passes on changes, and every other input to it
        // (Drive, DriveSignal, EventIn, Reset) runs it itself. Firmware that
        // sets an LED it already set in a polling loop pays a bus access,
        // not a recomputation of every pad (speed only, nothing else)
        public void WriteByte(long offset, byte value)
        {
            regsChanged = false;
            WriteLanes(offset, 1, value);
            if(regsChanged) UpdateFunc();
        }

        public void WriteWord(long offset, ushort value)
        {
            regsChanged = false;
            WriteLanes(offset, 2, value);
            if(regsChanged) UpdateFunc();
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            regsChanged = false;
            if((offset & 0x7F) == 0x28)
            {
                WrConfig((int)(offset / 0x80), value);
                regsChanged = true;
            }
            else
            {
                WriteLanes(offset, 4, value);
            }
            if(regsChanged) UpdateFunc();
        }

        private bool regsChanged;

        // -- pads --------------------------------------------------------------

        private uint Mask(int g, int bitInPincfg)
        {
            var m = 0u;
            for(var n = 0; n < 32; n++)
            {
                if((pincfg[g, n] & (1 << bitInPincfg)) != 0) m |= 1u << n;
            }
            return m;
        }

        // The peripheral function pin @n of group @g is muxed to, or -1
        private int Sel(int g, int n)
        {
            if((pincfg[g, n] & (1 << PincfgPmuxen)) == 0) return -1;
            return (pmux[g, n / 2] >> ((n & 1) * 4)) & 0xF;
        }

        // Pads the PORT drives: GPIO outputs not handed over to a peripheral
        private uint DriveMask(int g) => dir[g] & ~Mask(g, PincfgPmuxen);

        // Pads a peripheral drives (@level: their levels), and holds floating
        private uint Periph(int g, out uint level, out uint hiz)
        {
            uint mask = 0;
            level = 0;
            hiz = 0;
            for(var n = 0; n < 32; n++)
            {
                var f = Sel(g, n);
                if(f < 0) continue;
                var bit = 1u << n;
                if((fnMask[g, f] & bit) != 0)
                {
                    mask |= bit;
                    level |= fnLevel[g, f] & bit;
                }
                if((fnHiz[g, f] & bit) != 0) hiz |= bit;
            }
            return mask;
        }

        // Pads whose pull resistor is on, towards OUT: an input with PULLEN,
        // and no output peripheral holding it
        private uint Pulls(int g)
        {
            var periph = Periph(g, out _, out var hiz) & ~DriveMask(g);
            return Mask(g, PincfgPullen) & ~dir[g] & ~periph & ~hiz;
        }

        private uint Pads(int g)
        {
            var drive = DriveMask(g);
            var periph = Periph(g, out var plevel, out _) & ~drive;
            var bench = benchMask[g];
            var ext = (extMask[g] | bench) & ~drive & ~periph;
            var elevel = (extLevel[g] & ~bench) | (benchLevel[g] & bench);
            var pull = Pulls(g) & ~ext;
            return (outv[g] & drive) | (plevel & periph) | (elevel & ext) | (outv[g] & pull);
        }

        // Pads held at a level by the MCU: its outputs and its peripherals'
        private uint Driven(int g) => DriveMask(g) | Periph(g, out _, out _);

        // Pins whose PMUX selects function A (PMUXEN, PMUX nibble 0)
        private uint FuncAMask(int g)
        {
            var m = 0u;
            for(var n = 0; n < 32; n++)
            {
                if(Sel(g, n) == 0) m |= 1u << n;
            }
            return m;
        }

        // The EIC's inputs, the pads' watchers, and the peripherals whose
        // pads changed function
        private void UpdateFunc()
        {
            if(statsOn)                         // renode/web
            {
                lock(statLock)
                {
                    Account();
                    StatSnapshot();
                }
            }
            CheckWatches();
            RecordProbes();
            NotifyObserver();
            if(funcA.Count != 0)
            {
                var level = new bool[FuncInputs];
                var on = new uint[groups];
                for(var g = 0; g < groups; g++) on[g] = Pads(g) & FuncAMask(g);
                foreach(var p in funcA)
                {
                    int g = p.Item1 / 32, n = p.Item1 % 32;
                    if(g < groups && ((on[g] >> n) & 1) != 0) level[p.Item2] = true;
                }
                for(var i = 0; i < FuncInputs; i++)
                {
                    if(level[i] != funcLevel[i])
                    {
                        funcLevel[i] = level[i];
                        Connections[i].Set(level[i]);
                    }
                }
            }
            if(sigPins.Count == 0) return;
            var touched = new HashSet<string>();
            for(var g = 0; g < groups; g++)
            {
                for(var n = 0; n < 32; n++)
                {
                    var f = Sel(g, n) + 1;
                    var pin = g * 32 + n;
                    if(f == sel[pin]) continue;
                    foreach(var old in new[] { sel[pin] - 1, f - 1 })
                    {
                        if(old >= 0 && sigAt.TryGetValue(pin * Funcs + old, out var keys))
                        {
                            touched.UnionWith(keys);
                        }
                    }
                    sel[pin] = f;
                }
            }
            foreach(var key in touched)
            {
                var o = sigOwner[key];
                var active = SignalActive(o[0], o[1], int.Parse(o[2]));
                if(sigActive.TryGetValue(key, out var was) && was == active) continue;
                sigActive[key] = active;
                // TryGetByName<T> throws for a peripheral that is not a T
                if(machine.TryGetByName<IPeripheral>("sysbus." + o[0], out var p) &&
                   p is IPP_PadUser user)
                {
                    user.PadActiveChanged(o[1], int.Parse(o[2]), active);
                }
            }
            UpdateInputs();
        }

        // The pads' levels to the peripheral inputs on them
        private void UpdateInputs()
        {
            if(inKeys.Count == 0) return;
            var pads = new uint[groups];
            for(var g = 0; g < groups; g++) pads[g] = Pads(g);
            foreach(var key in inKeys)
            {
                var level = sigPins[key].Any(s => s[0] / 32 < groups &&
                    Sel(s[0] / 32, s[0] % 32) == s[1] && ((pads[s[0] / 32] >> (s[0] % 32)) & 1) != 0);
                if(sigIn.TryGetValue(key, out var was) && was == level) continue;
                sigIn[key] = level;
                var o = sigOwner[key];
                if(machine.TryGetByName<IPeripheral>("sysbus." + o[0], out var p) &&
                   p is IPP_PadUser user)
                {
                    user.PadIn(o[1], int.Parse(o[2]), level);
                }
            }
        }

        // -- the register file -------------------------------------------------

        private void ResetRegisters()
        {
            for(var g = 0; g < groups; g++)
            {
                dir[g] = outv[g] = ctrl[g] = evctrl[g] = 0;
                for(var i = 0; i < 16; i++) pmux[g, i] = 0;
                for(var i = 0; i < 32; i++) pincfg[g, i] = 0;
            }
            foreach(var o in resetOvr)
            {
                for(var i = 0; i < o[1]; i++) WriteLane(o[0] + i, (byte)(o[2] >> (8 * i)));
            }
        }

        private uint ReadLanes(long offset, int width)
        {
            // [bz] IN as a word: the pads once, not per lane (GPIO PORT polls)
            if(width == 4 && (offset & 0x7F) == 0x20 && offset / 0x80 < groups)
            {
                var g = (int)(offset / 0x80);
                return Pads(g) & Mask(g, PincfgInen);
            }
            var v = 0u;
            for(var i = 0; i < width; i++)
            {
                v |= (uint)ReadLane(offset + i) << (8 * i);
            }
            return v;
        }

        private void WriteLanes(long offset, int width, uint value)
        {
            for(var i = 0; i < width; i++)
            {
                WriteLane(offset + i, (byte)(value >> (8 * i)));
            }
        }

        private byte ReadLane(long offset)
        {
            int g = (int)(offset / 0x80), r = (int)(offset % 0x80);
            if(g >= groups) return 0;
            int lane = 8 * (r & 3);
            switch(r & ~3)
            {
                case 0x00: case 0x04: case 0x08: case 0x0C:
                    return (byte)(dir[g] >> lane);
                case 0x10: case 0x14: case 0x18: case 0x1C:
                    return (byte)(outv[g] >> lane);
                case 0x20:
                    return (byte)((Pads(g) & Mask(g, PincfgInen)) >> lane);
                case 0x24:
                    return (byte)(ctrl[g] >> lane);
                case 0x2C:
                    return (byte)(evctrl[g] >> lane);
            }
            if(r >= 0x30 && r < 0x40) return pmux[g, r - 0x30];
            if(r >= 0x40 && r < 0x60) return pincfg[g, r - 0x40];
            return 0;                           // WRCONFIG reads 0
        }

        private void WriteLane(long offset, byte b)
        {
            int g = (int)(offset / 0x80), r = (int)(offset % 0x80);
            if(g >= groups) return;
            uint d = dir[g], o = outv[g], c = ctrl[g], e = evctrl[g];
            byte pm = r >= 0x30 && r < 0x40 ? pmux[g, r - 0x30] : (byte)0;
            byte pc = r >= 0x40 && r < 0x60 ? pincfg[g, r - 0x40] : (byte)0;
            WriteLaneInner(g, r, b);
            if(d != dir[g] || o != outv[g] || c != ctrl[g] || e != evctrl[g] ||
               (r >= 0x30 && r < 0x40 && pm != pmux[g, r - 0x30]) ||
               (r >= 0x40 && r < 0x60 && pc != pincfg[g, r - 0x40]))
            {
                regsChanged = true;
            }
        }

        private void WriteLaneInner(int g, int r, byte b)
        {
            int lane = 8 * (r & 3);
            uint bits = (uint)b << lane, keep = ~(0xFFu << lane);
            switch(r & ~3)
            {
                case 0x00: dir[g] = (dir[g] & keep) | bits; return;
                case 0x04: dir[g] &= ~bits; return;
                case 0x08: dir[g] |= bits; return;
                case 0x0C: dir[g] ^= bits; return;
                case 0x10: outv[g] = (outv[g] & keep) | bits; return;
                case 0x14: outv[g] &= ~bits; return;
                case 0x18: outv[g] |= bits; return;
                case 0x1C: outv[g] ^= bits; return;
                case 0x24: ctrl[g] = (ctrl[g] & keep) | bits; return;
                case 0x2C: evctrl[g] = (evctrl[g] & keep) | bits; return;
            }
            if(r >= 0x30 && r < 0x40) pmux[g, r - 0x30] = b;
            else if(r >= 0x40 && r < 0x60) pincfg[g, r - 0x40] = (byte)(b & PincfgImpl);
        }

        // WRCONFIG (DS 27.7.11): PINMASK[15:0], PMUXEN 16, INEN 17, PULLEN 18,
        // DRVSTR 22, PMUX[27:24], WRPMUX 28, WRPINCFG 30, HWSEL 31
        private void WrConfig(int g, uint v)
        {
            if(g >= groups) return;
            var basePin = (v & (1u << 31)) != 0 ? 16 : 0;
            var cfg = (byte)(((v >> 16) & 0x07) | ((v >> 16) & 0x40));
            for(var i = 0; i < 16; i++)
            {
                if((v & (1u << i)) == 0) continue;
                var n = basePin + i;
                if((v & (1u << 30)) != 0) pincfg[g, n] = (byte)(cfg & PincfgImpl);
                if((v & (1u << 28)) != 0)
                {
                    var nib = (byte)((v >> 24) & 0xF);
                    var idx = n / 2;
                    pmux[g, idx] = (n & 1) != 0
                        ? (byte)((pmux[g, idx] & 0x0F) | (nib << 4))
                        : (byte)((pmux[g, idx] & 0xF0) | nib);
                }
            }
        }

        private static IEnumerable<string> Items(string s) =>
            s.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);

        private static string Key(string instance, string group, int index) =>
            $"{instance}.{group}.{index}";

        private const int PincfgPmuxen = 0;
        private const int PincfgInen = 1;
        private const int PincfgPullen = 2;
        private const byte PincfgImpl = 0x47;   // PMUXEN, INEN, PULLEN, DRVSTR
        private const int FuncInputs = 17;      // EXTINT0-15, NMI
        private const int Funcs = 16;
        private const int Events = 4;

        private uint evLevel;
        private readonly long[] evRise = new long[Events];
        private readonly uint[] evSaved = new uint[Events];

        private readonly IMachine machine;
        private readonly List<Tuple<int, int>> funcA = new List<Tuple<int, int>>();
        private readonly bool[] funcLevel = new bool[FuncInputs];
        private readonly Dictionary<string, List<int[]>> sigPins = new Dictionary<string, List<int[]>>();
        private readonly Dictionary<int, List<string>> sigAt = new Dictionary<int, List<string>>();
        private readonly Dictionary<string, string[]> sigOwner = new Dictionary<string, string[]>();
        private readonly List<string> inKeys = new List<string>();
        private readonly Dictionary<string, bool> sigIn = new Dictionary<string, bool>();
        private readonly Dictionary<string, bool> sigActive = new Dictionary<string, bool>();
        private readonly List<int[]> resetOvr = new List<int[]>();
        private readonly int groups;
        private readonly int[] sel;
        private readonly List<int> watchPins = new List<int>(), watchStates = new List<int>();
        private readonly List<Action> watchActions = new List<Action>();
        private bool watching;
        private readonly uint[] dir, outv, ctrl, evctrl, extMask, extLevel;
        private readonly uint[] benchMask, benchLevel;   // renode/cosim
        private readonly uint[] statDriven, statPads;    // renode/web
        private readonly long[,] highNs, lowNs;
        private readonly uint[,] fnMask, fnLevel, fnHiz;
        private readonly byte[,] pmux, pincfg;
    }
}
