//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip (Atmel) AT24CM02 2-Mbit I2C serial EEPROM (the EEPROM 3 Click)
// for Renode: a port of pp-qemu's hw/nvram/mchp_at24cm02.c, which follows
// the AT24CM02 data sheet (Atmel-8828E): 256 KiB in 1024 pages of 256
// bytes. The device address byte is 1010 A2 A17 A16 R/W, so the chip
// answers at four I2C addresses in a row, 0x50 + A17:A16 with its A2 pin
// low (@a2: 0x54 with it high), and two word address bytes (A15..A0)
// follow in a write. Data bytes after them go to a page buffer whose
// address wraps within the 256-byte page; the write cycle starts at STOP,
// if at least one data byte came, and lasts @writeMs (default 5 ms; the
// data sheet gives 10 ms at most), during which the chip does not
// acknowledge its address (firmware may poll for the ACK). With @wp (the
// WP pin) high the chip acknowledges everything and writes nothing. Reads
// run from the internal address counter, which holds the last address used
// plus one and is kept between transfers (a current-address read ignores
// A17:A16 of its device address), and wrap from 0x3FFFF to 0. The memory
// is erased (0xFF) at power-up: no backing file.
//
// For a front end, "ViewAt" (a hex address, as a string: pp-qemu's
// "view-at") chooses 32 bytes that "View" shows as hex and text. No
// physical part checked it.
//
// On a SERCOM's I2C bus, with a PP_I2CAlias at each of its other three
// addresses (pp-qemu's model takes them with match_and_add):
// "ext1_eeprom3: Miscellaneous.PP_At24cm02 @ sercom2 0x50". As in pp-qemu,
// a machine reset is not a power cycle of the part: nothing is reset.
//

