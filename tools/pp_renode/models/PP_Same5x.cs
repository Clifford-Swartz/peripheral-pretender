//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The SAM D5x/E5x system controllers for Renode: a port of pp-qemu's
// hw/misc/mchp_same5x.c (DS60001507 chapters GCLK, MCLK, OSCCTRL,
// OSC32KCTRL, SUPC, NVMCTRL, TRNG):
//
//   crystals -> OSCCTRL    (XOSC0, XOSC1, DFLL48M, FDPLL0, FDPLL1) --+
//               OSC32KCTRL (XOSC32K, OSCULP32K) ---------------------+->
//   GCLK generators (PP_Gclk, family "same5x") -> channels -> peripherals
//   GCLK generator 0 -> MCLK (/ CPUDIV) -> the CPU clock: SysTick
//
// As in pp-qemu, oscillators are ready as soon as they are enabled, the
// PLLs lock as soon as they have a reference and synchronization is
// instant. The DFLL48M gives 48 MHz in open loop and MUL times its
// reference in closed loop (USB clock recovery: open loop). Ready and lock
// flags rise on the status edges; a PLL losing its lock sets DPLLnLCKF.
//
// MCLK: CPUDIV takes powers of two up to 128 (another value is ignored),
// CKRDY sets again; the CPU clock (generator 0 / CPUDIV) is SysTick's
// (Renode's NVIC Frequency), as pp-qemu's armv7m cpuclk.
//
// SUPC U2407: no supply is modelled, so the regulators are ready at once.
//
// NVMCTRL U2409: READY at once, commands complete instantly. Writes to the
// flash and the user page load the 512-byte page buffer; EB erases a block
// of 16 pages, EP the user page, WP and WQW program (bits only clear), in
// manual or automatic mode (CTRLA.WMODE), PBC clears the buffer. As on
// PP_Nvmctrl, data accesses to the flash and the NVM rows go over the bus
// (a write hook loads the page buffer and leaves the array as it was) from
// the first command or ADDR write on; before it a write lands in the array
// (the image's configuration words in the user page). Not on Renode: bank
// swap, region locks, BOOTPROT, ECC, timing.
//
// SmartEEPROM (PP_SeeWindow5x at 0x44000000): plain storage that survives
// resets; its size comes from the SEESBLK and SEEPSZ fuses of the user
// page; outside it an access is ignored (pp-qemu: a bus error). It reads
// 0xFF when new. A write sets NVMCTRL's SEEWRC.
//
// TRNG U2242: DATARDY whenever enabled; each DATA read returns a new word.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.IRQControllers;
using Antmicro.Renode.Peripherals.Memory;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // OSCCTRL U2401
    public class PP_Oscctrl5x : PP_RegBlock, IPP_ClockSources
    {
        public PP_Oscctrl5x(IMachine machine, string table, long size = 0x400,
            bool clockSource = true, long xosc0Hz = 0, long xosc1Hz = 0,
            int dfllChannel = 0, int dpll0Channel = 1, int dpll1Channel = 2)
            : base(machine, table, size, -1, clockSource)
        {
            xtal = new[] { (ulong)xosc0Hz, (ulong)xosc1Hz };
            refChannel = new[] { dpll0Channel, dpll1Channel };
            this.dfllChannel = dfllChannel;
        }

        private const ulong DfllHz = 48000000;
        private const int Ndpll = 2, Nxosc = 2;

        private string Dpll(int n, string reg) => $"DPLL[{n}].{reg}";

        private uint F(string reg, string field) => Field(reg, field);

        private ulong XoscHz(int n) =>
            (Value("XOSCCTRL", n) & Mask("XOSCCTRL", "ENABLE")) != 0 ? xtal[n] : 0;

        private ulong ChannelHz(int ch)
        {
            var c = Clocks;
            return c == null || ch < 0 ? 0 : HzOf(c.ChannelPeriod(ch));
        }

        // A Clock period (2^-32 ns) as Hz
        public static ulong HzOf(ulong period) =>
            period == 0 ? 0 : (ulong)Math.Round(1e9 * 4294967296.0 / period);

        private ulong DfllHzNow()
        {
            if(F("DFLLCTRLA", "ENABLE") == 0) return 0;
            var mul = F("DFLLMUL", "MUL");
            if(F("DFLLCTRLB", "MODE") != 0 && F("DFLLCTRLB", "USBCRM") == 0 && mul != 0)
            {
                var refHz = ChannelHz(dfllChannel);
                if(refHz != 0) return refHz * mul;
            }
            return DfllHz;
        }

        private ulong DpllRefHz(int n)
        {
            var ctrlb = Dpll(n, "DPLLCTRLB");
            var div = Field(ctrlb, "DIV");
            switch(Field(ctrlb, "REFCLK"))
            {
                case 0: return ChannelHz(refChannel[n]);                   // GCLK
                case 1:                                                    // XOSC32
                    var o32 = Peer<IPP_ClockSources>("osc32kctrl");
                    return o32 == null ? 0 : o32.SourceHz("xosc32k");
                case 2: return XoscHz(0) / (2 * (div + 1));
                case 3: return XoscHz(1) / (2 * (div + 1));
                default: return 0;
            }
        }

        private bool DpllLocked(int n) =>
            Field(Dpll(n, "DPLLCTRLA"), "ENABLE") != 0 && DpllRefHz(n) != 0;

        // fDPLL = fREF * (LDR + 1 + LDRFRAC / 32)
        private ulong DpllHz(int n)
        {
            if(!DpllLocked(n)) return 0;
            var ratio = Dpll(n, "DPLLRATIO");
            var mul32 = 32UL * (Field(ratio, "LDR") + 1) + Field(ratio, "LDRFRAC");
            return DpllRefHz(n) * mul32 / 32;
        }

        public ulong SourceHz(string name)
        {
            if(depth > 2) return 0;             // a loop through a GCLK reference
            depth++;
            try
            {
                switch(name)
                {
                    case "xosc0": return XoscHz(0);
                    case "xosc1": return XoscHz(1);
                    case "dfll48m": return DfllHzNow();
                    case "dpll0": return DpllHz(0);
                    case "dpll1": return DpllHz(1);
                    default: return 0;
                }
            }
            finally
            {
                depth--;
            }
        }

        private uint Status()
        {
            uint status = 0;
            for(var n = 0; n < Nxosc; n++)
            {
                if(XoscHz(n) != 0) status |= Mask("STATUS", "XOSCRDY0") << n;
            }
            if(DfllHzNow() != 0)
            {
                status |= Mask("STATUS", "DFLLRDY");
                if(F("DFLLCTRLB", "MODE") != 0)
                {
                    status |= Mask("STATUS", "DFLLLCKF") | Mask("STATUS", "DFLLLCKC");
                }
            }
            for(var n = 0; n < Ndpll; n++)
            {
                if(DpllLocked(n)) status |= Mask("STATUS", "DPLL0LCKR") << (8 * n);
            }
            return status;
        }

        // Ready and lock flags rise on the status edges
        private void Compute()
        {
            if(computing) return;
            computing = true;
            try
            {
                var st = Status();
                var flags = st & ~status;
                for(var n = 0; n < Ndpll; n++)
                {
                    var lckr = Mask("STATUS", "DPLL0LCKR") << (8 * n);
                    if((status & ~st & lckr) != 0) flags |= lckr << 1;     // DPLLnLCKF
                }
                status = st;
                if(flags != 0) SetReg32("INTFLAG", Reg32("INTFLAG") | (flags & Find("INTFLAG").Impl));
                UpdateIrq();
            }
            finally
            {
                computing = false;
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "STATUS") return Status();
            for(var n = 0; n < Ndpll; n++)
            {
                if(r.Name == Dpll(n, "DPLLSTATUS"))
                {
                    return DpllLocked(n) ? Mask(r.Name, "LOCK") | Mask(r.Name, "CLKRDY") : 0;
                }
            }
            return 0;                           // DFLLSYNC, DPLLSYNCBUSY: instant
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) => Compute();

        protected override void OnClockChange() => Compute();

        // (the base constructor runs it before this one's fields are set:
        // the DFLL runs at reset, nothing else does)
        protected override void ResetHold() => status = xtal == null ? 0x100u : Status();

        protected override void ResetExit() => Compute();

        // Five lines: XOSC0, XOSC1, DFLL, DPLL0, DPLL1
        protected override uint IrqLines(int n)
        {
            var pend = PendingFlags();
            uint lines = 0;
            if((pend & 0x05) != 0) lines |= 1u << 0;
            if((pend & 0x0A) != 0) lines |= 1u << 1;
            if((pend & 0x1F00) != 0) lines |= 1u << 2;
            if((pend & 0x0F0000) != 0) lines |= 1u << 3;
            if((pend & 0x0F000000) != 0) lines |= 1u << 4;
            return lines;
        }

        private readonly ulong[] xtal;
        private readonly int[] refChannel;
        private readonly int dfllChannel;
        private uint status;
        private bool computing;
        private int depth;
    }

    // OSC32KCTRL U2400
    public class PP_Osc32kctrl5x : PP_RegBlock, IPP_ClockSources
    {
        public PP_Osc32kctrl5x(IMachine machine, string table, long size = 0x400,
            bool clockSource = true, long xosc32kHz = 0)
            : base(machine, table, size, -1, clockSource)
        {
            xtal32k = (ulong)xosc32kHz;
            status = Status();
        }

        private const ulong Osc32kHz = 32768;

        protected override bool PorOnly => true;      // the 32 kHz domain survives resets

        private uint Status() =>
            Field("XOSC32K", "ENABLE") != 0 && xtal32k != 0 ? Mask("STATUS", "XOSC32KRDY") : 0;

        public ulong SourceHz(string name)
        {
            switch(name)
            {
                case "xosc32k": return Status() != 0 && Field("XOSC32K", "EN32K") != 0 ? xtal32k : 0;
                case "osculp32k": return Field("OSCULP32K", "EN32K") != 0 ? Osc32kHz : 0;
                // CLK_RTC_OSC (RTCCTRL.RTCSEL; PP_Gclk computed it from these
                // registers until the 2026-11-10 cleanup)
                case "rtc": return PP_Clocks.RtcHz(this, xtal32k);
                default: return 0;
            }
        }

        private void Update()
        {
            var st = Status();
            if((st & ~status) != 0) SetReg32("INTFLAG", Reg32("INTFLAG") | (st & ~status));
            status = st;
            UpdateIrq();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) =>
            r.Name == "STATUS" ? Status() : stored;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var lockMask = r.Name == "XOSC32K" || r.Name == "OSCULP32K" ? Mask(r.Name, "WRTLOCK") : 0;
            if((oldValue & lockMask) != 0) Set(r, idx, oldValue);     // WRTLOCK: ignored
            Update();
        }

        protected override void ResetHold() => status = Status();

        protected override void ResetExit() => Update();

        private readonly ulong xtal32k;
        private uint status;
    }

    // MCLK U2408
    public class PP_Mclk5x : PP_RegBlock
    {
        public PP_Mclk5x(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        // The CPU clock: generator 0 / CPUDIV, SysTick's on Renode's NVIC
        private void Update()
        {
            var gclk = Clocks;
            if(gclk == null) return;
            var div = Value("CPUDIV");
            SetCpuClock(div == 0 ? 0 : PP_Clocks.HzFromPeriod(gclk.GeneratorPeriod(0)) / div);
        }

        protected override void OnClockChange() => Update();

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name != "CPUDIV") return;
            var div = Get(r, idx);
            if(div == 0 || (div & (div - 1)) != 0 || div > 128) Set(r, idx, oldValue);
            SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "CKRDY"));
            Update();
        }

        protected override void ResetExit() => Update();
    }

    // PM U2406: as PP_Pm (SLEEPCFG = STANDBY is the NVIC's deep sleep), and
    // the sleeps past standby as pp-qemu's pic32cm_deep_sleep() has them
    // (DS60001507 18.6.3.3): HIBERNATE and BACKUP stop what standby stops;
    // whatever wakes the CPU then leaves by a backup reset (RCAUSE.BACKUP,
    // BKUPEXIT.RTC, and HIB from hibernate). OFF leaves by a reset only,
    // reported as a power-on: the CPU stays halted until then. What the power
    // domains would lose is not modelled: SRAM stays.
    public class PP_Pm5x : PP_RegBlock
    {
        public PP_Pm5x(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        private const uint Hibernate = 5, Backup = 6, Off = 7;

        protected override void AfterWrite()
        {
            TellNvic();
            HookWfi();
        }

        protected override void ResetHold()
        {
            deep = false;
            if(haltedCpu != null)
            {
                haltedCpu.IsHalted = false;
                haltedCpu = null;
            }
            TellNvic();
        }

        private void TellNvic()
        {
            var nvic = Peer<IPeripheral>("nvic") as NVIC;
            if(nvic == null) return;
            var mode = Field("SLEEPCFG", "SLEEPMODE");
            nvic.HaltSystickOnDeepSleep = true;
            nvic.DeepSleepEnabled = mode >= EnumOf("SLEEPCFG", "SLEEPMODE", "STANDBY") && mode <= Off;
        }

        private void HookWfi()
        {
            if(cpu != null) return;
            foreach(var c in machine.SystemBus.GetCPUs())
            {
                if(c is TranslationCPU t)
                {
                    cpu = t;
                    t.AddHookAtWfiStateChange(OnWfi);
                }
            }
        }

        private void OnWfi(bool asleep)
        {
            var rstc = Peer<IPP_SleepExit>("rstc");
            if(!asleep)
            {
                if(!deep) return;
                deep = false;
                rstc?.BackupExit();
                return;
            }
            var mode = Field("SLEEPCFG", "SLEEPMODE");
            if(rstc == null || mode < Hibernate || mode > Off) return;
            deep = true;
            if(mode == Hibernate) rstc.ArmSleepExit(null, 0x80);       // BKUPEXIT.HIB
            else if(mode == Backup) rstc.ArmSleepExit(null, 0);
            else
            {
                rstc.ArmSleepExit("POR", 0);
                deep = false;
                haltedCpu = cpu;
                cpu.IsHalted = true;            // only a reset leaves OFF
            }
        }

        private TranslationCPU cpu, haltedCpu;
        private bool deep;
    }

    // A block that stores its registers; nothing it does shows on the twin
    // (pp-qemu's mchp-store: the CMCC U2015)
    public class PP_Store : PP_RegBlock
    {
        public PP_Store(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }
    }

    // SUPC U2407
    public class PP_Supc5x : PP_RegBlock
    {
        public PP_Supc5x(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name != "STATUS") return stored;
            return Mask("STATUS", "VREGRDY") | Mask("STATUS", "VCORERDY") | Mask("STATUS", "B33SRDY") |
                   (Field("BOD33", "ENABLE") != 0 ? Mask("STATUS", "BOD33RDY") : 0);
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "VREG") SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "VREGRDY"));
            else if(r.Name == "BOD33") SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "B33SRDY"));
        }

        // Its BOD33 is not CTRLA.ENABLE: nothing here is enable-protected
        protected override bool IsEnabled() => false;
    }

    // TRNG U2242
    public class PP_Trng5x : PP_RegBlock
    {
        public PP_Trng5x(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        private uint Word() => (uint)random.Next() ^ ((uint)random.Next() << 16);

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "INTFLAG") return Enabled() ? Mask("INTFLAG", "DATARDY") : 0;
            if(r.Name == "DATA" && sideEffects && Enabled())
            {
                var w = Word();
                Set(r, idx, w);
                return w;
            }
            return stored;
        }

        // Stopping the generator leaves its last word in DATA (Harmony's
        // TRNG_ReadData() clears ENABLE first and reads DATA afterwards)
        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "CTRLA" && (oldValue & Mask("CTRLA", "ENABLE")) != 0 && !Enabled())
            {
                SetReg32("DATA", Word());
            }
            UpdateIrq();
        }

        protected override bool IrqPending() => Enabled() && (Value("INTENSET") & Mask("INTENSET", "DATARDY")) != 0;

        private readonly Random random = new Random();
    }

    // NVMCTRL U2409
    public class PP_Nvmctrl5x : PP_RegBlock
    {
        public PP_Nvmctrl5x(IMachine machine, string table, long size = 0x400,
            string flash = "flash", long flashSize = 0x100000)
            : base(machine, table, size)
        {
            flashName = flash;
            this.flashSize = flashSize;
            ResetHold();
        }

        private const int Page = 512, Block = 16 * Page, Qword = 16;
        private const uint CmdexKey = 0xA5;

        private void Raise(uint flags) => SetReg32("INTFLAG", Reg32("INTFLAG") | flags);

        private uint Cmd(string name) => EnumOf("CTRLB", "CMD", name);

        // Route the flash's data accesses over the bus, with a write hook
        // per access width (the CPU exists only once the machine runs)
        private void Hook()
        {
            if(hooked) return;
            TranslationCPU cpu = null;
            foreach(var c in machine.SystemBus.GetCPUs())
            {
                if(c is TranslationCPU t) cpu = t;
            }
            mem = Peer<IPeripheral>(flashName) as MappedMemory;
            if(cpu == null || mem == null) return;
            hooked = true;
            for(long p = 0; p < flashSize; p += 0x400) cpu.SetPageAccessViaIo((ulong)p);
            var m = mem;
            machine.SystemBus.SetHookBeforePeripheralWrite<uint>(m, (v, off) =>
            {
                Load(off, v, 4);
                return m.ReadDoubleWord(off);
            }, null);
            machine.SystemBus.SetHookBeforePeripheralWrite<ushort>(m, (v, off) =>
            {
                Load(off, v, 2);
                return m.ReadWord(off);
            }, null);
            machine.SystemBus.SetHookBeforePeripheralWrite<byte>(m, (v, off) =>
            {
                Load(off, v, 1);
                return m.ReadByte(off);
            }, null);
            // The NVM rows: writes to the user page load the page buffer too
            var rows = Rows as IBusPeripheral;
            if(rows is IDoubleWordPeripheral r32 && rows is IWordPeripheral r16 && rows is IBytePeripheral r8)
            {
                machine.SystemBus.SetHookBeforePeripheralWrite<uint>(rows, (v, off) =>
                {
                    Load(RowsBase + off, v, 4);
                    return r32.ReadDoubleWord(off);
                }, null);
                machine.SystemBus.SetHookBeforePeripheralWrite<ushort>(rows, (v, off) =>
                {
                    Load(RowsBase + off, v, 2);
                    return r16.ReadWord(off);
                }, null);
                machine.SystemBus.SetHookBeforePeripheralWrite<byte>(rows, (v, off) =>
                {
                    Load(RowsBase + off, v, 1);
                    return r8.ReadByte(off);
                }, null);
            }
        }

        private const long RowsBase = 0x800000, UserPage = 0x804000;

        private IPeripheral Rows => Peer<IPeripheral>("nvm_rows");

        private static bool InUserPage(long addr) => addr >= UserPage && addr < UserPage + Page;

        // The user page (in the NVM rows peripheral, past the bus hook)
        private byte RowByte(long addr) => (Rows as IBytePeripheral)?.ReadByte(addr - RowsBase) ?? 0xFF;

        private void RowWrite(long addr, byte v) => (Rows as IBytePeripheral)?.WriteByte(addr - RowsBase, v);

        private void PbState()
        {
            var loaded = false;
            foreach(var b in pb) if(b != 0xFF) { loaded = true; break; }
            var st = Value("STATUS") & ~Mask("STATUS", "LOAD");
            SetReg32("STATUS", loaded ? st | Mask("STATUS", "LOAD") : st);
        }

        private void Erase(long addr, int len)
        {
            if(mem == null) mem = Peer<IPeripheral>(flashName) as MappedMemory;
            if(mem == null) return;
            var ones = new byte[len];
            for(var i = 0; i < len; i++) ones[i] = 0xFF;
            mem.WriteBytes(addr & ~(long)(len - 1), ones);
        }

        // Programming clears bits: flash AND page buffer, @len bytes at @addr
        private void Program(long addr, int len)
        {
            if(mem == null) mem = Peer<IPeripheral>(flashName) as MappedMemory;
            var off = (int)(addr % Page);
            var data = new byte[len];
            for(var i = 0; i < len; i++)
            {
                data[i] = (byte)((mem?.ReadByte(addr + i) ?? 0xFF) & pb[off + i]);
                pb[off + i] = 0xFF;
            }
            mem?.WriteBytes(addr, data);
        }

        private void Command(uint cmd)
        {
            var addr = (long)Value("ADDR");
            var flag = Mask("INTFLAG", "DONE");
            var addre = Mask("INTFLAG", "ADDRE");
            if(cmd == Cmd("EB"))
            {
                if(addr < flashSize) Erase(addr, Block);
                else flag |= addre;
            }
            else if(cmd == Cmd("WP"))
            {
                if(addr < flashSize) Program(addr & ~(long)(Page - 1), Page);
                else flag |= addre;
            }
            else if(cmd == Cmd("WQW"))
            {
                if(addr < flashSize) Program(addr & ~(long)(Qword - 1), Qword);
                else if(InUserPage(addr))
                {
                    var q = addr & ~(long)(Qword - 1);
                    var off = (int)(q % Page);
                    for(var i = 0; i < Qword; i++)
                    {
                        RowWrite(q + i, (byte)(RowByte(q + i) & pb[off + i]));
                        pb[off + i] = 0xFF;
                    }
                }
                else flag |= addre;
            }
            else if(cmd == Cmd("EP"))
            {
                if(InUserPage(addr))
                {
                    for(var i = 0; i < Page; i++) RowWrite(UserPage + i, 0xFF);
                }
                else flag |= addre;
            }
            else if(cmd == Cmd("PBC"))
            {
                for(var i = 0; i < pb.Length; i++) pb[i] = 0xFF;
            }
            // SEEFLUSH, SEERALOC, ASEES0/1: the window holds the data already;
            // the others complete without effect
            PbState();
            Raise(flag);
        }

        // A write of @size bytes to the flash or the rows at @addr loads the
        // page buffer (the user page has no WP: AP writes it by quad words)
        private void Load(long addr, uint val, int size)
        {
            var off = (int)(addr % Page);
            for(var i = 0; i < size && off + i < Page; i++) pb[off + i] = (byte)(val >> (8 * i));
            SetReg32("ADDR", (uint)addr);
            PbState();
            int unit;
            var mode = Field("CTRLA", "WMODE");
            if(mode == EnumOf("CTRLA", "WMODE", "ADW")) unit = 8;
            else if(mode == EnumOf("CTRLA", "WMODE", "AQW")) unit = Qword;
            else if(mode == EnumOf("CTRLA", "WMODE", "AP")) unit = InUserPage(addr) ? Qword : Page;
            else return;
            if((addr + size) % unit == 0)
            {
                Command(unit == Page ? Cmd("WP") : Cmd("WQW"));
                UpdateIrq();
            }
        }

        // SEESBLK and SEEPSZ: the user page's word 1
        public uint SeeFuses() => machine.SystemBus.ReadDoubleWord(0x804004);

        // SmartEEPROM bytes the fuses allocate (DS 25.6.8.4)
        public int SeeSize()
        {
            int[] limit = { 0, 4096, 8192, 16384, 16384, 32768, 32768, 32768, 32768, 65536, 65536 };
            var fuses = SeeFuses();
            int sblk = (int)(fuses & 0xF), psz = (int)((fuses >> 4) & 7);
            return sblk < limit.Length ? Math.Min(512 << psz, limit[sblk]) : 0;
        }

        public void SeeWritten()
        {
            Raise(Mask("INTFLAG", "SEEWRC"));
            UpdateIrq();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "SEESTAT")
            {
                var fuses = SeeFuses();
                stored = (stored & ~Mask("SEESTAT", "SBLK")) | ((fuses & 0xF) << 8);
                return (stored & ~Mask("SEESTAT", "PSZ")) | (((fuses >> 4) & 7) << 16);
            }
            if(r.Name == "STATUS") return stored | Mask("STATUS", "READY");
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "ADDR") Hook();
            if(r.Name != "CTRLB") return;
            Hook();
            var exMask = Mask("CTRLB", "CMDEX");
            if(((written & exMask) >> (int)Ctz(exMask)) != CmdexKey) Raise(Mask("INTFLAG", "PROGE"));
            else Command(written & Mask("CTRLB", "CMD"));
            UpdateIrq();
        }

        protected override void ResetHold()
        {
            if(pb == null) return;
            for(var i = 0; i < pb.Length; i++) pb[i] = 0xFF;
        }

        private readonly byte[] pb = new byte[Page];
        private readonly string flashName;
        private readonly long flashSize;
        private MappedMemory mem;
        private bool hooked;
    }

    // The SmartEEPROM window (NVMCTRL's second slot, 0x44000000)
    public class PP_SeeWindow5x : IBytePeripheral, IWordPeripheral, IDoubleWordPeripheral, IKnownSize
    {
        public PP_SeeWindow5x(IMachine machine, long size = 0x10000)
        {
            this.machine = machine;
            Size = size;
            see = new byte[size];
            for(var i = 0; i < see.Length; i++) see[i] = 0xFF;
        }

        public long Size { get; }

        // Survives resets (not power)
        public void Reset() { }

        private PP_Nvmctrl5x Nvm =>
            machine.TryGetByName<IPeripheral>("sysbus.nvmctrl", out var p) ? p as PP_Nvmctrl5x : null;

        private bool Inside(long offset, int size)
        {
            var nvm = Nvm;
            return nvm != null && offset + size <= nvm.SeeSize();
        }

        private uint Read(long offset, int size)
        {
            if(!Inside(offset, size)) return 0;
            uint v = 0;
            for(var i = 0; i < size; i++) v |= (uint)see[offset + i] << (8 * i);
            return v;
        }

        private void Write(long offset, int size, uint value)
        {
            if(!Inside(offset, size)) return;
            for(var i = 0; i < size; i++) see[offset + i] = (byte)(value >> (8 * i));
            Nvm?.SeeWritten();
        }

        public byte ReadByte(long offset) => (byte)Read(offset, 1);
        public ushort ReadWord(long offset) => (ushort)Read(offset, 2);
        public uint ReadDoubleWord(long offset) => Read(offset, 4);
        public void WriteByte(long offset, byte value) => Write(offset, 1, value);
        public void WriteWord(long offset, ushort value) => Write(offset, 2, value);
        public void WriteDoubleWord(long offset, uint value) => Write(offset, 4, value);

        private readonly IMachine machine;
        private readonly byte[] see;
    }
}
