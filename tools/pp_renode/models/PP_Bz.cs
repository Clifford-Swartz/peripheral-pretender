//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The PIC32-style system blocks of the WBZ45x / PIC32CX-BZ2, WBZ35x /
// PIC32CX-BZ3 and PIC32WM-BZ6 for Renode: a port of pp-qemu's
// hw/misc/mchp_bz.c (DS70005504E chapters 6, 13, 18, 19; DS70005541E
// chapters 6, 17; data sheet 00005998). Their SAM peripherals (SERCOM, TC,
// TCC, EIC, EVSYS, RTC, FREQM) are the usual models; these are what stands
// between them and the pads and clocks. Every register of these blocks has
// its read and write hooks on (platform.py flags them in the tables, as
// pp-qemu's bz_sfr_realize() does), and each hook looks at the register a
// CLR/SET/INV shadow changed (Storage(r), pp-qemu's bz_target()).
//
// CFG: the system lock (SYSKEY) and the peripheral clock selection.
//   CFGCON0, 1, 2 and 4 load from the fuses the image brings (DEVCFGn at
//   @fuses + 0x10C..0x118); erased words leave the ATDF's reset values. The
//   image is loaded after the platform is built, so the fuses are read at
//   the first access from the CPU after each reset. CLDO is always ready.
// CRU: the clock tree (IPP_ClockTree). Oscillators are ready when asked for
//   and a clock switch takes no time. SYS_CLK is NOSC's source and is
//   SysTick's clock (the NVIC's Frequency); SPLL_CLK1 is the RFPLL over
//   SPLL1POSTDIV1 (BZ2 96 MHz over 1, 1.5 or n; BZ3 64 MHz, BZ6 128 MHz
//   over n). REFOn divide by 2 * (RODIV + ROTRIM / 512). The peripheral
//   channels are the nibbles of CFGPCLKGENn (BZ6: Table 18-4's channel of
//   each nibble). CLK_RTC_OSC follows CFGCON4.
// RCON: POR and BOR after power-on, SWR after a software reset (armed by
//   RSWRST.SWRST under the unlocked system lock, fired by a read of RSWRST
//   through a shadow), WDTO and DMTO after their timeouts. It keeps its
//   state across resets: its power-on state is the one it is built with.
// WDT, DMT: each resets the chip with its bit in RCON. WDT: 2^WDTPSR ms
//   (DEVCFG2, read when it starts), cleared by the key 0x5743 in WDTCON's top
//   half. DMT: 2^(DMTCNT + 8) SYS_CLK cycles, cleared by STEP1 0x40 then
//   STEP2 0x08; anything else is an event and a reset.
// GPIO: the PIC32 register view of a PORT (PP_Port, at an address no
//   firmware uses), which stays the pad layer for LEDs, buttons and the
//   bench: TRIS, LAT, ODC, ANSEL, CNPU and CNPD become its DIR, OUT and
//   PINCFG; a pin with a PPS output is muxed to function 0. Change
//   notification (both modes) on the pads' levels. Section 6.2: every pin
//   an input at reset, ANSEL 0xFFFF, so a pin with an analog function
//   (@analog) starts analog.
// PPS: Tables 6-2 to 6-10 (BZ2), 6-2 to 6-11 (BZ3), 7-2 to 7-14 (BZ6).
//   Outputs own their pins; nothing drives them on Renode yet (pp-qemu
//   drives TC and TCC waveform outputs through it). Inputs: EXTINT0-3 and
//   NMI follow their pin (numbered outputs 0-3 and 16, to the EIC).
// Radio (BLE, BTZBSYS): only the status clock start-up waits on.
// CMCC, PCHE: stored; CMCC SR.CSTS follows CTRL.CEN.
//
// Not here, as in pp-qemu: CFGLOCK, the bus permission groups, the FSCM,
// sleep modes, the WDT window and the DMT window. Not here, unlike pp-qemu:
// the VCOM routing (the board's console is its vcom SERCOM, whatever the
// PPS says), TC/TCC waveform outputs through the PPS.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.IRQControllers;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The blocks' common base: peers looked up once (firmware polls GPIO
    // PORT in tight loops; a lookup by name per access costs the run)
    public abstract class PP_BzBlock : PP_RegBlock
    {
        protected PP_BzBlock(IMachine machine, string table, long size)
            : base(machine, table, size)
        {
        }

        protected T Cached<T>(string name) where T : class, IPeripheral
        {
            if(!peers.TryGetValue(name, out var p) || p == null)
            {
                p = Peer<IPeripheral>(name);
                if(p != null) peers[name] = p;
            }
            return p as T;
        }

        // A register by name (these blocks have one view), 0 if none
        protected uint V(string name)
        {
            if(!regs.TryGetValue(name, out var r)) regs[name] = r = Find(name);
            return r == null ? 0 : Get(r, 0);
        }

        private readonly Dictionary<string, IPeripheral> peers = new Dictionary<string, IPeripheral>();
        private readonly Dictionary<string, Reg> regs = new Dictionary<string, Reg>();
    }

    // Stored and silent: PCHE, CMCC
    public class PP_BzSfr : PP_BzBlock
    {
        public PP_BzSfr(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            // CMCC SR.CSTS follows CTRL.CEN
            if(r.Name == "SR" && Name == "cmcc") return Value("CTRL") & 1;
            return stored;
        }
    }

    // -- CFG ------------------------------------------------------------------

    public class PP_BzCfg : PP_BzBlock, IBytePeripheral, IWordPeripheral, IDoubleWordPeripheral
    {
        public PP_BzCfg(IMachine machine, string table, long size = 0x400, long fuses = 0)
            : base(machine, table, size)
        {
            this.fuses = fuses;
        }

        // Every access from the CPU loads the fuses first, if a reset left
        // them to load (re-implemented: PP_RegBlock's are not virtual)
        public new byte ReadByte(long offset) { LoadFuses(); return base.ReadByte(offset); }
        public new ushort ReadWord(long offset) { LoadFuses(); return base.ReadWord(offset); }
        public new uint ReadDoubleWord(long offset) { LoadFuses(); return base.ReadDoubleWord(offset); }
        public new void WriteByte(long offset, byte value) { LoadFuses(); base.WriteByte(offset, value); }
        public new void WriteWord(long offset, ushort value) { LoadFuses(); base.WriteWord(offset, value); }
        public new void WriteDoubleWord(long offset, uint value) { LoadFuses(); base.WriteDoubleWord(offset, value); }

        public bool Unlocked => unlocked;

        // A register for the other blocks, with the fuses loaded
        public uint Con(string name)
        {
            LoadFuses();
            return Value(name);
        }

        public bool Has(string name) => Find(name) != null;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "SYSKEY") return unlocked ? 1u : 0u;
            if(r.Name == "MISCSTAT") return stored | CldoRdy;
            return stored;
        }

        // Section 19.1: any write while unlocked locks; the two keys unlock
        private void Syskey(uint val)
        {
            if(unlocked)
            {
                unlocked = false;
                keyState = 0;
            }
            else if(keyState == 1 && val == Key2)
            {
                unlocked = true;
                keyState = 0;
            }
            else
            {
                keyState = val == Key1 ? 1 : 0;
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var name = Storage(r).Name;
            if(name == "SYSKEY")
            {
                Syskey(written);
            }
            else if(name.StartsWith("CFGPCLKGEN", StringComparison.Ordinal) || name == "CFGCON4")
            {
                Cru?.Update();
            }
            else if(name == "CFGCON1")
            {
                Pps?.Update();
            }
        }

        protected override void ResetHold()
        {
            unlocked = false;
            keyState = 0;
            fusesPending = true;
        }

        // The (L) registers take the image's fuses: once the CPU runs, as
        // pp-qemu's reset_exit does after its loader
        private void LoadFuses()
        {
            if(!fusesPending || !machine.SystemBus.TryGetCurrentCPU(out _)) return;
            fusesPending = false;
            foreach(var f in FuseWords)
            {
                var r = Find(f.Item1);
                var fuse = machine.SystemBus.ReadDoubleWord((ulong)(fuses + f.Item2));
                if(r != null && fuse != uint.MaxValue)            // erased: nothing programmed
                {
                    Set(r, 0, fuse & r.Impl);
                }
            }
            Cru?.Update();
            Pps?.Update();
        }

        private static readonly Tuple<string, long>[] FuseWords =
        {
            Tuple.Create("CFGCON4", 0x10CL), Tuple.Create("CFGCON2", 0x110L),
            Tuple.Create("CFGCON1", 0x114L), Tuple.Create("CFGCON0", 0x118L),
        };

        private PP_BzCru Cru => Cached<PP_BzCru>("cru");
        private PP_BzPps Pps => Cached<PP_BzPps>("pps");

        private const uint Key1 = 0xAA996655, Key2 = 0x556699AA;
        private const uint CldoRdy = 1u << 9;

        private readonly long fuses;
        private int keyState;
        private bool unlocked, fusesPending;
    }

    // -- CRU ------------------------------------------------------------------

    public class PP_BzCru : PP_BzBlock, IPP_ClockTree
    {
        public PP_BzCru(IMachine machine, string table, long size = 0x400,
            long xoscHz = 0, long xosc32kHz = 0)
            : base(machine, table, size)
        {
            this.xoscHz = (ulong)xoscHz;
            this.xosc32kHz = (ulong)xosc32kHz;
        }

        // -- IPP_ClockTree -------------------------------------------------------

        public ulong ChannelPeriod(int channel)
        {
            if(channel < 0 || Cfg == null) return 0;
            var sys = SysHz();
            var bz6 = Find("EPLLCON") != null;
            for(var i = 0; i < Pch; i++)
            {
                if((bz6 ? Bz6Pch[i] : i) != channel) continue;
                var gen = Cfg.Con($"CFGPCLKGEN{i / 8 + 1}");
                return PeriodFromHz(PchHz((gen >> ((i % 8) * 4)) & 0xF, sys));
            }
            return 0;
        }

        public ulong RtcPeriod() => Cfg == null ? 0 : PeriodFromHz(RtcHz());

        // A GCLK generator's period, for models that ask a clock tree for one
        // (e5x's IPP_ClockTree: generator 0 is the CPU's clock): SYS_CLK for
        // 0; no other generators here
        public ulong GeneratorPeriod(int n) => n == 0 ? PeriodFromHz(SysHz()) : 0;

        public void Subscribe(IPP_ClockUser user)
        {
            if(!users.Contains(user)) users.Add(user);
        }

        public void ClockChanged()
        {
            if(notifying) return;
            notifying = true;
            try
            {
                foreach(var u in users.ToArray()) u.OnClocksChanged();
            }
            finally
            {
                notifying = false;
            }
        }

        // SYS_CLK: NOSC's source once switched (COSC)
        public ulong SysHz() => Source((Value("OSCCON") >> 12) & 0xF, 0);

        public static ulong PeriodFromHz(ulong hz) => hz == 0 ? 0 : (1000000000UL << 32) / hz;

        private static ulong MulDiv(ulong a, ulong b, ulong c) =>
            c == 0 ? 0 : (ulong)((UInt128)a * b / c);

        // Table 13-2: the clock of ROSEL or NOSC value @sel; @sys for ROSEL
        private ulong Source(uint sel, ulong sys)
        {
            var osccon = Value("OSCCON");
            var postdiv = (Value("SPLLCON") >> 8) & 0xFF;
            var rfpll = Find("EPLLCON") != null ? Bz6RfpllHz : Bz3RfpllHz;
            var frcdiv = (int)((osccon >> 24) & 7);
            var bz3 = Cfg != null && Cfg.Has("CFGPCLKGEN4");
            switch(sel)
            {
                case 0: return FrcHz >> (frcdiv == 7 ? 8 : frcdiv);
                case 1:
                    return bz3 ? rfpll / Math.Max(postdiv, 1) :
                           postdiv == 1 ? Bz2RfpllHz * 2 / 3 :
                           Bz2RfpllHz / Math.Max(postdiv, 1);
                case 2: return xoscHz;
                case 3: return xosc32kHz;              // "provided to CRU ... on request"
                case 4: return LprcHz;
                case 5: return bz3 ? rfpll : Bz2RfpllHz;
                case 6:                                 // PB1_CLK: PBxDIV is stored only
                case 7: return sys;
                default: return 0;                      // REFI pin
            }
        }

        // CLK_RTC_OSC from CFGCON4: VBKP_1KCSEL, VBKP_32KCSEL, VBKP_DIVSEL
        private ulong RtcHz()
        {
            var con4 = Cfg.Con("CFGCON4");
            ulong hz = ((con4 >> 12) & 3) == 2 ? LpclkHz : LprcHz;
            if(((con4 >> 11) & 1) == 0) return hz;
            return ((con4 >> 14) & 1) != 0 ? MulDiv(hz, 4, 125) : hz / 32;
        }

        // REFO@n (1..6): section 13.14
        private ulong Refo(int n, ulong sys)
        {
            var refo = Value($"REFO{n}CON");
            if((refo & RefoOn) == 0) return 0;
            var hz = Source(refo & 0xF, sys);
            ulong rodiv = (refo >> 16) & 0x7FFF;
            if(rodiv != 0)
            {
                hz = MulDiv(hz, 512, 2 * (rodiv * 512 + ((Value($"REFO{n}TRIM") >> 23) & 0x1FF)));
            }
            return hz;
        }

        // A nibble of CFGPCLKGENn: enabled (bit 3), none, REFO1-6 or LPCLK
        private ulong PchHz(uint nibble, ulong sys)
        {
            var sel = (int)(nibble & 7);
            if((nibble & 8) == 0 || sel == 0) return 0;
            return sel == 7 ? LpclkHz : Refo(sel, sys);
        }

        // The clocks changed: SysTick's rate, and every clock's users
        public void Update()
        {
            if(updating || Cfg == null) return;
            updating = true;
            try
            {
                var sys = SysHz();
                if(sys != 0 && Cached<IPeripheral>("nvic") is NVIC nvic && nvic.Frequency != sys)
                {
                    nvic.Frequency = sys;
                }
                ClockChanged();
            }
            finally
            {
                updating = false;
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var name = Storage(r).Name;
            if(name == "CLKSTAT") return ClkstatReady;
            if(IsPbDiv(name)) return stored | PbDivRdy;
            if(IsRefoCon(name)) return (stored & RefoOn) != 0 ? stored | RefoActive : stored;
            return stored;
        }

        private static bool IsPbDiv(string name) =>
            name.StartsWith("PB", StringComparison.Ordinal) && name.EndsWith("DIV", StringComparison.Ordinal);

        private static bool IsRefoCon(string name) =>
            name.StartsWith("REFO", StringComparison.Ordinal) && name.EndsWith("CON", StringComparison.Ordinal);

        // What the system lock guards (section 13.17, OSCCON.CLKLOCK)
        private static bool Locked(string name) =>
            name == "OSCCON" || name == "OSCTUN" || name == "SPLLCON" || IsPbDiv(name);

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var target = Storage(r);
            var v = Get(target, idx);
            if(Locked(target.Name) && (Cfg == null || !Cfg.Unlocked))
            {
                // A write under the system lock is ignored
                Set(target, idx, oldValue);
                return;
            }
            if(target.Name == "OSCCON")
            {
                if((oldValue & ClkLock) != 0)
                {
                    v = (v & ~(0xFu << 8 | OsWen)) | (oldValue & (0xFu << 8));
                }
                if((v & OsWen) != 0)
                {
                    // The switch is instant: COSC takes NOSC, OSWEN clears
                    v = (v & ~OsWen & ~(0xFu << 12)) | (((v >> 8) & 0xF) << 12);
                }
                Set(target, idx, v);
            }
            else if(IsRefoCon(target.Name))
            {
                Set(target, idx, v & ~RefoDivSwen);
            }
            Update();
        }

        // Out of reset the CPU runs on the FRC, whatever NOSC says
        protected override void ResetHold()
        {
            var r = Find("OSCCON");
            if(r != null) Set(r, 0, Get(r, 0) & ~(0xFu << 12));
        }

        protected override void ResetExit() => Update();

        private PP_BzCfg Cfg => Cached<PP_BzCfg>("cfg");

        private const int Pch = 32;
        private const ulong FrcHz = 8000000, LprcHz = 32000, LpclkHz = 32768;
        private const ulong Bz2RfpllHz = 96000000, Bz3RfpllHz = 64000000, Bz6RfpllHz = 128000000;
        private const uint OsWen = 1u << 0, ClkLock = 1u << 7;
        private const uint RefoOn = 1u << 15, RefoActive = 1u << 8, RefoDivSwen = 1u << 9;
        private const uint PbDivRdy = 1u << 11;
        private const uint ClkstatReady = 0x0000022F;      // FRC, SPLL1, POSC, SOSC, LPRC, SPLL3

        // BZ6: the channel of Table 18-4 each nibble of CFGPCLKGENn gives
        private static readonly int[] Bz6Pch =
        {
            0, 2, 1, 4, 3, 25, 5, 27,           // EIC, FREQM REF, MSR, SERCOM0-2,
                                                // SERCOM6, TCC1-2, SERCOM3-5, trace
            12, 13, 14, 15, 16, 17, 18, 19,     // EVSYS 0-7
            20, 21, 22, 23, 26, 24, 30, 31,     // EVSYS 8-11, AC, TCC0, ETH, CVD
            6, 7, 8, 9, 10, 11, 28, 29,         // TC0, 1, 2-3, 4-5, 6-7, 8-9, CAN
        };

        private readonly ulong xoscHz, xosc32kHz;
        private readonly List<IPP_ClockUser> users = new List<IPP_ClockUser>();
        private bool updating, notifying;
    }

    // -- RCON -----------------------------------------------------------------

    public class PP_BzRcon : PP_BzBlock
    {
        public PP_BzRcon(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        // The cause survives the reset it reports: the state it is built
        // with is the power-on one, and no reset touches it
        public override void Reset()
        {
        }

        // A watchdog's timeout: its bit, then the reset
        public void Timeout(uint cause)
        {
            SetReg32("RCON", Value("RCON") | cause);
            machine.RequestReset();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var target = Storage(r);
            if(sideEffects && armed && target.Name == "RSWRST")
            {
                armed = false;
                Set(target, idx, 0);
                Timeout(Swr);
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var target = Storage(r);
            if(target.Name != "RSWRST") return;
            var cfg = Cached<PP_BzCfg>("cfg");
            if(cfg == null || !cfg.Unlocked)
            {
                Set(target, idx, oldValue);
                return;
            }
            armed = (Get(target, idx) & 1) != 0;
        }

        public const uint Wdto = 1u << 4, Dmto = 1u << 5, Swr = 1u << 6;

        private bool armed;
    }

    // -- WDT, DMT -------------------------------------------------------------

    public abstract class PP_BzWatch : PP_BzBlock
    {
        protected PP_BzWatch(IMachine machine, string table, long size, long fuses, uint cause)
            : base(machine, table, size)
        {
            devcfg2 = fuses + 0x110;
            this.cause = cause;
            timer = new VTimer(this, cause == PP_BzRcon.Wdto ? "wdt" : "dmt", _ => Due());
        }

        // The fuse word, read once after each reset (the image's: nothing
        // here programs flash)
        protected uint Devcfg2()
        {
            if(fuse == null) fuse = machine.SystemBus.ReadDoubleWord((ulong)devcfg2);
            return fuse.Value;
        }

        private uint? fuse;

        protected ulong DmtCycles() => 1UL << (int)(Math.Min((Devcfg2() >> 26) & 0x1F, 23) + 8);

        protected ulong SysHz()
        {
            var hz = Cached<PP_BzCru>("cru")?.SysHz() ?? 0;
            return hz != 0 ? hz : 1;
        }

        private long PeriodNs()
        {
            if(cause == PP_BzRcon.Wdto)
            {
                return (1L << (int)Math.Min((Devcfg2() >> 16) & 0x1F, 20)) * 1000000L;
            }
            return (long)((UInt128)DmtCycles() * 1000000000UL / SysHz());
        }

        // (Re)start the count. Firmware clears in tight loops: the timer
        // stays where it is and, when it comes, moves on to the latest
        // deadline if a clear came since (Renode's clock entries are dear)
        protected void Start()
        {
            started = NowNs();
            deadline = started + PeriodNs();
            if(!timer.Armed || timer.At > deadline) timer.Mod(deadline);
        }

        protected bool Running => timer.Armed;

        private void Due()
        {
            if(NowNs() < deadline)
            {
                timer.Mod(deadline);
                return;
            }
            Fire();
        }

        protected void Fire()
        {
            timer.Del();
            Cached<PP_BzRcon>("rcon")?.Timeout(cause);
        }

        protected override void ResetHold()
        {
            timer?.Del();
            step1 = false;
            fuse = null;
        }

        protected readonly VTimer timer;
        protected long started, deadline;
        protected bool step1;               // DMT: STEP1 taken
        private readonly long devcfg2;
        private readonly uint cause;
    }

    public class PP_BzWdt : PP_BzWatch
    {
        public PP_BzWdt(IMachine machine, string table, long size = 0x400, long fuses = 0)
            : base(machine, table, size, fuses, PP_BzRcon.Wdto)
        {
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var target = Storage(r);
            var con = Get(target, idx);
            // The key acts and is gone; it never reads back
            Set(target, idx, con & 0xFFFF);
            if((con & On) == 0)
            {
                timer.Del();
            }
            else if(!timer.Armed || con >> 16 == ClrKey)
            {
                Start();
            }
        }

        private const uint On = 1u << 15, ClrKey = 0x5743;
    }

    public class PP_BzDmt : PP_BzWatch
    {
        public PP_BzDmt(IMachine machine, string table, long size = 0x400, long fuses = 0)
            : base(machine, table, size, fuses, PP_BzRcon.Dmto)
        {
        }

        private void Bad(uint flag)
        {
            SetReg32("DMTSTAT", Value("DMTSTAT") | flag | StatEvent);
            Fire();
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var target = Storage(r);
            var value = Get(target, idx);
            switch(target.Name)
            {
                case "DMTCON":
                    if(timer.Armed)
                    {
                        Set(target, idx, value | On);       // once on, on until a reset
                    }
                    else if((value & On) != 0)
                    {
                        Start();
                    }
                    break;
                case "DMTPRECLR":
                    Set(target, idx, 0);
                    if(timer.Armed)
                    {
                        step1 = value >> 8 == Step1;
                        if(!step1) Bad(StatBad1);
                    }
                    break;
                case "DMTCLR":
                    Set(target, idx, 0);
                    if(timer.Armed)
                    {
                        if(step1 && value == Step2)
                        {
                            step1 = false;
                            Start();
                        }
                        else
                        {
                            Bad(StatBad2);
                        }
                    }
                    break;
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var name = Storage(r).Name;
            if(name == "DMTSTAT") return stored | StatWinopn;
            if(name == "DMTPSCNT") return (uint)Math.Min(DmtCycles(), uint.MaxValue);
            if(name == "DMTCNT" && timer.Armed)
            {
                return (uint)((UInt128)(ulong)(NowNs() - started) * SysHz() / 1000000000UL);
            }
            return stored;
        }

        private const uint On = 1u << 15, Step1 = 0x40, Step2 = 0x08;
        private const uint StatWinopn = 1u << 0, StatEvent = 1u << 5;
        private const uint StatBad2 = 1u << 6, StatBad1 = 1u << 7;
    }

    // -- GPIO -----------------------------------------------------------------

    public class PP_BzGpio : PP_BzBlock
    {
        public PP_BzGpio(IMachine machine, string table, long size = 0x400, int group = 0,
            long analog = 0)
            : base(machine, table, size)
        {
            this.group = group;
            this.analog = (uint)analog;
        }

        // Pins with a PPS output (PP_BzPps): muxed to function 0
        public void SetPpsMask(uint mask)
        {
            if(mask == ppsMask) return;
            ppsMask = mask;
            Sync();
        }

        // Port @group's register at @reg, as pp-qemu writes the PORT's file
        private void PortWrite(int reg, uint val, int size)
        {
            var port = Cached<IPeripheral>("port");
            long at = group * PortStride + reg;
            if(size == 1) (port as IBytePeripheral)?.WriteByte(at, (byte)val);
            else (port as IDoubleWordPeripheral)?.WriteDoubleWord(at, val);
        }

        // What TRIS, LAT and the rest ask of the pads
        private void Sync()
        {
            if(Cached<IPeripheral>("port") == null) return;
            dirty = false;
            Cached<PP_BzPps>("pps")?.Watch();
            uint tris = V("TRIS"), lat = V("LAT"), odc = V("ODC");
            uint ansel = V("ANSEL") & analog;
            uint cnpu = V("CNPU"), cnpd = V("CNPD");
            // OUT first: a pin turned to output must not glitch from its pull.
            // What the PORT already has is not written again (the PORT's
            // state is all this block's: a reset invalidates what it had)
            var outv = (lat & ~tris) | (cnpu & tris);
            var dir = ~tris & ~(odc & lat);
            if(outv != lastOut || !portKnown) PortWrite(PortOut, outv, 4);
            if(dir != lastDir || !portKnown) PortWrite(PortDir, dir, 4);
            lastOut = outv;
            lastDir = dir;
            portKnown = true;
            for(var pin = 0; pin < Pins; pin++)
            {
                var bit = 1u << pin;
                uint cfg = ((ansel & bit) != 0 ? 0 : PincfgInen) |
                           (((cnpu | cnpd) & tris & bit) != 0 ? PincfgPullen : 0) |
                           ((ppsMask & bit) != 0 ? PincfgPmuxen : 0);
                if(cfg != pincfg[pin])
                {
                    pincfg[pin] = cfg;
                    PortWrite(PortPincfg + pin, cfg, 1);
                }
            }
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(dirty) Sync();
            var port = Cached<IPeripheral>("port") as IDoubleWordPeripheral;
            if(Storage(r).Name != "PORT" || port == null) return stored;
            stored = port.ReadDoubleWord(group * PortStride + PortIn);
            if(sideEffects)
            {
                // Reading PORT ends a mismatch (section 6.2.5)
                var st = Find("CNSTAT");
                if(st != null && (V("CNCON") & CnEdge) == 0) Set(st, 0, 0);
            }
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var target = Storage(r);
            if(target.Name == "PORT")
            {
                // A write to PORT is a write to LAT
                SetReg32("LAT", Get(target, idx));
            }
            UpdateIrq();
            Sync();
        }

        protected override bool IrqPending()
        {
            var con = V("CNCON");
            if((con & CnOn) == 0) return false;
            return (con & CnEdge) != 0 ? V("CNF") != 0 : (V("CNSTAT") & V("CNEN")) != 0;
        }

        // Change notification: pad @pin of this group is at @level now
        public void Pad(int pin, bool level)
        {
            uint bit = 1u << pin, con = V("CNCON");
            var changed = ((pads & bit) != 0) != level;
            pads = level ? pads | bit : pads & ~bit;
            if(!changed || (con & CnOn) == 0) return;
            if((con & CnEdge) != 0)
            {
                if((V(level ? "CNEN" : "CNNE") & bit) != 0) SetIf("CNF", V("CNF") | bit);
            }
            else if((V("CNEN") & bit) != 0)
            {
                SetIf("CNSTAT", V("CNSTAT") | bit);
            }
            UpdateIrq();
        }

        private void SetIf(string name, uint value)
        {
            var r = Find(name);
            if(r != null) Set(r, 0, value);
        }

        protected override void ResetHold()
        {
            ppsMask = 0;
            // Unknown: the PORT may reset after this; the first access syncs
            for(var i = 0; i < Pins; i++) pincfg[i] = uint.MaxValue;
            dirty = true;
            portKnown = false;
            var tris = Find("TRIS");
            var ansel = Find("ANSEL");
            if(tris != null) Set(tris, 0, tris.Impl);
            if(ansel != null) Set(ansel, 0, 0xFFFF & ansel.Impl);
        }

        private const int Pins = 32;
        private const long PortStride = 0x80;
        private const int PortDir = 0x00, PortOut = 0x10, PortIn = 0x20, PortPincfg = 0x40;
        private const uint PincfgPmuxen = 1u << 0, PincfgInen = 1u << 1, PincfgPullen = 1u << 2;
        private const uint CnOn = 1u << 15, CnEdge = 1u << 11;

        private readonly uint[] pincfg = new uint[Pins];
        private readonly int group;
        private readonly uint analog;
        private uint ppsMask, pads, lastOut, lastDir;
        private bool dirty = true, portKnown;
    }

    // -- PPS ------------------------------------------------------------------

    public class PP_BzPps : PP_BzBlock, INumberedGPIOOutput
    {
        public PP_BzPps(IMachine machine, string table, long size = 0x400,
            string family = "bz2", int groups = 2)
            : base(machine, table, size)
        {
            tables = family == "bz6" ? Bz6 : family == "bz3" ? Bz3 : Bz2;
            this.groups = groups;
            var outs = new Dictionary<int, IGPIO>();
            for(var i = 0; i < Outputs; i++) outs[i] = new GPIO();
            Connections = outs;
            levels = new bool[groups * GroupPins];
            inPin = new int[tables.Inputs.Length];
        }

        // EXTINT0-3 (0-3) and NMI (16), to the EIC's inputs of those numbers
        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        // The pads' levels, once the PORT is there: change notification,
        // EXTINT and NMI (pp-qemu's mchp_bz_pps_connect_eic())
        public void Watch()
        {
            if(watched || !(Cached<IPeripheral>("port") is IPP_Port port)) return;
            watched = true;
            for(var pin = 0; pin < groups * GroupPins; pin++)
            {
                if(pin % GroupPins >= 16) continue;
                var p = pin;
                port.WatchLevel(p, level => OnPad(p, level));
            }
        }

        private void OnPad(int pin, bool level)
        {
            levels[pin] = level;
            Cached<PP_BzGpio>(GpioName(pin / GroupPins))?.Pad(pin % GroupPins, level);
            UpdateInputs();
        }

        private static string GpioName(int g) => "gpio" + (char)('a' + g);

        // The pin an input function reads, or -1
        private int InputPin(int func)
        {
            for(var i = 0; i < tables.Inputs.Length; i++)
            {
                if(tables.Inputs[i].Func == func) return inPin[i];
            }
            return -1;
        }

        private void UpdateInputs()
        {
            for(var n = 0; n < 4; n++)
            {
                var pin = InputPin(FExt + n);
                Connections[n].Set(pin >= 0 && pin < levels.Length && levels[pin]);
            }
            var nmi = InputPin(FNmi);
            Connections[NmiOutput].Set(nmi >= 0 && nmi < levels.Length && levels[nmi]);
        }

        // The output registers: RPxnGgR, by pin
        private List<Tuple<int, int, Reg>> OutRegs()
        {
            if(outRegs != null) return outRegs;
            outRegs = new List<Tuple<int, int, Reg>>();
            for(var g = 0; g < groups; g++)
            {
                for(var n = 0; n < GroupPins; n++)
                {
                    for(var gg = 1; gg <= 6; gg++)
                    {
                        var r = Find($"RP{(char)('A' + g)}{n}G{gg}R");
                        if(r != null && r.AliasOf < 0) outRegs.Add(Tuple.Create(g * GroupPins + n, gg, r));
                    }
                }
            }
            return outRegs;
        }

        public void Update()
        {
            Watch();
            var mask = new uint[groups];
            foreach(var o in OutRegs())
            {
                var v = (int)(Get(o.Item3, 0) & 0x3F);
                var table = o.Item2 - 1 < tables.Out.Length ? tables.Out[o.Item2 - 1] : new ushort[0];
                if(v < table.Length && table[v] != 0)
                {
                    mask[o.Item1 / GroupPins] |= 1u << (o.Item1 % GroupPins);
                }
            }
            for(var i = 0; i < tables.Inputs.Length; i++)
            {
                var input = tables.Inputs[i];
                var r = Find(input.Reg);
                var v = r == null ? 0 : (int)(Get(r, 0) & tables.InMask);
                var row = input.Group - 1 < tables.In.Length ? tables.In[input.Group - 1] : new short[0];
                inPin[i] = v < row.Length ? row[v] : 0;
            }
            for(var g = 0; g < groups; g++)
            {
                Cached<PP_BzGpio>(GpioName(g))?.SetPpsMask(mask[g]);
            }
            UpdateInputs();
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) => Update();

        protected override void ResetExit() => Update();

        private const int GroupPins = 32, Outputs = 17, NmiOutput = 16;
        private const int FExt = 0x400, FNmi = 0x4FF;

        private sealed class PpsInput
        {
            public PpsInput(string reg, int group, int func)
            {
                Reg = reg;
                Group = group;
                Func = func;
            }

            public readonly string Reg;
            public readonly int Group, Func;
        }

        // A family's tables: Out[output group][value] what it connects (0
        // off; SERCOM 0x1np, TCC 0x2nw, TC 0x3nw, another function 1), In[input
        // group][value] the pin (-1 none), the input registers it follows
        private sealed class PpsTables
        {
            public uint InMask;
            public ushort[][] Out;
            public short[][] In;
            public PpsInput[] Inputs;
        }

        // Converted from pp-qemu's bz2_pps, bz3_pps, bz6_pps
        private static readonly PpsTables Bz2 = new PpsTables
        {
            InMask = 0xF,
            Out = new[]
            {
                new ushort[] { 0x0, 0x103, 0x102, 0x101, 0x110, 0x112, 0x111, 0x120, 0x121, 0x130, 0x133, 0x200, 0x204, 0x202, 0x210, 0x214, 0x212, 0x220, 0x301, 0x1, 0x310, 0x320, 0x330, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x100, 0x103, 0x102, 0x111, 0x113, 0x112, 0x121, 0x122, 0x131, 0x130, 0x201, 0x205, 0x203, 0x211, 0x215, 0x213, 0x221, 0x301, 0x1, 0x311, 0x321, 0x331, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x101, 0x100, 0x103, 0x112, 0x110, 0x113, 0x122, 0x123, 0x132, 0x131, 0x202, 0x200, 0x204, 0x212, 0x210, 0x214, 0x220, 0x300, 0x1, 0x310, 0x320, 0x330, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x102, 0x101, 0x100, 0x113, 0x111, 0x110, 0x123, 0x120, 0x133, 0x132, 0x203, 0x201, 0x205, 0x213, 0x211, 0x215, 0x221, 0x300, 0x1, 0x311, 0x321, 0x331, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1 },
            },
            In = new[]
            {
                new short[] { -1, 3, 7, 11, 32, 36, 40, 44, 2, 6, 10, 14, 35, 39, 43, 9 },
                new short[] { -1, 4, 8, 12, 33, 37, 41, 45, 3, 7, 11, 32, 36, 40, 44, 0 },
                new short[] { -1, 5, 9, 13, 34, 38, 42, 0, 4, 8, 12, 33, 37, 41, 45, 1 },
                new short[] { -1, 6, 10, 14, 35, 39, 43, 1, 5, 9, 13, 34, 38, 42, 8, 2 },
            },
            Inputs = new[]
            {
                new PpsInput("EXTINT0R", 1, 0x400),
                new PpsInput("EXTINT1R", 2, 0x401),
                new PpsInput("EXTINT2R", 3, 0x402),
                new PpsInput("EXTINT3R", 4, 0x403),
                new PpsInput("NMIR", 4, 0x4FF),
                new PpsInput("SCOM0P3R", 1, 0x103),
                new PpsInput("SCOM1P2R", 1, 0x112),
                new PpsInput("SCOM2P1R", 1, 0x121),
                new PpsInput("SCOM3P0R", 1, 0x130),
                new PpsInput("SCOM0P0R", 2, 0x100),
                new PpsInput("SCOM1P3R", 2, 0x113),
                new PpsInput("SCOM2P2R", 2, 0x122),
                new PpsInput("SCOM3P1R", 2, 0x131),
                new PpsInput("SCOM0P1R", 3, 0x101),
                new PpsInput("SCOM1P0R", 3, 0x110),
                new PpsInput("SCOM2P3R", 3, 0x123),
                new PpsInput("SCOM3P2R", 3, 0x132),
                new PpsInput("SCOM0P2R", 4, 0x102),
                new PpsInput("SCOM1P1R", 4, 0x111),
                new PpsInput("SCOM2P0R", 4, 0x120),
                new PpsInput("SCOM3P3R", 4, 0x133),
            },
        };

        private static readonly PpsTables Bz3 = new PpsTables
        {
            InMask = 0xF,
            Out = new[]
            {
                new ushort[] { 0x0, 0x101, 0x111, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x100, 0x103, 0x102, 0x0, 0x113, 0x112, 0x201, 0x205, 0x203, 0x211, 0x215, 0x213, 0x221, 0x0, 0x301, 0x311, 0x321, 0x331, 0x341, 0x351, 0x361, 0x371, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x0, 0x100, 0x103, 0x112, 0x0, 0x113, 0x202, 0x200, 0x204, 0x212, 0x210, 0x214, 0x220, 0x0, 0x300, 0x310, 0x320, 0x330, 0x340, 0x350, 0x360, 0x370, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x102, 0x0, 0x100, 0x113, 0x0, 0x110, 0x203, 0x201, 0x205, 0x213, 0x211, 0x215, 0x221, 0x0, 0x300, 0x311, 0x321, 0x331, 0x341, 0x351, 0x361, 0x371, 0x1, 0x1, 0x1, 0x1, 0x1 },
            },
            In = new[]
            {
                new short[] { -1, 3, 7, 11, 32, 36, 40, 44, 2, 6, 10, 14, 35, 39, 43, 9 },
                new short[] { -1, 4, 8, 12, 33, 37, 41, 45, 3, 7, 11, 32, 36, 40, 44, 0 },
                new short[] { -1, 5, 9, 13, 34, 38, 42, 0, 4, 8, 12, 33, 37, 41, 45, 1 },
                new short[] { -1, 6, 10, 14, 35, 39, 43, 1, 5, 9, 13, 34, 38, 42, 8, 2 },
                new short[] { -1, 3, 5, 6, 7, 37, 38, 40, 41, -1, -1, -1, -1, -1, -1, -1 },
            },
            Inputs = new[]
            {
                new PpsInput("EXTINT0R", 1, 0x400),
                new PpsInput("EXTINT1R", 2, 0x401),
                new PpsInput("EXTINT2R", 3, 0x402),
                new PpsInput("EXTINT3R", 4, 0x403),
                new PpsInput("NMIR", 4, 0x4FF),
                new PpsInput("SCOM0P3R", 1, 0x103),
                new PpsInput("SCOM1P2R", 1, 0x112),
                new PpsInput("SCOM0P0R", 2, 0x100),
                new PpsInput("SCOM1P3R", 2, 0x113),
                new PpsInput("SCOM1P0R", 3, 0x110),
                new PpsInput("SCOM0P2R", 4, 0x102),
                new PpsInput("SCOM0P1R", 5, 0x101),
                new PpsInput("SCOM1P1R", 5, 0x111),
            },
        };

        private static readonly PpsTables Bz6 = new PpsTables
        {
            InMask = 0x1F,
            Out = new[]
            {
                new ushort[] { 0x0, 0x103, 0x102, 0x110, 0x112, 0x123, 0x122, 0x130, 0x132, 0x143, 0x142, 0x150, 0x152, 0x200, 0x204, 0x210, 0x214, 0x220, 0x301, 0x310, 0x320, 0x330, 0x340, 0x350, 0x360, 0x370, 0x380, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x1, 0x100, 0x103, 0x102, 0x113, 0x112, 0x120, 0x123, 0x122, 0x133, 0x132, 0x140, 0x143, 0x142, 0x153, 0x152, 0x201, 0x205, 0x203, 0x211, 0x215, 0x213, 0x221, 0x301, 0x311, 0x321, 0x331, 0x341, 0x351, 0x361, 0x371, 0x381, 0x390, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x1, 0x100, 0x103, 0x112, 0x110, 0x113, 0x120, 0x123, 0x132, 0x130, 0x133, 0x140, 0x143, 0x152, 0x150, 0x153, 0x202, 0x200, 0x204, 0x212, 0x210, 0x214, 0x220, 0x300, 0x310, 0x320, 0x330, 0x340, 0x350, 0x360, 0x370, 0x380, 0x391, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x1, 0x102, 0x100, 0x113, 0x110, 0x122, 0x120, 0x133, 0x130, 0x0, 0x140, 0x153, 0x150, 0x203, 0x201, 0x205, 0x213, 0x211, 0x215, 0x221, 0x300, 0x311, 0x321, 0x331, 0x341, 0x351, 0x361, 0x371, 0x390, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x1, 0x113, 0x120, 0x204, 0x202, 0x201, 0x214, 0x212, 0x211, 0x381, 0x391, 0x1, 0x1, 0x1, 0x1, 0x1, 0x1 },
                new ushort[] { 0x0, 0x101, 0x111, 0x121, 0x131, 0x141, 0x151, 0x1, 0x1, 0x1, 0x1, 0x1 },
            },
            In = new[]
            {
                new short[] { -1, 0, 6, 11, 32, 38, 43, 64, 102, 128, 134, 33, 73, 99, 132, 3, 7, 36, 40, 44, 2, 10, 14, 35, 39, 9, -1, -1, -1, -1, -1, -1 },
                new short[] { -1, 1, 7, 12, 33, 39, 65, 71, 103, 129, 3, 34, 64, 100, 134, 4, 8, 44, 37, 41, 45, 32, 36, 40, 0, 11, -1, -1, -1, -1, -1, -1 },
                new short[] { -1, 2, 8, 13, 34, 40, 45, 72, 98, 130, 4, 35, 65, 102, 128, 5, 9, 38, 42, 0, 33, 37, 41, 1, 12, -1, -1, -1, -1, -1, -1, -1 },
                new short[] { -1, 3, 9, 14, 35, 73, 99, 131, 0, 36, 71, 103, 129, 6, 10, 39, 43, 1, 5, 13, 34, 38, 42, 8, 2, -1, -1, -1, -1, -1, -1, -1 },
                new short[] { -1, 4, 10, 36, 42, 100, 132, 1, 32, 72, 98, 130, 74, 75, 15, 46, 47, 96, 97, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1 },
                new short[] { -1, 5, 37, 41, 101, 133, 3, 6, 7, 38, 40, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1, -1 },
            },
            Inputs = new[]
            {
                new PpsInput("EXTINT0R", 1, 0x400),
                new PpsInput("SCOM0P3R", 1, 0x103),
                new PpsInput("SCOM1P2R", 1, 0x112),
                new PpsInput("SCOM2P3R", 1, 0x123),
                new PpsInput("SCOM3P2R", 1, 0x132),
                new PpsInput("SCOM4P3R", 1, 0x143),
                new PpsInput("SCOM5P2R", 1, 0x152),
                new PpsInput("EXTINT1R", 2, 0x401),
                new PpsInput("SCOM0P0R", 2, 0x100),
                new PpsInput("SCOM1P3R", 2, 0x113),
                new PpsInput("SCOM2P0R", 2, 0x120),
                new PpsInput("SCOM3P3R", 2, 0x133),
                new PpsInput("SCOM4P0R", 2, 0x140),
                new PpsInput("SCOM5P3R", 2, 0x153),
                new PpsInput("EXTINT2R", 3, 0x402),
                new PpsInput("SCOM1P0R", 3, 0x110),
                new PpsInput("SCOM3P0R", 3, 0x130),
                new PpsInput("SCOM5P0R", 3, 0x150),
                new PpsInput("EXTINT3R", 4, 0x403),
                new PpsInput("NMIR", 4, 0x4FF),
                new PpsInput("SCOM0P2R", 4, 0x102),
                new PpsInput("SCOM2P2R", 4, 0x122),
                new PpsInput("SCOM4P2R", 4, 0x142),
                new PpsInput("SCOM0P1R", 6, 0x101),
                new PpsInput("SCOM1P1R", 6, 0x111),
                new PpsInput("SCOM2P1R", 6, 0x121),
                new PpsInput("SCOM3P1R", 6, 0x131),
                new PpsInput("SCOM4P1R", 6, 0x141),
                new PpsInput("SCOM5P1R", 6, 0x151),
            },
        };

        private readonly PpsTables tables;
        private readonly int groups;
        private readonly bool[] levels;
        private readonly int[] inPin;
        private List<Tuple<int, int, Reg>> outRegs;
        private bool watched;
    }

    // -- DSU ------------------------------------------------------------------

    // pp-qemu's DSU (hw/misc/mchp_sysctrl.c) as the BZ parts have it
    // (keep-did: the table's DID is whole): CTRL.CRC computes the CRC32 of
    // ADDR, LENGTH (word-aligned) seeded by DATA, reversed polynomial
    // 0xEDB88320, not complemented, at once; memory nothing is mapped at
    // ends it with STATUSA.BERR and DONE. Chip erase is not modelled.
    public class PP_BzDsu : PP_BzBlock
    {
        public PP_BzDsu(IMachine machine, string table, long size = 0x2000)
            : base(machine, table, size)
        {
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Offset != 0) return;              // CTRL; SWRST is PP_RegBlock's
            if((written & Mask("CTRL", "CRC")) != 0) Crc32();
        }

        private void Crc32()
        {
            var crc = Value("DATA");
            ulong addr = Value("ADDR") & 0xFFFFFFFCu;
            var left = Value("LENGTH") & 0xFFFFFFFCu;
            uint status = Mask("STATUSA", "DONE");
            while(left != 0)
            {
                var n = (int)Math.Min(left, 256u);
                if(machine.SystemBus.WhatIsAt(addr) == null ||
                   machine.SystemBus.WhatIsAt(addr + (ulong)n - 1) == null)
                {
                    status |= Mask("STATUSA", "BERR");
                    break;
                }
                var buf = machine.SystemBus.ReadBytes(addr, n);
                for(var i = 0; i < n; i++)
                {
                    crc ^= buf[i];
                    for(var b = 0; b < 8; b++) crc = (crc & 1) != 0 ? crc >> 1 ^ 0xEDB88320 : crc >> 1;
                }
                addr += (ulong)n;
                left -= (uint)n;
            }
            SetReg32("DATA", crc);
            SetReg32("STATUSA", Value("STATUSA") | status);
        }
    }

    // -- the radio: the status clock start-up waits on -------------------------

    public class PP_BzRadio : PP_BzBlock
    {
        public PP_BzRadio(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "SUBSYS_STATUS_REG1") return stored | XtalReady | PllLock;
            return stored;
        }

        // BZ6: an RF register write (plib_clk.c) is done at once: the go bit clears
        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "RFPWRMGMT") Set(r, idx, Get(r, idx) & ~SpiGo);
        }

        private const uint XtalReady = 1u << 0, PllLock = 0x3;  // the mask plib_clk.c tests
        private const uint SpiGo = 1u << 20;
    }
}
