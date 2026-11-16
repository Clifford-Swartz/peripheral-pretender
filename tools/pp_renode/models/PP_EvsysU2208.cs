//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// EVSYS (U2208) for Renode: a port of pp-qemu's hw/misc/mchp_evsys_u2208.c,
// the Event System of the SAM D2x/D1x/DA1/R21/HA1 (DS40001882H chapter 24).
// CHANNEL and USER are indirect: CHANNEL.CHANNEL and USER.USER select the
// element, an access to the ID byte alone selects what reads return (24.8.2,
// 24.8.3). Channels route a generator or a software event (CHANNEL.SWEVT) to
// the users that select them (USER.CHANNEL, n + 1 for channel n).
//
// The synchronous and resynchronized paths need the channel's generic clock
// and set EVD; an event a user is not ready for sets OVR and is lost. The
// asynchronous path passes the generator level to the users and sets no
// flags. What the data sheet leaves open follows the U2256 model (PP_Evsys).
// Not modelled, as in pp-qemu: CTRL.GCLKREQ, sleep, event latency.
// Generators and users are the descriptor's event table (@events, as
// PP_Evsys takes it); @channelClocks lists each channel's GCLK channel.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_EvsysU2208 : PP_RegBlock, IPP_Events
    {
        public PP_EvsysU2208(IMachine machine, string table, long size = 0x400,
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

        private const int Channels = 12, MaxUsers = 64;
        private const uint PathAsync = 2;
        private const uint EdgeRising = 1, EdgeFalling = 2, EdgeBoth = 3;

        // INTFLAG (and CHSTATUS, USRRDY and CHBUSY): channels 8-11 sit apart
        private static uint FOvr(int ch) => 1u << (ch < 8 ? ch : ch + 8);
        private static uint FEvd(int ch) => 1u << (ch < 8 ? ch + 8 : ch + 16);

        private uint F(string reg, string field, uint v)
        {
            var m = Mask(reg, field);
            return m == 0 ? 0 : (v & m) >> (int)Ctz(m);
        }

        private uint Dp(string reg, string field, uint v, uint f)
        {
            var m = Mask(reg, field);
            return (v & ~m) | ((f << (int)Ctz(m)) & m);
        }

        private int Evgen(int ch) => (int)F("CHANNEL", "EVGEN", channel[ch]);

        private bool Async(int ch) => F("CHANNEL", "PATH", channel[ch]) >= PathAsync;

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
            for(var u = 0; u < MaxUsers; u++)
            {
                if(F("USER", "CHANNEL", userSel[u]) == (uint)(ch + 1)) users |= 1UL << u;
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

        private void PulseUsers(ulong users)
        {
            for(var u = 0; u < MaxUsers; u++)
            {
                if(((users >> u) & 1) == 0) continue;
                SetUser(u, true);
                SetUser(u, false);
            }
        }

        // Users of asynchronous channels follow the generator; others idle at 0
        private void UpdateUsers()
        {
            for(var u = 0; u < MaxUsers; u++)
            {
                var sel = (int)F("USER", "CHANNEL", userSel[u]);
                var ch = sel - 1;
                SetUser(u, sel != 0 && ch < Channels && Async(ch) && GenLevel(Evgen(ch)));
            }
        }

        private void Flag(uint flags)
        {
            SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
            UpdateIrq();
        }

        // An event detected on synchronous or resynchronized channel @ch
        private void Event(int ch)
        {
            var now = NowNs();
            var users = Users(ch);
            var flags = FEvd(ch);
            if(lastEvent[ch] == now || users == 0 || (users & userBusy) != 0) flags |= FOvr(ch);
            else PulseUsers(users);
            lastEvent[ch] = now;
            Flag(flags);
        }

        // The input of channel @ch rose (@rising) or fell
        private void Edge(int ch, bool rising)
        {
            var edge = F("CHANNEL", "EDGSEL", channel[ch]);
            if(Async(ch) || !Clocked(ch)) return;
            if(edge == EdgeBoth || edge == (rising ? EdgeRising : EdgeFalling)) Event(ch);
        }

        private void SetGenerator(int gen, bool level)
        {
            if(gen == 0 || GenLevel(gen) == level) return;
            if(level) genLevel.Add(gen);
            else genLevel.Remove(gen);
            for(var ch = 0; ch < Channels; ch++)
            {
                if(Evgen(ch) == gen) Edge(ch, level);
            }
            UpdateUsers();
        }

        // DS 24.6.2.8: a software event is a generator pulse on @ch
        private void Swevt(int ch)
        {
            if(Async(ch))
            {
                PulseUsers(Users(ch));
                return;
            }
            Edge(ch, true);
            Edge(ch, false);
        }

        private uint ChStatus()
        {
            uint val = 0;
            for(var ch = 0; ch < Channels; ch++)
            {
                if(!Async(ch) && (Users(ch) & userBusy) == 0) val |= ch < 8 ? 1u << ch : 1u << (ch + 8);
            }
            return val;
        }

        // -- register hooks ----------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            r.Name == "CHSTATUS" ? ChStatus() : stored;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var val = Get(r, idx);
            var update = (we & ~0xFFu) != 0;
            int id;
            switch(r.Name)
            {
                case "CHANNEL":
                    id = (int)F("CHANNEL", "CHANNEL", val);
                    if(id >= Channels)
                    {
                        Set(r, idx, oldValue);
                        return;
                    }
                    if(update)
                    {
                        var swevt = (written & we & Mask("CHANNEL", "SWEVT")) != 0;
                        channel[id] = (channel[id] & ~we) | (written & we);
                        channel[id] &= ~Mask("CHANNEL", "SWEVT");
                        channel[id] = Dp("CHANNEL", "CHANNEL", channel[id], (uint)id);
                        UpdateUsers();
                        if(swevt) Swevt(id);
                    }
                    Set(r, idx, channel[id]);
                    break;
                case "USER":
                    id = (int)F("USER", "USER", val);
                    if(id >= MaxUsers)
                    {
                        Set(r, idx, oldValue);
                        return;
                    }
                    if(update)
                    {
                        userSel[id] = (userSel[id] & ~we) | (written & we);
                        userSel[id] = Dp("USER", "USER", userSel[id], (uint)id);
                        UpdateUsers();
                    }
                    Set(r, idx, userSel[id]);
                    break;
            }
        }

        private void ResetState()
        {
            for(var ch = 0; ch < Channels; ch++)
            {
                channel[ch] = (uint)ch;
                lastEvent[ch] = long.MinValue;
            }
            for(var u = 0; u < MaxUsers; u++) userSel[u] = (uint)u;
        }

        protected override void ResetHold() => ResetState();

        protected override void ResetExit() => UpdateUsers();

        private readonly Dictionary<string, int> genId = new Dictionary<string, int>();
        private readonly Dictionary<string, int> userId = new Dictionary<string, int>();
        private readonly Dictionary<int, string[]> userOf = new Dictionary<int, string[]>();
        private readonly HashSet<int> genLevel = new HashSet<int>();
        private readonly int[] chClock;
        private readonly uint[] channel = new uint[Channels];
        private readonly uint[] userSel = new uint[MaxUsers];
        private readonly long[] lastEvent = new long[Channels];
        private ulong userBusy, userLevel;
    }
}
