//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// PORT (U2210) for Renode: the PIC32CM / SAM D2x register file per group
// (0x80 apart: DIR, OUT with their CLR/SET/TGL aliases, IN, CTRL, WRCONFIG,
// EVCTRL, PMUX[16], PINCFG[32]) and the pads they make, by the rules of
// pp-qemu's PORT model (hw/gpio/mchp_port.c, checked on PIC32CM MC00
// silicon): a pad is the PORT's output where DIR drives it (and no
// peripheral function has it), else an external driver, else the pull
// resistor of an input towards OUT, else 0 floating; IN shows the pads
// whose input buffer (PINCFG.INEN) is on. Peripheral functions do not
// drive pads here. The bench drives pads with Drive(pin, level) (pin =
// group * 32 + n; level 0, 1, or -1 to let go) and reads them with
// State(): "DIR OUT LEVELS" per group, hex. Numbered outputs 0-16 are the
// EIC's EXTINT0-15 and NMI: the pads whose PMUX selects function A, OR-ed
// per input (pp-qemu's pic32cm_connect_eic(); PORT gives 0 for pads not on
// function A), from the map @extint ("pin:input,...", pin = group * 32 +
// n). Loaded by tools/pp_renode with "include @PP_Port.cs".
//

using System;
using System.Collections.Generic;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.GPIOPort
{
    public class PP_Port : IBytePeripheral, IWordPeripheral, IDoubleWordPeripheral,
        IKnownSize, INumberedGPIOOutput
    {
        public PP_Port(IMachine machine, int groups = 2, string extint = "")
        {
            var outs = new Dictionary<int, IGPIO>();
            for(var i = 0; i < FuncInputs; i++) outs[i] = new GPIO();
            Connections = outs;
            foreach(var item in extint.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var pair = item.Split(':');
                funcA.Add(Tuple.Create(int.Parse(pair[0]), int.Parse(pair[1])));
            }
            this.groups = groups;
            dir = new uint[groups];
            outv = new uint[groups];
            ctrl = new uint[groups];
            evctrl = new uint[groups];
            extMask = new uint[groups];
            extLevel = new uint[groups];
            pmux = new byte[groups, 16];
            pincfg = new byte[groups, 32];
        }

        public long Size => 0x400;

        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        public void Reset()
        {
            for(var g = 0; g < groups; g++)
            {
                dir[g] = outv[g] = ctrl[g] = evctrl[g] = 0;
                for(var i = 0; i < 16; i++) pmux[g, i] = 0;
                for(var i = 0; i < 32; i++) pincfg[g, i] = 0;
            }
            UpdateFunc();
        }

        // The bench: an external driver on a pad (-1: none)
        public void Drive(int pin, int level)
        {
            int g = pin / 32, n = pin % 32;
            if(g >= groups) return;
            var bit = 1u << n;
            if(level < 0)
            {
                extMask[g] &= ~bit;
            }
            else
            {
                extMask[g] |= bit;
                extLevel[g] = level != 0 ? extLevel[g] | bit : extLevel[g] & ~bit;
            }
            UpdateFunc();
        }

        public string State()
        {
            return string.Join(" ", Enumerable.Range(0, groups).Select(g =>
                $"{dir[g]:X8} {outv[g]:X8} {Pads(g):X8}"));
        }

        public byte ReadByte(long offset) => (byte)ReadLanes(offset, 1);
        public ushort ReadWord(long offset) => (ushort)ReadLanes(offset, 2);
        public uint ReadDoubleWord(long offset) => ReadLanes(offset, 4);

        public void WriteByte(long offset, byte value)
        {
            WriteLanes(offset, 1, value);
            UpdateFunc();
        }

        public void WriteWord(long offset, ushort value)
        {
            WriteLanes(offset, 2, value);
            UpdateFunc();
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            if((offset & 0x7F) == 0x28)
            {
                WrConfig((int)(offset / 0x80), value);
            }
            else
            {
                WriteLanes(offset, 4, value);
            }
            UpdateFunc();
        }

        // Pins whose PMUX selects function A (PMUXEN, PMUX nibble 0)
        private uint FuncAMask(int g)
        {
            var m = 0u;
            for(var n = 0; n < 32; n++)
            {
                if((pincfg[g, n] & (1 << PincfgPmuxen)) != 0 &&
                   ((pmux[g, n / 2] >> ((n & 1) * 4)) & 0xF) == 0)
                {
                    m |= 1u << n;
                }
            }
            return m;
        }

        private void UpdateFunc()
        {
            if(funcA.Count == 0) return;
            var level = new bool[FuncInputs];
            var on = new uint[groups];
            for(var g = 0; g < groups; g++) on[g] = Pads(g) & FuncAMask(g);
            foreach(var p in funcA)
            {
                int g = p.Item1 / 32, n = p.Item1 % 32;
                if(g < groups && ((on[g] >> n) & 1) != 0) level[p.Item2] = true;
            }
            for(var i = 0; i < FuncInputs; i++)
            {
                if(level[i] != funcLevel[i])
                {
                    funcLevel[i] = level[i];
                    Connections[i].Set(level[i]);
                }
            }
        }

        private uint Mask(int g, int bitInPincfg)
        {
            var m = 0u;
            for(var n = 0; n < 32; n++)
            {
                if((pincfg[g, n] & (1 << bitInPincfg)) != 0) m |= 1u << n;
            }
            return m;
        }

        // Pads the PORT drives: DIR, except pins a peripheral function has
        private uint DriveMask(int g) => dir[g] & ~Mask(g, PincfgPmuxen);

        private uint Pads(int g)
        {
            var drive = DriveMask(g);
            var ext = extMask[g] & ~drive;
            var pull = Mask(g, PincfgPullen) & ~dir[g] & ~ext;
            return (outv[g] & drive) | (extLevel[g] & ext) | (outv[g] & pull);
        }

        private uint ReadLanes(long offset, int width)
        {
            var v = 0u;
            for(var i = 0; i < width; i++)
            {
                v |= (uint)ReadLane(offset + i) << (8 * i);
            }
            return v;
        }

        private void WriteLanes(long offset, int width, uint value)
        {
            for(var i = 0; i < width; i++)
            {
                WriteLane(offset + i, (byte)(value >> (8 * i)));
            }
        }

        private byte ReadLane(long offset)
        {
            int g = (int)(offset / 0x80), r = (int)(offset % 0x80);
            if(g >= groups) return 0;
            int lane = 8 * (r & 3);
            switch(r & ~3)
            {
                case 0x00: case 0x04: case 0x08: case 0x0C:
                    return (byte)(dir[g] >> lane);
                case 0x10: case 0x14: case 0x18: case 0x1C:
                    return (byte)(outv[g] >> lane);
                case 0x20:
                    return (byte)((Pads(g) & Mask(g, PincfgInen)) >> lane);
                case 0x24:
                    return (byte)(ctrl[g] >> lane);
                case 0x2C:
                    return (byte)(evctrl[g] >> lane);
            }
            if(r >= 0x30 && r < 0x40) return pmux[g, r - 0x30];
            if(r >= 0x40 && r < 0x60) return pincfg[g, r - 0x40];
            return 0;                           // WRCONFIG reads 0
        }

        private void WriteLane(long offset, byte b)
        {
            int g = (int)(offset / 0x80), r = (int)(offset % 0x80);
            if(g >= groups) return;
            int lane = 8 * (r & 3);
            uint bits = (uint)b << lane, keep = ~(0xFFu << lane);
            switch(r & ~3)
            {
                case 0x00: dir[g] = (dir[g] & keep) | bits; return;
                case 0x04: dir[g] &= ~bits; return;
                case 0x08: dir[g] |= bits; return;
                case 0x0C: dir[g] ^= bits; return;
                case 0x10: outv[g] = (outv[g] & keep) | bits; return;
                case 0x14: outv[g] &= ~bits; return;
                case 0x18: outv[g] |= bits; return;
                case 0x1C: outv[g] ^= bits; return;
                case 0x24: ctrl[g] = (ctrl[g] & keep) | bits; return;
                case 0x2C: evctrl[g] = (evctrl[g] & keep) | bits; return;
            }
            if(r >= 0x30 && r < 0x40) pmux[g, r - 0x30] = b;
            else if(r >= 0x40 && r < 0x60) pincfg[g, r - 0x40] = (byte)(b & PincfgImpl);
        }

        // WRCONFIG (DS 27.7.11): PINMASK[15:0], PMUXEN 16, INEN 17, PULLEN 18,
        // DRVSTR 22, PMUX[27:24], WRPMUX 28, WRPINCFG 30, HWSEL 31
        private void WrConfig(int g, uint v)
        {
            if(g >= groups) return;
            var basePin = (v & (1u << 31)) != 0 ? 16 : 0;
            var cfg = (byte)(((v >> 16) & 0x07) | ((v >> 16) & 0x40));
            for(var i = 0; i < 16; i++)
            {
                if((v & (1u << i)) == 0) continue;
                var n = basePin + i;
                if((v & (1u << 30)) != 0) pincfg[g, n] = (byte)(cfg & PincfgImpl);
                if((v & (1u << 28)) != 0)
                {
                    var nib = (byte)((v >> 24) & 0xF);
                    var idx = n / 2;
                    pmux[g, idx] = (n & 1) != 0
                        ? (byte)((pmux[g, idx] & 0x0F) | (nib << 4))
                        : (byte)((pmux[g, idx] & 0xF0) | nib);
                }
            }
        }

        private const int PincfgPmuxen = 0;
        private const int PincfgInen = 1;
        private const int PincfgPullen = 2;
        private const byte PincfgImpl = 0x47;   // PMUXEN, INEN, PULLEN, DRVSTR

        private const int FuncInputs = 17;      // EXTINT0-15, NMI

        private readonly List<Tuple<int, int>> funcA = new List<Tuple<int, int>>();
        private readonly bool[] funcLevel = new bool[FuncInputs];
        private readonly int groups;
        private readonly uint[] dir, outv, ctrl, evctrl, extMask, extLevel;
        private readonly byte[,] pmux, pincfg;
    }
}
