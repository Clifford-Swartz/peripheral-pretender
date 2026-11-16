//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DMAC (U2223, PIC32CM JH01/MC00) for Renode: a port of pp-qemu's
// hw/dma/mchp_dmac_u2223.c, checked on PIC32CM MC00 silicon (firmware/
// hello APP=dmacprobe). Twelve channels behind one register window (CHID
// selects the channel seen at 0x40-0x4F), one NVIC line, the SAM D5x
// descriptor format and a CRC engine:
//   - Enabling a channel fetches its first descriptor (BASEADDR + 16 n)
//     into the write-back memory (WRBADDR + 16 n) at once. An invalid one
//     raises TERR and SUSP, sets CHSTATUS.FERR and leaves the channel
//     enabled and suspended.
//   - A trigger (peripheral, software, event) makes one request pending;
//     more while one is pending are lost. A grant runs the trigger action:
//     one beat, a block or every block; BUSY reads 1 meanwhile. The arbiter
//     grants a beat at a time: the highest enabled level wins, within a
//     level the lowest channel or, with PRICTRL.RRLVLENx, the next one after
//     the channel granted last.
//   - The write-back copy is updated at the end of a block, and with the
//     remaining BTCNT when the channel loses the arbiter, is suspended,
//     disabled or hits a bus error.
//   - BLOCKACT: INT raises TCMPL; the last block raises TCMPL and disables
//     the channel unless BLOCKACT suspends. RESUME does not clear SUSP; it
//     clears FERR and fetches the descriptor that failed again. A RESUME of
//     a channel not suspended skips its next suspend.
//   - SWTRIGx on a disabled channel stays set and fires when it is enabled.
//   - BTCNT 0 is 65536 beats. A bus error raises TERR and disables the
//     channel. Clearing CTRL.DMAENABLE stops the channels. CHID 12-15 read
//     channels 8-11 and ignore writes. INTPEND.ID is the lowest channel
//     with an enabled flag set. ACTIVE holds the last granted channel.
//   - CRC-16 CCITT and CRC-32 IEEE, from CRCDATAIN (I/O mode) or a
//     channel's beats.
//   - Event outputs (channels 0-3): BLOCK or BEAT pulses. Event inputs:
//     TRIG, SUSPEND, SSKIP, and RESUME only while the channel has a request
//     pending from its peripheral trigger (silicon).
// Transfers run at the next read of a DMAC register or 20 us after the
// write that started them; peripheral requests at once: pulses, level
// flags set when a channel is enabled, and levels whose peripheral kicks
// the DMAC. @levelTriggers: "id:flag address:mask,..." (the SoC's
// pic32cm_dmac_triggers()); @triggers: "id:instance:param,..." (the
// descriptor's table, for pulses). Not modelled: beat timing, CTRIG and
// CBLOCK events, QOSCTRL, ACTIVE.LVLEX, standby.
// The exact-C0 MCRAMC interface adds checked SRAM master ECC responses:
// descriptor/data read errors stop with TERR, retaining the prior writeback;
// a data read error retains ABUSY. Aligned full-word metadata writes replace
// old ECC; narrow destination RMW errors log DERR and still commit the write.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Dmac : PP_RegBlock, IPP_Dmac
    {
        public PP_Dmac(IMachine machine, string table, long size = 0x400,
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
            timer = new VTimer(this, "dmac", _ => Run());
            for(var ch = 0; ch < Nch; ch++) cur[ch] = new Desc();
            last = -1;
        }

        // -- IPP_Dmac ------------------------------------------------------------

        // A peripheral set its level trigger: run the channels now
        public void Kick()
        {
            var now = NowNs();
            if(!timer.Armed || timer.At > now) timer.Mod(now);
        }

        public void Trigger(string instance, string param)
        {
            if(!trigId.TryGetValue(instance + "." + param, out var id)) return;
            var any = false;
            for(var ch = 0; ch < Nch; ch++)
            {
                if(ChOn(ch) && fetched[ch] && TrigSrc(ch) == id)
                {
                    Request(ch, true);
                    any = true;
                }
            }
            if(any) Run();
        }

        // -- constants -----------------------------------------------------------

        private const int Nch = 12, Nev = 4, MaxTriggers = 64;
        private const long StartNs = 20000, PollNs = 100000;
        private const int Budget = 65536 * 2;
        private const uint ChctrlaMask = 0x43, ChctrlbMask = 0x00C03F7Fu, ChctrlbLvl = 0x60;
        private const byte FlagTerr = 1, FlagTcmpl = 2, FlagSusp = 4;
        private const byte StPend = 1, StBusy = 2, StFerr = 4;
        private const uint TrigactBeat = 2, TrigactTransaction = 3;
        private const uint CrcsrcIo = 1, CrcsrcCh0 = 0x20;

        // Descriptor BTCTRL (DS: VALID, EVOSEL, BLOCKACT, BEATSIZE, SRCINC,
        // DSTINC, STEPSEL, STEPSIZE)
        private const ushort BtValid = 1 << 0, BtSrcinc = 1 << 10, BtDstinc = 1 << 11, BtStepsrc = 1 << 12;
        private static uint BtEvosel(ushort v) => (uint)(v >> 1) & 3;
        private static uint BtBlockact(ushort v) => (uint)(v >> 3) & 3;
        private static uint BtBeatsize(ushort v) => (uint)(v >> 8) & 3;
        private static uint BtStepsize(ushort v) => (uint)(v >> 13) & 7;

        private class Desc
        {
            public ushort Btctrl, Btcnt;
            public uint Srcaddr, Dstaddr, Descaddr;
        }

        private static IEnumerable<string> Items(string s) =>
            s.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);

        // -- memory ------------------------------------------------------------

        private Antmicro.Renode.Peripherals.Bus.IBusController Bus => machine.SystemBus;

        private bool Mapped(ulong addr) => Bus.WhatIsAt(addr) != null;

        private IPP_MasterMemory MasterMemory
        {
            get
            {
                if(!memoryChecked) { masterMemory = Peer<IPP_MasterMemory>("mcramc"); memoryChecked = true; }
                return masterMemory;
            }
        }

        private uint MemRead(ulong addr, int size)
        {
            var memory = MasterMemory;
            if(memory != null && memory.Contains(addr, size))
            {
                if(!memory.ReadForMaster(addr, size, out var value)) throw new PP_MasterMemoryFault(addr);
                return value;
            }
            switch(size)
            {
                case 1: return Bus.ReadByte(addr);
                case 2: return Bus.ReadWord(addr);
                default: return Bus.ReadDoubleWord(addr);
            }
        }

        private void MemWrite(ulong addr, int size, uint v)
        {
            var memory = MasterMemory;
            if(memory != null && memory.Contains(addr, size))
            {
                if(!memory.WriteForMaster(addr, size, v)) throw new PP_MasterMemoryFault(addr);
                return;
            }
            switch(size)
            {
                case 1: Bus.WriteByte(addr, (byte)v); break;
                case 2: Bus.WriteWord(addr, (ushort)v); break;
                default: Bus.WriteDoubleWord(addr, v); break;
            }
        }

        private void DescLoad(ulong addr, Desc d)
        {
            if(MasterMemory != null && MasterMemory.Contains(addr, 16))
            {
                var first = MemRead(addr, 4);
                d.Btctrl = (ushort)first; d.Btcnt = (ushort)(first >> 16);
                d.Srcaddr = MemRead(addr + 4, 4); d.Dstaddr = MemRead(addr + 8, 4); d.Descaddr = MemRead(addr + 12, 4);
                return;
            }
            d.Btctrl = (ushort)MemRead(addr, 2);
            d.Btcnt = (ushort)MemRead(addr + 2, 2);
            d.Srcaddr = MemRead(addr + 4, 4);
            d.Dstaddr = MemRead(addr + 8, 4);
            d.Descaddr = MemRead(addr + 12, 4);
        }

        private void DescStore(ulong addr, Desc d)
        {
            if(MasterMemory != null && MasterMemory.Contains(addr, 16))
            {
                MemWrite(addr, 4, d.Btctrl | (uint)d.Btcnt << 16);
                MemWrite(addr + 4, 4, d.Srcaddr); MemWrite(addr + 8, 4, d.Dstaddr); MemWrite(addr + 12, 4, d.Descaddr);
                return;
            }
            MemWrite(addr, 2, d.Btctrl);
            MemWrite(addr + 2, 2, d.Btcnt);
            MemWrite(addr + 4, 4, d.Srcaddr);
            MemWrite(addr + 8, 4, d.Dstaddr);
            MemWrite(addr + 12, 4, d.Descaddr);
        }

        // -- state helpers -----------------------------------------------------

        private bool DmaOn() => Field("CTRL", "DMAENABLE") != 0;

        private bool ChOn(int ch) => (chctrla[ch] & Mask("CHCTRLA", "ENABLE")) != 0;

        private uint Chb(int ch, string field)
        {
            var m = Mask("CHCTRLB", field);
            return (chctrlb[ch] & m) >> (int)Ctz(m);
        }

        private uint TrigAct(int ch) => Chb(ch, "TRIGACT");

        private int TrigSrc(int ch) => (int)Chb(ch, "TRIGSRC");

        private ulong WbAddr(int ch) => Reg32("WRBADDR") + 16UL * (ulong)ch;

        // The remaining BTCNT into the write-back copy
        private void WriteBack(int ch)
        {
            if(!fetched[ch]) return;
            cur[ch].Btcnt = (ushort)left[ch];
            DescStore(WbAddr(ch), cur[ch]);
        }

        // -- CRC ---------------------------------------------------------------

        private bool Crc32() => Field("CRCCTRL", "CRCPOLY") == 1;

        private uint CrcSrc() => Field("CRCCTRL", "CRCSRC");

        private bool CrcOn() => Field("CTRL", "CRCENABLE") != 0;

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
            if(!CrcOn()) return false;
            if(src >= CrcsrcCh0 && src < CrcsrcCh0 + Nch) return ChOn((int)(src - CrcsrcCh0));
            return crcBusy;
        }

        private static uint RevBit32(uint v)
        {
            uint r = 0;
            for(var i = 0; i < 32; i++)
            {
                r = (r << 1) | (v & 1);
                v >>= 1;
            }
            return r;
        }

        // CRCCHKSUM as firmware reads it
        private uint CrcRead()
        {
            if(!Crc32()) return crc & 0xFFFF;
            return CrcBusy() ? RevBit32(crc) : ~crc;
        }

        // -- channels ----------------------------------------------------------

        // Fetch the descriptor at @addr for @ch; false: invalid (FERR)
        private bool Fetch(int ch, uint addr)
        {
            var d = new Desc();
            try { DescLoad(addr, d); }
            catch(PP_MasterMemoryFault)
            {
                // C0 ECC bus error is not a parsed VALID=0 descriptor.
                flag[ch] |= FlagTerr; ChStop(ch); return false;
            }
            if((d.Btctrl & BtValid) == 0)
            {
                flag[ch] |= FlagTerr | FlagSusp;
                ferr[ch] = true;
                susp[ch] = true;
                refetch[ch] = true;
                refetchAddr[ch] = addr;
                fetched[ch] = false;
                return false;
            }
            DescStore(WbAddr(ch), d);
            cur[ch] = d;
            total[ch] = left[ch] = d.Btcnt != 0 ? d.Btcnt : 65536u;
            fetched[ch] = true;
            inside[ch] = false;
            return true;
        }

        private void ChStop(int ch)
        {
            chctrla[ch] &= (byte)~Mask("CHCTRLA", "ENABLE");
            fetched[ch] = false;
            pend[ch] = pendHw[ch] = action[ch] = false;
            susp[ch] = ferr[ch] = refetch[ch] = skip[ch] = false;
        }

        // A queued software trigger becomes the pending request
        private void TakeSwtrig(int ch)
        {
            if((swtrig & (1u << ch)) != 0 && ChOn(ch) && !pend[ch])
            {
                swtrig &= ~(1u << ch);
                pend[ch] = true;
                pendHw[ch] = false;
            }
        }

        private void Request(int ch, bool hw)
        {
            if(ChOn(ch) && !pend[ch])
            {
                pend[ch] = true;
                pendHw[ch] = hw;
            }
        }

        private void Suspend(int ch)
        {
            if(!ChOn(ch) || susp[ch]) return;
            WriteBack(ch);
            susp[ch] = true;
            if(last == ch) abusy = false;
            flag[ch] |= FlagSusp;
        }

        private void Resume(int ch)
        {
            if(!ChOn(ch)) return;
            if(!susp[ch])
            {
                skip[ch] = true;
                return;
            }
            susp[ch] = false;
            if(refetch[ch])
            {
                refetch[ch] = false;
                ferr[ch] = false;
                Fetch(ch, refetchAddr[ch]);
            }
            else if(fetched[ch])
            {
                // An ongoing block continues from the write-back copy
                var l = left[ch];
                DescLoad(WbAddr(ch), cur[ch]);
                left[ch] = l;
            }
        }

        private void EvPulse(int ch, uint sel)
        {
            if(ch < Nev && Chb(ch, "EVOE") != 0 && BtEvosel(cur[ch].Btctrl) == sel) EventPulse("CH", ch);
        }

        private void BlockEnd(int ch)
        {
            var d = cur[ch];
            var act = BtBlockact(d.Btctrl);
            var isLast = d.Descaddr == 0;
            var blockEv = ch < Nev && Chb(ch, "EVOE") != 0 && BtEvosel(d.Btctrl) == 1;
            var next = d.Descaddr;
            d.Btctrl &= unchecked((ushort)~BtValid);
            d.Btcnt = 0;
            DescStore(WbAddr(ch), d);
            inside[ch] = false;
            if(last == ch) abusy = false;
            if((act & 2) != 0 && !skip[ch])
            {
                if((act & 1) != 0) flag[ch] |= FlagTcmpl;
                flag[ch] |= FlagSusp;
                susp[ch] = true;
                if(isLast)
                {
                    fetched[ch] = false;
                    refetch[ch] = true;             // RESUME: DESCADDR 0, invalid
                    refetchAddr[ch] = 0;
                }
                else
                {
                    Fetch(ch, next);
                }
                if(TrigAct(ch) != TrigactTransaction) action[ch] = false;
            }
            else
            {
                if((act & 2) != 0) skip[ch] = false;
                if(isLast)
                {
                    flag[ch] |= FlagTcmpl;
                    ChStop(ch);
                }
                else
                {
                    if((act & 1) != 0) flag[ch] |= FlagTcmpl;
                    Fetch(ch, next);
                    if(TrigAct(ch) != TrigactTransaction) action[ch] = false;
                }
            }
            if(blockEv) EventPulse("CH", ch);
        }

        // One beat of @ch
        private void Beat(int ch)
        {
            var d = cur[ch];
            var size = 1 << (int)Math.Min(BtBeatsize(d.Btctrl), 2u);
            var step = 1u << (int)BtStepsize(d.Btctrl);
            var stepsrc = (d.Btctrl & BtStepsrc) != 0;
            var k = total[ch] - left[ch];
            uint src = d.Srcaddr, dst = d.Dstaddr;
            if((d.Btctrl & BtSrcinc) != 0)
            {
                var inc = (uint)size * (stepsrc ? step : 1);
                src = d.Srcaddr - total[ch] * inc + k * inc;
            }
            if((d.Btctrl & BtDstinc) != 0)
            {
                var inc = (uint)size * (stepsrc ? 1 : step);
                dst = d.Dstaddr - total[ch] * inc + k * inc;
            }
            abusy = true;
            if(!Mapped(src) || !Mapped(dst))
            {
                activeBtcnt = (ushort)left[ch];
                WriteBack(ch);                      // BTCNT not decremented
                flag[ch] |= FlagTerr;
                ChStop(ch);
                return;
            }
            uint data;
            try { data = MemRead(src, size); MemWrite(dst, size, data); }
            catch(PP_MasterMemoryFault)
            {
                // Observed C0 SRAM read error: retain the earlier writeback
                // and ABUSY latch despite committed preceding destination data.
                activeBtcnt = (ushort)left[ch];
                flag[ch] |= FlagTerr; ChStop(ch); return;
            }
            if(CrcOn() && CrcSrc() == CrcsrcCh0 + (uint)ch) CrcFeed(data, size);
            left[ch]--;
            activeBtcnt = (ushort)left[ch];
            inside[ch] = true;
            EvPulse(ch, 3);
            if(TrigAct(ch) == TrigactBeat) action[ch] = false;
            if(left[ch] == 0) BlockEnd(ch);
            if(!action[ch]) TakeSwtrig(ch);
        }

        private bool TriggerReady(int ch)
        {
            var src = TrigSrc(ch);
            if(src == 0 || src >= MaxTriggers || trigMask[src] == 0) return false;
            return (Bus.ReadByte(trigAddr[src]) & trigMask[src]) != 0;
        }

        private bool Runnable(int ch)
        {
            var lvl = (int)Chb(ch, "LVL");
            return ChOn(ch) && fetched[ch] && !susp[ch] && (action[ch] || pend[ch]) &&
                   Field("CTRL", "LVLEN" + lvl) != 0;
        }

        // The channel the arbiter grants next, or -1
        private string PriorityControl => Find("PRICTRL") != null ? "PRICTRL" : "PRICTRL0";

        private int Arbitrate()
        {
            var pri = Reg32(PriorityControl);
            for(var lvl = 3; lvl >= 0; lvl--)
            {
                var rr = ((pri >> (8 * lvl + 7)) & 1) != 0;
                var start = rr ? (int)(((pri >> (8 * lvl)) & 0xF) + 1) % Nch : 0;
                for(var i = 0; i < Nch; i++)
                {
                    var ch = (start + i) % Nch;
                    if(Chb(ch, "LVL") == lvl && Runnable(ch))
                    {
                        if(rr)
                        {
                            var shift = 8 * lvl;
                            SetReg32(PriorityControl, (pri & ~(0xFu << shift)) | ((uint)ch << shift));
                        }
                        return ch;
                    }
                }
            }
            return -1;
        }

        private void UpdateWanted()
        {
            var want = new bool[MaxTriggers];
            for(var ch = 0; ch < Nch; ch++)
            {
                if(ChOn(ch)) want[TrigSrc(ch) % MaxTriggers] = true;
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

        private void Run()
        {
            var budget = Budget;
            bool waiting = false, more = false;
            if(DmaOn())
            {
                for(;;)
                {
                    for(var c = 0; c < Nch; c++)
                    {
                        if(ChOn(c) && fetched[c] && !action[c] && !pend[c] && TriggerReady(c))
                        {
                            pend[c] = pendHw[c] = true;
                        }
                    }
                    var ch = Arbitrate();
                    if(ch < 0) break;
                    if(budget-- == 0)
                    {
                        more = true;                // the rest in the next run
                        break;
                    }
                    if(last >= 0 && last != ch && inside[last]) WriteBack(last);   // lost the arbiter
                    last = ch;
                    if(!action[ch])
                    {
                        action[ch] = true;
                        pend[ch] = pendHw[ch] = false;
                    }
                    Beat(ch);
                }
                for(var c = 0; c < Nch; c++)
                {
                    var src = TrigSrc(c);
                    if(ChOn(c) && fetched[c] && !susp[c] && src != 0 && src < MaxTriggers && trigMask[src] != 0)
                    {
                        waiting = true;
                    }
                }
            }
            UpdateIrq();
            UpdateWanted();
            if(waiting || more) timer.Mod(NowNs() + (waiting ? PollNs : StartNs));
        }

        private void Schedule()
        {
            var when = NowNs() + StartNs;
            if(!timer.Armed || timer.At > when) timer.Mod(when);
        }

        // Event inputs DMAC_CH_n (EVSYS users)
        protected override void OnEventIn(string signal, int ch, bool level)
        {
            if(signal != "CH" || ch < 0 || ch >= Nev) return;
            var rose = level && !evLevel[ch];
            evLevel[ch] = level;
            if(!rose || Chb(ch, "EVIE") == 0) return;
            var act = Chb(ch, "EVACT");
            if(act == EnumOf("CHCTRLB", "EVACT", "TRIG")) Request(ch, false);
            else if(act == EnumOf("CHCTRLB", "EVACT", "SUSPEND")) Suspend(ch);
            else if(act == EnumOf("CHCTRLB", "EVACT", "RESUME"))
            {
                if(pendHw[ch]) Resume(ch);          // silicon, see above
            }
            else if(act == EnumOf("CHCTRLB", "EVACT", "SSKIP")) skip[ch] = true;
            else return;                            // NOACT, CTRIG, CBLOCK
            Run();
        }

        // -- registers ---------------------------------------------------------

        // The channel CHID selects: 12-15 read 8-11; -1 for writes there
        private int WindowCh(bool write)
        {
            var id = (int)(Reg32("CHID") & 0xF);
            if(id < Nch) return id;
            return write ? -1 : id - 4;
        }

        private byte ChStatus(int ch) =>
            (byte)((pend[ch] ? StPend : 0) | (action[ch] && ChOn(ch) ? StBusy : 0) | (ferr[ch] ? StFerr : 0));

        private byte PendingIrq(int ch) => (byte)(flag[ch] & inten[ch]);

        protected override bool IrqPending()
        {
            for(var ch = 0; ch < Nch; ch++)
            {
                if(PendingIrq(ch) != 0) return true;
            }
            return false;
        }

        // group tz: the SAM L1x and PIC32CM Lx have five lines: channels 0-3
        // one each, the rest the last (DS60001513J table 12-1, DMAC_0..3,
        // DMAC_OTHER), as pp-qemu's mchp_dmac_u2223.c irq_lines()
        protected override uint IrqLines(int n)
        {
            uint lines = 0;
            for(var ch = 0; ch < Nch; ch++)
            {
                if(PendingIrq(ch) != 0) lines |= 1u << Math.Min(ch, 4);
            }
            return lines;
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(sideEffects && timer.Armed)
            {
                timer.Del();
                Run();
            }
            var ch = WindowCh(false);
            switch(r.Name)
            {
                case "CRCCHKSUM":
                    return CrcOn() ? CrcRead() : stored;
                case "CRCSTATUS":
                    return (CrcBusy() ? Mask("CRCSTATUS", "CRCBUSY") : 0) |
                           (CrcOn() && crcFed && !CrcBusy() && CrcRead() == 0 ? Mask("CRCSTATUS", "CRCZERO") : 0);
                case "SWTRIGCTRL":
                    return swtrig;
                case "INTPEND":
                    for(var c = 0; c < Nch; c++)
                    {
                        if(PendingIrq(c) == 0) continue;
                        var st = ChStatus(c);
                        return (uint)c | (uint)flag[c] << 8 |
                               ((st & StFerr) != 0 ? Mask("INTPEND", "FERR") : 0) |
                               ((st & StBusy) != 0 ? Mask("INTPEND", "BUSY") : 0) |
                               ((st & StPend) != 0 ? Mask("INTPEND", "PEND") : 0);
                    }
                    return 0;
                case "INTSTATUS":
                case "BUSYCH":
                case "PENDCH":
                {
                    uint v = 0;
                    for(var c = 0; c < Nch; c++)
                    {
                        var bit = r.Name == "INTSTATUS" ? PendingIrq(c) != 0 :
                                  r.Name == "BUSYCH" ? (ChStatus(c) & StBusy) != 0 : pend[c];
                        if(bit) v |= 1u << c;
                    }
                    return v;
                }
                case "ACTIVE":
                    if(last < 0) return 0;
                    return ((uint)last << (int)Ctz(Mask("ACTIVE", "ID"))) |
                           (abusy ? Mask("ACTIVE", "ABUSY") : 0) |
                           ((uint)activeBtcnt << (int)Ctz(Mask("ACTIVE", "BTCNT")));
                case "CHCTRLA": return chctrla[ch];
                case "CHCTRLB": return chctrlb[ch];
                case "CHINTENCLR":
                case "CHINTENSET": return inten[ch];
                case "CHINTFLAG": return flag[ch];
                case "CHSTATUS": return ChStatus(ch);
                default: return stored;
            }
        }

        private void ChReset(int ch)
        {
            ChStop(ch);
            chctrla[ch] = 0;
            chctrlb[ch] = 0;
            inten[ch] = flag[ch] = 0;
            swtrig &= ~(1u << ch);
            inside[ch] = false;
        }

        private void StateReset()
        {
            timer?.Del();
            for(var ch = 0; ch < Nch; ch++)
            {
                ChReset(ch);
                left[ch] = total[ch] = 0;
            }
            swtrig = 0;
            last = -1;
            abusy = false;
            activeBtcnt = 0;
            crcFed = false;
            crc = 0;
            crcBusy = false;
        }

        private void CtrlWrite(uint old, uint written, uint we)
        {
            var swrst = Mask("CTRL", "SWRST");
            var enables = Mask("CTRL", "DMAENABLE") | Mask("CTRL", "CRCENABLE");
            var crcen = Mask("CTRL", "CRCENABLE");
            if((written & we & swrst) != 0)
            {
                if((old & enables) != 0)
                {
                    SetReg32("CTRL", old);          // SWRST while enabled: ignored
                }
                else
                {
                    var dbg = Reg32("DBGCTRL");
                    ResetAll();                     // all but DBGCTRL
                    SetReg32("DBGCTRL", dbg);
                }
                return;
            }
            // CRCENABLE stays set while the I/O mode CRC is busy
            if((old & crcen) != 0 && !CrcOn() && crcBusy)
            {
                SetReg32("CTRL", Reg32("CTRL") | crcen);
            }
            else if(CrcOn() && (old & crcen) == 0)
            {
                // CRCCHKSUM holds the seed, as the raw register
                var seed = Reg32("CRCCHKSUM");
                crc = Crc32() ? RevBit32(seed) : seed & 0xFFFF;
                crcBusy = false;
                crcFed = false;
            }
            else if(!CrcOn() && (old & crcen) != 0)
            {
                SetReg32("CRCCHKSUM", CrcRead());
            }
        }

        private void ChctrlaWrite(int ch, uint val)
        {
            var was = ChOn(ch);
            var swrst = Mask("CHCTRLA", "SWRST");
            if((val & swrst) != 0 && !was)
            {
                ChReset(ch);
                return;
            }
            chctrla[ch] = (byte)(val & ChctrlaMask & ~swrst);
            if(ChOn(ch) && !was)
            {
                ferr[ch] = susp[ch] = refetch[ch] = skip[ch] = false;
                pend[ch] = pendHw[ch] = action[ch] = false;
                Fetch(ch, Reg32("BASEADDR") + 16u * (uint)ch);
                TakeSwtrig(ch);
                if(TriggerReady(ch)) Kick();        // silicon serves it at once
            }
            else if(!ChOn(ch) && was)
            {
                WriteBack(ch);
                if(last == ch) abusy = false;
                ChStop(ch);
            }
        }

        private void ChctrlbWrite(int ch, uint val)
        {
            if(ChOn(ch)) chctrlb[ch] = (chctrlb[ch] & ~ChctrlbLvl) | (val & ChctrlbLvl);
            else chctrlb[ch] = val & ChctrlbMask;
            var cm = Mask("CHCTRLB", "CMD");
            switch((val & cm) >> (int)Ctz(cm))
            {
                case 1: Suspend(ch); break;
                case 2: Resume(ch); break;
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var val = written & we;
            var ch = WindowCh(true);
            switch(r.Name)
            {
                case "CTRL":
                    CtrlWrite(oldValue, written, we);
                    break;
                case "CRCCTRL":
                    if(CrcOn()) SetReg32("CRCCTRL", oldValue);      // enable-protected
                    break;
                case "CRCDATAIN":
                    if(CrcOn() && CrcSrc() == CrcsrcIo)
                    {
                        CrcFeed(val, 1 << (int)Math.Min(Field("CRCCTRL", "CRCBEATSIZE"), 2u));
                        crcBusy = true;
                    }
                    break;
                case "CRCCHKSUM":
                    if(CrcOn()) SetReg32("CRCCHKSUM", oldValue);    // enable-protected
                    break;
                case "CRCSTATUS":
                    if((val & Mask("CRCSTATUS", "CRCBUSY")) != 0) crcBusy = false;
                    break;
                case "SWTRIGCTRL":
                    swtrig = val & ((1u << Nch) - 1);
                    for(var c = 0; c < Nch; c++) TakeSwtrig(c);
                    break;
                case "INTPEND":
                {
                    var id = (int)(val & Mask("INTPEND", "ID"));
                    if(id < Nch) flag[id] &= (byte)~((val >> 8) & 7);
                    break;
                }
                case "CHCTRLA":
                    if(ch >= 0) ChctrlaWrite(ch, val);
                    break;
                case "CHCTRLB":
                    if(ch >= 0) ChctrlbWrite(ch, val);
                    break;
                case "CHINTENCLR":
                    if(ch >= 0) inten[ch] &= (byte)~(val & 7);
                    break;
                case "CHINTENSET":
                    if(ch >= 0) inten[ch] |= (byte)(val & 7);
                    break;
                case "CHINTFLAG":
                    if(ch >= 0) flag[ch] &= (byte)~(val & 7);
                    break;
            }
            UpdateIrq();
            UpdateWanted();
            Schedule();
        }

        // CTRL.SWRST: the registers (all but DBGCTRL, which the caller keeps)
        // and the channels
        private void ResetAll()
        {
            ResetRegisters();
            StateReset();
        }

        protected override void ResetHold() => StateReset();

        protected override void ResetExit() => UpdateWanted();

        private readonly ulong[] trigAddr = new ulong[MaxTriggers];
        private readonly byte[] trigMask = new byte[MaxTriggers];
        private readonly Dictionary<string, int> trigId = new Dictionary<string, int>();
        private readonly Dictionary<int, string[]> trigOwner = new Dictionary<int, string[]>();
        private readonly bool[] wanted = new bool[MaxTriggers];
        private readonly VTimer timer;
        private readonly byte[] chctrla = new byte[Nch], inten = new byte[Nch], flag = new byte[Nch];
        private readonly uint[] chctrlb = new uint[Nch], total = new uint[Nch], left = new uint[Nch];
        private readonly uint[] refetchAddr = new uint[Nch];
        private readonly Desc[] cur = new Desc[Nch];
        private readonly bool[] fetched = new bool[Nch], pend = new bool[Nch], pendHw = new bool[Nch],
            action = new bool[Nch], susp = new bool[Nch], ferr = new bool[Nch], refetch = new bool[Nch],
            skip = new bool[Nch], inside = new bool[Nch];
        private readonly bool[] evLevel = new bool[Nev];
        private uint swtrig, crc;
        private int last;
        private bool abusy, crcBusy, crcFed;
        private ushort activeBtcnt;
        private IPP_MasterMemory masterMemory;
        private bool memoryChecked;
    }
}
