//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// EVSYS (U2256) for Renode: a port of pp-qemu's hw/misc/mchp_evsys.c,
// which follows DS60001638E chapter 27 (PIC32CM MC00) and DS60001632H
// chapter 28 (PIC32CM JH01) and MC00 silicon (firmware/hello/tests/
// evprobe.c): channels route a generator (CHANNEL.EVGEN) or a software
// event (SWEVT) to the users that select them (USER.CHANNEL).
//  - The synchronous and resynchronized paths need the channel's generic
//    clock; without it events are lost without a flag. Channels without a
//    generic clock only work asynchronously.
//  - On those paths an event selected by EDGSEL sets EVD. It reaches the
//    users when all are ready; with a user not ready it sets OVR and is
//    lost; with no user at all it sets OVR and keeps CHBUSY set until a
//    user selects the channel or the channel is written. CHBUSY also reads
//    1 while a configured channel has no user.
//  - A software event is a generator pulse: it goes through EDGSEL.
//  - The asynchronous path passes the generator level to the users
//    whatever EDGSEL says, sets no flags and reads USRRDY 0.
//  - USER.CHANNEL keeps 4 bits, not the 5 of the ATDF.
// Generators and users are the descriptor's event table (@events:
// "g:id:instance:signal:index,..." and "u:..."); models drive generators
// and take user events through IPP_Events and IPP_EventUser. @channelClocks
// lists each channel's GCLK channel (-1: none).
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Evsys : PP_RegBlock, IPP_Events
    {
        public PP_Evsys(IMachine machine, string table, long size = 0x400,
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
            var clocks = channelClocks.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
            chClock = new int[clocks.Length];
            for(var i = 0; i < clocks.Length; i++) chClock[i] = int.Parse(clocks[i]);
            nchannels = Find("CHANNEL")?.Count ?? 0;
            nusers = Find("USER")?.Count ?? 0;
            lastEvent = new long[nchannels];
            ResetState();
        }

        // -- IPP_Events --------------------------------------------------------

        public void Generate(string instance, string signal, int index, bool level)
        {
            if(genId.TryGetValue(Key(instance, signal, index), out var gen)) SetGenerator(gen, level);
        }

        public void UserBusy(string instance, string signal, int index, bool busy)
        {
            if(!userId.TryGetValue(Key(instance, signal, index), out var u)) return;
            userBusy = busy ? userBusy | (1UL << u) : userBusy & ~(1UL << u);
        }

        private static string Key(string instance, string signal, int index) =>
            $"{instance}.{signal}.{Math.Max(index, 0)}";

        // -- channels ----------------------------------------------------------

        private const uint PathAsync = 2;
        private const uint EdgeRising = 1, EdgeFalling = 2, EdgeBoth = 3;
        private const uint UserChannelMask = 0xF;           // silicon: 4 bits

        private uint Channel(int ch) => Value("CHANNEL", ch);

        private uint ChField(int ch, string field)
        {
            var m = Mask("CHANNEL", field);
            return (Channel(ch) & m) >> (int)Ctz(m);
        }

        private int Evgen(int ch) => (int)ChField(ch, "EVGEN");

        private bool Async(int ch) => ChField(ch, "PATH") >= PathAsync;

        private bool Clocked(int ch)
        {
            if(ch >= chClock.Length || chClock[ch] < 0) return false;
            var gclk = Clocks;
            return gclk != null && gclk.ChannelPeriod(chClock[ch]) != 0;
        }

        private bool GenLevel(int gen) => gen != 0 && genLevel.Contains(gen);

        // The users selecting channel @ch
        private ulong Users(int ch)
        {
            ulong users = 0;
            for(var u = 0; u < nusers; u++)
            {
                if(Value("USER", u) == (uint)(ch + 1)) users |= 1UL << u;
            }
            return users;
        }

        private void SetUser(int u, bool level)
        {
            if(((userLevel >> u) & 1) != 0 == level) return;
            userLevel = level ? userLevel | (1UL << u) : userLevel & ~(1UL << u);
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
                var sel = Value("USER", u);
                var ch = (int)sel - 1;
                SetUser(u, sel != 0 && ch < nchannels && Async(ch) && GenLevel(Evgen(ch)));
            }
        }

        private void Flag(uint flags)
        {
            SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
            UpdateIrq();
        }

        private uint Ovr(int ch) => Mask("INTFLAG", "OVR" + ch);

        private uint Evd(int ch) => Mask("INTFLAG", "EVD" + ch);

        // An event detected on synchronous/resynchronized channel @ch
        private void Event(int ch)
        {
            var now = NowNs();
            var users = Users(ch);
            var flags = Evd(ch);
            if(lastEvent[ch] == now)
            {
                flags |= Ovr(ch);       // the channel is still busy
            }
            else if(users == 0)
            {
                flags |= Ovr(ch);
                pending |= 1u << ch;
            }
            else if((users & userBusy) != 0)
            {
                flags |= Ovr(ch);
            }
            else
            {
                for(var u = 0; u < nusers; u++)
                {
                    if(((users >> u) & 1) != 0) PulseUser(u);
                }
            }
            lastEvent[ch] = now;
            Flag(flags);
        }

        // The input of channel @ch rose (@rising) or fell
        private void Edge(int ch, bool rising)
        {
            var edge = ChField(ch, "EDGSEL");
            if(Async(ch) || !Clocked(ch)) return;
            if(edge == EdgeBoth || edge == (rising ? EdgeRising : EdgeFalling)) Event(ch);
        }

        private void SetGenerator(int gen, bool level)
        {
            if(gen == 0 || GenLevel(gen) == level) return;
            if(level) genLevel.Add(gen);
            else genLevel.Remove(gen);
            for(var ch = 0; ch < nchannels; ch++)
            {
                if(Evgen(ch) == gen) Edge(ch, level);
            }
            UpdateUsers();
        }

        private void Swevt(uint channels)
        {
            for(var ch = 0; ch < nchannels; ch++)
            {
                if(((channels >> ch) & 1) == 0) continue;
                if(Async(ch))
                {
                    var users = Users(ch);
                    for(var u = 0; u < nusers; u++)
                    {
                        if(((users >> u) & 1) != 0) PulseUser(u);
                    }
                    continue;
                }
                Edge(ch, true);
                Edge(ch, false);
            }
        }

        private uint ChStatus()
        {
            uint val = 0;
            var usrrdy = Mask("CHSTATUS", "USRRDY0");
            var chbusy = Mask("CHSTATUS", "CHBUSY0");
            var config = Mask("CHANNEL", "EVGEN") | Mask("CHANNEL", "EDGSEL");
            for(var ch = 0; ch < nchannels; ch++)
            {
                var users = Users(ch);
                if(Async(ch)) continue;
                if((users & userBusy) == 0) val |= usrrdy << ch;
                if(users == 0 && Clocked(ch) &&
                   (((pending >> ch) & 1) != 0 || (Channel(ch) & config) != 0))
                {
                    val |= chbusy << ch;
                }
            }
            return val;
        }

        // -- register hooks ----------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            r.Name == "CHSTATUS" ? ChStatus() : stored;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var val = Get(r, idx);
            switch(r.Name)
            {
                case "SWEVT":
                    Swevt(written & we);
                    Set(r, idx, 0);
                    break;
                case "CHANNEL":
                    pending &= ~(1u << idx);
                    UpdateUsers();
                    break;
                case "USER":
                    val &= UserChannelMask;
                    Set(r, idx, val);
                    if(val != 0 && val - 1 < 32) pending &= ~(1u << (int)(val - 1));
                    UpdateUsers();
                    break;
            }
        }

        private void ResetState()
        {
            pending = 0;
            if(lastEvent == null) return;
            for(var ch = 0; ch < nchannels; ch++) lastEvent[ch] = long.MinValue;
        }

        protected override void ResetHold() => ResetState();

        protected override void ResetExit() => UpdateUsers();

        private readonly Dictionary<string, int> genId = new Dictionary<string, int>();
        private readonly Dictionary<string, int> userId = new Dictionary<string, int>();
        private readonly Dictionary<int, string[]> userOf = new Dictionary<int, string[]>();
        private readonly HashSet<int> genLevel = new HashSet<int>();
        private readonly int[] chClock;
        private readonly int nchannels, nusers;
        private readonly long[] lastEvent;
        private ulong userBusy, userLevel;
        private uint pending;
    }
}
