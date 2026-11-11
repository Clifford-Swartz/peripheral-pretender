//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The PIC32MX system blocks for Renode: a port of pp-qemu's
// hw/mips/pic32m_periph.c (the PIC32MX330/350/370/430/450/470 data sheet
// DS60001185H chapters 7, 8, 13, 14, 20 and 28; the PIC32 Family
// Reference Manual section 2 (DS61113E) for the core's EIC interface and
// section 21 (DS60001107H) for the UART). Every register of these blocks
// has its read and write hooks on (platform's tables, as pp-qemu's
// p32_hook_all()), and each hook looks at the register a CLR/SET/INV
// shadow changed (Storage(r), pp-qemu's p32_target()). The CPU is
// PP_MipsCpu ("cpu"); the GPIO blocks, RCON and the stored ones are
// PP_Bz.cs's, as pp-qemu's pic32m_models[] takes them from mchp_bz.c.
//
// EVIC ("int"): every source sets its IFSx flag on a rising edge of its
//   input; a source whose input stays high (a persistent interrupt: the
//   core timer, a UART with data) sets the flag again whenever software
//   clears it. Of the flagged and enabled sources the one with the highest
//   priority, then subpriority, then the lowest vector is presented to the
//   core in EIC mode: RIPL its priority, the vector its vector in
//   multi-vector mode (INTCON.MVEC) and 0 in single-vector mode, the shadow
//   set 1 for the priority DEVCFG3.FSRSSEL names (single-vector mode:
//   INTCON.SS0). INTSTAT shows the last request presented. The core timer
//   and the core software interrupts come from the CPU. Not modelled: the
//   proximity timer, the external interrupt pins.
// OSC ("osc"): OSCCON starts from DEVCFG1 (FNOSC, FPBDIV, FSOSCEN) and
//   DEVCFG2 (FPLLMUL, FPLLODIV), the PLL's input divider from FPLLIDIV.
//   SYSCLK is the current source (FRC 8 MHz, LPRC 31.25 kHz, the primary
//   oscillator, the secondary one, FRC over 16 or FRCDIV, and with the PLL
//   the source over FPLLIDIV times PLLMULT over PLLODIV); PBCLK is SYSCLK
//   over PBDIV. A switch takes no time. The configuration words are read at
//   the first access after a reset (the image loads after the platform).
//   SYSCLK sets the CPU's rate and its Count's (SYSCLK / 2).
// UART: the 8-level transmit FIFO ahead of the shift register, which sends
//   a character in a frame's time at PBCLK / (16 (UxBRG + 1)), or / 4 with
//   BRGH (start, data, parity, stop bits); UTXBF when full, TRMT while
//   nothing waits or shifts. The character goes out (Renode's IUART) as
//   its frame starts. Received characters fill the 8-level FIFO, OERR when
//   it overflows. The requests: error (OERR, FERR, PERR), receive
//   (URXISEL), transmit (UTXISEL): lines 0, 1 and 2.
// TMR: Timer1 (type A, TCKPS 1, 8, 64, 256) and Timer2-5 (type B, 1 to
//   256) count PBCLK over the prescaler up to PR, then reset to 0 and pulse
//   their interrupt. Not modelled: T32 pairs, external clocks, gating.
//
// PIC32MM (renode/mips, no pp-qemu model; DS60001324B): the same EVIC with
//   the vector spacing in INTCON.VS (the controller presents the offset,
//   EBase + 0x200 + vector * (VS << 3): the pack's linker script) and the
//   shadow set of each priority in PRISS (PRInSS; single-vector mode SS0);
//   the clock and reset unit ("cru", PP_Pic32mmCru): SYSCLK from FRC over
//   FRCDIV, the system PLL (FRC or POSC times PLLMULT over PLLODIV), POSC,
//   SOSC or LPRC, from FOSCSEL at reset (Registers 8-1, 8-2, 23-5); PBCLK
//   is SYSCLK; CLKSTAT shows every enabled source ready.
//
// Not here, unlike pp-qemu: the UART frames on the pads (pp_wire) and the
// PPS hand-over of UART TX pins to the UART.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.UART;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The oscillator block the UARTs and timers take PBCLK from ("osc" on a
    // PIC32MX, "cru" on a PIC32MM)
    public interface IPP_Pic32mClock : IPeripheral
    {
        ulong PbclkHz { get; }
        event Action PbclkChanged;
    }

    // The configuration words: DEVCFG3 is the first word at @config
    public static class PP_Pic32mConfig
    {
        public static IPP_Pic32mClock Clock(Func<string, IPP_Pic32mClock> peer) =>
            peer("osc") ?? peer("cru");

        public static uint Devcfg(IMachine machine, long config, int n) =>
            machine.SystemBus.ReadDoubleWord((ulong)(config + 4 * (3 - n)));
    }

    // -- EVIC -------------------------------------------------------------------

    public class PP_Pic32mEvic : PP_BzBlock, IGPIOReceiver
    {
        // @vectors: "irq:vector,..." (the descriptor's interrupt table);
        // @config: the configuration words' address (DEVCFG3)
        public PP_Pic32mEvic(IMachine machine, string table, long size = 0x400,
            string vectors = "", int irqs = 0, long config = 0, int shadowSets = 1,
            bool intconVs = false)
            : base(machine, table, size)
        {
            this.intconVs = intconVs;
            this.irqs = Math.Min(irqs, MaxIrq);
            this.config = config;
            this.shadowSets = shadowSets;
            foreach(var pair in vectors.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var kv = pair.Split(':');
                var irq = int.Parse(kv[0]);
                if(irq < MaxIrq) vector[irq] = (byte)int.Parse(kv[1]);
            }
        }

        // Input @number: interrupt source (IRQ) @number at @value
        public void OnGPIO(int number, bool value)
        {
            if(number < 0 || number >= irqs) return;
            Link();
            var w = number / 32;
            var bit = 1u << (number % 32);
            var was = (level[w] & bit) != 0;
            level[w] = value ? level[w] | bit : level[w] & ~bit;
            var ifs = Find("IFS" + w);
            if(value && !was && ifs != null) Set(ifs, 0, Get(ifs, 0) | bit);
            Update();
        }

        public override void Reset()
        {
            base.Reset();
            for(var w = 0; w < level.Length; w++) level[w] = 0;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var t = Storage(r);
            // A persistent source sets its flag again while it is active
            if(t.Name.StartsWith("IFS") && int.TryParse(t.Name.Substring(3), out var w) && w < level.Length)
            {
                Set(t, 0, Get(t, 0) | level[w]);
            }
            Update();
        }

        protected override void ResetHold()
        {
            fsrssel = null;
        }

        protected override void ResetExit()
        {
            Update();
        }

        // The CPU's own sources: the core timer (IRQ 0), CS0 and CS1 (1, 2)
        private void Link()
        {
            if(linked) return;
            // (not there yet while the platform is being built)
            var cpu = Peer<PP_MipsCpu>("cpu");
            if(cpu == null) return;
            linked = true;
            this.cpu = cpu;
            cpu.CoreTimerChanged += v => OnGPIO(0, v);
            cpu.SoftwareInterruptChanged += (n, v) => OnGPIO(1 + n, v);
        }

        private void Update()
        {
            Link();
            uint bestIp = 0, bestIs = 0, bestVec = 0, srs;
            var intcon = V("INTCON");
            var mvec = (intcon & IntconMvec) != 0;
            for(var w = 0; w * 32 < irqs; w++)
            {
                var pend = V("IFS" + w) & V("IEC" + w);
                while(pend != 0)
                {
                    var bit = Ctz(pend);
                    pend &= pend - 1;
                    var irq = w * 32 + (int)bit;
                    if(irq >= irqs) continue;
                    var vec = vector[irq];
                    if(Find("IPC" + (vec / 4)) == null) continue;
                    var ipc = V("IPC" + (vec / 4)) >> (8 * (vec % 4));
                    uint ip = (ipc >> 2) & 7, isub = ipc & 3;
                    if(ip > bestIp || (ip != 0 && ip == bestIp && (isub > bestIs || (isub == bestIs && vec < bestVec))))
                    {
                        bestIp = ip;
                        bestIs = isub;
                        bestVec = vec;
                    }
                }
            }
            if(intconVs)
            {
                // PIC32MM: PRISS (SS0 in single-vector mode, PRInSS)
                var priss = V("PRISS");
                if(!mvec)
                {
                    bestVec = 0;
                    srs = priss & 1;
                }
                else
                {
                    srs = bestIp != 0 ? (priss >> (int)(4 * bestIp)) & 0xF : 0;
                }
            }
            else if(!mvec)
            {
                bestVec = 0;
                srs = (intcon & IntconSs0) != 0 ? 1u : 0u;
            }
            else
            {
                srs = bestIp != 0 && bestIp == Fsrssel() ? 1u : 0u;
            }
            if(shadowSets == 0) srs = 0;
            if(bestIp != 0) SetReg32("INTSTAT", bestVec | bestIp << 8);
            if(intconVs && mvec)
            {
                // the pack's linker script: EBase + 0x200 + vector * (VS << 3)
                var vs = (intcon >> 16) & 0x7F;
                cpu?.EicRequestOffset(bestIp, bestVec, 0x200 + bestVec * (vs << 3), srs);
            }
            else
            {
                cpu?.EicRequest(bestIp, bestVec, srs);
            }
        }

        // DS60001185H Register 28-4: FSRSSEL<2:0> is DEVCFG3<18:16>
        private uint Fsrssel()
        {
            if(fsrssel == null) fsrssel = (PP_Pic32mConfig.Devcfg(machine, config, 3) >> 16) & 7;
            return fsrssel.Value;
        }

        private const int MaxIrq = 256;
        private const uint IntconMvec = 1u << 12, IntconSs0 = 1u << 16;

        private readonly byte[] vector = new byte[MaxIrq];
        private readonly uint[] level = new uint[MaxIrq / 32];
        private readonly int irqs;
        private readonly long config;
        private readonly int shadowSets;
        private readonly bool intconVs;
        private PP_MipsCpu cpu;
        private bool linked;
        private uint? fsrssel;
    }

    // -- OSC --------------------------------------------------------------------

    public class PP_Pic32mOsc : PP_BzBlock, IPP_Pic32mClock
    {
        public PP_Pic32mOsc(IMachine machine, string table, long size = 0x400,
            long config = 0, long poscHz = 0, long soscHz = 0)
            : base(machine, table, size)
        {
            this.config = config;
            this.poscHz = (ulong)poscHz;
            this.soscHz = (ulong)soscHz;
        }

        // SYSCLK and PBCLK now (Hz)
        public ulong SysclkHz
        {
            get
            {
                Load();
                return sysclk;
            }
        }

        public ulong PbclkHz
        {
            get
            {
                Load();
                return pbclk;
            }
        }

        // The models whose clock is PBCLK (the timers): told at each change
        public event Action PbclkChanged;

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(!loaded)
            {
                Load();
                return Get(Storage(r), idx);
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            Load();
            if(Storage(r).Name != "OSCCON") return;
            var v = V("OSCCON");
            if((v & Oswen) != 0)
            {
                // The switch to NOSC completes at once
                v = (v & ~(7u << 12)) | (((v >> 8) & 7) << 12);
                SetReg32("OSCCON", v & ~Oswen);
            }
            Update();
        }

        protected override void ResetHold()
        {
            loaded = false;
        }

        // The reset value from the configuration words (Registers 8-1, 28-2
        // and 28-3): read once the image is there
        private void Load()
        {
            if(loaded) return;
            loaded = true;
            uint cfg1 = PP_Pic32mConfig.Devcfg(machine, config, 1);
            uint cfg2 = PP_Pic32mConfig.Devcfg(machine, config, 2);
            var fnosc = cfg1 & 7;
            uint v = fnosc << 12 | fnosc << 8;
            v |= ((cfg1 >> 12) & 3) << 19;
            v |= ((cfg2 >> 4) & 7) << 16;
            v |= ((cfg2 >> 16) & 7) << 27;
            v |= 1u << 24;                      // FRCDIV: FRC / 2
            if(((cfg1 >> 5) & 1) != 0) v |= Soscen;
            pllidiv = PllIdiv[cfg2 & 7];
            poscOff = ((cfg1 >> 8) & 3) == 3;
            SetReg32("OSCCON", v);
            Update();
        }

        private ulong Sysclk(uint osccon)
        {
            var posc = poscOff ? 0 : poscHz;
            ulong pll = 0;
            var cosc = (osccon >> 12) & 7;
            if(cosc == 1 || cosc == 3)
            {
                pll = (cosc == 1 ? FrcHz : posc) / pllidiv * PllMult[(osccon >> 16) & 7] /
                      Div256[(osccon >> 27) & 7];
            }
            switch(cosc)
            {
                case 0: return FrcHz;
                case 2: return posc;
                case 4: return (osccon & Soscen) != 0 ? soscHz : 0;
                case 5: return LprcHz;
                case 6: return FrcHz / 16;
                case 7: return FrcHz / Div256[(osccon >> 24) & 7];
                default: return pll;
            }
        }

        private void Update()
        {
            var osccon = V("OSCCON");
            var sys = Sysclk(osccon);
            if((osccon & Soscen) != 0 && soscHz != 0) osccon |= Soscrdy;
            else osccon &= ~Soscrdy;
            SetReg32("OSCCON", osccon | Slock | Pbdivrdy);
            var pb = sys >> (int)((osccon >> 19) & 3);
            var changed = sys != sysclk || pb != pbclk;
            sysclk = sys;
            pbclk = pb;
            if(!changed) return;
            var cpu = Peer<PP_MipsCpu>("cpu");
            if(cpu != null && sys != 0)
            {
                cpu.CountFrequency = sys / 2;
                cpu.PerformanceInMips = (uint)Math.Max(1, sys / 1000000);
            }
            PbclkChanged?.Invoke();
        }

        private static readonly uint[] PllIdiv = { 1, 2, 3, 4, 5, 6, 10, 12 };
        private static readonly uint[] PllMult = { 15, 16, 17, 18, 19, 20, 21, 24 };
        private static readonly uint[] Div256 = { 1, 2, 4, 8, 16, 32, 64, 256 };
        private const ulong FrcHz = 8000000, LprcHz = 31250;     // Figure 8-1
        private const uint Oswen = 1u << 0, Soscen = 1u << 1, Slock = 1u << 5;
        private const uint Pbdivrdy = 1u << 21, Soscrdy = 1u << 22;

        private readonly long config;
        private readonly ulong poscHz, soscHz;
        private uint pllidiv = 1;
        private bool poscOff, loaded;
        private ulong sysclk = FrcHz, pbclk = FrcHz / 8;
    }

    // -- PIC32MM CRU ------------------------------------------------------------

    public class PP_Pic32mmCru : PP_BzBlock, IPP_Pic32mClock
    {
        // @foscsel: the FOSCSEL configuration word's address (DS60001324B
        // Table 23-3: 0x1FC017D4)
        public PP_Pic32mmCru(IMachine machine, string table, long size = 0x400,
            long foscsel = 0, long poscHz = 0, long soscHz = 0)
            : base(machine, table, size)
        {
            this.foscsel = foscsel;
            this.poscHz = (ulong)poscHz;
            this.soscHz = (ulong)soscHz;
        }

        public ulong SysclkHz
        {
            get
            {
                Load();
                return sysclk;
            }
        }

        public ulong PbclkHz => SysclkHz;

        public event Action PbclkChanged;

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(!loaded)
            {
                Load();
                return Get(Storage(r), idx);
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            Load();
            var name = Storage(r).Name;
            if(name == "OSCCON")
            {
                var v = V("OSCCON");
                if((v & Oswen) != 0)
                {
                    // The switch to NOSC completes at once
                    v = (v & ~(7u << 12)) | (((v >> 8) & 7) << 12);
                    SetReg32("OSCCON", v & ~Oswen);
                }
            }
            Update();
        }

        protected override void ResetHold()
        {
            loaded = false;
        }

        // OSCCON and SPLLCON from FOSCSEL (Registers 8-1, 8-2, 23-5): read
        // once the image is there
        private void Load()
        {
            if(loaded) return;
            loaded = true;
            var cfg = machine.SystemBus.ReadDoubleWord((ulong)foscsel);
            var fnosc = cfg & 7;
            uint v = fnosc << 12 | fnosc << 8;
            if(((cfg >> 6) & 1) != 0) v |= Soscen;
            poscOff = ((cfg >> 8) & 3) == 3;
            SetReg32("OSCCON", v);
            // PLLMULT 3x, PLLODIV 1 (Register 8-2's reset), PLLICLK from PLLSRC
            SetReg32("SPLLCON", 1u << 16 | (((cfg >> 4) & 1) != 0 ? PllIclk : 0));
            Update();
        }

        private ulong Sysclk(uint osccon)
        {
            var frc = FrcHz / Div256[(osccon >> 24) & 7];
            switch((osccon >> 12) & 7)
            {
                case 1:
                {
                    var spll = V("SPLLCON");
                    ulong input = (spll & PllIclk) != 0 ? FrcHz : (poscOff ? 0 : poscHz);
                    return input * PllMult[(spll >> 16) & 7] / Div256[(spll >> 24) & 7];
                }
                case 2: return poscOff ? 0 : poscHz;
                case 4: return (osccon & Soscen) != 0 ? soscHz : 0;
                case 5: return LprcHz;
                default: return frc;
            }
        }

        private void Update()
        {
            var osccon = V("OSCCON");
            var sys = Sysclk(osccon);
            // CLKSTAT: every source that runs is ready at once
            uint stat = FrcRdy | SpdivRdy | LprcRdy;
            if(!poscOff && poscHz != 0) stat |= PoscRdy;
            if((osccon & Soscen) != 0 && soscHz != 0) stat |= SoscRdy;
            if(((osccon >> 12) & 7) == 1) stat |= SpllRdy;
            SetReg32("CLKSTAT", stat);
            var changed = sys != sysclk;
            sysclk = sys;
            if(!changed) return;
            var cpu = Peer<PP_MipsCpu>("cpu");
            if(cpu != null && sys != 0)
            {
                cpu.CountFrequency = sys / 2;
                cpu.PerformanceInMips = (uint)Math.Max(1, sys / 1000000);
            }
            PbclkChanged?.Invoke();
        }

        private static readonly uint[] PllMult = { 2, 3, 4, 6, 8, 12, 24, 24 };
        private static readonly uint[] Div256 = { 1, 2, 4, 8, 16, 32, 64, 256 };
        private const ulong FrcHz = 8000000, LprcHz = 32000;
        private const uint Oswen = 1u << 0, Soscen = 1u << 1, PllIclk = 1u << 7;
        private const uint SpllRdy = 1u << 7, LprcRdy = 1u << 5, SoscRdy = 1u << 4;
        private const uint PoscRdy = 1u << 2, SpdivRdy = 1u << 1, FrcRdy = 1u << 0;

        private readonly long foscsel;
        private readonly ulong poscHz, soscHz;
        private bool poscOff, loaded;
        private ulong sysclk = FrcHz;
    }

    // -- UART -------------------------------------------------------------------

    public class PP_Pic32mUart : PP_BzBlock, IUART
    {
        public PP_Pic32mUart(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
            txTimer = new VTimer(this, "uart-tx", _ => TxDone());
        }

        // -- IUART ---------------------------------------------------------------

        public event Action<byte> CharReceived;

        // A character from the host into the receive FIFO
        public void WriteChar(byte value)
        {
            var sta = V("UxSTA");
            if(!On() || (sta & StaUrxen) == 0) return;
            if(rxCount == Fifo)
            {
                SetReg32("UxSTA", sta | StaOerr);
            }
            else
            {
                rx[(rxHead + rxCount++) % Fifo] = value;
            }
            Update();
        }

        public uint BaudRate
        {
            get
            {
                var hz = PP_Pic32mConfig.Clock(Cached<IPP_Pic32mClock>)?.PbclkHz ?? 0;
                var div = ((V("UxMODE") & ModeBrgh) != 0 ? 4u : 16u) * ((V("UxBRG") & 0xFFFF) + 1);
                return (uint)(hz / div);
            }
        }

        public Bits StopBits => (V("UxMODE") & ModeStsel) != 0 ? Bits.Two : Bits.One;

        public Parity ParityBit
        {
            get
            {
                switch((V("UxMODE") >> 1) & 3)
                {
                    case 1: return Parity.Even;
                    case 2: return Parity.Odd;
                    default: return Parity.None;
                }
            }
        }

        // ---------------------------------------------------------------------------

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var name = Storage(r).Name;
            if(name == "UxSTA")
            {
                stored &= ~(StaUrxda | StaUtxbf | StaTrmt);
                stored |= StaRidle;
                if(txCount == Fifo) stored |= StaUtxbf;
                if(!tsrBusy && txCount == 0) stored |= StaTrmt;
                if(rxCount != 0) stored |= StaUrxda;
                return stored;
            }
            if(name == "UxRXREG")
            {
                uint v = rxCount != 0 ? rx[rxHead] : 0u;
                if(sideEffects && rxCount != 0)
                {
                    rxHead = (rxHead + 1) % Fifo;
                    rxCount--;
                    Update();
                }
                return v;
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var name = Storage(r).Name;
            if(name == "UxTXREG")
            {
                if(TxEnabled() && txCount < Fifo)
                {
                    txFifo[txCount++] = (ushort)(written & 0x1FF);
                    if(!tsrBusy) TxLoad();
                }
                // else: off (ignored) or full (UTXBF: the character is lost)
            }
            else if(name == "UxMODE" && !On())
            {
                // Turning the UART off empties its buffers (Register 20-1)
                rxCount = 0;
                TxAbort();
            }
            else if(name == "UxSTA" && !TxEnabled())
            {
                // UTXEN clear: pending transmission aborted, buffer reset
                TxAbort();
            }
            Update();
        }

        protected override void ResetHold()
        {
            rxHead = rxCount = 0;
            TxAbort();
        }

        protected override void ResetExit()
        {
            Update();
        }

        // Lines: 0 error, 1 receive, 2 transmit
        protected override uint IrqLines(int n)
        {
            var sta = V("UxSTA");
            var on = On();
            int need;
            switch((sta >> 6) & 3)          // URXISEL (Register 20-2)
            {
                case 1: need = Fifo / 2; break;
                case 2: need = Fifo * 3 / 4; break;
                default: need = 1; break;
            }
            bool tx;
            switch((sta >> 14) & 3)         // UTXISEL (Register 21-2)
            {
                case 0: tx = txCount < Fifo; break;
                case 1: tx = !tsrBusy && txCount == 0; break;
                case 2: tx = txCount == 0; break;
                default: tx = false; break;
            }
            uint lines = 0;
            if(on && (sta & (StaOerr | StaFerr | StaPerr)) != 0) lines |= 1;
            if(on && rxCount >= need) lines |= 2;
            if(on && (sta & StaUtxen) != 0 && tx) lines |= 4;
            return lines;
        }

        protected override bool IrqPending() => false;

        private bool On() => (V("UxMODE") & ModeOn) != 0;

        private bool TxEnabled() => On() && (V("UxSTA") & StaUtxen) != 0;

        private void Update() => UpdateIrq();

        // The frame's length in bits and its time (ns); 0 with no PBCLK
        private int Frame(out long ns)
        {
            ns = 0;
            var hz = PP_Pic32mConfig.Clock(Cached<IPP_Pic32mClock>)?.PbclkHz ?? 0;
            if(hz == 0) return 0;
            var mode = V("UxMODE");
            var pdsel = (mode >> 1) & 3;
            var n = 1 + (pdsel == 3 ? 9 : 8) + (pdsel == 1 || pdsel == 2 ? 1 : 0) +
                    ((mode & ModeStsel) != 0 ? 2 : 1);
            // Equations 21-1 and 21-2
            var bitNs = (double)((mode & ModeBrgh) != 0 ? 4 : 16) * ((V("UxBRG") & 0xFFFF) + 1) * 1e9 / hz;
            ns = (long)Math.Ceiling(bitNs * n);
            return n;
        }

        // The next character into the shift register
        private void TxLoad()
        {
            var c = txFifo[0];
            txCount--;
            Array.Copy(txFifo, 1, txFifo, 0, txCount);
            CharReceived?.Invoke((byte)c);
            if(Frame(out var ns) == 0)
            {
                tsrBusy = false;            // no clock: at once
                return;
            }
            tsrBusy = true;
            txTimer.Mod(NowNs() + ns);
        }

        private void TxDone()
        {
            tsrBusy = false;
            if(txCount != 0 && TxEnabled()) TxLoad();
            Update();
        }

        private void TxAbort()
        {
            txTimer?.Del();
            txCount = 0;
            tsrBusy = false;
        }

        private const int Fifo = 8;                 // DS60001185H 20.0
        private const uint ModeOn = 1u << 15, ModeBrgh = 1u << 3, ModeStsel = 1u << 0;
        private const uint StaUrxda = 1u << 0, StaOerr = 1u << 1, StaFerr = 1u << 2;
        private const uint StaPerr = 1u << 3, StaRidle = 1u << 4, StaTrmt = 1u << 8;
        private const uint StaUtxbf = 1u << 9, StaUtxen = 1u << 10, StaUrxen = 1u << 12;

        private readonly ushort[] rx = new ushort[Fifo];
        private readonly ushort[] txFifo = new ushort[Fifo];
        private readonly VTimer txTimer;
        private int rxHead, rxCount, txCount;
        private bool tsrBusy;
    }

    // -- TMR --------------------------------------------------------------------

    public class PP_Pic32mTmr : PP_BzBlock
    {
        // @typeA: Timer1 (TCKPS 1, 8, 64, 256)
        public PP_Pic32mTmr(IMachine machine, string table, long size = 0x400, bool typeA = false)
            : base(machine, table, size)
        {
            this.typeA = typeA;
            timer = new VTimer(this, "tmr", _ => Expire());
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            Subscribe();
            return Storage(r).Name == "TMR" ? Count() : stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            Subscribe();
            var t = Storage(r);
            if(t.Name == "TMR")
            {
                baseCount = Get(t, 0) & 0xFFFF;
                baseNs = NowNs();
            }
            else if(t.Name == "TxCON")
            {
                var now = Get(t, 0);
                var was = (oldValue & On) != 0 && (oldValue & (Tcs | Tgate)) == 0;
                if(!was)
                {
                    // A stopped timer keeps its count; it runs from now on
                    baseNs = NowNs();
                }
                else
                {
                    // The count it reached under the old setup
                    Set(t, 0, oldValue);
                    baseCount = Count();
                    Set(t, 0, now);
                    baseNs = NowNs();
                }
            }
            else if(t.Name == "PR")
            {
                // The count so far, under the new period from here on
                Set(t, 0, oldValue);
                baseCount = Count();
                baseNs = NowNs();
                Set(t, 0, written & t.Wmask);
            }
            SetReg32("TMR", baseCount);
            Schedule();
        }

        protected override void ResetHold()
        {
            timer?.Del();
            baseCount = 0;
            baseNs = NowNs();
        }

        protected override bool IrqPending() => false;

        private void Subscribe()
        {
            if(subscribed) return;
            var osc = PP_Pic32mConfig.Clock(Cached<IPP_Pic32mClock>);
            if(osc == null) return;
            subscribed = true;
            osc.PbclkChanged += () =>
            {
                // The count so far at the old rate, the new one from here
                baseCount = Count(lastHz);
                baseNs = NowNs();
                Schedule();
            };
        }

        private ulong Pbclk() => lastHz = PP_Pic32mConfig.Clock(Cached<IPP_Pic32mClock>)?.PbclkHz ?? 0;

        private uint Prescale(uint con)
        {
            return typeA ? TypeA[(con >> 4) & 3] : Div256[(con >> 4) & 7];
        }

        private bool Running(uint con, ulong hz) => (con & On) != 0 && (con & (Tcs | Tgate)) == 0 && hz != 0;

        private long TickNs(uint con, ulong hz) => Math.Max(1L, (long)(Prescale(con) * 1000000000UL / hz));

        private uint Count() => Count(Pbclk());

        // TMR now: it counts to PR, then starts again at 0
        private uint Count(ulong hz)
        {
            var con = V("TxCON");
            ulong pr = V("PR") & 0xFFFF;
            if(!Running(con, hz)) return baseCount;
            var ticks = (ulong)Math.Max(0, NowNs() - baseNs) / (ulong)TickNs(con, hz);
            if(baseCount > pr)
            {
                // Past PR it runs to 0xFFFF and wraps to 0 first
                var top = 0x10000UL - baseCount;
                if(ticks < top) return (uint)(baseCount + ticks);
                ticks -= top;
                return (uint)(ticks % (pr + 1));
            }
            return (uint)((baseCount + ticks) % (pr + 1));
        }

        private ulong Left()
        {
            ulong pr = V("PR") & 0xFFFF;
            return baseCount > pr ? 0x10000UL - baseCount + pr + 1 : pr + 1 - baseCount;
        }

        private void Schedule()
        {
            timer.Del();
            var con = V("TxCON");
            var hz = Pbclk();
            if(!Running(con, hz)) return;
            timer.Mod(baseNs + (long)Left() * TickNs(con, hz));
        }

        private void Expire()
        {
            var con = V("TxCON");
            var hz = Pbclk();
            if(!Running(con, hz)) return;
            // The period match: TMR starts again from 0
            baseNs += (long)Left() * TickNs(con, hz);
            baseCount = 0;
            IRQ.Set(true);
            IRQ.Set(false);
            Schedule();
        }

        private static readonly uint[] TypeA = { 1, 8, 64, 256 };
        private static readonly uint[] Div256 = { 1, 2, 4, 8, 16, 32, 64, 256 };
        private const uint On = 1u << 15, Tcs = 1u << 1, Tgate = 1u << 7;

        private readonly bool typeA;
        private readonly VTimer timer;
        private long baseNs;
        private uint baseCount;
        private ulong lastHz;
        private bool subscribed;
    }
}
