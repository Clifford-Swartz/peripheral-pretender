//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DMAC (U2503, SAM D5x/E5x and PIC32CX SG) for Renode: a port of pp-qemu's
// hw/dma/mchp_dmac.c. Channels follow DS60001507 (DMAC chapter): enabling a
// channel fetches its first descriptor (BASEADDR + 16 * channel) into the
// write-back memory (WRBADDR + 16 * channel); each trigger then moves a
// burst (TRIGACT BURST, BURSTLEN + 1 beats), a block (BLOCK) or every block
// (TRANSACTION). With SRCINC/DSTINC the descriptor addresses are the end of
// the block. At the end of a block BLOCKACT may raise TCMPL and suspend the
// channel; the next descriptor (DESCADDR) is fetched, or, at the end of the
// transfer (DESCADDR 0), TCMPL is set and the channel disables itself. An
// invalid descriptor raises TERR and CHSTATUS.FERR.
//
// A started transfer runs at the next read of a DMAC status register, or
// 20 us of virtual time later at the latest; never during the write that
// started it. It runs as fast as the triggers allow, at most a budget of
// beats per run; channels waiting for a trigger are looked at again every
// 100 us. Pulsed triggers (a TC overflow) are served when they come, one
// pending per channel. A block ending with CHEVCTRL.EVOE and BTCTRL.EVOSEL
// BLOCK pulses the channel's event output (EVSYS generator DMAC_CH_n).
// Not modelled: priorities and arbitration (lowest channel first), event
// inputs, other event output selections, the threshold, beat timing.
//
// The CRC engine (CRCCTRL.CRCSRC: the I/O interface or a channel): CRC-16
// CCITT, CRC-32 reflected, read while idle reversed and complemented.
// @levelTriggers: "id:flag address:mask,..." (the SoC's
// pic32cm_dmac_triggers()); @triggers: "id:instance:param,..." (pulses).
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Dmac5x : PP_RegBlock, IPP_Dmac
    {
        public PP_Dmac5x(IMachine machine, string table, long size = 0x400,
            string levelTriggers = "", string triggers = "")
            : base(machine, table, size)
        {
            foreach(var item in Items(levelTriggers))
            {
                var f = item.Split(':');
                var id = int.Parse(f[0]);
                if(id < MaxTriggers)
                {
                    trigAddr[id] = Convert.ToUInt64(f[1], 16);
                    trigMask[id] = Convert.ToByte(f[2], 16);
                }
            }
            foreach(var item in Items(triggers))
            {
                var f = item.Split(':');
                var id = int.Parse(f[0]);
                trigId[f[1] + "." + f[2]] = id;
                trigOwner[id] = new[] { f[1], f[2] };
            }
            while(nch < MaxCh && Find($"CHANNEL[{nch}].CHCTRLA") != null) nch++;
            timer = new VTimer(this, "dmac", _ => Run());
        }

        private const int MaxCh = 32, MaxTriggers = 128;
        private const int ChOffset = 0x40, ChStride = 0x10;
        private const int RCtrla = 0x0, RCtrlb = 0x4, RPrilvl = 0x5, REvctrl = 0x6,
            RIntenset = 0xD, RIntflag = 0xE, RStatus = 0xF;
        private const int ACtrl = 0x00, ACrcctrl = 0x02, ACrcdatain = 0x04, ACrcchksum = 0x08,
            ACrcstatus = 0x0C, ASwtrig = 0x10, AIntpend = 0x20, AIntstatus = 0x24,
            ABusych = 0x28, APendch = 0x2C, AActive = 0x30, ABaseaddr = 0x34, AWrbaddr = 0x38;
        private const long StartNs = 20000, PollNs = 100000;
        private const int Budget = 65536;
        private const byte Terr = 1, Tcmpl = 2, Susp = 4;
        private const uint StPend = 1, StBusy = 2, StFerr = 4;
        private const uint CtrlaEnable = 2, CtrlaSwrst = 1;
        private const uint TrigactBlock = 0, TrigactBurst = 2;
        private const uint CrcsrcIo = 1, CrcsrcCh0 = 0x20;

        private static IEnumerable<string> Items(string s) =>
            s.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);

        private static int Ch(int ch, int r) => ChOffset + ch * ChStride + r;

        // -- IPP_Dmac ------------------------------------------------------------

        // A peripheral set its level trigger: the channels run soon
        public void Kick() => Schedule();

        // A pulsed trigger: one pending per channel that selects it
        public void Trigger(string instance, string param)
        {
            if(!trigId.TryGetValue(instance + "." + param, out var id)) return;
            uint pulsed = 0;
            for(var ch = 0; ch < nch; ch++)
            {
                if(Runnable(ch) && TrigSrc(ch) == id)
                {
                    pulses[ch] = 1;
                    pulsed |= 1u << ch;
                }
            }
            if(pulsed != 0) RunChannels(pulsed);
        }

        // -- memory --------------------------------------------------------------

        private Antmicro.Renode.Peripherals.Bus.IBusController Bus => machine.SystemBus;

        private class Desc
        {
            public ushort Btctrl, Btcnt;
            public uint Srcaddr, Dstaddr, Descaddr;
        }

        private Desc Load(ulong addr) => new Desc
        {
            Btctrl = Bus.ReadWord(addr), Btcnt = Bus.ReadWord(addr + 2),
            Srcaddr = Bus.ReadDoubleWord(addr + 4), Dstaddr = Bus.ReadDoubleWord(addr + 8),
            Descaddr = Bus.ReadDoubleWord(addr + 12),
        };

        private void Store(ulong addr, Desc d)
        {
            Bus.WriteWord(addr, d.Btctrl);
            Bus.WriteWord(addr + 2, d.Btcnt);
            Bus.WriteDoubleWord(addr + 4, d.Srcaddr);
            Bus.WriteDoubleWord(addr + 8, d.Dstaddr);
            Bus.WriteDoubleWord(addr + 12, d.Descaddr);
        }

        // Descriptor BTCTRL: VALID, EVOSEL, BLOCKACT, BEATSIZE, SRCINC, DSTINC,
        // STEPSEL, STEPSIZE
        private static bool BtValid(ushort v) => (v & 1) != 0;
        private static uint BtEvosel(ushort v) => (uint)(v >> 1) & 3;
        private static uint BtBlockact(ushort v) => (uint)(v >> 3) & 3;
        private static uint BtBeatsize(ushort v) => (uint)(v >> 8) & 3;
        private static bool BtSrcinc(ushort v) => (v & (1 << 10)) != 0;
        private static bool BtDstinc(ushort v) => (v & (1 << 11)) != 0;
        private static bool BtStepsel(ushort v) => (v & (1 << 12)) != 0;
        private static uint BtStepsize(ushort v) => (uint)(v >> 13) & 7;
        private const uint EvoselBlock = 1;

        // -- CRC -------------------------------------------------------------------

        private uint CrcSrc() => (Peek(ACrcctrl, 2) >> 8) & 0x3F;

        private bool Crc32() => ((Peek(ACrcctrl, 2) >> 2) & 3) == 1;

        private void CrcFeed(uint data, int bytes)
        {
            crcFed = true;
            for(var i = 0; i < bytes; i++)
            {
                var b = (byte)(data >> (8 * i));
                if(Crc32())
                {
                    crc ^= b;
                    for(var k = 0; k < 8; k++) crc = (crc >> 1) ^ ((crc & 1) != 0 ? 0xEDB88320u : 0);
                }
                else
                {
                    crc ^= (uint)b << 8;
                    for(var k = 0; k < 8; k++) crc = (crc << 1) ^ ((crc & 0x8000) != 0 ? 0x1021u : 0);
                    crc &= 0xFFFF;
                }
            }
        }

        private bool CrcBusy()
        {
            var src = CrcSrc();
            if(src >= CrcsrcCh0) return src - CrcsrcCh0 < nch && ChEnabled((int)(src - CrcsrcCh0));
            return src == CrcsrcIo && crcBusy;
        }

        private static uint RevBit32(uint v)
        {
            uint r = 0;
            for(var i = 0; i < 32; i++) r |= ((v >> i) & 1) << (31 - i);
            return r;
        }

        private uint CrcRead()
        {
            if(!Crc32()) return crc & 0xFFFF;
            return CrcBusy() ? RevBit32(crc) : ~crc;
        }

        // -- channels --------------------------------------------------------------

        private uint Ctrla(int ch) => Peek(Ch(ch, RCtrla), 4);

        private bool ChEnabled(int ch) => (Ctrla(ch) & CtrlaEnable) != 0;

        private int TrigSrc(int ch) => (int)((Ctrla(ch) >> 8) & 0x7F);

        private uint Trigact(int ch) => (Ctrla(ch) >> 20) & 3;

        private uint Burstlen(int ch) => (Ctrla(ch) >> 24) & 0xF;

        private bool Runnable(int ch) =>
            ChEnabled(ch) && (active & (1u << ch)) != 0 && (suspended & (1u << ch)) == 0;

        private void ChDisable(int ch)
        {
            Poke(Ch(ch, RCtrla), 4, Ctrla(ch) & ~CtrlaEnable);
            active &= ~(1u << ch);
        }

        private void ChFlag(int ch, byte flags) =>
            Poke(Ch(ch, RIntflag), 1, Peek(Ch(ch, RIntflag), 1) | flags);

        private ulong Wb(int ch) => Peek(AWrbaddr, 4) + 16UL * (uint)ch;

        // Fetch the descriptor at @addr into the write-back memory of @ch
        private bool Fetch(int ch, ulong addr)
        {
            var d = Load(addr);
            if(!BtValid(d.Btctrl))
            {
                ferr |= 1u << ch;
                ChFlag(ch, Terr);
                ChDisable(ch);
                return false;
            }
            Store(Wb(ch), d);
            blockBeats[ch] = d.Btcnt;
            active |= 1u << ch;
            return true;
        }

        private bool TriggerReady(int ch)
        {
            if((Peek(ASwtrig, 4) & (1u << ch)) != 0 || pulses[ch] != 0) return true;
            var src = TrigSrc(ch);
            if(src == 0 || src >= MaxTriggers || trigMask[src] == 0) return false;
            return (Bus.ReadByte(trigAddr[src]) & trigMask[src]) != 0;
        }

        private uint MemRead(ulong addr, int size)
        {
            switch(size)
            {
                case 1: return Bus.ReadByte(addr);
                case 2: return Bus.ReadWord(addr);
                default: return Bus.ReadDoubleWord(addr);
            }
        }

        private void MemWrite(ulong addr, int size, uint v)
        {
            switch(size)
            {
                case 1: Bus.WriteByte(addr, (byte)v); break;
                case 2: Bus.WriteWord(addr, (ushort)v); break;
                default: Bus.WriteDoubleWord(addr, v); break;
            }
        }

        // One beat of @ch
        private void Beat(int ch, Desc d)
        {
            var size = 1 << (int)BtBeatsize(d.Btctrl);
            if(size > 4) size = 4;                  // reserved BEATSIZE
            var step = 1u << (int)BtStepsize(d.Btctrl);
            var stepsrc = BtStepsel(d.Btctrl);
            uint total = blockBeats[ch];
            uint k = total - d.Btcnt;
            uint src = d.Srcaddr, dst = d.Dstaddr;
            if(BtSrcinc(d.Btctrl))
            {
                var inc = (uint)size * (stepsrc ? step : 1);
                src = d.Srcaddr - total * inc + k * inc;
            }
            if(BtDstinc(d.Btctrl))
            {
                var inc = (uint)size * (stepsrc ? 1 : step);
                dst = d.Dstaddr - total * inc + k * inc;
            }
            var v = MemRead(src, size);
            MemWrite(dst, size, v);
            if(CrcSrc() == CrcsrcCh0 + (uint)ch) CrcFeed(v, size);
            d.Btcnt--;
        }

        // The block of @ch ended: block action, next descriptor or the end
        private void BlockEnd(int ch, Desc d)
        {
            var act = BtBlockact(d.Btctrl);
            var ev = BtEvosel(d.Btctrl) == EvoselBlock && (Peek(Ch(ch, REvctrl), 1) & 0x80) != 0;
            Store(Wb(ch), d);
            if(d.Descaddr == 0)
            {
                ChFlag(ch, Tcmpl);
                ChDisable(ch);
            }
            else
            {
                if((act & 1) != 0) ChFlag(ch, Tcmpl);
                if((act & 2) != 0)
                {
                    ChFlag(ch, Susp);
                    suspended |= 1u << ch;
                }
                Fetch(ch, d.Descaddr);
            }
            if(ev) EventPulse("CH", ch);
        }

        // Serve one trigger of @ch; returns the beats moved
        private int Serve(int ch, int budget)
        {
            var trigact = Trigact(ch);
            var sw = Peek(ASwtrig, 4);
            if((sw & (1u << ch)) == 0 && pulses[ch] != 0) pulses[ch]--;
            Poke(ASwtrig, 4, sw & ~(1u << ch));
            var limit = trigact == TrigactBurst ? (int)Burstlen(ch) + 1 : budget;
            var beats = 0;
            while(beats < Math.Min(limit, budget) && (active & (1u << ch)) != 0 &&
                  (suspended & (1u << ch)) == 0)
            {
                var d = Load(Wb(ch));
                if(d.Btcnt != 0)
                {
                    Beat(ch, d);
                    beats++;
                    Store(Wb(ch), d);
                }
                if(d.Btcnt == 0)
                {
                    BlockEnd(ch, d);
                    if(trigact == TrigactBlock || trigact == TrigactBurst) break;
                }
            }
            return beats != 0 ? beats : 1;
        }

        // Tell the pulsed triggers which of them an enabled channel waits for
        private void UpdateWanted()
        {
            var want = new bool[MaxTriggers];
            for(var ch = 0; ch < nch; ch++)
            {
                var src = TrigSrc(ch);
                if(ChEnabled(ch) && src < MaxTriggers) want[src] = true;
            }
            for(var id = 1; id < MaxTriggers; id++)
            {
                if(want[id] == wanted[id]) continue;
                wanted[id] = want[id];
                if(trigOwner.TryGetValue(id, out var o) &&
                   machine.TryGetByName<IPeripheral>("sysbus." + o[0].ToLowerInvariant(), out var p) &&
                   p is IPP_DmaUser user)
                {
                    user.DmaWanted(o[1], want[id]);
                }
            }
        }

        // Serve the channels in @mask as far as their triggers allow
        private void RunChannels(uint mask)
        {
            var budget = Budget;
            bool waiting = false, progress = true;
            if((Peek(ACtrl, 2) & 2) == 0) return;      // DMAENABLE
            if(running) return;
            running = true;
            try
            {
                while(progress && budget > 0)
                {
                    progress = false;
                    for(var ch = 0; ch < nch && budget > 0; ch++)
                    {
                        if((mask & (1u << ch)) == 0 || !Runnable(ch)) continue;
                        if(!TriggerReady(ch))
                        {
                            waiting = true;
                            continue;
                        }
                        var n = Serve(ch, budget);
                        budget -= Math.Min(n, budget);
                        progress = true;
                    }
                }
            }
            finally
            {
                running = false;
            }
            UpdateIrq();
            UpdateWanted();
            if(mask != uint.MaxValue) return;           // the others keep their schedule
            if(waiting || budget == 0) timer.Mod(NowNs() + (budget > 0 ? PollNs : StartNs));
        }

        private void Run() => RunChannels(uint.MaxValue);

        private void Schedule()
        {
            var when = NowNs() + StartNs;
            if(!timer.Armed || timer.At > when) timer.Mod(when);
        }

        private uint Pending(int ch) => Peek(Ch(ch, RIntflag), 1) & Peek(Ch(ch, RIntenset), 1);

        // Lines 0-3: channels 0-3; line 4: channels 4-31
        protected override uint IrqLines(int n)
        {
            uint lines = 0;
            for(var ch = 0; ch < nch; ch++)
            {
                if(Pending(ch) != 0) lines |= 1u << (n == 2 ? (ch >= 4 ? 1 : 0) : Math.Min(ch, 4));
            }
            return lines;
        }

        protected override bool IrqPending() => IrqLines(5) != 0;

        private uint ChStatus(int ch)
        {
            uint st = 0;
            if(Runnable(ch))
            {
                st |= StBusy;
                if(TriggerReady(ch)) st |= StPend;
            }
            if((ferr & (1u << ch)) != 0) st |= StFerr;
            return st;
        }

        // -- register hooks ----------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(sideEffects && timer.Armed && !running)
            {
                // Firmware looks: what was started has run by now
                timer.Del();
                Run();
                stored = Peek(r.Offset, r.Size) | r.Ready;
            }
            uint v = 0;
            switch(r.Offset)
            {
                case ACrcchksum:
                    return CrcSrc() != 0 ? CrcRead() : stored;
                case ACrcstatus:
                    return (CrcBusy() ? 1u : 0) |
                           (CrcSrc() != 0 && crcFed && !CrcBusy() && CrcRead() == 0 ? 4u : 0);
                case AIntpend:
                    for(var ch = 0; ch < nch; ch++)
                    {
                        var f = Pending(ch);
                        if(f == 0) continue;
                        var st = ChStatus(ch);
                        return (uint)ch | (f << 8) | ((st & StPend) != 0 ? 0x8000u : 0) |
                               ((st & StBusy) != 0 ? 0x4000u : 0) | ((st & StFerr) != 0 ? 0x2000u : 0);
                    }
                    return 0;
                case AIntstatus:
                    for(var ch = 0; ch < nch; ch++) if(Pending(ch) != 0) v |= 1u << ch;
                    return v;
                case ABusych:
                case APendch:
                    for(var ch = 0; ch < nch; ch++)
                    {
                        if((ChStatus(ch) & (r.Offset == ABusych ? StBusy : StPend)) != 0) v |= 1u << ch;
                    }
                    return v;
                case AActive:
                    return 0;                   // transfers run between accesses
            }
            if(r.Offset >= ChOffset && (r.Offset - ChOffset) % ChStride == RStatus)
            {
                return ChStatus((r.Offset - ChOffset) / ChStride);
            }
            return stored;
        }

        private void ChReset(int ch)
        {
            foreach(var reg in new[] { RCtrlb, RPrilvl, REvctrl, RIntenset, RIntflag }) Poke(Ch(ch, reg), 1, 0);
            Poke(Ch(ch, RCtrla), 4, 0);
            pulses[ch] = 0;
            active &= ~(1u << ch);
            suspended &= ~(1u << ch);
            ferr &= ~(1u << ch);
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var off = r.Offset;
            if(off == ACrcctrl)
            {
                var src = (oldValue >> 8) & 0x3F;
                if(src == 0 && CrcSrc() != 0)
                {
                    var seed = Peek(ACrcchksum, 4);
                    crc = Crc32() ? RevBit32(seed) : seed & 0xFFFF;
                    crcBusy = crcFed = false;
                }
                else if(src != 0 && CrcSrc() == 0)
                {
                    crcBusy = false;
                }
                return;
            }
            if(off == ACrcchksum)
            {
                if(CrcSrc() != 0) crc = Crc32() ? RevBit32(written) : written & 0xFFFF;
                return;
            }
            if(off == ACrcdatain)
            {
                if(CrcSrc() == CrcsrcIo)
                {
                    CrcFeed(written, 1 << (int)Math.Min(Peek(ACrcctrl, 2) & 3, 2));
                    crcBusy = true;
                }
                return;
            }
            if(off == ACrcstatus)
            {
                if((written & we & 1) != 0) crcBusy = false;
                return;
            }
            if(off == AIntpend)
            {
                // Writing TERR/TCMPL/SUSP clears them in channel ID
                var ch = (int)(written & 0x1F);
                if(ch < nch)
                {
                    var f = Ch(ch, RIntflag);
                    Poke(f, 1, Peek(f, 1) & ~(((written & we) >> 8) & 7));
                }
                Poke(AIntpend, 2, 0);
            }
            else if(off >= ChOffset && off < ChOffset + nch * ChStride)
            {
                var ch = (off - ChOffset) / ChStride;
                var reg = (off - ChOffset) % ChStride;
                if(reg == RCtrla)
                {
                    var now = Ctrla(ch);
                    if((written & we & CtrlaSwrst) != 0)
                    {
                        ChReset(ch);
                    }
                    else if((now & CtrlaEnable) != 0 && (oldValue & CtrlaEnable) == 0)
                    {
                        ferr &= ~(1u << ch);
                        suspended &= ~(1u << ch);
                        Fetch(ch, Peek(ABaseaddr, 4) + 16UL * (uint)ch);
                    }
                    else if((now & CtrlaEnable) == 0)
                    {
                        active &= ~(1u << ch);
                    }
                }
                else if(reg == RCtrlb)
                {
                    switch(written & 3)
                    {
                        case 1:                         // SUSPEND
                            suspended |= 1u << ch;
                            ChFlag(ch, Susp);
                            break;
                        case 2:                         // RESUME
                            suspended &= ~(1u << ch);
                            break;
                    }
                    Poke(off, 1, 0);
                }
            }
            UpdateWanted();
            Schedule();
        }

        protected override void ResetHold()
        {
            timer?.Del();
            active = suspended = ferr = 0;
            crc = 0;
            crcBusy = crcFed = false;
            if(blockBeats == null) return;
            Array.Clear(blockBeats, 0, blockBeats.Length);
            Array.Clear(pulses, 0, pulses.Length);
        }

        protected override void ResetExit() => UpdateWanted();

        private readonly ulong[] trigAddr = new ulong[MaxTriggers];
        private readonly byte[] trigMask = new byte[MaxTriggers];
        private readonly bool[] wanted = new bool[MaxTriggers];
        private readonly Dictionary<string, int> trigId = new Dictionary<string, int>();
        private readonly Dictionary<int, string[]> trigOwner = new Dictionary<int, string[]>();
        private readonly ushort[] blockBeats = new ushort[MaxCh];
        private readonly byte[] pulses = new byte[MaxCh];
        private readonly VTimer timer;
        private readonly int nch;
        private uint active, suspended, ferr, crc;
        private bool crcBusy, crcFed, running;
    }
}
