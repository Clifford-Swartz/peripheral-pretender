//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The classic SAM system controllers for Renode (SAM E7x/V7x, PIC32CZ CA70,
// SAM G5x): a port of pp-qemu's hw/misc/mchp_sam_sys.c (DS60001527J 22 to
// 26).
// PP_SamRstc: PROCRST with its key resets the system; RSTC_SR.RSTTYP tells
//   the type of the last reset: the one a source announced
//   (SystemReset("WDT"), "SOFT"), else the NRST pin (USER). NRST assertion
//   and the user reset interrupt are not modelled.
// PP_SamSupc: XTALSEL moves SLCK to the 32.768 kHz crystal, for good (the
//   PMC's SlowXtal); the backup domain outlasts a reset. Brownout, the
//   supply monitor and the wake-up inputs just store.
// PP_SamWdt (WDT, RSWDT with its own key): a 12-bit down counter on SLCK /
//   128, running from reset unless MR says WDDIS; MR takes one write. The
//   window (WDD), WDDBGHLT and WDIDLEHLT are not modelled.
// PP_SamEfc: the command set on the flash array (@flash, @pageSize), with
//   the latch buffer that bus writes to the array fill: pages program as NOR
//   flash does (bits only fall), erase commands fill with ones. GPNVM and
//   lock bits live here and outlast a reset. Bus writes reach the latch in
//   a 256 KiB window of the array that the last erase or program command
//   moved to its page (Renode takes no 2 MiB of I/O pages; data accesses
//   there go over the bus, slower); elsewhere, and before the first such
//   command, they land in the array. The user signature and the unique id
//   are not modelled.
// PP_SamCmcc: the G55's cache controller answers: SR.CSTS follows CTRL.CEN.
// PP_SamQuiet: registers that only store (a FLEXCOM's mode register).
//

