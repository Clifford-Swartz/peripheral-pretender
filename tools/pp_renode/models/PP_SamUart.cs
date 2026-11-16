//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// UART (6418) and USART (6089, 11278) in asynchronous mode for Renode: a
// port of pp-qemu's hw/char/mchp_sam_uart.c (DS60001527J 45 and 46). A
// character goes from THR to the shift register and leaves on Renode's
// UART interface (CharReceived) one frame later, at the baud rate of BRGR:
// UART clock / (16 * CD), USART clock / (8 * (2 - OVER) * (CD + FP/8)),
// the clock being MCK, MCK / 8 (USCLKS 1) or PCK4. CD = 0 stops the baud
// clock, and a character waits. With the peripheral clock off (PMC) the
// block takes no commands or characters. Received characters (WriteChar)
// wait while RHR is full, so OVRE stays clear. CHMODE local loopback is
// modelled; parity, framing errors and the USART's other modes are not.
// The XDMAC's request lines follow TXRDY and RXRDY (@dmaTx, @dmaRx: the
// ATDF's DMAC_ID_*). @usart: the US_ registers (MR, BRGR fields). @pdc: a
// G55 FLEXCOM's USART, with its PDC (at @address + 0x100), whose flags
// show in US_CSR. Not on Renode: the event recorder, "rx-inject".
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.UART;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_SamUart : PP_SamBlock, IUART
    {
        public PP_SamUart(IMachine machine, string table, long size = 0x400,
            int pid = -1, bool usart = false, int dmaTx = -1, int dmaRx = -1,
            bool pdc = false, long address = 0)
            : base(machine, table, size, pid)
        {
            this.usart = usart;
            this.dmaTx = dmaTx;
            this.dmaRx = dmaRx;
            txTimer = new VTimer(this, "tx", _ => TxDone());
            this.pdc = new Pdc(this, pdc, address + 0x18, address + 0x1C, Update);
        }

        private const uint SrRxrdy = 1u << 0, SrTxrdy = 1u << 1, SrOvre = 1u << 5;
        private const uint SrFrame = 1u << 6, SrPare = 1u << 7, SrTxempty = 1u << 9;
        private const uint CrRstrx = 1u << 2, CrRsttx = 1u << 3, CrRxen = 1u << 4;
        private const uint CrRxdis = 1u << 5, CrTxen = 1u << 6, CrTxdis = 1u << 7;
        private const uint CrRststa = 1u << 8;
        private const uint ChmodeLocalLoopback = 2;

        // -- IUART ---------------------------------------------------------------

        public event Action<byte> CharReceived;

        // A character from the terminal's thread: the receiver takes it in
        // the emulation's, where time and the XDMAC may be touched
        public void WriteChar(byte value)
        {
            lock(inject) inject.Enqueue(value);
            machine.LocalTimeSource.ExecuteInNearestSyncedState(_ => Update());
        }

        public uint BaudRate
        {
            get
            {
                var ns = FrameNs();
                return ns == 0 ? 0 : (uint)(10.0e9 / ns);
            }
        }

        public Bits StopBits => Bits.One;

        public Parity ParityBit => Parity.None;

        // -- timing --------------------------------------------------------------

        // US_MR (USART mode) and UART_MR fields, DS 46.7.2 and 45.6.2: the
        // ATDF's USART mode register comes in several views, so by position
        private static readonly Dictionary<string, int[]> MrFields = new Dictionary<string, int[]>
        {
            { "USCLKS", new[] { 4, 2 } }, { "CHRL", new[] { 6, 2 } }, { "PAR", new[] { 9, 3 } },
            { "NBSTOP", new[] { 12, 2 } }, { "BRSRCCK", new[] { 12, 1 } }, { "CHMODE", new[] { 14, 2 } },
            { "OVER", new[] { 19, 1 } },
        };

        private uint MrField(string field)
        {
            var f = MrFields[field];
            return (Value(usart ? "US_MR" : "UART_MR") >> f[0]) & ((1u << f[1]) - 1);
        }

        private string BrgrName => usart ? "US_BRGR" : "UART_BRGR";

        // Nanoseconds a frame takes, 0 while the baud clock stands
        private long FrameNs()
        {
            var clk = MckHz();
            ulong eighths, div;
            ulong bits;
            if(usart)
            {
                var chrl = MrField("CHRL");
                var par = MrField("PAR");
                var nbstop = MrField("NBSTOP");
                var cd = Field(BrgrName, "CD");
                var fp = Field(BrgrName, "FP");
                switch(MrField("USCLKS"))
                {
                    case 1: clk /= 8; break;
                    case 2: clk = Hz("pck4"); break;
                }
                if(cd == 0) return 0;
                eighths = cd * 8ul + fp;
                div = MrField("OVER") != 0 ? 8ul : 16ul;
                bits = 1 + 5 + chrl + (par < 4 ? 1u : 0u) + 1 + (nbstop != 0 ? 1u : 0u);
            }
            else
            {
                var cd = Field(BrgrName, "CD");
                if(MrField("BRSRCCK") != 0) clk = Hz("pck4");
                if(cd == 0) return 0;
                eighths = cd * 8ul;
                div = 16;
                // 8 data bits, a stop bit and PAR's parity bit
                bits = MrField("PAR") == 4 ? 10u : 11u;
            }
            if(clk == 0) return 0;
            return (long)((double)(bits * eighths * div) * 1e9 / (clk * 8.0));
        }

        // -- the transmitter and receiver ----------------------------------------

        private void Update()
        {
            DmaRequest(dmaTx, (sr & SrTxrdy) != 0);
            DmaRequest(dmaRx, (sr & SrRxrdy) != 0);
            pdc?.Request(false, (sr & SrTxrdy) != 0);
            pdc?.Request(true, (sr & SrRxrdy) != 0);
            UpdateIrq();
            if(Pclk() && rxEn && (sr & SrRxrdy) == 0)
            {
                byte c;
                lock(inject)
                {
                    if(inject.Count == 0) return;
                    c = inject.Dequeue();
                }
                Receive(c);
            }
        }

        // The next character into the shift register, its frame starting now
        private void Shift()
        {
            var ns = FrameNs();
            if(ns != 0) txTimer.Mod(NowNs() + ns);
        }

        private void TxLoad()
        {
            txShift = thr;
            thrFull = false;
            shifting = true;
            sr |= SrTxrdy;
            sr &= ~SrTxempty;
            Shift();
        }

        private void Receive(byte c)
        {
            if((sr & SrRxrdy) != 0) sr |= SrOvre;
            rhr = c;
            sr |= SrRxrdy;
            Update();
        }

        // The last stop bit left
        private void TxDone()
        {
            if(MrField("CHMODE") == ChmodeLocalLoopback)
            {
                if(rxEn) Receive(txShift);
            }
            else
            {
                CharReceived?.Invoke(txShift);
            }
            shifting = false;
            if(thrFull) TxLoad();
            else sr |= SrTxempty;
            Update();
        }

        private void TxStop()
        {
            txTimer?.Del();
            shifting = false;
            thrFull = false;
        }

        private void WriteCr(uint v)
        {
            if(!Pclk()) return;         // its peripheral clock off: ignored
            if((v & CrRstrx) != 0)
            {
                rxEn = false;
                sr &= ~SrRxrdy;
            }
            if((v & CrRsttx) != 0)
            {
                txEn = false;
                TxStop();
                sr &= ~(SrTxrdy | SrTxempty);
            }
            if((v & CrRststa) != 0) sr &= ~(SrOvre | SrFrame | SrPare);
            if((v & CrRxen) != 0) rxEn = true;
            if((v & CrRxdis) != 0) rxEn = false;
            if((v & CrTxen) != 0 && !txEn)
            {
                txEn = true;
                sr |= SrTxrdy | SrTxempty;
            }
            if((v & CrTxdis) != 0)
            {
                txEn = false;
                sr &= ~SrTxrdy;
                if(!shifting) sr &= ~SrTxempty;
            }
        }

        // -- registers -----------------------------------------------------------

        protected override bool ReadsHaveEffects => true;

        // The status with the PDC's flags at the USART's places (Atmel-11289F 33.8)
        private uint Status()
        {
            var f = pdc == null ? 0 : pdc.Flags();
            return sr | ((f & Pdc.EndRx) != 0 ? 1u << 3 : 0) | ((f & Pdc.EndTx) != 0 ? 1u << 4 : 0) |
                   ((f & Pdc.TxBufe) != 0 ? 1u << 11 : 0) | ((f & Pdc.RxBuff) != 0 ? 1u << 12 : 0);
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(pdc.Owns(r.Offset))
            {
                pdc.Write(r.Offset, written);
                Update();
                return;
            }
            switch(r.Offset)
            {
                case 0x00:              // CR
                    WriteCr(written);
                    break;
                case 0x1C:              // THR
                    if(!Pclk() || !txEn) break;     // the transmitter off: ignored
                    thr = (byte)written;
                    thrFull = true;
                    sr &= ~SrTxrdy;
                    if(!shifting) TxLoad();
                    break;
                case 0x20:              // BRGR: a character waiting for a baud clock starts
                    if(shifting && !txTimer.Armed) Shift();
                    break;
            }
            Update();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(pdc.Owns(r.Offset)) return pdc.Read(r.Offset);
            if(r.Offset == 0x14) return Status();   // SR, CSR
            // RHR: the character read, before the next one comes in (on
            // QEMU the chardev's next character arrives after the read)
            var c = rhr;
            if(sideEffects)
            {
                sr &= ~SrRxrdy;
                Update();
            }
            return c;
        }

        protected override bool IrqPending() => (Status() & Peek(0x10, 4)) != 0;   // IMR

        protected override void OnPclk(int k, bool on) => Update();

        protected override void ResetHold()
        {
            TxStop();
            txEn = false;
            rxEn = false;
            sr = 0;
            rhr = 0;
            pdc?.Reset();
        }

        private readonly bool usart;
        private readonly int dmaTx, dmaRx;
        private readonly VTimer txTimer;
        private readonly Pdc pdc;
        private readonly Queue<byte> inject = new Queue<byte>();
        private bool txEn, rxEn, shifting, thrFull;
        private byte txShift, thr, rhr;
        private uint sr;
    }
}
