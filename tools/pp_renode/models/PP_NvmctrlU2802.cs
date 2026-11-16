//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// NVMCTRL U2802 (SAM L1x, PIC32CM LE00/LS00/LS60) for Renode: a port of
// pp-qemu's hw/misc/mchp_nvmctrl_u2802.c (DS60001513J chapter 30).
//   - Writes to an array load the one 64-byte page buffer that FLASH and
//     DATA FLASH share and leave their address in ADDR (ARRAY << 22 |
//     offset); an 8-bit write is a bus error. Write Page programs the page
//     ADDR names, bits only falling, and clears the buffer; with CTRLC.MANW
//     = 0 loading the last location of a page does the same. Erase Row sets
//     the 256-byte row to ones. A wrong CMDEX raises KEYE; a command that
//     does not exist, or a location that cannot be written, PROGE.
//   - Data flash is read-while-write: code runs on while it erases (6 ms)
//     or programs (2.5 ms), STATUS.READY low and DONE to come
//     (DS60001615L NVM_9, NVM_11). Main flash stalls the CPU that fetches
//     from it, so its commands take no time: READY reads 1 and DONE is up
//     at once. The array changes at once either way; a command during a
//     busy spell is taken.
//   - SULCK/NSULCK are stored (LOCKE never rises); tamper erase, the
//     scrambling key, DAL, NONSEC and NSCHK only hold their values.
// The arrays (@arrays: "name:base:size,...", main flash first, then data
// flash) are Renode memories whose data accesses go over the bus from the
// first command or ADDR write on, as PP_Nvmctrl does (a write hook loads the
// page buffer and leaves the array as it was).
// Not on Renode: programming the NVM rows (user row, BOCOR), which are a
// read-only Python peripheral here: a page or row command on them is
// taken (DONE) but changes nothing.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.Memory;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_NvmctrlU2802 : PP_RegBlock
    {
        public PP_NvmctrlU2802(IMachine machine, string table, long size = 0x400,
            string arrays = "")
            : base(machine, table, size)
        {
            foreach(var item in arrays.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                var f = item.Split(':');
                names.Add(f[0]);
                bases.Add(Convert.ToInt64(f[1], 16));
                sizes.Add(Convert.ToInt64(f[2], 16));
                mems.Add(null);
            }
            timer = new VTimer(this, "nvm", _ => Ready());
            ResetHold();
        }

        private const int Page = 64, Row = 256, Main = 0, DataFlash = 1, Rows = 2;
        private const int ArrayShift = 22;
        private const uint OffsetMask = (1u << ArrayShift) - 1, Key = 0xA5;
        private const uint DataAbort = 4;              // tlib's EXCP_DATA_ABORT
        private const long EraseNs = 6000000, WriteNs = 2500000;
        // NVM rows software can write, from the rows' base
        private const long UserRow = 0x4000, Bocor = 0xC000;

        private void Flag(string name) => SetReg32("INTFLAG", Reg32("INTFLAG") | Mask("INTFLAG", name));

        private void PbClear()
        {
            for(var i = 0; i < pb.Length; i++) pb[i] = uint.MaxValue;
            loaded = false;
        }

        // The array and offset ADDR names; false when no such location can
        // change
        private bool Target(out int a, out long off)
        {
            var addr = Reg32("ADDR");
            a = (int)(addr >> ArrayShift);
            off = addr & OffsetMask;
            if(a == Rows)
            {
                var row = off & ~(long)(Row - 1);
                return row == UserRow || row == Bocor;
            }
            return a < sizes.Count && off < sizes[a];
        }

        private void Done(int a, long ns)
        {
            if(a == DataFlash)
            {
                timer.Mod(NowNs() + ns);
            }
            else
            {
                Flag("DONE");
            }
        }

        private void Ready()
        {
            Flag("DONE");
            UpdateIrq();
        }

        private void Store(int a, long off, byte[] buf)
        {
            if(a < mems.Count) mems[a]?.WriteBytes(off, buf);
        }

        private void WritePage()
        {
            if(!Target(out var a, out var off))
            {
                Flag("PROGE");
                return;
            }
            off &= ~(long)(Page - 1);
            if(a < mems.Count && mems[a] != null)
            {
                var page = new byte[Page];
                for(var i = 0; i < Page / 4; i++)
                {
                    var w = mems[a].ReadDoubleWord(off + 4 * i) & pb[i];
                    BitConverter.GetBytes(w).CopyTo(page, 4 * i);
                }
                Store(a, off, page);
            }
            PbClear();
            Done(a, WriteNs);
        }

        private void EraseRow()
        {
            if(!Target(out var a, out var off))
            {
                Flag("PROGE");
                return;
            }
            var ones = new byte[Row];
            for(var i = 0; i < Row; i++) ones[i] = 0xFF;
            Store(a, off & ~(long)(Row - 1), ones);
            Done(a, EraseNs);
        }

        // -- the arrays --------------------------------------------------------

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
                    BusError(cpu);
                    return mem.ReadByte(off);
                }, null);
            }
        }

        // An 8-bit write to an array: a bus error on the store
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

        // A write of @size bytes to array @a at @off loads the page buffer
        private void Load(int a, long off, uint val, int size)
        {
            var word = (int)((off % Page) / 4);
            pb[word] = size == 4 ? val :
                (pb[word] & ~(0xFFFFu << (int)(8 * (off & 2)))) | ((val & 0xFFFF) << (int)(8 * (off & 2)));
            loaded = true;
            SetReg32("ADDR", ((uint)a << ArrayShift) | (uint)off);
            if(Field("CTRLC", "MANW") == 0 && off % Page + size == Page) WritePage();
            UpdateIrq();
        }

        // -- hooks -------------------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name != "STATUS") return stored;
            return (timer.Armed ? 0 : Mask("STATUS", "READY")) |
                   (loaded ? Mask("STATUS", "LOAD") : 0) |
                   (prm ? Mask("STATUS", "PRM") : 0);
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "CTRLA" || r.Name == "ADDR") Hook();
            if(r.Name != "CTRLA") return;
            if(Field("CTRLA", "CMDEX") != Key)
            {
                Flag("KEYE");
            }
            else
            {
                Command(Field("CTRLA", "CMD"));
            }
            Set(r, idx, 0);
            UpdateIrq();
        }

        private uint Cmd(string name)
        {
            try
            {
                return EnumOf("CTRLA", "CMD", name);
            }
            catch(Exception)
            {
                return uint.MaxValue;
            }
        }

        private void Command(uint cmd)
        {
            if(cmd == Cmd("ER"))
            {
                EraseRow();
                return;
            }
            if(cmd == Cmd("WP"))
            {
                WritePage();
                return;
            }
            if(cmd == Cmd("SPRM")) prm = true;
            else if(cmd == Cmd("CPRM")) prm = false;
            else if(cmd == Cmd("PBC")) PbClear();
            else if(cmd == Cmd("INVALL") || cmd == Cmd("SDAL0")) { }
            else
            {
                Flag("PROGE");
                return;
            }
            Flag("DONE");
        }

        protected override void ResetHold()
        {
            timer?.Del();
            for(var i = 0; i < pb.Length; i++) pb[i] = uint.MaxValue;
            loaded = false;
            prm = false;
        }

        private readonly List<string> names = new List<string>();
        private readonly List<long> bases = new List<long>(), sizes = new List<long>();
        private readonly List<MappedMemory> mems = new List<MappedMemory>();
        private readonly uint[] pb = new uint[Page / 4];
        private readonly VTimer timer;
        private bool loaded, prm, hooked, faultHooked, faultPending;
        private ulong faultPc;
    }
}
