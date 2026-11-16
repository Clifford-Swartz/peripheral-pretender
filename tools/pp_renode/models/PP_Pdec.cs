//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PDEC (U2263) for Renode: a port of pp-qemu's hw/timer/mchp_pdec.c, QDEC,
// HALL and COUNTER modes as PIC32CM MC00 silicon showed them (firmware/hello
// APP=pdec; pdecprobe, pdecprobe2):
//   - Inputs S0-S2: the pad QDI[n] (CTRLA.PINENn, inverted by PINVENn;
//     PP_Port's pad inputs) or the event EVUn (EVCTRL.EVEIn, EVINVn);
//     CTRLA.SWAP swaps S0 and S1 in QDEC and HALL. Input changes in the same
//     instant are one transition (one event into EVU0 and EVU1 is a
//     simultaneous S0/S1 change, as on silicon).
//   - The enable leaves QDEC and HALL stopped (STATUS.STOP) until a START
//     command; COUNTER counts from the enable. STOP keeps COUNT; RETRIGGER
//     loads 0; a re-enable stops again.
//   - QDEC X4: every S0/S1 transition counts, the S0-leading order up. A
//     reversal sets STATUS.DIR at its first edge and INTFLAG.DIR at the
//     second; every transition but that first one raises VLC. A
//     simultaneous S0/S1 change sets STATUS.QERR and ERR and does not count,
//     except the first transition after START. X2: each S0 edge counts, down
//     while S1 is 1; STATUS.DIR follows S1, INTFLAG.DIR flags a count in the
//     other direction than the last.
//   - COUNT holds the angular count in its ANGULAR + 9 low bits and the
//     revolution count above; each part wraps at its TOP (all ones, or its
//     part of CC0 with PEREN), a wrap of both raises OVF.
//   - COUNTER counts GCLK_PDEC / 2^PRESC up to TOP (0xFFFF, or CC0 with
//     PEREN), then wraps with OVF.
//   - MC0 and MC1 flag COUNT becoming CC0, CC1, and a match at START and
//     RETRIGGER.
//   - HALL: the code S2 S1 S0 lands in COUNT[2:0]; 0 and 7 set HERR and ERR;
//     the 1-3-2-6-4-5 order clears STATUS.DIR, the reverse sets it.
//   - COUNT reads the copy READSYNC (or a COUNT write) left. CCBUFx,
//     PRESCBUF and FILTERBUF set their STATUS valid bit; CCx reads show
//     CCBUFx while it is valid, and a CCBUFx write meanwhile is dropped; the
//     UPDATE command, and an overflow unless CTRLB.LUPD, copies them.
//   - Events: OVF, ERR, VLC, MC0, MC1 pulse (their EVCTRL ...EO), DIR gives
//     STATUS.DIR as a level.
// Not modelled (nor in pp-qemu): the index, AUTOC's correction, the HALL
// window and delay counters, the input filter, COUNTER's event actions,
// standby.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pdec : PP_RegBlock
    {
        public PP_Pdec(IMachine machine, string table, long size = 0x400, int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
            timer = new VTimer(this, "pdec", at => Advance(at));
            inTimer = new VTimer(this, "pdec-in", _ => Decode());
        }

        private const int ModeQdec = 0, ModeHall = 1, ModeCounter = 2;
        private const int ConfX2 = 2, ConfX2S = 3;
        private const int CmdRetrigger = 1, CmdUpdate = 2, CmdReadsync = 3, CmdStart = 4, CmdStop = 5;
        private const byte FlagOvf = 0x01, FlagErr = 0x02, FlagDir = 0x04, FlagVlc = 0x08,
            FlagMc0 = 0x10, FlagMc1 = 0x20;

        private uint Mode() => Field("CTRLA", "MODE");

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        private bool Stopped() => (Reg32("STATUS") & Mask("STATUS", "STOP")) != 0;

        private bool Down() => (Reg32("STATUS") & Mask("STATUS", "DIR")) != 0;

        private void Status(uint clear, uint set) =>
            SetReg32("STATUS", (Reg32("STATUS") & ~clear) | set);

        private void Status(string clear, string set) =>
            Status(clear == null ? 0 : Mask("STATUS", clear), set == null ? 0 : Mask("STATUS", set));

        private void DirEvent()
        {
            var level = Down() && Field("EVCTRL", "DIREO") != 0;
            if(level == dirLevel) return;
            dirLevel = level;
            EventOut("DIR", 0, level);
        }

        // Raise @flags, pulse their events
        private void Flag(byte flags)
        {
            if(flags == 0) return;
            SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
            if((flags & FlagOvf) != 0 && Field("EVCTRL", "OVFEO") != 0) EventPulse("OVF", 0);
            if((flags & FlagErr) != 0 && Field("EVCTRL", "ERREO") != 0) EventPulse("ERR", 0);
            if((flags & FlagVlc) != 0 && Field("EVCTRL", "VLCEO") != 0) EventPulse("VLC", 0);
            for(var n = 0; n < 2; n++)
            {
                if((flags & (FlagMc0 << n)) != 0 && Field("EVCTRL", "MCEO" + n) != 0) EventPulse("MC", n);
            }
            UpdateIrq();
        }

        // CCx as compared: the register (CCBUFx waits for an update)
        private ushort Cc(int n) => (ushort)Get(Find("CC"), n);

        private byte Matches() =>
            (byte)((count == Cc(0) ? FlagMc0 : 0) | (count == Cc(1) ? FlagMc1 : 0));

        // Copy the valid buffers into their registers
        private void Update()
        {
            var st = Reg32("STATUS");
            for(var n = 0; n < 2; n++)
            {
                if((st & Mask("STATUS", "CCBUFV" + n)) != 0) Set(Find("CC"), n, Get(Find("CCBUF"), n));
            }
            if((st & Mask("STATUS", "PRESCBUFV")) != 0) SetReg32("PRESC", Reg32("PRESCBUF"));
            if((st & Mask("STATUS", "FILTERBUFV")) != 0) SetReg32("FILTER", Reg32("FILTERBUF"));
            Status(Mask("STATUS", "CCBUFV0") | Mask("STATUS", "CCBUFV1") |
                   Mask("STATUS", "PRESCBUFV") | Mask("STATUS", "FILTERBUFV"), 0);
        }

        private void Overflow()
        {
            if((Reg32("CTRLBSET") & Mask("CTRLBSET", "LUPD")) == 0) Update();
        }

        // One QDEC count up or down: the angular and revolution parts
        private byte CountStep(bool down)
        {
            var abits = (int)Math.Min(Field("CTRLA", "ANGULAR") + 9, 16);
            uint amask = (1u << abits) - 1, rmask = 0xFFFFu >> abits;
            uint ang = count & amask, rev = (uint)(count >> abits) & rmask;
            uint atop = amask, rtop = rmask;
            byte flags = 0;
            if(Field("CTRLA", "PEREN") != 0)
            {
                atop = Cc(0) & amask;
                rtop = (uint)(Cc(0) >> abits) & rmask;
            }
            if(!down)
            {
                if(ang >= atop)
                {
                    ang = 0;
                    if(rev >= rtop)
                    {
                        rev = 0;
                        flags |= FlagOvf;
                    }
                    else
                    {
                        rev++;
                    }
                }
                else
                {
                    ang++;
                }
            }
            else
            {
                if(ang == 0)
                {
                    ang = atop;
                    if(rev == 0)
                    {
                        rev = rtop;
                        flags |= FlagOvf;
                    }
                    else
                    {
                        rev--;
                    }
                }
                else
                {
                    ang--;
                }
            }
            var next = (ushort)((rev << abits) | ang);
            if(next == count) return flags;     // a match flags only on the way in
            count = next;
            if((flags & FlagOvf) != 0) Overflow();
            return (byte)(flags | Matches());
        }

        // Position of an S0/S1 state in the S0-leading order 00 10 11 01
        private static readonly int[] QuadPos = { 0, 1, 3, 2 };

        private void Qdec(int old, int now)
        {
            var conf = Field("CTRLA", "CONF");
            var changed = (old ^ now) & 3;
            byte flags = 0;
            bool down;
            if(changed == 0) return;            // the index is not modelled
            if(conf == ConfX2 || conf == ConfX2S)
            {
                down = (now & 2) != 0;
                Status("DIR", down ? "DIR" : null);
                if((changed & 1) != 0)
                {
                    flags = (byte)(FlagVlc | CountStep(down));
                    if(down != lastDown) flags |= FlagDir;
                    lastDown = down;
                }
                DirEvent();
                Flag(flags);
                return;
            }
            if(changed == 3)
            {
                if(started)
                {
                    Status(null, "QERR");
                    flags |= FlagErr;
                }
                started = true;
                Flag(flags);
                return;
            }
            started = true;
            down = QuadPos[now & 3] != (QuadPos[old & 3] + 1) % 4;
            if(down != Down())
            {
                Status("DIR", down ? "DIR" : null);
                reversing = true;
            }
            else if(reversing)
            {
                reversing = false;
                flags |= FlagDir | FlagVlc;
            }
            else
            {
                flags |= FlagVlc;
            }
            flags |= CountStep(down);
            DirEvent();
            Flag(flags);
        }

        // Position of a hall code in the 1-3-2-6-4-5 order, -1 if invalid
        private static readonly int[] HallPos = { -1, 0, 2, 1, 4, 5, 3, -1 };

        private void Hall(int old, int now)
        {
            int po = HallPos[old & 7], pn = HallPos[now & 7];
            byte flags = 0;
            count = (ushort)((count & ~7) | (now & 7));
            if(pn < 0)
            {
                Status(null, "HERR");
                flags |= FlagErr;
            }
            else if(po >= 0 && pn != po)
            {
                var down = pn != (po + 1) % 6;
                if(down != Down()) flags |= FlagDir;
                Status("DIR", down ? "DIR" : null);
                flags |= FlagVlc;
            }
            DirEvent();
            Flag(flags);
        }

        // S0-S2 from the pads or events, inverted, swapped
        private int Inputs()
        {
            var ctrla = Reg32("CTRLA");
            var ev = Reg32("EVCTRL");
            var pinen = Mask("CTRLA", "PINEN0");
            var pinven = Mask("CTRLA", "PINVEN0");
            int evei = (int)Ctz(Mask("EVCTRL", "EVEI")), evinv = (int)Ctz(Mask("EVCTRL", "EVINV"));
            var v = 0;
            for(var n = 0; n < 3; n++)
            {
                var bit = false;
                if((ctrla & (pinen << n)) != 0)
                {
                    bit = (((pad >> n) & 1) != 0) ^ ((ctrla & (pinven << n)) != 0);
                }
                else if(((ev >> (evei + n)) & 1) != 0)
                {
                    bit = (((evu >> n) & 1) != 0) ^ (((ev >> (evinv + n)) & 1) != 0);
                }
                if(bit) v |= 1 << n;
            }
            if(Field("CTRLA", "SWAP") != 0 && Mode() != ModeCounter)
            {
                v = (v & 4) | ((v & 1) << 1) | ((v >> 1) & 1);
            }
            return v;
        }

        // The inputs as they settled this instant
        private void Decode()
        {
            int old = inState, now = Inputs();
            inState = now;
            if(old == now || !Enabled() || Stopped()) return;
            if(Mode() == ModeQdec) Qdec(old, now);
            else if(Mode() == ModeHall) Hall(old, now);
        }

        private void InputChanged() => inTimer.Mod(NowNs());

        protected override void OnPadIn(string group, int index, bool level)
        {
            if(group != "QDI" || index < 0 || index > 2) return;
            pad = level ? pad | (1 << index) : pad & ~(1 << index);
            InputChanged();
        }

        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal != "EVU" || index < 0 || index > 2) return;
            evu = level ? evu | (1 << index) : evu & ~(1 << index);
            InputChanged();
        }

        // -- COUNTER mode ----------------------------------------------------------

        private static long TicksToNs(ulong period, ulong ticks)
        {
            var v = ((UInt128)period * ticks) >> 32;
            return v > long.MaxValue ? long.MaxValue : (long)(ulong)v;
        }

        // The length of a counter tick in ns at GCLK period @period, 0 while
        // it does not count
        private long TickNs(ulong period)
        {
            var presc = Field("PRESC", "PRESC");
            if(period == 0 || Mode() != ModeCounter || !Enabled() || Stopped() || presc > 10) return 0;
            return Math.Max(TicksToNs(period, 1UL << (int)presc), 1);
        }

        private ushort Top() => Field("CTRLA", "PEREN") != 0 ? Cc(0) : (ushort)0xFFFF;

        // Ticks from COUNT to the next match or wrap
        private uint NextEvent()
        {
            var top = Top();
            var next = (uint)(top - Math.Min(count, top)) + 1;     // wrap
            for(var n = 0; n < 2; n++)
            {
                var cc = Cc(n);
                if(cc > count && cc <= top) next = Math.Min(next, (uint)(cc - count));
            }
            return next;
        }

        private void Advance(long now)
        {
            gclkPeriod = GclkPeriod();
            AdvanceAt(now, gclkPeriod);
        }

        private void AdvanceAt(long now, ulong period)
        {
            var tick = TickNs(period);
            if(tick == 0)
            {
                timer.Del();
                return;
            }
            for(;;)
            {
                var n = NextEvent();
                var top = Top();
                var elapsed = now > tBase ? (ulong)((now - tBase) / tick) : 0;
                if(elapsed < n)
                {
                    count = (ushort)(count + elapsed);
                    tBase += (long)elapsed * tick;
                    timer.Mod(tBase + (long)(n - elapsed) * tick);
                    return;
                }
                tBase += n * tick;
                if((uint)count + n > top)
                {
                    count = 0;
                    Overflow();
                    Flag((byte)(FlagOvf | Matches()));
                }
                else
                {
                    count = (ushort)(count + n);
                    Flag(Matches());
                }
            }
        }

        private void Sync() => Advance(NowNs());

        private void RestartBase()
        {
            tBase = NowNs();
            Sync();
        }

        // GCLK_PDEC changed: count at the old rate up to now, then on
        protected override void OnClockChange()
        {
            var p = GclkPeriod();
            if(p == gclkPeriod) return;
            var now = NowNs();
            if(TickNs(gclkPeriod) != 0) AdvanceAt(now, gclkPeriod);
            else tBase = now;
            Advance(now);
        }

        // -- commands and registers ------------------------------------------------

        private void Command(uint cmd)
        {
            Sync();
            switch(cmd)
            {
                case CmdRetrigger:
                    count = 0;
                    reversing = false;
                    Flag(Matches());
                    break;
                case CmdUpdate:
                    Update();
                    break;
                case CmdReadsync:
                    SetReg32("COUNT", count);
                    break;
                case CmdStart:
                    if(Enabled() && Stopped())
                    {
                        Status("STOP", null);
                        started = false;
                        reversing = false;
                        inState = Inputs();
                        Flag(Matches());
                    }
                    break;
                case CmdStop:
                    Status(null, "STOP");
                    break;
                default:
                    return;
            }
            RestartBase();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "CC" && (Reg32("STATUS") & (Mask("STATUS", "CCBUFV0") << idx)) != 0)
            {
                return Get(Find("CCBUF"), idx);
            }
            if(sideEffects) Sync();
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var val = Get(Storage(r), idx);
            var enable = Mask("CTRLA", "ENABLE");
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & Mask("CTRLA", "SWRST")) != 0) return;   // reset next
                    if((oldValue & enable) == 0 && (val & enable) != 0)
                    {
                        // QDEC and HALL wait for START; COUNTER runs
                        Status("STOP", Mode() == ModeCounter ? null : "STOP");
                        inState = Inputs();
                        started = false;
                        reversing = false;
                    }
                    else if((oldValue & enable) != 0 && (val & enable) == 0)
                    {
                        Sync();
                        Status(null, "STOP");
                    }
                    RestartBase();
                    break;
                case "CTRLBCLR":
                case "CTRLBSET":
                {
                    var cmdMask = Mask("CTRLBSET", "CMD");
                    var cmd = (written & we & cmdMask) >> (int)Ctz(cmdMask);
                    // CMD reads back 0 once done
                    SetReg32("CTRLBSET", Reg32("CTRLBSET") & ~cmdMask);
                    if(r.Name == "CTRLBSET" && cmd != 0) Command(cmd);
                    break;
                }
                case "COUNT":
                    Sync();
                    count = (ushort)val;
                    RestartBase();
                    break;
                case "CC":
                case "PRESC":
                    Sync();
                    RestartBase();
                    break;
                case "CCBUF":
                    var valid = Mask("STATUS", "CCBUFV0") << idx;
                    if((Reg32("STATUS") & valid) != 0) Set(r, idx, oldValue);     // dropped
                    Status(0, valid);
                    break;
                case "PRESCBUF":
                    Status(null, "PRESCBUFV");
                    break;
                case "FILTERBUF":
                    Status(null, "FILTERBUFV");
                    break;
            }
        }

        protected override void ResetHold()
        {
            timer?.Del();
            inTimer?.Del();
            count = 0;
            reversing = lastDown = started = false;
            inState = 0;
            if(dirLevel)
            {
                dirLevel = false;
                EventOut("DIR", 0, false);
            }
        }

        private readonly VTimer timer, inTimer;
        private int pad, evu, inState;
        private ushort count;
        private bool reversing, lastDown, started, dirLevel;
        private long tBase;
        private ulong gclkPeriod;
    }
}
