//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// SERCOM (U2201) in USART mode with an internal clock, for Renode: the
// register file of the PIC32CM / SAM D2x/D5x SERCOM USART (CTRLA..DATA, as
// devices/<device>.json lists them), a character out on each DATA write
// while enabled with TXEN, characters in through Renode's UART backends.
// DRE stays set (the shift register empties at once), TXC is set by each
// character and cleared by writing 1, RXC follows the receive queue and
// reading DATA takes the next character. IRQ is INTFLAG & INTEN.
// Loaded by tools/pp_renode/run.py with "include @PP_SercomUsart.cs".
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.UART
{
    public class PP_SercomUsart : UARTBase, IBytePeripheral, IWordPeripheral,
        IDoubleWordPeripheral, IKnownSize
    {
        public PP_SercomUsart(IMachine machine) : base(machine)
        {
            IRQ = new GPIO();
            ResetRegisters();
        }

        public GPIO IRQ { get; }

        public long Size => 0x400;

        public override Bits StopBits =>
            (ctrlb & CtrlbSbmode) != 0 ? Bits.Two : Bits.One;

        public override Parity ParityBit => Parity.None;

        public override uint BaudRate => 115200;

        public override void Reset()
        {
            base.Reset();
            ResetRegisters();
        }

        public byte ReadByte(long offset) => (byte)Read(offset, 1);
        public ushort ReadWord(long offset) => (ushort)Read(offset, 2);
        public uint ReadDoubleWord(long offset) => Read(offset, 4);
        public void WriteByte(long offset, byte value) => Write(offset, 1, value);
        public void WriteWord(long offset, ushort value) => Write(offset, 2, value);
        public void WriteDoubleWord(long offset, uint value) =>
            Write(offset, 4, value);

        protected override void CharWritten() => UpdateInterrupts();

        protected override void QueueEmptied() => UpdateInterrupts();

        // (offset, size) of each register in the USART view
        private static readonly int[,] Layout =
        {
            { 0x00, 4 }, { 0x04, 4 }, { 0x08, 4 }, { 0x0C, 2 }, { 0x0E, 1 },
            { 0x14, 1 }, { 0x16, 1 }, { 0x18, 1 }, { 0x1A, 2 }, { 0x1C, 4 },
            { 0x28, 2 },
        };

        private bool Find(long offset, out int start, out int size)
        {
            for(var i = 0; i < Layout.GetLength(0); i++)
            {
                if(offset >= Layout[i, 0] && offset < Layout[i, 0] + Layout[i, 1])
                {
                    start = Layout[i, 0];
                    size = Layout[i, 1];
                    return true;
                }
            }
            start = size = 0;
            return false;
        }

        private uint Read(long offset, int width)
        {
            if(!Find(offset, out var start, out _))
            {
                return 0;
            }
            uint value;
            switch(start)
            {
                case 0x00: value = ctrla; break;
                case 0x04: value = ctrlb; break;
                case 0x08: value = ctrlc; break;
                case 0x0C: value = baud; break;
                case 0x0E: value = rxpl; break;
                case 0x14:
                case 0x16: value = inten; break;
                case 0x18: value = IntFlag(); break;
                case 0x1A: value = status; break;
                case 0x28: value = ReadData(); break;
                default: value = 0; break;  // SYNCBUSY: never busy
            }
            var shift = 8 * (int)(offset - start);
            return (uint)((value >> shift) & ((1UL << (8 * width)) - 1));
        }

        private void Write(long offset, int width, uint value)
        {
            if(!Find(offset, out var start, out _))
            {
                return;
            }
            var shift = 8 * (int)(offset - start);
            var mask = (uint)(((1UL << (8 * width)) - 1) << shift);
            var w = (value << shift) & mask;
            switch(start)
            {
                case 0x00:
                    ctrla = (ctrla & ~mask) | w;
                    if((ctrla & CtrlaSwrst) != 0)
                    {
                        ResetRegisters();
                        ClearBuffer();
                    }
                    break;
                case 0x04: ctrlb = (ctrlb & ~mask) | w; break;
                case 0x08: ctrlc = (ctrlc & ~mask) | w; break;
                case 0x0C: baud = (baud & ~mask) | w; break;
                case 0x0E: rxpl = (rxpl & ~mask) | w; break;
                case 0x14: inten &= ~w; break;
                case 0x16: inten |= w; break;
                case 0x18: flags &= ~(w & (FlagTxc | FlagRxs | FlagError)); break;
                case 0x1A: status &= ~w; break;
                case 0x28:
                    if((ctrla & CtrlaEnable) != 0 && (ctrlb & CtrlbTxen) != 0)
                    {
                        TransmitCharacter((byte)w);
                        flags |= FlagTxc;
                    }
                    break;
            }
            UpdateInterrupts();
        }

        private uint IntFlag()
        {
            var f = flags | FlagDre;
            if(Count > 0)
            {
                f |= FlagRxc;
            }
            return f;
        }

        private uint ReadData()
        {
            var c = TryGetCharacter(out var ch) ? ch : (byte)0;
            UpdateInterrupts();
            return c;
        }

        private void UpdateInterrupts()
        {
            IRQ.Set((IntFlag() & inten) != 0);
        }

        private void ResetRegisters()
        {
            ctrla = ctrlb = ctrlc = baud = rxpl = inten = flags = status = 0;
            IRQ?.Unset();
        }

        private const uint CtrlaSwrst = 1u << 0;
        private const uint CtrlaEnable = 1u << 1;
        private const uint CtrlbSbmode = 1u << 6;
        private const uint CtrlbTxen = 1u << 16;
        private const uint FlagDre = 1u << 0;
        private const uint FlagTxc = 1u << 1;
        private const uint FlagRxc = 1u << 2;
        private const uint FlagRxs = 1u << 3;
        private const uint FlagError = 1u << 7;

        private uint ctrla, ctrlb, ctrlc, baud, rxpl, inten, flags, status;
    }
}
