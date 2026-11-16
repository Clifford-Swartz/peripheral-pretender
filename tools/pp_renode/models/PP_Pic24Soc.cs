//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// A PIC24 / dsPIC device's SFRs for Renode: the counterpart of pp-qemu's
// hw/pic24 (pic24_soc.c, pic24_uart.c, pic24_port.c), built from a table
// tools/pp_renode/pic24.py writes from the device descriptor
// (devices/<device>.json, from the pack's EDC file). One peripheral covers
// the data space from the end of the CPU's registers to the end of the
// SFRs (pp-qemu's "sfr" region); the UARTs are engines inside it, at their
// UxMODE addresses, as pp-qemu maps them over the SFR file.
//
// Facts, as pp-qemu has them, from the PIC24FJ256GA705 family data sheet
// (DS30010118E, "DS") and the dsPIC33/PIC24 Family Reference Manual:
// - the SFR file: implemented bits (the EDC access string), writable bits,
//   reset values (its POR string);
// - the interrupt controller (DS section 8: IRQ n is IFS(n/16),
//   IEC(n/16) and the 3-bit field IPC(n/4)<4(n%4)+2:4(n%4)>): the best
//   pending, enabled source (priority, then the lower IRQ) goes to the CPU
//   (PP_Pic24Cpu.SetPendingIrq); GIE clear masks them all;
// - the oscillator (DS section 9): FRC 8 MHz, LPRC 31 kHz, the 32 MHz PLL
//   branch and CPDIV, FRCDIV; the dsPIC33C's PLL (FPLLO = FPLLI x M / (N1
//   x N2 x N3)); OSCCON's unlock bytes are not stored, OSWEN switches at
//   once; COSC/NOSC from FNOSC at reset. FCY = FOSC / 2, the CPU's rate;
// - Timers 1-5 as 16-bit timers on virtual time (FCY, the 32 kHz SOSC, or
//   LPRC for Timer1's TECS 10);
// - the ports (DS section 11): TRISx, LATx, PORTx reads the pads, ODCx,
//   ANSx/ANSELx, IOCPUx/CNPUx and IOCPDx/CNPDx; PPS outputs (RPORx) carry
//   a UART's TX in place of LATx;
// - RCON: SWR on RESET, IOPUWR on an illegal opcode, SLEEP/IDLE on PWRSAV,
//   kept over resets; INTCON1's trap flags; INTTREG on each vector taken;
// - the UARTs (DS section 19, the dsPIC33CK UART): a 4-deep transmit
//   buffer ahead of the shift register, a frame's time per character at
//   Fcy / (16 (UxBRG + 1)) or / 4 with BRGH, UTXBF, TRMT, UTXISEL; a
//   4-deep receive buffer, URXDA, OERR, URXISEL.
//
// The console (repl "console: n", the kit's vcom) is UART n as this
// peripheral's IUART. The bench: State() and Drive() as PP_Port's.
//
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.UART;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Pic24Soc : IBytePeripheral, IWordPeripheral, IKnownSize, IUART
    {
        public PP_Pic24Soc(IMachine machine, PP_Pic24Cpu cpu, string table, long size, long coreEnd, int console = 1,
                           bool intcon2Gie = false, int div0err = -1, long fnoscAddr = 0, int fnoscShift = 0,
                           string uartTxPps = "", long poscHz = 0, long soscHz = 32768, string pulls = "",
                           bool pace = true)
        {
            this.machine = machine;
            this.cpu = cpu;
            cpu.CoreEvent += OnCoreEvent;
            Size = size;
            this.coreEnd = (int)coreEnd;
            this.console = console;
            this.intcon2Gie = intcon2Gie;
            this.div0err = div0err;
            this.fnoscAddr = fnoscAddr;
            this.fnoscShift = fnoscShift;
            this.poscHz = poscHz;
            this.soscHz = soscHz;
            this.pace = pace;
            txPps = uartTxPps.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries)
                .Select(x => int.Parse(x.Trim(), CultureInfo.InvariantCulture)).ToArray();
            Load(table);
            foreach(var p in pulls.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                // "PA08:1": the board pulls pad A8 high (an LED from VDD)
                var kv = p.Split(':');
                var pad = Pad(kv[0]);
                if(pad >= 0)
                {
                    groups[pad / Pins].PullMask |= (ushort)(1 << (pad % Pins));
                    if(int.Parse(kv[1], CultureInfo.InvariantCulture) > 0)
                        groups[pad / Pins].PullLevel |= (ushort)(1 << (pad % Pins));
                }
            }
            for(var i = 0; i < Timers; i++)
            {
                var t = new Timer { N = i + 1 };
                t.Tmr = Find($"TMR{i + 1}");
                t.Pr = Find($"PR{i + 1}");
                t.Con = Find($"T{i + 1}CON");
                t.Irq = Vector($"T{i + 1}");
                if(t.Tmr == null || t.Pr == null) t.Con = null;
                var tt = t;
                t.VTimer = new VTimer(this, $"t{i + 1}", at => Expire(tt, at));
                tmr[i] = t;
            }
            for(var i = 0; i < 6; i++)
            {
                var mode = Find($"U{i + 1}MODE");
                if(mode == null) continue;
                var u = new Uart(this, i + 1, mode.Addr, Find($"U{i + 1}MODEH") != null);
                u.IrqRx = Vector($"U{i + 1}RX");
                u.IrqTx = Vector($"U{i + 1}TX");
                u.IrqErr = Vector($"U{i + 1}Err");
                if(u.IrqErr < 0) u.IrqErr = Vector($"U{i + 1}E");
                uarts.Add(u);
            }
            rpBase = pins.Where(p => p.Rp >= 0).Select(p => p.Rp & ~1).DefaultIfEmpty(0).Min();
            for(var g = 0; g < Groups; g++)
            {
                var pr = PortRegsOf(g);
                if(pr != null) groups[g].Exists = (ushort)pr.Port.Impl;
            }
            r.Intcon1 = Find("INTCON1");
            r.Intcon2 = Find("INTCON2");
            r.Inttreg = Find("INTTREG");
            r.Ifs0 = Find("IFS0");
            r.Iec0 = Find("IEC0");
            r.Ipc0 = Find("IPC0");
            r.Osccon = Find("OSCCON");
            r.Clkdiv = Find("CLKDIV");
            r.Oscdiv = Find("OSCDIV");
            r.Pllfbd = Find("PLLFBD");
            r.Plldiv = Find("PLLDIV");
            r.Rcon = Find("RCON");
        }

        public long Size { get; }

        // -- the CPU --------------------------------------------------------------

        private PP_Pic24Cpu Cpu => cpu;

        // pp-qemu's pic24_soc_cpu_event (arch/pic24/cpu.h PIC24CpuEvent)
        private void OnCoreEvent(int ev, int arg)
        {
            lock(sync) CoreEvent(ev, arg);
        }

        private void CoreEvent(int ev, int arg)
        {
            Boot();
            switch(ev)
            {
            case EvTrap:
                // DS Register 8-3: OSCFAIL 1, STKERR 2, ADDRERR 3, MATHERR 4
                var bit = arg == 0 ? 1 : arg == 1 ? 3 : arg == 3 ? 2 : arg == 4 ? 4 : 0;
                if(r.Intcon1 != null && bit != 0) Set(r.Intcon1, Get(r.Intcon1) | (1u << bit));
                this.Log(LogLevel.Warning, "trap {0}", arg);
                break;
            case EvDiv0:
                if(r.Intcon1 != null && div0err >= 0) Set(r.Intcon1, Get(r.Intcon1) | (1u << div0err));
                break;
            case EvIrqEnter:
                if(r.Inttreg != null) Set(r.Inttreg, (uint)(arg & 0xff) | (Cpu.Ipl & 7) << 8);
                {
                    // pp-qemu's -d int line: the frame's PC<15:0> and PC<22:16>
                    var sp = (ulong)Cpu.GetRegister(15) & 0xfffe;
                    var lo = machine.SystemBus.ReadWord(0x04000000UL + sp - 4);
                    var hi = machine.SystemBus.ReadWord(0x04000000UL + sp - 2) & 0x7f;
                    this.Log(LogLevel.Debug, "exception {0} (IVT entry), return to 0x{1:X6}, level {2}",
                             arg, (uint)hi << 16 | lo, Cpu.Ipl | ((uint)Cpu.CORCON & 8));
                }
                break;
            case EvReset:
                Set(r.Rcon, Get(r.Rcon) | RconSwr);
                machine.RequestReset();
                break;
            case EvIllegal:
                Set(r.Rcon, Get(r.Rcon) | RconIopuwr);
                machine.RequestReset();
                break;
            case EvPwrsav:
                Set(r.Rcon, Get(r.Rcon) | (arg != 0 ? RconIdle : RconSleep));
                break;
            }
        }

        // -- interrupt controller ---------------------------------------------

        private int Priority(int irq)
        {
            var ipc = Peek(r.Ipc0.Addr + 2 * (irq / 4));
            return (int)(ipc >> (4 * (irq % 4))) & 7;
        }

        private void IrqUpdate()
        {
            int best = -1, bestLevel = 0;

            if(r.Ifs0 == null || r.Iec0 == null || r.Ipc0 == null) return;
            if(!intcon2Gie || (Get(r.Intcon2) & Intcon2Gie) != 0)
            {
                for(var w = 0; w * 16 < nirqs; w++)
                {
                    var pend = Peek(r.Ifs0.Addr + 2 * w) & Peek(r.Iec0.Addr + 2 * w);
                    while(pend != 0)
                    {
                        var b = 0;
                        while(((pend >> b) & 1) == 0) b++;
                        var irq = w * 16 + b;
                        var level = Priority(irq);
                        pend &= pend - 1;
                        if(level > bestLevel)
                        {
                            best = irq;
                            bestLevel = level;
                        }
                    }
                }
            }
            if(best != Cpu.PendingVector || bestLevel != Cpu.PendingLevel)
            {
                Cpu.SetPendingIrq(best, bestLevel);
            }
        }

        // A source's request: a rising edge sets its IFS flag
        private void IrqIn(int irq)
        {
            if(irq < 0 || r.Ifs0 == null) return;
            var a = r.Ifs0.Addr + 2 * (irq / 16);
            Poke(a, Peek(a) | (1u << (irq % 16)));
            IrqUpdate();
        }

        // -- oscillator -------------------------------------------------------

        private long SourceHz(int src)
        {
            var clkdiv = Get(r.Clkdiv);
            switch(src)
            {
            case 0: return FrcHz;
            case 1:
            case 3:
                if(r.Pllfbd != null)
                {
                    var input = src == 1 ? FrcHz : poscHz;
                    var m = Get(r.Pllfbd) & 0xff;
                    var pll = Get(r.Plldiv);
                    var n = (clkdiv & 0xf) * ((pll >> 4) & 7) * (pll & 7);
                    return n != 0 ? input * m / n : 0;
                }
                return PllHz >> (int)((clkdiv >> 6) & 3);
            case 2: return poscHz;
            case 4: return soscHz;
            case 5: return LprcHz;
            default: return FrcHz;
            }
        }

        private void ClockUpdate()
        {
            var cosc = (int)(Get(r.Osccon) >> 12) & 7;
            long hz;

            if(cosc == 7 && r.Oscdiv != null)
            {
                var div = Get(r.Oscdiv) & 0x7fff;
                hz = SourceHz((int)(Get(r.Clkdiv) >> 8) & 7);
                if(div != 0) hz /= 2 * div;
            }
            else if(cosc == 7)
            {
                var rcdiv = (int)(Get(r.Clkdiv) >> 8) & 7;
                hz = FrcHz >> (rcdiv == 7 ? 8 : rcdiv);
            }
            else
            {
                hz = SourceHz(cosc);
            }
            foscHz = hz != 0 ? hz : FrcHz;
            if(cosc == 1 || cosc == 3) Set(r.Osccon, Get(r.Osccon) | OscconLock);
            // The CPU runs an instruction a cycle at FCY (Renode: whole MIPS)
            if(pace)
            {
                var mips = (uint)Math.Max(1, foscHz / 2 / 1000000);
                if(Cpu.PerformanceInMips != mips) Cpu.PerformanceInMips = mips;
            }
        }

        public long Fcy => foscHz / 2;

        // -- timers -----------------------------------------------------------

        private long TickNs(Timer t)
        {
            var con = Get(t.Con);
            long hz;
            if((con & T1conTcs) != 0)
                hz = (t.N == 1 && ((con >> 8) & 3) == 2) ? LprcHz : soscHz;
            else
                hz = foscHz / 2;
            if(hz == 0) return 0;
            return Math.Max(1, 1000000000L * Prescale[(con >> 4) & 3] / hz);
        }

        private uint TimerCount(Timer t)
        {
            var tick = TickNs(t);
            var pr = Get(t.Pr);
            var now = NowNs();
            if(!t.Running || tick == 0 || now < t.BaseNs) return t.Base;
            var ticks = (ulong)((now - t.BaseNs) / tick);
            if(t.Base > pr)
            {
                var toWrap = 0x10000UL - t.Base;
                if(ticks < toWrap) return (uint)(t.Base + ticks);
                ticks -= toWrap;
                return pr != 0 ? (uint)(ticks % (pr + 1UL)) : 0;
            }
            return pr != 0 ? (uint)((t.Base + ticks) % (pr + 1UL)) : 0;
        }

        private void TimerSchedule(Timer t)
        {
            var tick = TickNs(t);
            var pr = Get(t.Pr);
            var count = TimerCount(t);
            t.Base = count;
            t.BaseNs = NowNs();
            if(!t.Running || tick == 0 || pr == 0)
            {
                t.VTimer.Del();
                return;
            }
            var left = count <= pr ? pr - count + 1 : 0x10000 - count + pr + 1;
            t.MatchNs = t.BaseNs + left * tick;
            t.VTimer.Mod(t.MatchNs);
        }

        private void Expire(Timer t, long at)
        {
            var tick = TickNs(t);
            var pr = Get(t.Pr);
            var now = NowNs();
            t.Base = 0;
            t.BaseNs = t.MatchNs;
            IrqIn(t.Irq);
            if(!t.Running || tick == 0 || pr == 0) return;
            var period = (long)(pr + 1) * tick;
            t.MatchNs += period;
            if(t.MatchNs <= now)
            {
                t.MatchNs += ((now - t.MatchNs) / period + 1) * period;
                t.BaseNs = t.MatchNs - period;
            }
            t.VTimer.Mod(t.MatchNs);
        }

        private void TimerControl(Timer t)
        {
            if(t.Running) t.Base = TimerCount(t);
            t.BaseNs = NowNs();
            t.Running = (Get(t.Con) & T1conTon) != 0;
            TimerSchedule(t);
        }

        private Timer TimerOf(Sfr s)
        {
            return tmr.FirstOrDefault(t => t.Con != null && (s == t.Tmr || s == t.Pr || s == t.Con));
        }

        private void TimerAllControl()
        {
            foreach(var t in tmr)
            {
                if(t.Con != null) TimerControl(t);
            }
        }

        // -- ports --------------------------------------------------------------

        private PortRegs PortRegsOf(int g)
        {
            var c = (char)('A' + g);
            var p = new PortRegs
            {
                Tris = Find($"TRIS{c}"), Port = Find($"PORT{c}"), Lat = Find($"LAT{c}"),
                Odc = Find($"ODC{c}"), Ans = Find($"ANS{c}") ?? Find($"ANSEL{c}"),
                Pu = Find($"IOCPU{c}") ?? Find($"CNPU{c}"), Pd = Find($"IOCPD{c}") ?? Find($"CNPD{c}"),
            };
            return p.Tris != null && p.Port != null && p.Lat != null ? p : null;
        }

        private void PortSync(int g)
        {
            var p = PortRegsOf(g);
            if(p == null) return;
            var x = groups[g];
            x.Tris = (ushort)Get(p.Tris);
            x.Lat = (ushort)Get(p.Lat);
            x.Odc = (ushort)Get(p.Odc);
            x.Ans = (ushort)Get(p.Ans);
            x.Pu = (ushort)Get(p.Pu);
            x.Pd = (ushort)Get(p.Pd);
        }

        private static readonly string[] PortPrefixes =
            { "TRIS", "PORT", "LAT", "ODC", "ANS", "IOCPU", "IOCPD", "ANSEL", "CNPU", "CNPD" };

        private static int PortOf(Sfr s)
        {
            foreach(var pre in PortPrefixes)
            {
                if(s.Name.Length == pre.Length + 1 && s.Name.StartsWith(pre, StringComparison.Ordinal) &&
                   s.Name[pre.Length] >= 'A' && s.Name[pre.Length] <= 'K')
                {
                    return s.Name[pre.Length] - 'A';
                }
            }
            return -1;
        }

        // What the chip drives on group @g: mask and level
        private void Driven(Group x, out ushort mask, out ushort level)
        {
            var output = (ushort)(~x.Tris & x.Exists);
            var lat = (ushort)((x.Lat & ~x.PerMask) | (x.PerLevel & x.PerMask));
            mask = (ushort)(output & ~(x.Odc & lat));
            level = (ushort)(lat & mask);
        }

        private ushort Pads(int g)
        {
            var x = groups[g];
            Driven(x, out var mask, out var level);
            var v = (level & mask) | (x.InLevel & x.InMask & ~mask);
            v |= x.PullLevel & x.PullMask & ~mask & ~x.InMask;
            v |= x.Pu & ~x.Pd & ~mask & ~x.InMask & ~x.PullMask;
            return (ushort)(v & x.Exists);
        }

        private uint PortRead(int g) => (uint)(Pads(g) & ~groups[g].Ans);

        // PPS: a pin whose RPnR holds a UART's TX code carries its TX level
        private void PpsUpdate()
        {
            var mask = new ushort[Groups];
            var level = new ushort[Groups];
            foreach(var p in pins)
            {
                var g = p.Port - 'A';
                if(p.Rp < 0 || p.Rp < rpBase || g >= Groups) continue;
                var k = p.Rp - rpBase;
                var rpor = Find($"RPOR{k / 2}");
                if(rpor == null) continue;
                var code = (int)(Get(rpor) >> ((k & 1) * 8)) & 0x3f;
                foreach(var u in uarts)
                {
                    if(u.N - 1 < txPps.Length && code != 0 && code == txPps[u.N - 1] && u.TxLevel >= 0)
                    {
                        mask[g] |= (ushort)(1 << p.Bit);
                        if(u.TxLevel > 0) level[g] |= (ushort)(1 << p.Bit);
                    }
                }
            }
            for(var g = 0; g < Groups; g++)
            {
                groups[g].PerMask = mask[g];
                groups[g].PerLevel = (ushort)(level[g] & mask[g]);
            }
        }

        // -- the bench (PP_Port's) ----------------------------------------------

        // Pad @pin (group * 32 + n) driven from outside: 0, 1, or -1 to let go
        public void Drive(int pin, int level)
        {
            int g = pin / 32, b = pin % 32;
            if(g >= Groups || b >= Pins) return;
            lock(sync)
            {
                if(level < 0) groups[g].InMask &= (ushort)~(1 << b);
                else
                {
                    groups[g].InMask |= (ushort)(1 << b);
                    groups[g].InLevel = (ushort)(level != 0 ? groups[g].InLevel | (1 << b) : groups[g].InLevel & ~(1 << b));
                }
            }
        }

        // "DRIVEN PADS PULLS" per group, hex
        public string State()
        {
            var sb = new StringBuilder();
            lock(sync)
            {
                Boot();
                for(var g = 0; g < Groups; g++)
                {
                    Driven(groups[g], out var mask, out _);
                    var x = groups[g];
                    var pulls = (x.Pu & ~x.Pd) | (x.PullMask & x.PullLevel);
                    sb.AppendFormat("{0:X8} {1:X8} {2:X8}\n", mask, Pads(g), pulls);
                }
            }
            return sb.ToString();
        }

        // -- SFR file -----------------------------------------------------------

        private Sfr SfrAt(int a)
        {
            return a / 2 < index.Length ? index[a / 2] : null;
        }

        private Sfr Find(string name) => byName.TryGetValue(name, out var s) ? s : null;

        private int Vector(string name) => vectors.TryGetValue(name, out var v) ? v : -1;

        private uint Get(Sfr s) => s == null ? 0 : s.Value;

        private void Set(Sfr s, uint v)
        {
            if(s != null) s.Value = v & s.Impl;
        }

        // Raw storage by data address (mchp_regfile_peek/poke)
        private uint Peek(int a) => SfrAt(a)?.Value ?? 0;

        private void Poke(int a, uint v)
        {
            var s = SfrAt(a);
            if(s != null) s.Value = v & 0xffff;
        }

        private static bool IsIntc(Sfr s, Sfr intcon2)
        {
            return s.Name.StartsWith("IFS", StringComparison.Ordinal) || s.Name.StartsWith("IEC", StringComparison.Ordinal) ||
                   s.Name.StartsWith("IPC", StringComparison.Ordinal) || s == intcon2;
        }

        private static bool IsStorage(Sfr s)
        {
            return s.Name.StartsWith("RPOR", StringComparison.Ordinal) || s.Name.StartsWith("RPINR", StringComparison.Ordinal) ||
                   s.Name.StartsWith("PMD", StringComparison.Ordinal) || s.Name == "INTCON1" || s.Name == "INTCON4" ||
                   s.Name == "RCON" || s.Name == "NVMKEY";
        }

        private uint PreRead(Sfr s, uint stored)
        {
            var g = PortOf(s);
            if(g >= 0 && s.Name.StartsWith("PORT", StringComparison.Ordinal)) return PortRead(g);
            var t = TimerOf(s);
            if(t != null && s == t.Tmr) return TimerCount(t);
            if(s == r.Intcon2) return (stored & ~Intcon2Disi) | (Cpu.DisiCount != 0 ? Intcon2Disi : 0);
            return stored;
        }

        private void PostWrite(Sfr s, uint oldValue, uint written, uint we)
        {
            var g = PortOf(s);
            if(g >= 0)
            {
                var p = PortRegsOf(g);
                if(s.Name.StartsWith("PORT", StringComparison.Ordinal) && p != null)
                {
                    // A write to PORTx writes the latch (DS 11.1)
                    var lat = Get(p.Lat);
                    Set(p.Lat, (lat & ~we) | (written & we));
                    Set(s, oldValue);
                }
                PortSync(g);
                return;
            }
            if(IsIntc(s, r.Intcon2))
            {
                IrqUpdate();
                return;
            }
            if(s == r.Osccon)
            {
                // The unlock bytes (0x46, 0x57 low; 0x78, 0x9A high, DS 9.4)
                // are not stored. OSWEN switches to NOSC at once.
                var v = Get(s);
                uint lo = written & 0xff, hi = (written >> 8) & 0xff;
                if((we == 0x00ff && (lo == 0x46 || lo == 0x57)) || (we == 0xff00 && (hi == 0x78 || hi == 0x9a)))
                {
                    Set(s, oldValue);
                    return;
                }
                if((v & OscconOswen) != 0)
                {
                    v = (v & ~(OscconOswen | 0x7000u)) | ((v >> 8) & 7) << 12;
                    Set(s, v);
                    ClockUpdate();
                    TimerAllControl();
                }
                return;
            }
            if(s == r.Clkdiv || s == r.Oscdiv || s == r.Pllfbd || s == r.Plldiv)
            {
                ClockUpdate();
                TimerAllControl();
                return;
            }
            var t = TimerOf(s);
            if(t != null && s == t.Tmr)
            {
                t.Base = Get(s);
                t.BaseNs = NowNs();
                TimerSchedule(t);
                return;
            }
            if(t != null)
            {
                TimerControl(t);
                return;
            }
            if(s.Name.StartsWith("RPOR", StringComparison.Ordinal))
            {
                PpsUpdate();
                return;
            }
            if(IsStorage(s)) return;
            if(!unimp.TryGetValue(s.Name, out var n)) n = 0;
            if(n <= UnimpLogMax)
            {
                unimp[s.Name] = n + 1;
                if(n == UnimpLogMax) this.Log(LogLevel.Debug, "sfr.{0}: further writes not logged", s.Name);
                else this.Log(LogLevel.Debug, "sfr.{0}: write 0x{1:X4} not modelled", s.Name, written & we);
            }
        }

        private Uart UartAt(int a) => uarts.FirstOrDefault(u => a >= u.Base && a < u.Base + u.Size);

        private uint SfrRead(int a, int size)
        {
            var u = UartAt(a);
            if(u != null) return u.Read(a - u.Base, size);
            var s = SfrAt(a);
            if(s == null)
            {
                this.Log(LogLevel.Debug, "read of unimplemented address 0x{0:X4}", a);
                return 0;
            }
            var v = PreRead(s, s.Value) & s.Impl;
            if(size == 1) return (a & 1) != 0 ? (v >> 8) & 0xff : v & 0xff;
            return v & 0xffff;
        }

        private void SfrWrite(int a, uint val, int size)
        {
            var u = UartAt(a);
            if(u != null)
            {
                u.Write(a - u.Base, val, size);
                return;
            }
            var s = SfrAt(a);
            if(s == null)
            {
                this.Log(LogLevel.Debug, "write 0x{0:X} to unimplemented address 0x{1:X4}", val, a);
                return;
            }
            uint we, lval;
            if(size == 2)
            {
                we = 0xffff;
                lval = val & 0xffff;
            }
            else if((a & 1) != 0)
            {
                we = 0xff00;
                lval = (val & 0xff) << 8;
            }
            else
            {
                we = 0x00ff;
                lval = val & 0xff;
            }
            var old = s.Value;
            var writable = s.Wmask & we;
            s.Value = (old & ~writable) | (lval & writable);
            PostWrite(s, old, lval, we);
        }

        public byte ReadByte(long offset)
        {
            lock(sync)
            {
                Boot();
                return (byte)SfrRead((int)offset + coreEnd, 1);
            }
        }

        public void WriteByte(long offset, byte value)
        {
            lock(sync)
            {
                Boot();
                SfrWrite((int)offset + coreEnd, value, 1);
            }
        }

        public ushort ReadWord(long offset)
        {
            lock(sync)
            {
                Boot();
                var a = (int)offset + coreEnd;
                if((a & 1) != 0) return (ushort)(SfrRead(a, 1) | SfrRead(a + 1, 1) << 8);
                return (ushort)SfrRead(a, 2);
            }
        }

        public void WriteWord(long offset, ushort value)
        {
            lock(sync)
            {
                Boot();
                var a = (int)offset + coreEnd;
                if((a & 1) != 0)
                {
                    SfrWrite(a, value & 0xffu, 1);
                    SfrWrite(a + 1, (uint)value >> 8, 1);
                    return;
                }
                SfrWrite(a, value, 2);
            }
        }

        // -- reset --------------------------------------------------------------

        // The SFRs at reset; the rest when the firmware is in (Boot)
        public void Reset()
        {
            lock(sync)
            {
                var rcon = Get(r.Rcon);
                foreach(var s in sfrs) s.Value = s.Reset;
                // RCON keeps its flags over resets; POR and BOR only at power-on
                if(warm && r.Rcon != null) r.Rcon.Value = rcon;
                warm = true;
                foreach(var t in tmr)
                {
                    t.VTimer.Del();
                    t.Running = false;
                    t.Base = 0;
                }
                for(var g = 0; g < Groups; g++)
                {
                    groups[g].Tris = 0xffff;
                    groups[g].Lat = groups[g].Odc = 0;
                    groups[g].PerMask = groups[g].PerLevel = 0;
                    PortSync(g);
                }
                foreach(var u in uarts) u.Reset();
                unimp.Clear();
                booted = false;
            }
        }

        // What reset takes from the flash (the configuration words), at the
        // first access after a reset: Renode loads the image after building
        // the machine (pp-qemu's reset runs after its loader)
        private void Boot()
        {
            if(booted) return;
            booted = true;
            // COSC and NOSC from FNOSC (DS Register 9-1 note 2)
            uint fnosc = 7;
            if(fnoscAddr != 0)
            {
                fnosc = (ProgWord(fnoscAddr) >> fnoscShift) & 7;
            }
            if(r.Osccon != null)
            {
                Set(r.Osccon, (Get(r.Osccon) & ~0x7700u) | fnosc << 12 | fnosc << 8);
            }
            ClockUpdate();
            IrqUpdate();
        }

        // A program word (24 bits) of the flash: at twice its address
        private uint ProgWord(long addr)
        {
            return machine.SystemBus.ReadDoubleWord((ulong)(2 * addr)) & 0xffffff;
        }

        // -- IUART: the console UART ----------------------------------------------

        public event Action<byte> CharReceived;

        public void WriteChar(byte value)
        {
            lock(sync)
            {
                ConsoleUart?.Receive(value);
            }
        }

        public uint BaudRate
        {
            get
            {
                var u = ConsoleUart;
                if(u == null || Fcy == 0) return 115200;
                return (uint)(Fcy / ((u.Brgh ? 4 : 16) * (u.Brg + 1)));
            }
        }

        public Bits StopBits => Bits.One;

        public Parity ParityBit => Parity.None;

        private Uart ConsoleUart => uarts.FirstOrDefault(u => u.N == console);

        private void Send(Uart u, byte ch)
        {
            if(u.N == console) CharReceived?.Invoke(ch);
            else this.Log(LogLevel.Debug, "uart{0}: 0x{1:X2} (not the console)", u.N, ch);
        }

        // -- virtual time ---------------------------------------------------------

        public long NowNs()
        {
            if(machine.SystemBus.TryGetCurrentCPU(out var c) && c is TranslationCPU t)
            {
                t.SyncTime();
            }
            return (long)machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;
        }

        // A one-shot timer on virtual time (QEMU's timer_mod/timer_del), as
        // PP_RegBlock's: a clock entry at 1 GHz
        private sealed class VTimer
        {
            public VTimer(PP_Pic24Soc owner, string name, Action<long> fire)
            {
                this.owner = owner;
                this.name = name;
                this.fire = fire;
                handler = OnTime;
            }

            public bool Armed { get; private set; }

            public void Mod(long atNs)
            {
                var now = owner.NowNs();
                var delay = (ulong)Math.Max(1, atNs - now);
                at = now + (long)delay;
                Armed = true;
                var entry = new ClockEntry(delay, 1000000000, handler, owner, name, true,
                                           Direction.Ascending, WorkMode.OneShot, 1);
                owner.machine.ClockSource.ExchangeClockEntryWith(handler, _ => entry, () => entry);
            }

            public void Del()
            {
                if(!Armed) return;
                Armed = false;
                owner.machine.ClockSource.TryRemoveClockEntry(handler);
            }

            private void OnTime()
            {
                if(!Armed) return;
                Armed = false;
                // No lock here: the clock source calls this holding its own,
                // and the CPU's accesses take ours, then the clock source's
                // (Mod): the two orders deadlocked (DM240004's hello hung)
                fire(at);
            }

            private readonly PP_Pic24Soc owner;
            private readonly string name;
            private readonly Action<long> fire;
            private readonly Action handler;
            private long at;
        }

        // -- the table ------------------------------------------------------------

        // Lines: "sfr NAME ADDR RESET IMPL WMASK", "vector NAME IRQ",
        // "pin PORT BIT RP" (numbers in hex where 0x-prefixed)
        private void Load(string path)
        {
            foreach(var raw in File.ReadAllLines(path))
            {
                var line = raw.Trim();
                if(line.Length == 0 || line[0] == '#') continue;
                var f = line.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                switch(f[0])
                {
                case "sfr":
                    var s = new Sfr { Name = f[1], Addr = Num(f[2]), Reset = (uint)Num(f[3]), Impl = (uint)Num(f[4]), Wmask = (uint)Num(f[5]) };
                    s.Value = s.Reset;
                    sfrs.Add(s);
                    byName[s.Name] = s;
                    break;
                case "vector":
                    vectors[f[1]] = Num(f[2]);
                    nirqs = Math.Max(nirqs, Num(f[2]) + 1);
                    break;
                case "pin":
                    pins.Add(new Pin { Port = f[1][0], Bit = Num(f[2]), Rp = Num(f[3]) });
                    break;
                }
            }
            nirqs = Math.Min(nirqs, 256);
            var end = sfrs.Select(x => x.Addr + 2).DefaultIfEmpty(0).Max();
            index = new Sfr[end / 2 + 1];
            foreach(var s in sfrs)
            {
                if(s.Addr >= coreEnd) index[s.Addr / 2] = s;
            }
        }

        private static int Num(string s)
        {
            return s.StartsWith("0x", StringComparison.OrdinalIgnoreCase)
                ? int.Parse(s.Substring(2), NumberStyles.HexNumber, CultureInfo.InvariantCulture)
                : int.Parse(s, CultureInfo.InvariantCulture);
        }

        // "PA08" -> group * 16 + bit
        private static int Pad(string name)
        {
            if(name.Length < 3 || name[0] != 'P') return -1;
            return (name[1] - 'A') * Pins + int.Parse(name.Substring(2), CultureInfo.InvariantCulture);
        }

        // -- UART engines (pp-qemu's pic24_uart.c) ---------------------------------

        private sealed class Uart
        {
            public Uart(PP_Pic24Soc soc, int n, int baseAddr, bool v2)
            {
                this.soc = soc;
                N = n;
                Base = baseAddr;
                V2 = v2;
                Size = v2 ? 0x12 : 0xc;
                timer = new VTimer(soc, $"uart{n}", _ => TxDone());
            }

            public readonly int N, Base, Size;
            public readonly bool V2;
            public int IrqRx = -1, IrqTx = -1, IrqErr = -1;
            public int TxLevel = -2;

            public bool Brgh => V2 ? (mode & 0x80) != 0 : (mode & ModeBrgh) != 0;
            public uint Brg => brg;

            public void Reset()
            {
                mode = sta = brg = admd = modeh = stah = brgh = 0;
                rxCount = 0;
                timer.Del();
                txCount = 0;
                tsrBusy = false;
                TxOut();
            }

            private bool TxOnV1 => (mode & ModeUarten) != 0 && (sta & StaUtxen) != 0;
            private bool TxOnV2 => (mode & ModeUarten) != 0 && (mode & V2ModeUtxen) != 0;
            private bool TxEn => V2 ? TxOnV2 : TxOnV1;
            private int Idle => V2 || (sta & StaUtxinv) == 0 ? 1 : 0;

            private void TxOut()
            {
                var level = !TxEn ? -1 : Idle;
                if(level != TxLevel)
                {
                    TxLevel = level;
                    soc.PpsUpdate();
                }
            }

            // Bits of a frame and its bit time in ns, 0 bits with no clock
            private int Frame(out double bitNs)
            {
                var fcy = soc.Fcy;
                var pdsel = V2 ? 0 : (int)(mode & ModePdsel) >> 1;
                var stop = !V2 && (mode & ModeStsel) != 0 ? 2 : 1;
                var data = pdsel == 3 ? 9 : 8;
                bitNs = 0;
                if(fcy == 0) return 0;
                var n = 1 + data + (pdsel == 1 || pdsel == 2 ? 1 : 0) + stop;
                bitNs = (Brgh ? 4.0 : 16.0) * (brg + 1) * 1e9 / fcy;
                return n;
            }

            private void TxLoad()
            {
                var c = txFifo[0];
                txCount--;
                Array.Copy(txFifo, 1, txFifo, 0, txCount);
                soc.Send(this, (byte)(c & 0xff));
                // UTXISEL 00: a character moved; 10: and the buffer is empty
                if(V2 || (sta & StaUtxisel0) == 0)
                {
                    if(V2 || (sta & StaUtxisel1) == 0 || txCount == 0) soc.IrqIn(IrqTx);
                }
                var n = Frame(out var bitNs);
                if(n == 0)
                {
                    tsrBusy = false;
                    return;
                }
                tsrBusy = true;
                timer.Mod(soc.NowNs() + (long)Math.Ceiling(n * bitNs));
            }

            private void TxDone()
            {
                tsrBusy = false;
                if(txCount != 0 && TxEn)
                {
                    TxLoad();
                    return;
                }
                // UTXISEL 01: the last character has left
                if(!V2 && (sta & StaUtxisel0) != 0 && (sta & StaUtxisel1) == 0) soc.IrqIn(IrqTx);
            }

            private void TxPush(uint c)
            {
                if(txCount == Fifo)
                {
                    soc.Log(LogLevel.Warning, "uart{0}: TXREG written while the buffer is full (UTXBF); the character is lost", N);
                    return;
                }
                txFifo[txCount++] = (ushort)c;
                while(!tsrBusy && txCount != 0) TxLoad();
            }

            private void TxAbort()
            {
                if(!TxEn)
                {
                    timer.Del();
                    txCount = 0;
                    tsrBusy = false;
                }
                TxOut();
            }

            private uint StaV1()
            {
                var v = sta & (StaWmask | StaOerr);
                v |= StaRidle;
                if(txCount == Fifo) v |= StaUtxbf;
                if(!tsrBusy && txCount == 0) v |= StaTrmt;
                if(rxCount != 0) v |= StaUrxda;
                return v;
            }

            private uint StahV2()
            {
                var v = (stah & V2StahWmask) | V2StahRidle | V2StahXon;
                if(txCount == 0) v |= V2StahUtxbe;
                if(txCount == Fifo) v |= V2StahUtxbf;
                if(rxCount == 0) v |= V2StahUrxbe;
                else if(rxCount == Fifo) v |= V2StahUrxbf;
                return v;
            }

            private uint PopRx()
            {
                var v = (uint)rxFifo[0];
                rxCount--;
                Array.Copy(rxFifo, 1, rxFifo, 0, rxCount);
                return v;
            }

            public uint Read(int addr, int size)
            {
                uint v = 0;
                var reg = addr & ~1;
                if(!V2)
                {
                    switch(reg)
                    {
                    case 0x0: v = mode; break;
                    case 0x2: v = StaV1(); break;
                    case 0x6: if(rxCount != 0) v = PopRx(); break;
                    case 0x8: v = brg; break;
                    case 0xa: v = admd; break;
                    }
                }
                else
                {
                    switch(reg)
                    {
                    case 0x0: v = mode; break;
                    case 0x2: v = modeh; break;
                    case 0x4: v = (sta & (V2StaWmask | V2StaOerr)) | (!tsrBusy && txCount == 0 ? V2StaTrmt : 0); break;
                    case 0x6: v = StahV2(); break;
                    case 0x8: v = brg; break;
                    case 0xa: v = brgh; break;
                    case 0xc: if((addr & 1) == 0 && rxCount != 0) v = PopRx(); break;
                    }
                }
                if(size == 1) return (addr & 1) != 0 ? (v >> 8) & 0xff : v & 0xff;
                return v & 0xffff;
            }

            public void Write(int addr, uint val, int size)
            {
                var reg = addr & ~1;
                if(!V2)
                {
                    if(size == 1)
                    {
                        var cur = reg == 0x4 ? 0 : Read(reg, 2);
                        val = (addr & 1) != 0 ? (cur & 0x00ff) | ((val & 0xff) << 8) : (cur & 0xff00) | (val & 0xff);
                    }
                    switch(reg)
                    {
                    case 0x0:
                        mode = val & 0xbbff;
                        if((mode & ModeUarten) == 0) rxCount = 0;
                        TxAbort();
                        break;
                    case 0x2:
                        var old = sta;
                        sta = (val & StaWmask) | (old & val & StaOerr);
                        if((sta & StaUtxen) != 0 && (old & StaUtxen) == 0 && (mode & ModeUarten) != 0) soc.IrqIn(IrqTx);
                        TxAbort();
                        break;
                    case 0x4:
                        if(!TxOnV1)
                        {
                            soc.Log(LogLevel.Warning, "uart{0}: TXREG written while the transmitter is off", N);
                            break;
                        }
                        TxPush(val & 0x1ff);
                        break;
                    case 0x8: brg = val & 0xffff; break;
                    case 0xa: admd = val & 0xffff; break;
                    }
                    return;
                }
                if(size == 1 && reg != 0x10)
                {
                    var cur = reg == 0xc ? 0 : Read(reg, 2);
                    val = (addr & 1) != 0 ? (cur & 0x00ff) | ((val & 0xff) << 8) : (cur & 0xff00) | (val & 0xff);
                }
                switch(reg)
                {
                case 0x0:
                    var oldMode = mode;
                    mode = val & 0xbbff;
                    if((mode & ModeUarten) == 0) rxCount = 0;
                    if(TxOnV2 && !((oldMode & ModeUarten) != 0 && (oldMode & V2ModeUtxen) != 0)) soc.IrqIn(IrqTx);
                    TxAbort();
                    break;
                case 0x2: modeh = val & 0x8fff; break;
                case 0x4:
                    var oldSta = sta;
                    sta = (val & V2StaWmask) | (oldSta & val & V2StaOerr);
                    break;
                case 0x6: stah = val & V2StahWmask; break;
                case 0x8: brg = val & 0xffff; break;
                case 0xa: brgh = val & 0xf; break;
                case 0x10:
                    if((addr & 1) != 0) break;
                    if(!TxOnV2)
                    {
                        soc.Log(LogLevel.Warning, "uart{0}: TXREG written while the transmitter is off", N);
                        break;
                    }
                    TxPush(val & 0xff);
                    break;
                }
            }

            public void Receive(byte b)
            {
                if((mode & ModeUarten) == 0 || (V2 && (mode & V2ModeUrxen) == 0)) return;
                if(rxCount == Fifo)
                {
                    sta |= StaOerr;
                    soc.IrqIn(IrqErr);
                    return;
                }
                rxFifo[rxCount++] = b;
                if(V2)
                {
                    soc.IrqIn(IrqRx);
                    return;
                }
                var need = 1;
                switch((sta & StaUrxisel) >> 6)
                {
                case 2: need = 3; break;
                case 3: need = 4; break;
                }
                if(rxCount >= need) soc.IrqIn(IrqRx);
            }

            private const int Fifo = 4;
            private const uint ModeUarten = 1u << 15, ModeBrgh = 1u << 3, ModePdsel = 3u << 1, ModeStsel = 1;
            private const uint StaUtxinv = 1u << 14, StaUtxisel0 = 1u << 13, StaUtxisel1 = 1u << 15;
            private const uint StaUtxen = 1u << 10, StaUtxbf = 1u << 9, StaTrmt = 1u << 8, StaUrxisel = 3u << 6;
            private const uint StaRidle = 1u << 4, StaOerr = 1u << 1, StaUrxda = 1, StaWmask = 0xfce0;
            private const uint V2ModeUtxen = 1u << 5, V2ModeUrxen = 1u << 4, V2StaTrmt = 1u << 7, V2StaOerr = 1u << 1;
            private const uint V2StahUtxbe = 1u << 5, V2StahUtxbf = 1u << 4, V2StahRidle = 1u << 3, V2StahXon = 1u << 2;
            private const uint V2StahUrxbe = 1u << 1, V2StahUrxbf = 1, V2StaWmask = 0xff35, V2StahWmask = 0x77c0;

            private readonly PP_Pic24Soc soc;
            private readonly VTimer timer;
            private uint mode, sta, brg, admd, modeh, stah, brgh;
            private readonly ushort[] txFifo = new ushort[Fifo];
            private readonly ushort[] rxFifo = new ushort[Fifo];
            private int txCount, rxCount;
            private bool tsrBusy;
        }

        // -- state ------------------------------------------------------------------

        private sealed class Sfr
        {
            public string Name;
            public int Addr;
            public uint Reset, Impl, Wmask, Value;
        }

        private sealed class Pin
        {
            public char Port;
            public int Bit, Rp;
        }

        private sealed class PortRegs
        {
            public Sfr Tris, Port, Lat, Odc, Ans, Pu, Pd;
        }

        private sealed class Group
        {
            public ushort Exists, Tris = 0xffff, Lat, Odc, Ans, Pu, Pd;
            public ushort InMask, InLevel, PullMask, PullLevel, PerMask, PerLevel;
        }

        private sealed class Timer
        {
            public int N, Irq;
            public Sfr Tmr, Pr, Con;
            public VTimer VTimer;
            public long BaseNs, MatchNs;
            public uint Base;
            public bool Running;
        }

        private sealed class Regs
        {
            public Sfr Intcon1, Intcon2, Inttreg, Ifs0, Iec0, Ipc0, Osccon, Clkdiv, Oscdiv, Pllfbd, Plldiv, Rcon;
        }

        private const int Groups = 11, Pins = 16, Timers = 5, UnimpLogMax = 8;
        private const long FrcHz = 8000000, LprcHz = 31000, PllHz = 32000000;
        private const uint OscconOswen = 1, OscconLock = 1u << 5, T1conTon = 1u << 15, T1conTcs = 1u << 1;
        private const uint Intcon2Gie = 1u << 15, Intcon2Disi = 1u << 14;
        private const uint RconIdle = 1u << 2, RconSleep = 1u << 3, RconSwr = 1u << 6, RconIopuwr = 1u << 14;
        private static readonly int[] Prescale = { 1, 8, 64, 256 };

        // tlib's arch/pic24/cpu.h PIC24CpuEvent
        private const int EvTrap = 0, EvClrwdt = 1, EvPwrsav = 2, EvReset = 3, EvIllegal = 4, EvIrqEnter = 5,
                          EvIrqExit = 6, EvDiv0 = 7;

        private readonly IMachine machine;
        private readonly object sync = new object();
        private readonly int coreEnd, console, div0err, fnoscShift;
        private readonly bool intcon2Gie, pace;
        private readonly long fnoscAddr, poscHz, soscHz;
        private readonly int[] txPps;
        private readonly List<Sfr> sfrs = new List<Sfr>();
        private readonly Dictionary<string, Sfr> byName = new Dictionary<string, Sfr>();
        private readonly Dictionary<string, int> vectors = new Dictionary<string, int>();
        private readonly List<Pin> pins = new List<Pin>();
        private readonly List<Uart> uarts = new List<Uart>();
        private readonly Group[] groups = Enumerable.Range(0, Groups).Select(_ => new Group()).ToArray();
        private readonly Timer[] tmr = new Timer[Timers];
        private readonly Regs r = new Regs();
        private readonly Dictionary<string, int> unimp = new Dictionary<string, int>();
        private Sfr[] index = new Sfr[0];
        private readonly int rpBase;
        private int nirqs;
        private long foscHz = FrcHz;
        private bool warm, booted;
        private readonly PP_Pic24Cpu cpu;
    }
}
