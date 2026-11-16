//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// TC (U2249) for Renode: a port of pp-qemu's hw/timer/mchp_tc.c, which
// follows DS60001638E chapter 33 (PIC32CM MC00) and DS60001632H chapter 34
// (PIC32CM JH01) and PIC32CM MC00 silicon (firmware/hello/tests/tcprobe*.c):
// 8, 16 and 32-bit counting from GCLK_TC through the prescaler, up or down,
// TOP from PER (COUNT8), MAX or CC0 by WAVE.WAVEGEN, overflow/underflow and
// compare-match flags, one-shot, the RETRIGGER/STOP/UPDATE/READSYNC
// commands, double buffering of PER and CCx, COUNT32 pairing (the odd TC
// of a pair reports STATUS.SLAVE), the event input (count, retrigger,
// start, stamp, period and pulse-width capture) and the two-deep capture
// FIFO. COUNT reads return the last synchronized value: firmware issues
// READSYNC first, as on silicon. See mchp_tc.c for the behaviour silicon
// showed where the data sheet leaves it open.
//
// Counting is event driven on virtual time, as in pp-qemu: the timer fires
// at the next overflow or compare match only while that changes something.
// Tick instants are exact: t_base plus t_frac (2^-32 ns) is the instant of
// the tick last counted. GCLK_TC's period comes from PP_Gclk; a change of
// it is seen at the TC's next access or event, counted at the old rate up
// to then (pp-qemu is told at once).
//
// The waveform outputs WO[x] drive the pads muxed to them (PP_Port); the
// overflow and match events and the event input go through PP_Evsys, the
// overflow's DMAC trigger through PP_Dmac (every overflow served while a
// channel waits for it).
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Tc : PP_RegBlock
    {
        public PP_Tc(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, string client = "", bool preserveDebugOnSoftwareReset = false)
            : base(machine, table, size, gclkChannel)
        {
            this.clientName = client;
            this.preserveDebugOnSoftwareReset = preserveDebugOnSoftwareReset;
            timer = new VTimer(this, "tc", at => { Advance(Math.Max(at, NowNs())); UpdateIrq(); });
            refillTimer = new VTimer(this, "tc-refill", OnRefill);
            for(var ch = 0; ch < Channels; ch++) padLevel[ch] = -1;
        }

        // The event input (EVSYS user TCn_EVU)
        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal == "EVU") SetEvent(level);
        }

        // A DMAC channel waits for the overflow: serve every one
        protected override void OnDmaWanted(string param, bool wanted)
        {
            if(param != "DMAC_ID_OVF" || dmaWanted == wanted) return;
            Sync();
            dmaWanted = wanted;
            Sync();
        }

        // An event user is ready while the TC is enabled (silicon)
        private void UpdateBusy() => EventBusy("EVU", 0, !Enabled());

        private const int Channels = 2;
        private const int MaxSteps = 64;
        private const int MaxDmaSteps = 65536;
        private static readonly uint[] Prescale = { 1, 2, 4, 8, 16, 64, 256, 1024 };
        private const uint ModeCount16 = 0, ModeCount8 = 1, ModeCount32 = 2;
        private const uint WaveNfrq = 0, WaveMfrq = 1, WaveNpwm = 2, WaveMpwm = 3;
        private const uint EvOff = 0, EvRetrigger = 1, EvCount = 2, EvStart = 3, EvStamp = 4,
            EvPpw = 5, EvPwp = 6, EvPw = 7;
        private const uint CmdRetrigger = 1, CmdStop = 2, CmdUpdate = 3, CmdReadsync = 4;

        // -- registers by name ----------------------------------------------

        private int Off(string name) => Find(name).Offset;
        private uint R(string name, int size) => Peek(Off(name), size);
        private void W(string name, int size, uint v) => Poke(Off(name), size, v);
        private void Mod(string name, int size, uint clear, uint set) =>
            W(name, size, (R(name, size) & ~clear) | set);
        private uint M(string reg, string field) => Mask(reg, field);
        private uint Fx(string reg, int size, string field)
        {
            var m = M(reg, field);
            return m == 0 ? 0 : (R(reg, size) & m) >> (int)Ctz(m);
        }

        private uint ModeNow() => Fx("CTRLA", 4, "MODE");

        private int SizeNow()
        {
            switch(ModeNow())
            {
                case ModeCount8: return 1;
                case ModeCount32: return 4;
                default: return 2;
            }
        }

        private uint Max() => (uint)((1UL << (8 * SizeNow())) - 1);

        private uint Cc(int ch) => Peek(Off("CC") + ch * SizeNow(), SizeNow());

        private void SetCc(int ch, uint v) => Poke(Off("CC") + ch * SizeNow(), SizeNow(), v);

        private uint Wavegen() => Fx("WAVE", 1, "WAVEGEN");

        // TOP per WAVE.WAVEGEN (DS Table 33-3)
        private uint Top()
        {
            switch(Wavegen())
            {
                case WaveMfrq:
                case WaveMpwm:
                    return Cc(0);
                default:
                    return ModeNow() == ModeCount8 ? Peek(PerOffset, 1) : Max();
            }
        }

        // PER and PERBUF are COUNT8's; their offsets are the same in the
        // table's COUNT8 view whichever view is active
        private const int PerOffset = 0x1B, PerbufOffset = 0x2F;

        private bool Down() => (R("CTRLBSET", 1) & M("CTRLBSET", "DIR")) != 0;

        private bool CaptureOn(int ch) => (R("CTRLA", 4) & M("CTRLA", "CAPTEN" + ch)) != 0;

        private uint Evact() => Fx("EVCTRL", 2, "EVACT");

        // Events, not the prescaled clock, move the counter
        private bool CountsEvents() =>
            (R("EVCTRL", 2) & M("EVCTRL", "TCEI")) != 0 && Evact() == EvCount;

        private ulong Prescaler() => Prescale[Fx("CTRLA", 4, "PRESCALER")];

        private bool Enabled() => (R("CTRLA", 4) & M("CTRLA", "ENABLE")) != 0;

        // -- GCLK_TC -----------------------------------------------------------

        private ulong Period()
        {
            CheckClock();
            return period;
        }

        protected override void OnClockChange() => CheckClock();

        private bool Hz() => Period() != 0;

        // A GCLK_TC change (told by PP_Gclk, or found at an access): count at
        // the old rate up to now (the ticks since the last event included),
        // then on at the new one
        private void CheckClock()
        {
            var p = GclkPeriod();
            if(p == period || inClockCheck) return;
            inClockCheck = true;
            try
            {
                var now = NowNs();
                if(period != 0)
                {
                    Advance(now);
                    var ticks = Ticks(now);
                    count = Value(ticks);
                    BaseTick(ticks);
                    WoResync();
                    UpdatePads();
                }
                else
                {
                    BaseSet(now);       // stopped: no ticks
                }
                period = p;
                Advance(now);
            }
            finally
            {
                inClockCheck = false;
            }
        }

        // -- exact tick instants -----------------------------------------------

        private void TickAt(ulong n, out long ns, out uint frac)
        {
            var total = (UInt128)period * (n * Prescaler()) + tFrac;
            frac = (uint)(total & 0xFFFFFFFF);
            ns = tBase + (long)(ulong)(total >> 32);
        }

        private void BaseTick(ulong n) => TickAt(n, out tBase, out tFrac);

        private void BaseSet(long now)
        {
            tBase = now;
            tFrac = 0;
        }

        // Whole counter ticks between t_base and @now
        private ulong Ticks(long now)
        {
            if(!running || !Hz() || CountsEvents() || now <= tBase) return 0;
            var d = (UInt128)(ulong)(now - tBase) << 32;
            d -= tFrac;
            return (ulong)(d / period) / Prescaler();
        }

        // A time by which tick @n after t_base has happened
        private long TickTime(ulong n)
        {
            if(n == 0) return tBase;
            TickAt(n, out var ns, out var frac);
            return ns + (frac != 0 ? 1 : 0);
        }

        // -- the next events ---------------------------------------------------

        private void NextAll(out ulong ovf, ulong[] match, bool all)
        {
            uint top = Top(), c = count;
            var down = Down();
            if(down)
            {
                ovf = (ulong)c + 1;
            }
            else
            {
                // Above a lowered TOP the counter wraps at MAX (DS 33.6.2.7)
                ovf = (ulong)(c > top ? Max() : top) - c + 1;
            }
            for(var ch = 0; ch < Channels; ch++)
            {
                var cc = Cc(ch);
                match[ch] = 0;
                if(!all && CaptureOn(ch)) continue;
                if(!down && cc > c && (ulong)cc - c < ovf) match[ch] = cc - c;
                else if(!down && cc == 0) match[ch] = ovf;        // at the wrap to ZERO
                else if(down && cc < c) match[ch] = c - cc;
                else if(down && cc == top) match[ch] = ovf;       // at the reload of TOP
            }
        }

        private bool Toggles()
        {
            var w = Wavegen();
            return w == WaveNfrq || w == WaveMfrq;
        }

        private void WoStep(bool ovf, bool[] match)
        {
            bool down = Down(), toggles = Toggles();
            for(var ch = 0; ch < Channels; ch++)
            {
                var o = ((wo >> ch) & 1) != 0;
                if(ovf && !toggles) o = !down;
                if(match[ch]) o = toggles ? !o : down;
                wo = (byte)(o ? wo | (1 << ch) : wo & ~(1 << ch));
            }
        }

        // The outputs at a start from count: the start acts as a wrap
        private void WoStart()
        {
            var match = new bool[Channels];
            for(var ch = 0; ch < Channels; ch++) match[ch] = Cc(ch) == count;
            if(Toggles()) wo = 0;
            WoStep(true, match);
        }

        // A start at COUNT = CCx is a match: CC1 = 0 sets MC1 at once (silicon)
        private void StartFlags()
        {
            uint flags = 0, evctrl = R("EVCTRL", 2);
            for(var ch = 0; ch < Channels; ch++)
            {
                if(!CaptureOn(ch) && Cc(ch) == count)
                {
                    flags |= M("INTFLAG", "MC" + ch);
                    if((evctrl & M("EVCTRL", "MCEO" + ch)) != 0) EventPulse("MC", ch);
                }
            }
            Mod("INTFLAG", 1, 0, flags);
        }

        // PWM outputs from the count alone, after the counter jumped
        private void WoResync()
        {
            if(Toggles()) return;
            for(var ch = 0; ch < Channels; ch++)
            {
                var cc = Cc(ch);
                var o = Down() ? count <= cc : count < cc;
                wo = (byte)(o ? wo | (1 << ch) : wo & ~(1 << ch));
            }
        }

        // Drive the pads: low while stopped, floating (pull off) while disabled
        private void UpdatePads()
        {
            var on = Enabled();
            var inv = R("DRVCTRL", 1);
            var ctrla = R("CTRLA", 4);
            for(var ch = 0; ch < Channels; ch++)
            {
                var copen = (ctrla & M("CTRLA", "COPEN" + ch)) != 0;
                // A capture pin (COPENx) is an input: not driven, pull off
                int level = !on || copen ? PadHiz : !running ? 0 :
                    (int)((((uint)wo >> ch) & 1) ^ ((inv >> ch) & 1));
                if(level != padLevel[ch])
                {
                    padLevel[ch] = level;
                    DrivePad("WO", ch, level);
                }
            }
        }

        // Capture @v on channel @ch: CCx, else its buffer, else ERR
        private void CaptureValue(int ch, uint v)
        {
            var mc = M("INTFLAG", "MC" + ch);
            if((R("INTFLAG", 1) & mc) == 0 && ((refill >> ch) & 1) == 0)
            {
                SetCc(ch, v);
                Mod("INTFLAG", 1, 0, mc);
                if((R("EVCTRL", 2) & M("EVCTRL", "MCEO" + ch)) != 0) EventPulse("MC", ch);
            }
            else if(((capFull >> ch) & 1) == 0)
            {
                capBuf[ch] = v;
                capFull |= (byte)(1 << ch);
            }
            else
            {
                Mod("INTFLAG", 1, 0, M("INTFLAG", "ERR"));
            }
        }

        private bool EventCapture(int ch) =>
            CaptureOn(ch) && (R("CTRLA", 4) & M("CTRLA", "COPEN" + ch)) == 0;

        // Copy the valid buffers into PER/CCx (UPDATE condition or command)
        private void UpdateBuffers()
        {
            var status = R("STATUS", 1);
            var size = SizeNow();
            if((status & M("STATUS", "PERBUFV")) != 0) Poke(PerOffset, 1, Peek(PerbufOffset, 1));
            for(var ch = 0; ch < Channels; ch++)
            {
                if((status & M("STATUS", "CCBUFV" + ch)) != 0)
                {
                    SetCc(ch, Peek(Off("CCBUF") + ch * size, size));
                }
            }
            Mod("STATUS", 1, M("STATUS", "PERBUFV") | M("STATUS", "CCBUFV0") | M("STATUS", "CCBUFV1"), 0);
        }

        // Starting value: ZERO up, TOP down (DS 33.6.2.5)
        private uint StartValue() => Down() ? Top() : 0;

        private void Stop(uint c)
        {
            running = false;
            count = c;
            Mod("STATUS", 1, 0, M("STATUS", "STOP"));
            UpdatePads();
        }

        // Apply the events @n ticks after t_base
        private void Step(ulong n, bool ovf, bool[] match, bool[] woMatch)
        {
            uint flags = 0, evctrl = R("EVCTRL", 2);
            var down = Down();
            BaseTick(n);
            if(ovf) count = down ? Top() : 0;
            else count = down ? (uint)(count - n) : (uint)(count + n);
            WoStep(ovf, woMatch);
            if(ovf && Evact() == EvStamp)
            {
                // STAMP captures MAX at an overflow (DS 33.6.3.2)
                for(var ch = 0; ch < Channels; ch++)
                {
                    if(EventCapture(ch)) CaptureValue(ch, Max());
                }
            }
            for(var ch = 0; ch < Channels; ch++)
            {
                if(match[ch])
                {
                    flags |= M("INTFLAG", "MC" + ch);
                    if((evctrl & M("EVCTRL", "MCEO" + ch)) != 0) EventPulse("MC", ch);
                }
            }
            if(ovf)
            {
                flags |= M("INTFLAG", "OVF");
                if((evctrl & M("EVCTRL", "OVFEO")) != 0) EventPulse("OVF", 0);
                if(dmaWanted) DmaPulse("DMAC_ID_OVF");
                if((R("CTRLBSET", 1) & M("CTRLBSET", "LUPD")) == 0) UpdateBuffers();
                if((R("CTRLBSET", 1) & M("CTRLBSET", "ONESHOT")) != 0) Stop(count);
            }
            Mod("INTFLAG", 1, 0, flags);
            UpdatePads();
        }

        // Firing the timer changes nothing: every flag it would set is set,
        // and there is no one-shot, pending buffer or event output to serve
        private bool Quiet(ulong[] match)
        {
            var flags = R("INTFLAG", 1);
            var want = M("INTFLAG", "OVF");
            for(var ch = 0; ch < Channels; ch++)
            {
                if(match[ch] != 0) want |= M("INTFLAG", "MC" + ch);
            }
            var stamp = Evact() == EvStamp && (EventCapture(0) || EventCapture(1));
            return (flags & want) == want && woActive == 0 && !stamp &&
                   (R("CTRLBSET", 1) & M("CTRLBSET", "ONESHOT")) == 0 &&
                   (R("STATUS", 1) & (M("STATUS", "PERBUFV") | M("STATUS", "CCBUFV0") |
                                      M("STATUS", "CCBUFV1"))) == 0 &&
                   (R("EVCTRL", 2) & (M("EVCTRL", "OVFEO") | M("EVCTRL", "MCEO0") |
                                      M("EVCTRL", "MCEO1"))) == 0 &&
                   !dmaWanted;
        }

        // The counter value at t_base + @ticks, without events (closed form)
        private uint Value(ulong ticks)
        {
            ulong top = Top(), per = top + 1;
            if(ticks == 0) return count;
            if(Down())
            {
                if(ticks <= count) return (uint)(count - ticks);
                return (uint)(top - (ticks - count - 1) % per);
            }
            if(count > top)
            {
                var wrap = (ulong)Max() - count + 1;
                if(ticks < wrap) return (uint)(count + ticks);
                return (uint)((ticks - wrap) % per);
            }
            return (uint)((count + ticks) % per);
        }

        // Bring the counter up to @now and schedule the next event that matters
        private void Advance(long now)
        {
            var match = new ulong[Channels];
            var wom = new ulong[Channels];
            var at = new bool[Channels];
            var wat = new bool[Channels];
            for(var steps = 0; running && Hz() && !CountsEvents(); steps++)
            {
                NextAll(out var ovf, match, false);
                NextAll(out ovf, wom, true);
                var quiet = Quiet(match);
                if(quiet || steps >= (dmaWanted ? MaxDmaSteps : MaxSteps))
                {
                    // Nothing to do on the way, or too far behind: jump to now
                    var ticks = Ticks(now);
                    count = Value(ticks);
                    BaseTick(ticks);
                    WoResync();
                    UpdatePads();
                    if(quiet)
                    {
                        timer.Del();
                        return;
                    }
                    // Flags that a long gap set at least once; then go on
                    Mod("INTFLAG", 1, 0, M("INTFLAG", "OVF"));
                    steps = 0;
                    continue;
                }
                var next = ovf;
                for(var ch = 0; ch < Channels; ch++)
                {
                    if(match[ch] != 0 && match[ch] < next) next = match[ch];
                    if(woActive != 0 && wom[ch] != 0 && wom[ch] < next) next = wom[ch];
                }
                if(TickTime(next) > now)
                {
                    timer.Mod(TickTime(next));
                    return;
                }
                for(var ch = 0; ch < Channels; ch++)
                {
                    at[ch] = match[ch] == next;
                    wat[ch] = wom[ch] == next;
                }
                Step(next, next == ovf, at, wat);
            }
            timer.Del();
        }

        private void Sync()
        {
            Advance(NowNs());
            UpdateIrq();
        }

        // Restart the time base at @c from now
        private void Load(uint c)
        {
            count = c & Max();
            BaseSet(NowNs());
            WoResync();
            UpdatePads();
        }

        // A retrigger while running: from the start value, outputs as at a start
        private void Restart(uint c)
        {
            Load(c);
            WoStart();
            StartFlags();
            UpdatePads();
        }

        // Count on from the current value; starting is an UPDATE condition
        private void Start()
        {
            Mod("STATUS", 1, M("STATUS", "STOP"), 0);
            if((R("CTRLBSET", 1) & M("CTRLBSET", "LUPD")) == 0) UpdateBuffers();
            running = true;
            BaseSet(NowNs());
            WoStart();
            StartFlags();
            UpdatePads();
        }

        // The odd TC of a COUNT32 pair reports STATUS.SLAVE (DS 33.6.2.4)
        private void UpdateClient()
        {
            if(clientName == "") return;
            var client = Peer<PP_Tc>(clientName);
            if(client == null) return;
            var paired = Enabled() && ModeNow() == ModeCount32;
            client.SetSlave(paired);
        }

        public void SetSlave(bool on)
        {
            var m = M("STATUS", "SLAVE");
            Mod("STATUS", 1, m, on ? m : 0);
        }

        private void Command(uint cmd)
        {
            var now = NowNs();
            if(!Enabled()) return;                  // commands need the TC enabled
            Advance(now);
            switch(cmd)
            {
                case CmdRetrigger:
                    if(running) Restart(StartValue());
                    else Start();                   // resume from COUNT
                    break;
                case CmdStop:
                    if(running) Stop(StartValue());
                    break;
                case CmdUpdate:
                    UpdateBuffers();
                    break;
                case CmdReadsync:
                    Poke(Off("COUNT"), SizeNow(), Value(Ticks(now)));
                    break;
            }
        }

        // One event with EVACT COUNT: a counter tick
        private void CountEvent(long now)
        {
            var match = new ulong[Channels];
            var wom = new ulong[Channels];
            var at = new bool[Channels];
            var wat = new bool[Channels];
            NextAll(out var ovf, match, false);
            NextAll(out ovf, wom, true);
            for(var ch = 0; ch < Channels; ch++)
            {
                at[ch] = match[ch] == 1;
                wat[ch] = wom[ch] == 1;
            }
            Step(1, ovf == 1, at, wat);
            BaseSet(now);
        }

        private void CaptureAll(uint v)
        {
            for(var ch = 0; ch < Channels; ch++)
            {
                if(EventCapture(ch)) CaptureValue(ch, v);
            }
        }

        // PPW, PWP and PW act on both edges of the input (@active: the edge to
        // the level TCINV does not invert away)
        private void PeriodEvent(uint evact, bool active, uint nowCount)
        {
            var per = evact == EvPwp ? 1 : 0;
            if(evact == EvPw)
            {
                if(!active && !running) return;    // no pulse started yet (silicon)
                if(!active)
                {
                    // The pulse ends: capture its width, clear and stop
                    if(EventCapture(0)) CaptureValue(0, nowCount);
                    Stop(0);
                }
                else if(running)
                {
                    Load(0);
                }
                else
                {
                    count = 0;
                    Start();
                }
                return;
            }
            if(active)
            {
                // A period ends: capture it and count the next from ZERO
                if(EventCapture(per)) CaptureValue(per, nowCount);
                if(running) Load(0);
            }
            else if(EventCapture(1 - per))
            {
                CaptureValue(1 - per, nowCount);
            }
        }

        // The event input; the edge TCINV selects acts
        private void SetEvent(bool level)
        {
            var now = NowNs();
            var evctrl = R("EVCTRL", 2);
            var inv = (evctrl & M("EVCTRL", "TCINV")) != 0;
            var evact = Evact();
            if(evLevel == level) return;
            evLevel = level;
            var active = evLevel != inv;
            if((evctrl & M("EVCTRL", "TCEI")) == 0 || !Enabled()) return;
            Advance(now);
            var nowCount = Value(Ticks(now));
            if(evact >= EvPpw)
            {
                PeriodEvent(evact, active, nowCount);
                Advance(now);
                UpdateIrq();
                return;
            }
            if(!active) return;
            CaptureAll(nowCount);
            switch(evact)
            {
                case EvCount:
                    if(running && Hz()) CountEvent(now);
                    break;
                case EvRetrigger:
                    if(running) Restart(StartValue());
                    else Start();
                    break;
                case EvStart:
                    if(!running) Start();
                    break;
            }
            Advance(now);
            UpdateIrq();
        }

        private void RefillArm()
        {
            var next = long.MaxValue;
            for(var ch = 0; ch < Channels; ch++)
            {
                if(((refill >> ch) & 1) != 0) next = Math.Min(next, refillAt[ch]);
            }
            if(next == long.MaxValue) refillTimer.Del();
            else refillTimer.Mod(next);
        }

        // Captures moved up the FIFO are valid by now
        private void OnRefill(long at)
        {
            var now = Math.Max(at, NowNs());
            for(var ch = 0; ch < Channels; ch++)
            {
                if(((refill >> ch) & 1) != 0 && refillAt[ch] <= now)
                {
                    Mod("INTFLAG", 1, 0, M("INTFLAG", "MC" + ch));
                    refill &= (byte)~(1 << ch);
                }
            }
            RefillArm();
            UpdateIrq();
        }

        // A pad is muxed to WO[@x] (or no longer)
        protected override void OnPadActive(string group, int x, bool active)
        {
            if(group != "WO" || x >= Channels) return;
            Advance(NowNs());
            woActive = (byte)(active ? woActive | (1 << x) : woActive & ~(1 << x));
            Sync();
            UpdatePads();
        }

        // -- register hooks ----------------------------------------------------

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(sideEffects) Sync();                 // flags due by now
            switch(r.Name)
            {
                case "COUNT":
                    return stored;                  // the last synchronized value
                case "PER":
                    // While PERBUFV is set, PER reads show PERBUF (silicon)
                    if((R("STATUS", 1) & M("STATUS", "PERBUFV")) != 0) return Peek(PerbufOffset, 1);
                    return stored;
                case "CC":
                    if(CaptureOn(idx))
                    {
                        var mc = M("INTFLAG", "MC" + idx);
                        // A read empties CCx and moves the FIFO's buffer up;
                        // MCx comes back two GCLK_TC cycles later (silicon)
                        if(sideEffects && (R("INTFLAG", 1) & mc) != 0)
                        {
                            Mod("INTFLAG", 1, mc, 0);
                            if(((capFull >> idx) & 1) != 0)
                            {
                                capFull &= (byte)~(1 << idx);
                                SetCc(idx, capBuf[idx]);
                                refill |= (byte)(1 << idx);
                                var p = Period();
                                refillAt[idx] = NowNs() + (p != 0 ? (long)((2 * (UInt128)p) >> 32) : 100);
                                RefillArm();
                            }
                            UpdateIrq();
                        }
                        return stored;
                    }
                    // Likewise CCx while CCBUFVx is set
                    if((R("STATUS", 1) & M("STATUS", "CCBUFV" + idx)) != 0)
                    {
                        return Peek(Off("CCBUF") + idx * SizeNow(), SizeNow());
                    }
                    return stored;
                case "SYNCBUSY":
                    // Synchronization is instant once GCLK_TC runs
                    if(Hz()) syncPending = 0;
                    return syncPending;
                default:
                    return stored;
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var now = NowNs();
            var val = Get(r, idx);
            if(r.Syncbusy != 0 && !Hz())
            {
                // CTRLA.SWRST/ENABLE sit at their SYNCBUSY bits; only written ones
                syncPending |= r.Name == "CTRLA" ? written & we & r.Syncbusy :
                               r.Syncbusy << (r.Count > 1 ? idx : 0);
            }
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & M("CTRLA", "SWRST")) != 0)
                    {
                        // DS60001632H34.6.2.2 excludes DBGCTRL from a disabled
                        // software reset. Measured independently on all eight
                        // C0 instances; generic/system reset defaults stay intact.
                        softwareResetDebug = preserveDebugOnSoftwareReset &&
                            ((oldValue | (written & we)) & M("CTRLA", "ENABLE")) == 0
                            ? (uint?)R("DBGCTRL", 1) : null;
                        return; // the base register block performs the reset next
                    }
                    var enable = M("CTRLA", "ENABLE");
                    if((val & ~oldValue & enable) != 0)
                    {
                        var evact = Evact();
                        // RETRIGGER/START event actions wait for an event, PW
                        // for the start of a pulse (silicon)
                        if(evact != EvRetrigger && evact != EvStart &&
                           !(evact == EvPw && (R("EVCTRL", 2) & M("EVCTRL", "TCEI")) != 0))
                        {
                            Start();
                        }
                    }
                    else if((oldValue & ~val & enable) != 0)
                    {
                        Advance(now);
                        running = false;
                        timer.Del();
                    }
                    UpdateClient();
                    UpdateBusy();
                    UpdatePads();
                    break;
                case "DRVCTRL":
                    Advance(now);
                    UpdatePads();
                    break;
                case "CTRLBSET":
                {
                    var cmd = (val & M("CTRLBSET", "CMD")) >> (int)Ctz(M("CTRLBSET", "CMD"));
                    Advance(now);
                    Mod("CTRLBSET", 1, M("CTRLBSET", "CMD"), 0);
                    if(cmd != 0) Command(cmd);
                    break;
                }
                case "CTRLBCLR":
                    Advance(now);
                    break;
                case "COUNT":
                    Load(val);
                    break;
                case "PERBUF":
                    Mod("STATUS", 1, 0, M("STATUS", "PERBUFV"));
                    break;
                case "CCBUF":
                    Mod("STATUS", 1, 0, M("STATUS", "CCBUFV" + idx));
                    break;
            }
            Advance(now);
            UpdateIrq();
        }

        protected override void ResetHold()
        {
            if(softwareResetDebug.HasValue)
            {
                W("DBGCTRL", 1, softwareResetDebug.Value);
                softwareResetDebug = null;
            }
            timer?.Del();
            refillTimer?.Del();
            running = false;
            syncPending = 0;
            count = 0;
            wo = 0;
            capFull = 0;
            refill = 0;
            period = 0;
            if(timer != null)
            {
                UpdateClient();
                UpdateBusy();
                UpdatePads();
            }
        }

        private readonly string clientName;
        private readonly bool preserveDebugOnSoftwareReset;
        private uint? softwareResetDebug;
        private readonly VTimer timer, refillTimer;
        private readonly int[] padLevel = new int[Channels];
        private readonly uint[] capBuf = new uint[Channels];
        private readonly long[] refillAt = new long[Channels];
        private bool running, evLevel, inClockCheck, dmaWanted;
        private uint syncPending, count, tFrac;
        private long tBase;
        private ulong period;
        private byte wo, woActive, capFull, refill;
    }
}
