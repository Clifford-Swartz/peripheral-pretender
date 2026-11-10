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
// Not on Renode: programming the NVM rows (EAR and WAP only take their
// time), the cache, ECC, SLEEPPRM, the AHB stalls.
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
            int gclkChannel = -1)   // samdc: the SAM C21's instance names one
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
            timer = new VTimer(this, "nvm", _ => Done());
            ResetHold();
        }

        private const int Page = 64, Row = 256, Main = 0;
        private const uint DataAbort = 4;              // tlib's EXCP_DATA_ABORT
        private const long ErNs = 777000, WpNs = 169000, DferNs = 768000, DfwpNs = 130000;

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
                    cpu.PC = faultPc;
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
            for(var i = 0; i < Page / 4; i++)
            {
                var w = (mem?.ReadDoubleWord(off + 4 * i) ?? uint.MaxValue) & pb[i];
                BitConverter.GetBytes(w).CopyTo(page, 4 * i);
            }
            Store(a, off, page);
            PbClear();
            Busy(ns);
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
        private int pblArray;
        private long pblSection;
        private bool security, prmSeen, hooked, faultHooked, faultPending;
        private ulong faultPc;
    }
}
