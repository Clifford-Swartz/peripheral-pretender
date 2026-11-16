//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// NVMCTRL (03929, PIC32CM JH and MC) for Renode: a port of the NVMCTRL of
// pp-qemu's hw/misc/mchp_sysctrl.c, commands, the page buffer and the
// programming of the flash arrays as a PIC32CM MC00 does them
// (firmware/hello APP=nvmctrl; nvmctrlprobe):
//   - writes to an array load the 64-byte page buffer through the 64-bit
//     PBLDATA register, which a write outside its 64-bit section first
//     resets to ones. 32- and 16-bit writes load; an 8-bit write loads its
//     byte on both lanes of its halfword and is a bus error (a HardFault
//     with the store's address stacked). ADDR takes the
//     halfword address, from the start of the array;
//   - a command needs the CMDEX key and READY; a command without them, or a
//     reserved one, sets PROGE and ERROR and leaves CTRLA as it was;
//   - ER and DFER erase a row (777 and 768 us), WP and DFWP AND the page
//     buffer into a page (169 and 130 us), READY low meanwhile; the array
//     changes at once. A locked region or the BOOTPROT section (@bootprot,
//     from the user row) refuses ER and WP with LOCKE and ERROR;
//   - with CTRLB.MANW = 0, loading the last location of a page writes it;
//   - LR and UR lock and unlock a region until the next reset;
//   - SPRM sets STATUS.PRM, cleared at the second STATUS read by code in an
//     array.
// The arrays (@arrays: "name:base:size,...", the main array first) are
// Renode memories: as pp-qemu's ROM devices, instruction fetches go to
// them directly while data accesses go over the bus, where a write hook
// loads the page buffer and leaves the array as it was. That routing
// slows reads of constants in flash, so it starts at the first command
// (a CTRLA or ADDR write), not when firmware only sets the wait states;
// before it, a write lands in the array directly.
// The tested JH01 part opts into 64+8-bit data-access ECC, read/write fault
// injection, counters, capture and one-way disable. Capture/protection quirks
// are selected explicitly for the observed C0 revision (APP=nvmecc).
// Optional command-time parameters retain MC00 defaults. The observed JH C0
// profile has separately measured nominals and an empty data-page fast path;
// it does not simulate cell/payload-dependent programming pulses or PVT.
// The explicit C0 profile also supplies a main-empty nominal from a separate
// page/cache/READY-IRQ holdout. Both empty overrides default to zero, retaining
// the prior full-page duration on other parts/revisions.
// Not on Renode: programming NVM rows (EAR/WAP only take their time), the
// cache, ECC checks on direct instruction fetches/NVM rows, SLEEPPRM, AHB stalls.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.Memory;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Nvmctrl : PP_RegBlock
    {
        public PP_Nvmctrl(IMachine machine, string table, long size = 0x400,
            string arrays = "", int bootprot = 7,
            int gclkChannel = -1, bool ecc = false, bool captureFlagOnInjection = true,
            bool protectedWriteBusError = true, bool protectFaultMode = true,
            long eraseTimeNs = 777000, long writeTimeNs = 169000,
            long dataEraseTimeNs = 768000, long dataWriteTimeNs = 130000,
            long dataEmptyWriteTimeNs = 0, long mainEmptyWriteTimeNs = 0,
            bool dataCounterGatedSerr = false, bool mainCounterGatedSerr = false)
            : base(machine, table, size, gclkChannel)
        {
            foreach(var item in arrays.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var f = item.Split(':');
                names.Add(f[0]);
                bases.Add(Convert.ToInt64(f[1], 16));
                sizes.Add(Convert.ToInt64(f[2], 16));
                mems.Add(null);
            }
            bootSize = bootprot == 7 ? 0 : 512u << (6 - bootprot);
            supportsEcc = ecc && Find("ECCCTRL") != null;
            this.captureFlagOnInjection = captureFlagOnInjection;
            this.protectedWriteBusError = protectedWriteBusError;
            this.protectFaultMode = protectFaultMode;
            if(eraseTimeNs <= 0 || writeTimeNs <= 0 || dataEraseTimeNs <= 0 ||
               dataWriteTimeNs <= 0 || dataEmptyWriteTimeNs < 0 || mainEmptyWriteTimeNs < 0)
                throw new ArgumentOutOfRangeException("NVM command times must be positive (empty-write override may be zero)");
            ErNs = eraseTimeNs; WpNs = writeTimeNs;
            DferNs = dataEraseTimeNs; DfwpNs = dataWriteTimeNs;
            this.dataEmptyWriteTimeNs = dataEmptyWriteTimeNs;
            this.mainEmptyWriteTimeNs = mainEmptyWriteTimeNs;
            this.dataCounterGatedSerr = dataCounterGatedSerr;
            this.mainCounterGatedSerr = mainCounterGatedSerr;
            if(supportsEcc)
                foreach(var name in new[] { "ECCCTRL", "FLTCTRL", "FFLTPTR", "FFLTADR" })
                    Find(name).Flags |= FlagHookPostWrite;
            timer = new VTimer(this, "nvm", _ => Done());
            ResetHold();
        }

        private const int Page = 64, Row = 256, Main = 0;
        private const uint DataAbort = 4;              // tlib's EXCP_DATA_ABORT
        private readonly long ErNs, WpNs, DferNs, DfwpNs, dataEmptyWriteTimeNs, mainEmptyWriteTimeNs;
        private readonly bool dataCounterGatedSerr, mainCounterGatedSerr;

        private uint St(string field) => Mask("STATUS", field);

        // A command's code; MaxValue when the device has no such command
        private uint Cmd(string name)
        {
            try
            {
                var v = EnumOf("CTRLA", "CMD", name);
                // -- renode/pic32cm: NVMCTRL U2207 (SAM L2x, PIC32CM JH00)
                // names the data flash commands after its RWWEE array; pp-qemu
                // takes them by code, the 03929 ones (0x1A, 0x1C)
                if(v == uint.MaxValue && name == "DFER") v = EnumOf("CTRLA", "CMD", "RWWEEER");
                if(v == uint.MaxValue && name == "DFWP") v = EnumOf("CTRLA", "CMD", "RWWEEWP");
                // -- end renode/pic32cm
                return v;
            }
            catch(Exception)
            {
                return uint.MaxValue;
            }
        }

        private long ArraySize(int a) => a < sizes.Count ? sizes[a] : 0;

        private uint AddrMask() => (uint)(ArraySize(Main) / 2 - 1);

        private void Error(uint status)
        {
            SetReg32("STATUS", Reg32("STATUS") | status);
            SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "ERROR"));
            UpdateIrq();
        }

        private bool Ready() => (Reg32("INTFLAG") & Mask("INTFLAG", "READY")) != 0;

        private void Busy(long ns)
        {
            SetReg32("INTFLAG", Reg32("INTFLAG") & ~Mask("INTFLAG", "READY"));
            UpdateIrq();
            timer.Mod(NowNs() + ns);
        }

        private void Done()
        {
            SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", "READY"));
            UpdateIrq();
        }

        // samdc: U2207 before 4.x has no PBLDATA registers (SAM D2x): the
        // page buffer alone (pp-qemu's mchp_nvm_has_pbl())
        private bool HasPbl() => Find("PBLDATA0") != null;

        private void PbClear()
        {
            for(var i = 0; i < pb.Length; i++) pb[i] = uint.MaxValue;
            if(HasPbl())
            {
                SetReg32("PBLDATA0", uint.MaxValue);
                SetReg32("PBLDATA1", uint.MaxValue);
            }
            SetReg32("STATUS", Reg32("STATUS") & ~St("LOAD"));
        }

        // -- the arrays ----------------------------------------------------------

        // Route the arrays' data accesses over the bus, with a write hook
        // per access width (the CPU exists only once the machine runs)
        private void Hook()
        {
            if(hooked) return;
            TranslationCPU cpu = null;
            foreach(var c in machine.SystemBus.GetCPUs())
            {
                if(c is TranslationCPU t) cpu = t;
            }
            if(cpu == null) return;
            hooked = true;
            for(var a = 0; a < names.Count; a++)
            {
                var mem = Peer<IPeripheral>(names[a]) as MappedMemory;
                if(mem == null) continue;
                mems[a] = mem;
                for(long p = 0; p < sizes[a]; p += 0x400) cpu.SetPageAccessViaIo((ulong)(bases[a] + p));
                var k = a;
                machine.SystemBus.SetHookBeforePeripheralWrite<uint>(mem, (v, off) =>
                {
                    Load(k, off, v, 4);
                    return mem.ReadDoubleWord(off);
                }, null);
                machine.SystemBus.SetHookBeforePeripheralWrite<ushort>(mem, (v, off) =>
                {
                    Load(k, off, v, 2);
                    return mem.ReadWord(off);
                }, null);
                machine.SystemBus.SetHookBeforePeripheralWrite<byte>(mem, (v, off) =>
                {
                    Load(k, off, v, 1);
                    BusError(cpu);
                    return mem.ReadByte(off);
                }, null);
                if(supportsEcc)
                {
                    machine.SystemBus.SetHookAfterPeripheralRead<uint>(mem, (v, off) => (uint)EccRead(k, off, 4), null);
                    machine.SystemBus.SetHookAfterPeripheralRead<ushort>(mem, (v, off) => (ushort)EccRead(k, off, 2), null);
                    machine.SystemBus.SetHookAfterPeripheralRead<byte>(mem, (v, off) => (byte)EccRead(k, off, 1), null);
                }
            }
        }

        // An 8-bit write to an array is a bus error (silicon: a HardFault on
        // the store). The CPU takes the abort once the store is done, so the
        // abort's start puts the PC back on the store: the stacked return
        // address is the faulting instruction's, as on silicon.
        private void BusError(TranslationCPU cpu)
        {
            if(!faultHooked)
            {
                faultHooked = true;
                cpu.AddHookAtInterruptBegin(n =>
                {
                    if(n != DataAbort || !faultPending) return;
                    faultPending = false;
                    cpu.PC = faultPc | 1UL; // Cortex-M PC setter expects the Thumb state bit
                });
            }
            faultPc = cpu.PC;
            faultPending = true;
            cpu.RaiseException(DataAbort);
        }

        private void Store(int a, long off, byte[] buf)
        {
            var mem = mems[a];
            if(mem == null) return;
            mem.WriteBytes(off, buf);
        }

        // Main array rows that LOCK or BOOTPROT protect
        private bool Protected(long off)
        {
            var lockBits = Reg32("LOCK");
            var region = ArraySize(Main) / 16;
            return off < bootSize || ((lockBits >> (int)(off / region)) & 1) == 0;
        }

        private void Erase(int a, long off, long ns)
        {
            if(supportsEcc)
                for(var p = off & ~(long)(Row - 1); p < (off & ~(long)(Row - 1)) + Row; p += 8)
                    parity.Remove(bases[a] + p);
            var ones = new byte[Row];
            for(var i = 0; i < Row; i++) ones[i] = 0xFF;
            Store(a, off & ~(long)(Row - 1), ones);
            Busy(ns);
        }

        // Programming clears bits: the page becomes page AND page buffer
        private void Program(int a, long off, long ns)
        {
            off &= ~(long)(Page - 1);
            var page = new byte[Page];
            var mem = mems[a];
            var emptyBuffer = true;
            for(var i = 0; i < Page / 4; i++)
            {
                emptyBuffer &= pb[i] == uint.MaxValue;
                var w = (mem?.ReadDoubleWord(off + 4 * i) ?? uint.MaxValue) & pb[i];
                BitConverter.GetBytes(w).CopyTo(page, 4 * i);
            }
            if(supportsEcc)
            {
                for(var i = 0; i < Page; i += 8)
                {
                    var address = bases[a] + off + i;
                    var prior = (ulong)(mem?.ReadDoubleWord(off + i) ?? uint.MaxValue) |
                        (ulong)(mem?.ReadDoubleWord(off + i + 4) ?? uint.MaxValue) << 32;
                    var data = (ulong)pb[i / 4] | (ulong)pb[i / 4 + 1] << 32;
                    var code = Encode(data);
                    Inject(address, true, ref data, ref code);
                    emptyBuffer &= data == ulong.MaxValue && code == byte.MaxValue;
                    var oldCode = parity.TryGetValue(address, out var saved) ? saved : Encode(prior);
                    parity[address] = (byte)(oldCode & code);
                    BitConverter.GetBytes(prior & data).CopyTo(page, i);
                }
            }
            Store(a, off, page);
            PbClear();
            var emptyNs = a == Main ? mainEmptyWriteTimeNs : dataEmptyWriteTimeNs;
            Busy(emptyBuffer && emptyNs > 0 ? emptyNs : ns);
        }

        // A page write to @a at @off: WP, DFWP, or a MANW = 0 load
        private void WritePage(int a, long off)
        {
            if(a == Main)
            {
                if(Protected(off))
                {
                    Error(St("LOCKE"));
                    return;
                }
                Program(a, off, WpNs);
            }
            else
            {
                Program(a, off % ArraySize(a), DfwpNs);
            }
        }

        // A write of @size bytes to array @a at @off loads the page buffer
        private void Load(int a, long off, uint val, int size)
        {
            int word = (int)((off >> 2) & 1), lane = (int)((off >> 1) & 1);
            var sec = (int)((off % Page) / 8);
            var regs = HasPbl();
            uint[] pbl = { regs ? Reg32("PBLDATA0") : pb[2 * sec], regs ? Reg32("PBLDATA1") : pb[2 * sec + 1] };
            if(a != pblArray || off / 8 != pblSection)
            {
                pbl[0] = pbl[1] = uint.MaxValue;
                pblArray = a;
                pblSection = off / 8;
            }
            if(size == 4)
            {
                pbl[word] = val;
            }
            else
            {
                // An 8-bit write puts its byte on both lanes of the halfword
                var half = size == 2 ? val & 0xFFFF : (val & 0xFF) * 0x0101;
                pbl[word] = (pbl[word] & ~(0xFFFFu << (16 * lane))) | (half << (16 * lane));
            }
            if(regs)
            {
                SetReg32("PBLDATA0", pbl[0]);
                SetReg32("PBLDATA1", pbl[1]);
            }
            pb[2 * sec] = pbl[0];
            pb[2 * sec + 1] = pbl[1];
            if(supportsEcc && Field("FLTCTRL", "FLTEN") != 0 &&
               (Reg32("FFLTADR") & ~7u) == (uint)(bases[a] + (off & ~7L)))
                SetReg32("FFLTPAR", (uint)Encode((ulong)pbl[0] | (ulong)pbl[1] << 32) << 16);
            SetReg32("ADDR", (uint)(off >> 1) & AddrMask());
            SetReg32("STATUS", Reg32("STATUS") | St("LOAD"));
            if(Field("CTRLB", "MANW") == 0 && off % Page + size == Page)
            {
                if(Ready()) WritePage(a, off);
                else Error(St("PROGE"));
            }
        }

        // Code running from an array: its fetches clear STATUS.PRM
        private bool CpuInArray()
        {
            if(!machine.SystemBus.TryGetCurrentCPU(out var cpu)) return false;
            ulong pc = cpu.PC;
            for(var a = 0; a < names.Count; a++)
            {
                if(pc >= (ulong)bases[a] && pc - (ulong)bases[a] < (ulong)sizes[a]) return true;
            }
            return false;
        }

        // -- hooks -----------------------------------------------------------------

        // DS60001632H 26.5.10, Table 26-5. Each column is the syndrome of
        // one data-bit error. Stored parity is inverted (the manual's
        // 0x12345678A5A5A5A5 example produces 0x8C); erased all-ones is valid.
        private static byte Encode(ulong data)
        {
            byte result = 0xFF;
            for(var i = 0; i < 64; i++) if((data & (1UL << i)) != 0) result ^= Syndromes[i];
            return result;
        }

        private static void Flip(int pointer, ref ulong data, ref byte code)
        {
            if(pointer >= 72) return;
            if(pointer == 0) { code ^= 1; return; }
            if((pointer & (pointer - 1)) == 0)
            {
                var bit = 1;
                for(var p = pointer; p > 1; p >>= 1) bit++;
                code ^= (byte)(1 << bit);
                return;
            }
            var index = 0;
            for(var p = 1; p < pointer; p++) if((p & (p - 1)) != 0) index++;
            data ^= 1UL << index;
        }

        private void Inject(long address, bool write, ref ulong data, ref byte code)
        {
            if(Field("FLTCTRL", "FLTEN") == 0 || (Reg32("FFLTADR") & ~7u) != (uint)address) return;
            var mode = Field("FLTCTRL", "FLTMD");
            if(mode != (write ? 6u : 4u) && mode != (write ? 7u : 5u)) return;
            Flip((int)Field("FFLTPTR", "FLT1PTR"), ref data, ref code);
            if((mode & 1) != 0) Flip((int)Field("FFLTPTR", "FLT2PTR"), ref data, ref code);
        }

        private ulong EccRead(int array, long offset, int size)
        {
            var aligned = offset & ~7L;
            var mem = mems[array];
            var data = (ulong)mem.ReadDoubleWord(aligned) | (ulong)mem.ReadDoubleWord(aligned + 4) << 32;
            var address = bases[array] + aligned;
            var code = parity.TryGetValue(address, out var saved) ? saved : Encode(data);
            var cpuAccess = machine.SystemBus.TryGetCurrentCPU(out var current);
            var debuggerMode = cpuAccess ? 0u : Field("DBGCTRL", "DBGECC");
            if(!cpuAccess && (debuggerMode & 1) != 0) return Slice(data, offset, size);
            Inject(address, false, ref data, ref code);
            if((Reg32("ECCCTRL") & (array == Main ? 1u : 2u)) != 0) return Slice(data, offset, size);
            var computed = Encode(data);
            var syndrome = (byte)(computed ^ code);
            if(syndrome == 0) return Slice(data, offset, size);
            var bit = Array.IndexOf(Syndromes, syndrome);
            var single = bit >= 0 || (syndrome & (syndrome - 1)) == 0;
            var oldFlags = Reg32("INTFLAG");
            var count = Field("ECCCTRL", "SECCNT");
            var notify = cpuAccess || debuggerMode == 2;
            if(single && count != 0) SetReg32("ECCCTRL", Reg32("ECCCTRL") - (1u << 8));
            if(notify)
            {
                var serr = Mask("INTFLAG", "SERR");
                var derr = Mask("INTFLAG", "DERR");
                var captured = Mask("INTFLAG", "FLTCAP");
                var flags = single ? (count == 0 ? serr : 0) : serr | derr;
                // Exact JH01 C0 observations, independently enabled per
                // array: even DED only generates SERR at pre-read count zero.
                // Existing sticky flags remain set; both defaults stay off.
                var gatedSerr = array == Main ? mainCounterGatedSerr : dataCounterGatedSerr;
                if(gatedSerr && count != 0) flags &= ~serr;
                if(Field("FLTCTRL", "FLTEN") != 0 && Field("FLTCTRL", "FLTMD") != 0)
                {
                    // A DED replaces an SEC capture; a DED capture remains
                    // locked until all of its associated flags are cleared.
                    var locked = (oldFlags & derr) != 0 ||
                        (single && (oldFlags & (serr | captured)) != 0);
                    if(!locked)
                    {
                        SetReg32("FFLTCAP", (uint)address);
                        SetReg32("FFLTPAR", code | (uint)computed << 16);
                        // C0's two kind bits describe newly generated SERR
                        // and DERR, not merely the decoded SEC/DED class.
                        var kind = gatedSerr ? ((count == 0 ? 1u : 0u) | (single ? 0u : 2u)) : (single ? 1u : 2u);
                        SetReg32("FFLTSYN", kind << 16 | syndrome);
                    }
                    if(captureFlagOnInjection || Field("FLTCTRL", "FLTMD") == 2) flags |= captured;
                }
                SetReg32("INTFLAG", oldFlags | flags);
                UpdateIrq();
            }
            if(single)
            {
                if(bit >= 0) data ^= 1UL << bit;
            }
            else if(cpuAccess && current is TranslationCPU cpu) BusError(cpu);
            return Slice(data, offset, size);
        }

        private static ulong Slice(ulong value, long offset, int size) =>
            (value >> (int)((offset & 7) * 8)) & (size == 4 ? uint.MaxValue : (1UL << (size * 8)) - 1);

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name != "STATUS" || !sideEffects || (stored & St("PRM")) == 0 || !CpuInArray())
            {
                return stored;
            }
            if(!prmSeen)
            {
                prmSeen = true;
                return stored;
            }
            stored &= ~St("PRM");
            Set(r, idx, stored);
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            Hook();
            if(supportsEcc)
            {
                if(r.Name == "ECCCTRL")
                {
                    // Disable bits can only return to zero at reset.
                    Set(r, idx, Get(r, idx) | (oldValue & 3));
                    return;
                }
                var oldFaultEnable = Field("FLTCTRL", "FLTEN") != 0;
                if(r.Name == "FLTCTRL")
                {
                    if((written & we & Mask("FLTCTRL", "FLTRST")) != 0)
                    {
                        foreach(var name in new[] { "FLTCTRL", "FFLTPTR", "FFLTADR", "FFLTCAP", "FFLTPAR", "FFLTSYN" }) SetReg32(name, 0);
                        return;
                    }
                    oldFaultEnable = (oldValue & Mask("FLTCTRL", "FLTEN")) != 0;
                }
                if(oldFaultEnable && (r.Name == "FFLTPTR" || r.Name == "FFLTADR" ||
                    (protectFaultMode && r.Name == "FLTCTRL" && ((Get(r, idx) ^ oldValue) & Mask("FLTCTRL", "FLTMD")) != 0)))
                {
                    Set(r, idx, oldValue);
                    if(protectedWriteBusError && machine.SystemBus.TryGetCurrentCPU(out var current) && current is TranslationCPU cpu) BusError(cpu);
                    return;
                }
            }
            if(r.Name == "ADDR")
            {
                Set(r, idx, Get(r, idx) & AddrMask());
                return;
            }
            if(r.Name != "CTRLA") return;
            var cmdMask = Mask("CTRLA", "CMD");
            var cmd = (written & cmdMask) >> (int)Ctz(cmdMask);
            var exMask = Mask("CTRLA", "CMDEX");
            if((written & exMask) >> (int)Ctz(exMask) != EnumOf("CTRLA", "CMDEX", "KEY") || !Ready())
            {
                Set(r, idx, oldValue);
                Error(St("PROGE"));
                return;
            }
            var addr = (long)Reg32("ADDR") * 2;
            var region = ArraySize(Main) / 16;
            var lockBits = Reg32("LOCK");
            if(cmd == Cmd("ER"))
            {
                if(Protected(addr)) Error(St("LOCKE"));
                else Erase(Main, addr, ErNs);
            }
            else if(cmd == Cmd("WP"))
            {
                WritePage(Main, addr);
            }
            else if(cmd == Cmd("DFER") || cmd == Cmd("DFWP"))
            {
                if(names.Count < 2) Error(St("PROGE"));
                else if(cmd == Cmd("DFER")) Erase(1, addr % ArraySize(1), DferNs);
                else WritePage(1, addr);
            }
            else if(cmd == Cmd("EAR") || cmd == Cmd("WAP"))
            {
                if(security) Error(St("PROGE"));
                else if(cmd == Cmd("EAR")) Busy(ErNs);
                else
                {
                    PbClear();
                    Busy(WpNs);
                }
            }
            else if(cmd == Cmd("LR") || cmd == Cmd("UR"))
            {
                var bit = 1u << (int)(addr / region);
                SetReg32("LOCK", cmd == Cmd("UR") ? lockBits | bit : lockBits & ~bit);
            }
            else if(cmd == Cmd("SPRM"))
            {
                prmSeen = false;
                SetReg32("STATUS", Reg32("STATUS") | St("PRM"));
            }
            else if(cmd == Cmd("CPRM"))
            {
                SetReg32("STATUS", Reg32("STATUS") & ~St("PRM"));
            }
            else if(cmd == Cmd("PBC"))
            {
                PbClear();
            }
            else if(cmd == Cmd("SSB"))
            {
                security = true;
                SetReg32("STATUS", Reg32("STATUS") | St("SB"));
            }
            else if(cmd == Cmd("INVALL"))
            {
                // no cache
            }
            else if(cmd == Cmd("SCEHL"))
            {
                if(!security) Error(St("PROGE"));
            }
            else
            {
                Set(r, idx, oldValue);
                Error(St("PROGE"));
            }
        }

        protected override void ResetHold()
        {
            timer?.Del();
            for(var i = 0; i < pb.Length; i++) pb[i] = uint.MaxValue;
            pblArray = Main;
            pblSection = 0;
            if(security) SetReg32("STATUS", Reg32("STATUS") | St("SB"));
        }

        private readonly List<string> names = new List<string>();
        private readonly List<long> bases = new List<long>(), sizes = new List<long>();
        private readonly List<MappedMemory> mems = new List<MappedMemory>();
        private readonly uint[] pb = new uint[Page / 4];
        private readonly uint bootSize;
        private readonly VTimer timer;
        private readonly bool supportsEcc;
        private readonly bool captureFlagOnInjection;
        private readonly bool protectedWriteBusError, protectFaultMode;
        private readonly Dictionary<long, byte> parity = new Dictionary<long, byte>();
        private static readonly byte[] Syndromes = {
            0x23,0x43,0x83,0x3D,0x45,0x85,0x89,0x49,0x46,0x86,0x07,0x7A,0x8A,0x0B,0x13,0x92,
            0x8C,0x0D,0x0E,0xF4,0x15,0x16,0x26,0x25,0x19,0x1A,0x1C,0xE9,0x2A,0x2C,0x4C,0x4A,
            0x32,0x34,0x38,0xD3,0x54,0x58,0x98,0x94,0x64,0x68,0x70,0xA7,0xA8,0xB0,0x31,0x29,
            0xC8,0xD0,0xE0,0x4F,0x51,0x61,0x62,0x52,0x91,0xA1,0xC1,0x9E,0xA2,0xC2,0xC4,0xA4
        };
        private int pblArray;
        private long pblSection;
        private bool security, prmSeen, hooked, faultHooked, faultPending;
        private ulong faultPc;
    }
}
