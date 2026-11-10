//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// EVSYS (U2504, SAM D5x/E5x and PIC32CX SG) for Renode: a port of pp-qemu's
// hw/misc/mchp_evsys5x.c, which follows DS60001507 (EVSYS chapter): channel
// n routes generator CHANNEL.EVGEN (or a software event, SWEVT) to the
// users whose USER register holds n + 1. On the asynchronous path the users
// follow the generator's level; on the synchronous and resynchronized paths
// an edge selected by EDGSEL is an event: it sets CHINTFLAG.EVD (OVR when
// EVD was still set) and pulses the users. IRQ lines: EVSYS_0..3 for
// channels 0-3, EVSYS_OTHER for the rest. Users are always ready
// (CHSTATUS.RDYUSR, READYUSR); channels never busy.
// Generators and users are the descriptor's event table (@events, as
// PP_Evsys takes it); models drive generators and take user events through
// IPP_Events and IPP_EventUser.
// Not modelled: the channels' generic clocks, priorities and INTPEND
// arbitration beyond the lowest channel, ONDEMAND and RUNSTDBY, event
// latency.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Evsys5x : PP_RegBlock, IPP_Events
    {
        public PP_Evsys5x(IMachine machine, string table, long size = 0x400,
            string events = "", string channelClocks = "")
            : base(machine, table, size)
        {
            foreach(var item in events.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var f = item.Split(':');
                var id = int.Parse(f[1]);
                var key = Key(f[2], f[3], int.Parse(f[4]));
                if(f[0] == "g") genId[key] = id;
                else
                {
                    userId[key] = id;
                    userOf[id] = new[] { f[2], f[3], f[4] };
                }
            }
            var user = Find("USER");
            nusers = user?.Count ?? 0;
            userSize = user?.Size ?? 4;
            userOffset = user?.Offset ?? 0;
            while(nch < 32 && Find($"CHANNEL[{nch}].CHANNEL") != null) nch++;
            userLevel = new bool[nusers];
        }

        private const int ChOffset = 0x20, ChStride = 8;
        private const int RChannel = 0, RIntenset = 5, RIntflag = 6, RStatus = 7;
        private const uint Evd = 0x2, Ovr = 0x1;
        private const uint PathAsync = 2;
        private const uint EdgeRising = 1, EdgeFalling = 2, EdgeBoth = 3;

        // -- IPP_Events --------------------------------------------------------

        public void Generate(string instance, string signal, int index, bool level)
        {
            if(genId.TryGetValue(Key(instance, signal, index), out var gen)) SetGenerator(gen, level);
        }

        public void UserBusy(string instance, string signal, int index, bool busy)
        {
            // Users are always ready
        }

        private static string Key(string instance, string signal, int index) =>
            $"{instance}.{signal}.{Math.Max(index, 0)}";

        // -- channels ----------------------------------------------------------

        private uint Channel(int ch) => Peek(ChOffset + ch * ChStride + RChannel, 4);

        private int Evgen(int ch) => (int)(Channel(ch) & 0x7F);

        private uint Path(int ch) => (Channel(ch) >> 8) & 3;

        private uint Edgsel(int ch) => (Channel(ch) >> 10) & 3;

        private bool GenLevel(int gen) => gen != 0 && genLevel.Contains(gen);

        private uint UserChannel(int u) => Peek(userOffset + userSize * u, userSize) & 0x3F;

        private void SetUser(int u, bool level)
        {
            if(userLevel[u] == level) return;
            userLevel[u] = level;
            if(!userOf.TryGetValue(u, out var o)) return;
            if(machine.TryGetByName<IPeripheral>("sysbus." + o[0], out var p) &&
               p is IPP_EventUser user)
            {
                user.EventIn(o[1], int.Parse(o[2]), level);
            }
        }

        private void PulseUser(int u)
        {
            SetUser(u, true);
            SetUser(u, false);
        }

        // Users of asynchronous channels follow the generator; others idle at 0
        private void UpdateUsers()
        {
            for(var u = 0; u < nusers; u++)
            {
                var sel = UserChannel(u);
                var ch = (int)sel - 1;
                SetUser(u, sel != 0 && ch < nch && Path(ch) >= PathAsync && GenLevel(Evgen(ch)));
            }
        }

        // An event on synchronous/resynchronized channel @ch
        private void Event(int ch)
        {
            var off = ChOffset + ch * ChStride + RIntflag;
            var flags = Peek(off, 1);
            Poke(off, 1, flags | Evd | ((flags & Evd) != 0 ? Ovr : 0));
            for(var u = 0; u < nusers; u++)
            {
                if(UserChannel(u) == (uint)(ch + 1)) PulseUser(u);
            }
            UpdateIrq();
        }

        private void Edge(int ch, bool rising)
        {
            var edge = Edgsel(ch);
            if(Path(ch) >= PathAsync) return;
            if(edge == EdgeBoth || edge == (rising ? EdgeRising : EdgeFalling)) Event(ch);
        }

        private void SetGenerator(int gen, bool level)
        {
            if(gen == 0 || GenLevel(gen) == level) return;
            if(level) genLevel.Add(gen);
            else genLevel.Remove(gen);
            for(var ch = 0; ch < nch; ch++)
            {
                if(Evgen(ch) == gen) Edge(ch, level);
            }
            UpdateUsers();
        }

        private void Swevt(uint channels)
        {
            for(var ch = 0; ch < nch; ch++)
            {
                if(((channels >> ch) & 1) == 0) continue;
                if(Path(ch) >= PathAsync)
                {
                    for(var u = 0; u < nusers; u++)
                    {
                        if(UserChannel(u) == (uint)(ch + 1)) PulseUser(u);
                    }
                    continue;
                }
                Edge(ch, true);
                Edge(ch, false);
            }
        }

        private uint Pending(int ch) =>
            Peek(ChOffset + ch * ChStride + RIntflag, 1) & Peek(ChOffset + ch * ChStride + RIntenset, 1);

        protected override uint IrqLines(int n)
        {
            uint lines = 0;
            for(var ch = 0; ch < nch; ch++)
            {
                if(Pending(ch) != 0) lines |= 1u << Math.Min(ch, 4);
            }
            return lines;
        }

        protected override bool IrqPending() => IrqLines(5) != 0;

        // -- register hooks ----------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            switch(r.Name)
            {
                case "INTPEND":
                    for(var ch = 0; ch < nch; ch++)
                    {
                        var f = Peek(ChOffset + ch * ChStride + RIntflag, 1);
                        if(f != 0)
                        {
                            return (uint)ch | ((f & Ovr) != 0 ? Mask("INTPEND", "OVR") : 0) |
                                   ((f & Evd) != 0 ? Mask("INTPEND", "EVD") : 0) | Mask("INTPEND", "READY");
                        }
                    }
                    return Mask("INTPEND", "READY");
                case "INTSTATUS":
                    uint v = 0;
                    for(var ch = 0; ch < nch; ch++) if(Pending(ch) != 0) v |= 1u << ch;
                    return v;
                case "BUSYCH":
                    return 0;
                case "READYUSR":
                    return uint.MaxValue;
            }
            if(r.Offset >= ChOffset && (r.Offset - ChOffset) % ChStride == RStatus && r.Offset < ChOffset + 32 * ChStride)
            {
                return 1;                       // RDYUSR
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "SWEVT")
            {
                Swevt(written & we);
                Set(r, idx, 0);
            }
            else
            {
                UpdateUsers();
            }
            UpdateIrq();
        }

        protected override void ResetHold()
        {
            if(userLevel == null) return;
            for(var u = 0; u < nusers; u++) SetUser(u, false);
        }

        private readonly Dictionary<string, int> genId = new Dictionary<string, int>();
        private readonly Dictionary<string, int> userId = new Dictionary<string, int>();
        private readonly Dictionary<int, string[]> userOf = new Dictionary<int, string[]>();
        private readonly HashSet<int> genLevel = new HashSet<int>();
        private readonly int nusers, userSize, userOffset;
        private readonly int nch;
        private readonly bool[] userLevel;
    }
}
