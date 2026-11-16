//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// XDMAC (11161: SAM E7x/V7x, PIC32CZ CA70) for Renode: a port of pp-qemu's
// hw/dma/mchp_sam_xdmac.c (DS60001527J 35). 24 channels moving microblocks
// through the system bus. A memory channel runs as soon as it is enabled; a
// peripheral channel moves one datum while its hardware request line
// (Request(PERID)) is high, which the peripherals keep high for as long as
// they can take or give a datum. Fixed and incrementing addressing, blocks
// (XDMAC_CBC), memset, the linked lists of views 0 to 3 with the channel's
// interrupts. The transfer takes no virtual time: it runs one nanosecond
// after what started it (pp-qemu's bottom half). Not modelled: chunks (one
// datum a request), stride addressing, software requests, suspend, flush and
// bus errors; the FIFO and the DS 35.5 arbitration.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_SamXdmac : PP_SamBlock, IPP_SamXdmac
    {
        public PP_SamXdmac(IMachine machine, string table, long size = 0x1000, int pid = -1)
            : base(machine, table, size, pid)
        {
            bh = new VTimer(this, "xdmac", _ => Run());
        }

        private const int Channels = 24;
        private const int ChOffset = 0x50, ChStride = 0x40;
        private const int Gie = 0x0C, Gim = 0x14, Gis = 0x18, Ge = 0x1C, Gd = 0x20, Gs = 0x24;
        private const int Cim = 0x08, Cis = 0x0C, Csa = 0x10, Cda = 0x14, Cnda = 0x18;
        private const int Cndc = 0x1C, Cubc = 0x20, Cbc = 0x24, Cc = 0x28, CdsMsp = 0x2C;
        private const int Csus = 0x30;
        private const uint CcType = 1u << 0, CcDsync = 1u << 4, CcMemset = 1u << 7;
        private const uint UbcNde = 1u << 24, UbcNsen = 1u << 25, UbcNden = 1u << 26;
        private const uint CisBis = 1u << 0, CisLis = 1u << 1, CisDis = 1u << 2;

        private static int ChReg(int n, int r) => ChOffset + n * ChStride + r;

        private uint X(int offset) => Peek(offset, 4);

        private void XSet(int offset, uint value) => Poke(offset, 4, value);

        private bool Requested(uint perid) => perid < 128 && ((req[perid / 64] >> (int)(perid % 64)) & 1) != 0;

        public void Request(int perid, bool level)
        {
            if(perid < 0 || perid >= 128) return;
            var bit = 1UL << (perid % 64);
            req[perid / 64] = level ? req[perid / 64] | bit : req[perid / 64] & ~bit;
            if(level) Schedule();
        }

        private void Schedule()
        {
            if(!bh.Armed) bh.Mod(NowNs());
        }

        private void Finish(int n, uint flags)
        {
            cis[n] |= flags;
            XSet(Gs, X(Gs) & ~(1u << n));
            UpdateIrq();
        }

        private uint ReadBus(uint addr, int width)
        {
            var bus = machine.SystemBus;
            switch(width)
            {
                case 1: return bus.ReadByte(addr);
                case 2: return bus.ReadWord(addr);
                default: return bus.ReadDoubleWord(addr);
            }
        }

        private void WriteBus(uint addr, uint v, int width)
        {
            var bus = machine.SystemBus;
            switch(width)
            {
                case 1: bus.WriteByte(addr, (byte)v); break;
                case 2: bus.WriteWord(addr, (ushort)v); break;
                default: bus.WriteDoubleWord(addr, v); break;
            }
        }

        // Load the descriptor at CNDA; false when the list has ended
        private bool LoadDescriptor(int n)
        {
            var cnda = X(ChReg(n, Cnda)) & ~3u;
            var cndc = X(ChReg(n, Cndc));
            var view = (cndc >> 3) & 3;
            var d = new uint[8];
            if((cndc & 1) == 0) return false;           // NDE
            // A view's descriptor is 1 to 8 words long (DS Table 35-4)
            uint[] words = { 3, 4, 5, 8 };
            for(var i = 0; i < words[view]; i++) d[i] = ReadBus(cnda + (uint)(4 * i), 4);
            XSet(ChReg(n, Cnda), d[0]);
            XSet(ChReg(n, Cubc), d[1] & 0xFFFFFF);
            left[n] = d[1] & 0xFFFFFF;
            // What the previous descriptor's NSEN and NDEN allow (CNDC bits 1, 2)
            if(view == 0)
            {
                if((X(ChReg(n, Cc)) & CcDsync) != 0)
                {
                    if((cndc & 2) != 0) XSet(ChReg(n, Csa), d[2]);
                }
                else if((cndc & 4) != 0)
                {
                    XSet(ChReg(n, Cda), d[2]);
                }
            }
            else
            {
                if((cndc & 2) != 0) XSet(ChReg(n, Csa), d[2]);
                if((cndc & 4) != 0) XSet(ChReg(n, Cda), d[3]);
            }
            if(view >= 2) XSet(ChReg(n, Cc), d[4]);
            if(view == 3)
            {
                XSet(ChReg(n, Cbc), d[5]);
                XSet(ChReg(n, CdsMsp), d[6]);
                XSet(ChReg(n, Csus), d[7]);
            }
            blocks[n] = view == 3 ? d[5] & 0xFFF : 0;
            // This descriptor says what the next one looks like
            XSet(ChReg(n, Cndc), ((d[1] & UbcNde) != 0 ? 1u : 0) | ((d[1] & UbcNsen) != 0 ? 2u : 0) |
                                 ((d[1] & UbcNden) != 0 ? 4u : 0) | (((d[1] >> 27) & 3) << 3));
            return true;
        }

        // Bring up the channel's first microblock when it is enabled
        private void Start(int n)
        {
            if((X(ChReg(n, Cndc)) & 1) != 0)
            {
                LoadDescriptor(n);
            }
            else
            {
                left[n] = X(ChReg(n, Cubc)) & 0xFFFFFF;
                blocks[n] = X(ChReg(n, Cbc)) & 0xFFF;
            }
        }

        // The microblock ran out: the next one, or the end
        private bool Next(int n)
        {
            if(blocks[n] != 0)
            {
                blocks[n]--;
                left[n] = X(ChReg(n, Cubc)) & 0xFFFFFF;
                return true;
            }
            cis[n] |= CisBis;
            if(LoadDescriptor(n)) return true;
            Finish(n, X(ChReg(n, Cndc)) != 0 ? CisLis : 0);
            return false;
        }

        private void Move(int n, uint cc)
        {
            var width = 1 << (int)((cc >> 11) & 3);
            var sa = X(ChReg(n, Csa));
            var da = X(ChReg(n, Cda));
            uint v = 0;
            if((cc & CcMemset) == 0) v = ReadBus(sa, width);
            WriteBus(da, v, width);
            if(((cc >> 16) & 3) != 0) XSet(ChReg(n, Csa), sa + (uint)width);
            if(((cc >> 18) & 3) != 0) XSet(ChReg(n, Cda), da + (uint)width);
            left[n]--;
        }

        private void Run()
        {
            if(running) return;
            running = true;
            try
            {
                for(var n = 0; n < Channels; n++)
                {
                    while((X(Gs) & (1u << n)) != 0)
                    {
                        var cc = X(ChReg(n, Cc));
                        if((cc & CcType) != 0 && !Requested((cc >> 24) & 0x7F)) break;
                        if(left[n] != 0) Move(n, cc);
                        if(left[n] == 0 && !Next(n)) break;
                    }
                }
            }
            finally
            {
                running = false;
            }
            UpdateIrq();
        }

        protected override bool ReadsHaveEffects => true;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Offset == Ge)
            {
                var started = written & ~oldValue;
                for(var n = 0; n < Channels; n++)
                {
                    if((started & (1u << n)) != 0) Start(n);
                }
                Schedule();
            }
            else if(r.Offset == Gd)
            {
                for(var n = 0; n < Channels; n++)
                {
                    if((written & oldValue & (1u << n)) != 0) cis[n] |= CisDis;
                }
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Offset == Gis)
            {
                uint gis = 0;
                for(var n = 0; n < Channels; n++)
                {
                    if((cis[n] & X(ChReg(n, Cim))) != 0) gis |= 1u << n;
                }
                return gis;
            }
            if(r.Offset >= ChOffset)
            {
                var n = (r.Offset - ChOffset) / ChStride;
                var reg = (r.Offset - ChOffset) % ChStride;
                if(reg == Cis)
                {
                    var v = cis[n];
                    if(sideEffects) cis[n] = 0;
                    return v;
                }
                if(reg == Cubc) return left[n];
            }
            return stored;
        }

        protected override bool IrqPending()
        {
            var gim = X(Gim);
            for(var n = 0; n < Channels; n++)
            {
                if((gim & (1u << n)) != 0 && (cis[n] & X(ChReg(n, Cim))) != 0) return true;
            }
            return false;
        }

        protected override void ResetHold()
        {
            Array.Clear(left, 0, left.Length);
            Array.Clear(blocks, 0, blocks.Length);
            Array.Clear(cis, 0, cis.Length);
        }

        private readonly VTimer bh;
        private readonly ulong[] req = new ulong[2];
        private readonly uint[] left = new uint[Channels];
        private readonly uint[] blocks = new uint[Channels];
        private readonly uint[] cis = new uint[Channels];
        private bool running;
    }
}