using System;
using System.Collections.Generic;
using System.Linq;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.Memory;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public static class PP_Sam
    {
        public const uint Key = 0xA5;           // the KEY field's password
        public const uint RswdtKey = 0xC4;      // RSWDT's own (DS 25.5.1)

        public static uint KeyOf(uint v) => v >> 24;
    }

    public class PP_SamRstc : PP_SamBlock, IPP_ResetController
    {
        public PP_SamRstc(IMachine machine, string table, long size = 0x400, int pid = -1)
            : base(machine, table, size, pid)
        {
        }

        private static readonly Dictionary<string, uint> Types = new Dictionary<string, uint>
        {
            { "GENERAL", 0 }, { "BACKUP", 1 }, { "WDT", 2 }, { "SOFT", 3 }, { "USER", 4 },
        };

        public void SystemReset(string cause)
        {
            lastType = Types.TryGetValue(cause, out var t) ? t : Types["USER"];
            machine.RequestReset();
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var key = PP_Sam.KeyOf(written) == PP_Sam.Key;
            if(r.Name == "RSTC_MR")
            {
                Set(r, idx, key ? written & r.Wmask : oldValue);
            }
            else if(key && (written & Mask("RSTC_CR", "PROCRST")) != 0)
            {
                SystemReset("SOFT");
            }
        }

        protected override void ResetHold()
        {
            SetReg32("RSTC_SR", (lastType ?? 0) << 8);
            // A reset nobody asked for here is the NRST pin
            lastType = Types["USER"];
        }

        private uint? lastType;
    }

    public class PP_SamSupc : PP_SamBlock
    {
        public PP_SamSupc(IMachine machine, string table, long size = 0x400, int pid = -1)
            : base(machine, table, size, pid)
        {
        }

        protected override bool PorOnly => true;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(PP_Sam.KeyOf(written) != PP_Sam.Key || (written & Mask("SUPC_CR", "XTALSEL")) == 0) return;
            SetReg32("SUPC_SR", Reg32("SUPC_SR") | Mask("SUPC_SR", "OSCSEL"));
            (Peer<IPeripheral>("pmc") as PP_SamPmc)?.SlowXtal();
        }
    }

    public class PP_SamWdt : PP_SamBlock
    {
        public PP_SamWdt(IMachine machine, string table, long size = 0x400, int pid = -1,
            bool rswdt = false)
            : base(machine, table, size, pid)
        {
            this.rswdt = rswdt;
            timer = new VTimer(this, "wdt", _ => Expired());
            Restart();
        }

        private const long TickHz = 32768 / 128;      // SLCK / 128 (DS 24.4)
        private const uint MrWdv = 0xFFF, MrWdfien = 1u << 12, MrWdrsten = 1u << 13;
        private const uint MrWddis = 1u << 15, CrWdrstt = 1u << 0, SrWdunf = 1u << 0;

        private uint Mr => Reg32(rswdt ? "RSWDT_MR" : "WDT_MR");

        // Restart the counter from WDV, unless WDDIS
        private void Restart()
        {
            if(timer == null) return;
            var mr = Mr;
            // WDV 0 underflows on the next tick of SLCK / 128, not at once
            var ticks = Math.Max(mr & MrWdv, 1u);
            if((mr & MrWddis) != 0)
            {
                timer.Del();
                return;
            }
            timer.Mod(NowNs() + (long)(ticks * 1000000000L / TickHz));
        }

        private void Expired()
        {
            sr |= SrWdunf;
            UpdateIrq();
            if((Mr & MrWdrsten) != 0) Peer<IPP_ResetController>("rstc")?.SystemReset("WDT");
            Restart();
        }

        protected override bool ReadsHaveEffects => true;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Offset == 4)               // MR
            {
                if(mrWritten)
                {
                    Set(r, idx, oldValue);  // MR takes one write
                    return;
                }
                mrWritten = true;
                Restart();
            }
            else if(PP_Sam.KeyOf(written) == (rswdt ? PP_Sam.RswdtKey : PP_Sam.Key) &&
                    (written & CrWdrstt) != 0)
            {
                Restart();
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var v = sr;
            if(sideEffects) sr = 0;
            return v;
        }

        protected override bool IrqPending() => sr != 0 && (Mr & MrWdfien) != 0;

        protected override void ResetHold()
        {
            sr = 0;
            mrWritten = false;
            Restart();
        }

        private readonly bool rswdt;
        private readonly VTimer timer;
        private bool mrWritten;
        private uint sr;
    }

    // A block whose registers just store, on purpose (FLEXCOM's mode). A
    // FLEXCOM's USART, SPI and TWI share its interrupt line: their IRQs come
    // in as GPIO inputs 0-2 and its IRQ is their OR (pp-qemu's OR gate)
    public class PP_SamQuiet : PP_SamBlock, IGPIOReceiver
    {
        public PP_SamQuiet(IMachine machine, string table, long size = 0x400, int pid = -1)
            : base(machine, table, size, pid)
        {
        }

        public void OnGPIO(int number, bool value)
        {
            if(number < 0 || number >= 32) return;
            inputs = value ? inputs | (1u << number) : inputs & ~(1u << number);
            UpdateIrq();
        }

        protected override bool IrqPending() => inputs != 0;

        private uint inputs;
    }

    public class PP_SamCmcc : PP_SamBlock
    {
        public PP_SamCmcc(IMachine machine, string table, long size = 0x400, int pid = -1)
            : base(machine, table, size, pid)
        {
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Offset == 0x08) Poke(0x0C, 4, written & 1);
        }
    }

    public class PP_SamEfc : PP_SamBlock
    {
        public PP_SamEfc(IMachine machine, string table, long size = 0x400, int pid = -1,
            string flash = "iflash", long flashBase = 0x400000, long flashSize = 0x200000,
            int pageSize = 512)
            : base(machine, table, size, pid)
        {
            this.flash = flash;
            this.flashBase = flashBase;
            this.flashSize = flashSize;
            this.pageSize = pageSize;
            latch = new byte[pageSize];
            locks = new uint[LocksMax / 32];
            // GPNVM1, boot from flash: images reach the twin as a programmer's do
            gpnvm = 1u << 1;
            ResetHold();
        }

        private const int LockBytes = 16 * 1024;    // DS Table 11-2
        private const int LocksMax = 256;
        private const int GpnvmBits = 9;
        private const uint EfcKey = 0x5A;           // DS 22.5.2
        private const uint FsrFrdy = 1u << 0, FsrFcmde = 1u << 1, FsrFlocke = 1u << 2;
        private const uint FmrFrdy = 1u << 0;

        private enum Cmd
        {
            Getd = 0x00, Wp, Wpl, Ewp, Ewpl, Ea, Epa = 0x07, Slb, Clb, Glb, Sgpb, Cgpb, Ggpb,
            Stui, Spui, Gcalb, Es, Wus, Eus, Stus, Spus,
        }

        private int NLocks => (int)(flashSize / LockBytes);

        private int Region(long page) => (int)(page * pageSize / LockBytes);

        private bool Locked(long page, long npages)
        {
            for(var r = Region(page); r <= Region(page + npages - 1); r++)
            {
                if(r < NLocks && ((locks[r / 32] >> (r % 32)) & 1) != 0) return true;
            }
            return false;
        }

        private void SetLock(int region, bool on)
        {
            if(region >= NLocks) return;
            locks[region / 32] = on ? locks[region / 32] | (1u << (region % 32))
                                    : locks[region / 32] & ~(1u << (region % 32));
        }

        // -- the array -------------------------------------------------------------

        // Route the array's data writes over the bus to the latch (the CPU
        // exists only once the machine runs), in a window of WindowPages
        // 1 KiB pages from page @at's sector on: Renode will not take the
        // whole 2 MiB array as I/O pages. An erase or program command moves
        // the window to its page, so that the writes that follow (Harmony
        // erases, then writes) reach the latch.
        private void Hook(long at)
        {
            TranslationCPU cpu = null;
            foreach(var c in machine.SystemBus.GetCPUs())
            {
                if(c is TranslationCPU t) cpu = t;
            }
            mem = mem ?? Peer<IPeripheral>(flash) as MappedMemory;
            if(cpu == null || mem == null) return;
            var span = Math.Min(WindowPages * 0x400L, flashSize);
            var start = Math.Max(0, Math.Min(at & ~0x3FFFL, flashSize - span));
            if(hooked && start >= winStart && at < winStart + span) return;
            if(hooked)
            {
                for(long p = 0; p < span; p += 0x400) cpu.ClearPageAccessViaIo((ulong)(flashBase + winStart + p));
            }
            winStart = start;
            for(long p = 0; p < span; p += 0x400) cpu.SetPageAccessViaIo((ulong)(flashBase + winStart + p));
            if(hooked) return;
            hooked = true;
            machine.SystemBus.SetHookBeforePeripheralWrite<uint>(mem, (v, off) =>
            {
                Load(off, v, 4);
                return mem.ReadDoubleWord(off);
            }, null);
            machine.SystemBus.SetHookBeforePeripheralWrite<ushort>(mem, (v, off) =>
            {
                Load(off, v, 2);
                return mem.ReadWord(off);
            }, null);
            machine.SystemBus.SetHookBeforePeripheralWrite<byte>(mem, (v, off) =>
            {
                Load(off, v, 1);
                return mem.ReadByte(off);
            }, null);
        }

        private const int WindowPages = 256;
        private long winStart;

        // DS 22.4.3.2: the latch wraps at the page; the page number is FARG's
        private void Load(long off, uint val, int size)
        {
            var at = (int)(off & (pageSize - 1) & ~(size - 1));
            for(var i = 0; i < size; i++) latch[at + i] = (byte)(val >> (8 * i));
        }

        private void Erase(long off, long size)
        {
            if(mem == null || off >= flashSize) return;
            size = Math.Min(size, flashSize - off);
            var ones = Enumerable.Repeat((byte)0xFF, (int)size).ToArray();
            mem.WriteBytes(off, ones);
        }

        // What the latch holds goes to page @page: NOR flash, bits only fall
        private void Program(long page)
        {
            var off = page * pageSize;
            if(mem == null || off >= flashSize) return;
            var buf = mem.ReadBytes(off, pageSize);
            for(var i = 0; i < pageSize; i++) buf[i] &= latch[i];
            mem.WriteBytes(off, buf);
            for(var i = 0; i < pageSize; i++) latch[i] = 0xFF;
        }

        // The sector of a page: 8 + 8 + 112 Kbytes, then 128 Kbytes (DS 11.1.5.2)
        private void Sector(long page, out long start, out long size)
        {
            long[] small = { 8 * 1024, 8 * 1024, 112 * 1024 };
            var off = page * pageSize;
            start = 0;
            foreach(var s in small)
            {
                if(off < start + s)
                {
                    size = s;
                    return;
                }
                start += s;
            }
            size = 128 * 1024;
            start += (off - start) / size * size;
        }

        private void Command(Cmd cmd, uint arg)
        {
            frrPos = frrLen = 0;
            mem = mem ?? Peer<IPeripheral>(flash) as MappedMemory;
            if(cmd == Cmd.Wp || cmd == Cmd.Wpl || cmd == Cmd.Ewp || cmd == Cmd.Ewpl ||
               cmd == Cmd.Epa || cmd == Cmd.Es)
            {
                Hook((long)(cmd == Cmd.Epa ? arg & ~3u : arg) * pageSize);
            }
            switch(cmd)
            {
                case Cmd.Getd:
                    frr[0] = 0;                 // FL_ID: no value in the data sheet
                    frr[1] = (uint)flashSize;
                    frr[2] = (uint)pageSize;
                    frr[3] = 1;
                    frr[4] = frr[1];
                    frr[5] = (uint)NLocks;
                    frr[6] = LockBytes;
                    frrLen = 7;
                    break;
                case Cmd.Ewp:
                case Cmd.Ewpl:
                case Cmd.Wp:
                case Cmd.Wpl:
                    if(Locked(arg, 1))
                    {
                        fsr |= FsrFlocke;
                        return;
                    }
                    if(cmd == Cmd.Ewp || cmd == Cmd.Ewpl) Erase((long)arg * pageSize, pageSize);
                    Program(arg);
                    if(cmd == Cmd.Wpl || cmd == Cmd.Ewpl) SetLock(Region(arg), true);
                    break;
                case Cmd.Ea:
                    for(var i = 0; i < NLocks; i++)
                    {
                        if(((locks[i / 32] >> (i % 32)) & 1) != 0)
                        {
                            fsr |= FsrFlocke;
                            return;
                        }
                    }
                    Erase(0, flashSize);
                    break;
                case Cmd.Epa:
                {
                    // FARG[1:0]: 4 << n pages; the start page is a multiple of that
                    var pages = 4u << (int)(arg & 3);
                    arg = arg / pages * pages;
                    if(Locked(arg, pages))
                    {
                        fsr |= FsrFlocke;
                        return;
                    }
                    Erase((long)arg * pageSize, (long)pages * pageSize);
                    break;
                }
                case Cmd.Es:
                    Sector(arg, out var start, out var size);
                    if(Locked(start / pageSize, size / pageSize))
                    {
                        fsr |= FsrFlocke;
                        return;
                    }
                    Erase(start, size);
                    break;
                case Cmd.Slb:
                case Cmd.Clb:
                    SetLock((int)arg, cmd == Cmd.Slb);
                    break;
                case Cmd.Glb:
                    Array.Copy(locks, frr, locks.Length);
                    frrLen = (NLocks + 31) / 32;
                    break;
                case Cmd.Sgpb:
                case Cmd.Cgpb:
                    if(arg >= GpnvmBits)
                    {
                        fsr |= FsrFcmde;
                        return;
                    }
                    gpnvm = cmd == Cmd.Sgpb ? gpnvm | (1u << (int)arg) : gpnvm & ~(1u << (int)arg);
                    break;
                case Cmd.Ggpb:
                    frr[0] = gpnvm;
                    frrLen = 1;
                    break;
                default:
                    this.Log(LogLevel.Warning, "efc: command 0x{0:X2} not modelled", (uint)cmd);
                    break;
            }
        }

        // -- registers -----------------------------------------------------------

        protected override bool ReadsHaveEffects => true;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Offset == 0x04)            // FCR
            {
                var fcmd = written & 0xFF;
                var farg = (written >> 8) & 0xFFFF;
                if((written >> 24) != EfcKey || fcmd > (uint)Cmd.Spus) fsr |= FsrFcmde;
                else Command((Cmd)fcmd, farg);
            }
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            uint v;
            if(r.Offset == 0x08)            // FSR
            {
                v = fsr | FsrFrdy;
                if(sideEffects) fsr = 0;
                return v;
            }
            v = frrPos < frrLen ? frr[frrPos] : 0;      // FRR
            if(sideEffects && frrPos < frrLen) frrPos++;
            return v;
        }

        protected override bool IrqPending() => (Reg32("EEFC_FMR") & FmrFrdy) != 0;

        protected override void ResetHold()
        {
            fsr = 0;
            frrPos = frrLen = 0;
            if(latch == null) return;
            for(var i = 0; i < latch.Length; i++) latch[i] = 0xFF;
        }

        private readonly string flash;
        private readonly long flashBase, flashSize;
        private readonly int pageSize;
        private readonly byte[] latch;
        private readonly uint[] locks;
        private readonly uint[] frr = new uint[7 + LocksMax / 32];
        private int frrPos, frrLen;
        private uint fsr, gpnvm;
        private bool hooked;
        private MappedMemory mem;
    }
}
