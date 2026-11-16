//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The base of the classic SAM models (SAM E7x/V7x, PIC32CZ CA70, SAM G5x)
// for Renode: a PP_RegBlock with the PMC's peripheral clock gate(s) and
// clocks, as pp-qemu's mchp_sam_soc.c wires them (hw/arm/mchp_sam_soc.c:
// "pclk" from the PMC by PID, the host clock MCK as the block's clock).
//
// pp-qemu pushes clock rates and gate levels into its models (QEMU Clocks
// and GPIO lines); here a model asks the PMC (IPP_SamPmc, the peripheral
// "pmc") for them when it needs them, and the PMC tells every
// IPP_SamClockUser of a change, before (pre: a counter brings itself up to
// date at the old rate, QEMU's ClockPreUpdate) and after it. A gate that
// changed is reported per line to OnPclk. @pid: the first PID of the
// instance (a TC has one per channel, @pids of them); -1: no gate, the
// clock runs. Loaded with "include @PP_SamBlock.cs" after PP_RegBlock.cs.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The PMC (PP_SamPmc): clock rates in Hz by name ("slck", "mainck",
    // "mck", "hclk", "systick", "pck0" to "pck7"), and peripheral PID's gate
    public interface IPP_SamPmc : IPeripheral
    {
        ulong Hz(string clock);

        bool PeripheralClock(int pid);
    }

    // Told of a change of the PMC's clocks or gates, before (@pre) and after
    public interface IPP_SamClockUser : IPeripheral
    {
        void SamClocks(bool pre);
    }

    // The XDMAC (PP_SamXdmac): peripheral request line @perid (the ATDF's
    // DMAC_ID_*) at @level, as pp-qemu's "request" GPIO inputs
    public interface IPP_SamXdmac : IPeripheral
    {
        void Request(int perid, bool level);
    }

    public class PP_SamBlock : PP_RegBlock, IPP_SamClockUser
    {
        public PP_SamBlock(IMachine machine, string table, long size = 0x400,
            int pid = -1, int pids = 1)
            : base(machine, table, size)
        {
            this.pid = pid;
            pclkSeen = new bool[Math.Max(1, pids)];
        }

        public override void Reset()
        {
            Array.Clear(pclkSeen, 0, pclkSeen.Length);
            base.Reset();
        }

        public void SamClocks(bool pre)
        {
            if(pre)
            {
                OnClockPre();
                return;
            }
            OnClockChange();
            for(var k = 0; k < pclkSeen.Length; k++)
            {
                var on = Pclk(k);
                if(on == pclkSeen[k]) continue;
                pclkSeen[k] = on;
                OnPclk(k, on);
            }
        }

        // The clocks are about to change: bring counters up to date
        protected virtual void OnClockPre() { }

        // Gate @k (PID pid + k) turned on or off
        protected virtual void OnPclk(int k, bool on) { }

        protected IPP_SamPmc Pmc => pmc ?? (pmc = Peer<IPP_SamPmc>("pmc"));

        // Whether gate @k's clock runs (no PMC, no PID: it does)
        protected bool Pclk(int k = 0)
        {
            if(pid < 0) return true;
            var p = Pmc;
            return p == null || p.PeripheralClock(pid + k);
        }

        // A clock of the PMC, in Hz (0: stopped)
        protected ulong Hz(string clock)
        {
            var p = Pmc;
            return p == null ? 0 : p.Hz(clock);
        }

        // The host clock, the peripherals' clock
        protected ulong MckHz() => Hz("mck");

        // Request line @perid of the XDMAC at @level (none: -1, or no XDMAC),
        // set at every update as pp-qemu's qemu_set_irq() does
        protected void DmaRequest(int perid, bool level)
        {
            if(perid < 0) return;
            var x = xdmac ?? (xdmac = Peer<IPP_SamXdmac>("xdmac"));
            x?.Request(perid, level);
        }

        private IPP_SamXdmac xdmac;

        // -- the PDC -------------------------------------------------------------

        // The Peripheral DMA Controller (PDC 6031: the SAM G55) of a block with
        // PDC registers at 0x100-0x124: a port of pp-qemu's mchp_sam_pdc.c.
        // A receive channel moves the peripheral's RHR to memory while its
        // receive request is high, a transmit channel memory to THR while the
        // transmit request is, @width bytes a datum, through the next
        // pointer and counter (or around again, circular); it runs one
        // nanosecond after what started it (pp-qemu's bottom half), at most
        // 65536 data a channel a run. @rhr, @thr: the bus addresses.
        protected sealed class Pdc
        {
            public Pdc(PP_SamBlock owner, bool present, long rhr, long thr, Action update)
            {
                this.owner = owner;
                Present = present;
                this.rhr = (ulong)rhr;
                this.thr = (ulong)thr;
                this.update = update;
                Width = 1;
                if(present) bh = new VTimer(owner, "pdc", _ => Run());
            }

            public const uint EndRx = 1, EndTx = 2, RxBuff = 4, TxBufe = 8;
            private const int Rpr = 0x100, Rcr = 0x104, Tpr = 0x108, Tcr = 0x10C;
            private const int Rnpr = 0x110, Rncr = 0x114, Tnpr = 0x118, Tncr = 0x11C;
            private const int Ptcr = 0x120, Ptsr = 0x124;
            private const uint RxTen = 1u << 0, TxTen = 1u << 8, RxCben = 1u << 16, TxCben = 1u << 18;
            private const uint CountMask = 0xFFFF;
            private const int Burst = 0x10000;

            public bool Present { get; }

            public int Width;

            public bool Owns(int offset) => Present && offset >= Rpr && offset <= Ptsr;

            private static void Next(ref uint ptr, ref uint count, ref uint nptr, ref uint ncount, bool circular)
            {
                if(count != 0 || ncount == 0) return;
                ptr = nptr;
                count = ncount;
                if(!circular)
                {
                    nptr = 0;
                    ncount = 0;
                }
            }

            private void Schedule()
            {
                if(bh != null && !bh.Armed) bh.Mod(owner.NowNs());
            }

            private void Run()
            {
                var bus = owner.machine.SystemBus;
                var moved = false;
                int rxLeft = Burst, txLeft = Burst;
                while((ptsr & RxTen) != 0 && rxReq && rcr != 0 && rxLeft-- > 0)
                {
                    var v = bus.ReadDoubleWord(rhr);
                    for(var i = 0; i < Width; i++) bus.WriteByte(rpr + (ulong)i, (byte)(v >> (8 * i)));
                    rpr += (uint)Width;
                    rcr--;
                    Next(ref rpr, ref rcr, ref rnpr, ref rncr, (ptsr & RxCben) != 0);
                    moved = true;
                }
                while((ptsr & TxTen) != 0 && txReq && tcr != 0 && txLeft-- > 0)
                {
                    uint v = 0;
                    for(var i = 0; i < Width; i++) v |= (uint)bus.ReadByte(tpr + (ulong)i) << (8 * i);
                    tpr += (uint)Width;
                    tcr--;
                    Next(ref tpr, ref tcr, ref tnpr, ref tncr, (ptsr & TxCben) != 0);
                    bus.WriteDoubleWord(thr, v);
                    moved = true;
                }
                if(moved) update();
                if(rxLeft <= 0 || txLeft <= 0) Schedule();
            }

            public void Reset()
            {
                rpr = rnpr = tpr = tnpr = 0;
                rcr = rncr = tcr = tncr = 0;
                ptsr = 0;
                rxReq = txReq = false;
            }

            public uint Read(int offset)
            {
                switch(offset)
                {
                    case Rpr: return rpr;
                    case Rcr: return rcr;
                    case Tpr: return tpr;
                    case Tcr: return tcr;
                    case Rnpr: return rnpr;
                    case Rncr: return rncr;
                    case Tnpr: return tnpr;
                    case Tncr: return tncr;
                    case Ptsr: return ptsr;
                }
                return 0;
            }

            public void Write(int offset, uint value)
            {
                switch(offset)
                {
                    case Rpr: rpr = value; break;
                    case Rcr: rcr = value & CountMask; break;
                    case Tpr: tpr = value; break;
                    case Tcr: tcr = value & CountMask; break;
                    case Rnpr: rnpr = value; break;
                    case Rncr: rncr = value & CountMask; break;
                    case Tnpr: tnpr = value; break;
                    case Tncr: tncr = value & CountMask; break;
                    case Ptcr:
                        foreach(var bit in new[] { RxTen, TxTen, RxCben, TxCben })
                        {
                            if((value & (bit << 1)) != 0) ptsr &= ~bit;
                            else if((value & bit) != 0) ptsr |= bit;
                        }
                        break;
                    default: return;
                }
                Next(ref rpr, ref rcr, ref rnpr, ref rncr, (ptsr & RxCben) != 0);
                Next(ref tpr, ref tcr, ref tnpr, ref tncr, (ptsr & TxCben) != 0);
                Schedule();
            }

            public void Request(bool rx, bool level)
            {
                if(!Present) return;
                if(rx) rxReq = level;
                else txReq = level;
                if(level) Schedule();
            }

            // ENDRX, ENDTX, RXBUFF, TXBUFE as the peripheral's status shows them
            public uint Flags()
            {
                uint flags = 0;
                if(!Present) return 0;
                if(rcr == 0)
                {
                    flags |= EndRx;
                    if(rncr == 0) flags |= RxBuff;
                }
                if(tcr == 0)
                {
                    flags |= EndTx;
                    if(tncr == 0) flags |= TxBufe;
                }
                return flags;
            }

            private readonly PP_SamBlock owner;
            private readonly ulong rhr, thr;
            private readonly Action update;
            private readonly VTimer bh;
            private uint rpr, rnpr, tpr, tnpr, rcr, rncr, tcr, tncr, ptsr;
            private bool rxReq, txReq;
        }

        protected readonly int pid;
        private readonly bool[] pclkSeen;
        private IPP_SamPmc pmc;
    }
}