using System;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_At24cm02 : PP_PadDevice, IPP_I2CMultiAddress
    {
        public PP_At24cm02(IMachine machine, int address = 0x50, int a2 = 0, bool wp = false,
            uint writeMs = 5, string port = "port") : base(machine, port)
        {
            if(a2 < 0 || a2 > 1)
            {
                throw new RecoverableException("a2 is a pin: 0 or 1");
            }
            I2CAddress = address;
            this.a2 = a2 != 0;
            this.wp = wp;
            this.writeMs = writeMs;
            for(var i = 0; i < Size; i++) mem[i] = 0xFF;    // erased
            timer = new PadTimer(this, "at24cm02-write", () => busy = false);
        }

        public int I2CAddress { get; }

        // "0x00100": where View starts, a multiple of 32
        public string ViewAt
        {
            get => string.Format("0x{0:X5}", viewAt);
            set
            {
                if(!TryParseU64(value, out var a) || a >= Size)
                {
                    throw new RecoverableException("view-at must be an address below 0x40000");
                }
                viewAt = (uint)a & ~(uint)(ViewBytes - 1);
            }
        }

        // "00100: 4D 69 6B ...  Mik..." in two lines of 16
        public string View
        {
            get
            {
                var text = new StringBuilder();
                for(uint row = 0; row < ViewBytes; row += 16)
                {
                    var a = (viewAt + row) % Size;
                    text.AppendFormat("{0}{1:X5}:", row != 0 ? "\n" : "", a);
                    for(uint i = 0; i < 16; i++)
                    {
                        text.AppendFormat(" {0:X2}", mem[(a + i) % Size]);
                    }
                    text.Append("  ");
                    for(uint i = 0; i < 16; i++)
                    {
                        var c = mem[(a + i) % Size];
                        text.Append(c >= 0x20 && c < 0x7F ? (char)c : '.');
                    }
                }
                return text.ToString();
            }
        }

        // pp-qemu's model has no reset handler: the contents, the address
        // counter and a write cycle under way all outlive a machine reset
        public override void Reset() { }

        protected override void OnConnect() { }             // no pins on pads

        // -- I2C ---------------------------------------------------------------

        public bool I2CStart(bool read) => I2CStartAt(I2CAddress, read);

        public bool I2CStartAt(int address, bool read)
        {
            addressed = false;
            if((address & 0x7C) != (BaseAddress | (a2 ? 4 : 0)) || busy)
            {
                return false;               // busy: no acknowledgement
            }
            addressed = true;
            matched = (byte)address;
            if(!read)
            {
                nsent = 0;
                nwritten = 0;
                Array.Clear(dirty, 0, dirty.Length);
            }
            return true;
        }

        // The two word address bytes, then data to the page buffer
        public bool I2CSend(byte data)
        {
            if(nsent == 0)
            {
                counter = (uint)(matched & 3) << 16 | (uint)data << 8;
            }
            else if(nsent == 1)
            {
                counter |= data;
                page = counter & ~(uint)(PageBytes - 1);
                off = (byte)(counter & (PageBytes - 1));
            }
            else
            {
                buf[off] = data;
                dirty[off] = true;
                off++;                      // wraps within the page
                nwritten++;
                counter = page | off;
            }
            nsent++;
            return true;
        }

        public byte I2CRecv()
        {
            var v = mem[counter];
            counter = (counter + 1) % Size;
            return v;
        }

        public void I2CNack() { }

        // A transfer the chip did not acknowledge is not its to end
        public void I2CStop()
        {
            if(addressed && nwritten != 0)
            {
                Commit();
                nwritten = 0;
            }
            addressed = false;
        }

        // -- the memory --------------------------------------------------------

        private void Commit()
        {
            if(!wp)
            {
                for(var i = 0; i < PageBytes; i++)
                {
                    if(dirty[i]) mem[page + i] = buf[i];
                }
            }
            busy = true;
            timer.After((long)writeMs * 1000000);
        }

        // qemu_strtou64(value, NULL, 0, &a): C's strtoull with base 0 (leading
        // white space, a sign, 0x for hex, 0 for octal), the whole string
        private static bool TryParseU64(string s, out ulong result)
        {
            result = 0;
            if(s == null) return false;
            var i = 0;
            while(i < s.Length && (s[i] == ' ' || (s[i] >= '\t' && s[i] <= '\r'))) i++;
            var negative = false;
            if(i < s.Length && (s[i] == '+' || s[i] == '-'))
            {
                negative = s[i] == '-';
                i++;
            }
            ulong radix = 10;
            if(i + 2 < s.Length && s[i] == '0' && (s[i + 1] == 'x' || s[i + 1] == 'X') &&
               Digit(s[i + 2]) < 16)
            {
                radix = 16;
                i += 2;
            }
            else if(i < s.Length && s[i] == '0')
            {
                radix = 8;
            }
            var digits = 0;
            var overflow = false;
            for(; i < s.Length && (ulong)Digit(s[i]) < radix; i++, digits++)
            {
                var d = (ulong)Digit(s[i]);
                if(result > (ulong.MaxValue - d) / radix) overflow = true;
                result = unchecked(result * radix + d);
            }
            if(digits == 0 || i != s.Length) return false;
            if(overflow) result = ulong.MaxValue;           // ERANGE
            else if(negative) result = unchecked(0 - result);
            return true;
        }

        private static int Digit(char c)
        {
            if(c >= '0' && c <= '9') return c - '0';
            if(c >= 'a' && c <= 'z') return c - 'a' + 10;
            if(c >= 'A' && c <= 'Z') return c - 'A' + 10;
            return 99;
        }

        private const int Size = 256 * 1024, PageBytes = 256, ViewBytes = 32;
        private const int BaseAddress = 0x50;   // A2 = 0; A17:A16 select one of four in a row

        private readonly bool a2, wp;
        private readonly uint writeMs;
        private readonly byte[] mem = new byte[Size];
        // A write transfer: word address bytes, then the page buffer
        private readonly byte[] buf = new byte[PageBytes];
        private readonly bool[] dirty = new bool[PageBytes];
        private readonly PadTimer timer;
        private uint counter;                   // the internal address counter
        private uint page;                      // page base address
        private uint nsent, nwritten, viewAt;
        private byte matched;                   // the address of this transfer
        private byte off;                       // next byte in the page
        private bool busy;                      // in the write cycle
        private bool addressed;
    }
}
