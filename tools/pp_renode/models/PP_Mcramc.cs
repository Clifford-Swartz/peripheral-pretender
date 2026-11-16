// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
// MCRAMC03727 3a0, observed PIC32CM5164JH01048 C0 scratch ECC subset.
// DS60001632H45 supplies the 32+7 syndrome matrix. C0 observations select
// the affine parity constant, scrub/capture values, quiet protected-write
// rejection, sticky capture data after W1C, and INTSTA PAC erratum2.7.1.
// Only injected words need stored parity; other mapped data is assumed valid.
// Explicit DSU/DMA accesses distinguish master errors from CPU data aborts.
// Uninitialized SRAM, instruction-fetch ECC, unaligned/other master paths,
// exact timing and complete reset/sleep/debug behavior are not qualified.
using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.Memory;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mcramc : PP_RegBlock, IPP_MasterMemory
    {
        public PP_Mcramc(IMachine machine, string table, long size = 0x400,
            string memory = "dram", long memoryBase = 0x20000000,
            long memorySize = 0x10000, int pacId = 12) : base(machine, table, size)
        {
            if(memorySize <= 0 || (memoryBase & 3) != 0 || (memorySize & 3) != 0)
                throw new ArgumentException("MCRAMC requires aligned SRAM geometry");
            memoryName = memory; ramBase = memoryBase; ramSize = memorySize; this.pacId = pacId;
            foreach(var name in new[] { "CTRLA", "INTENCLR", "INTENSET", "INTSTA", "FLTCTRL", "FLTPTR", "FLTADR", "ERRCADR", "ERRCPAR", "ERRCSYN" })
            {
                var r = Find(name);
                r.Flags |= FlagHookPreRead | FlagHookPostWrite;
                if((r.Flags & FlagReadOnly) == 0) r.Flags |= FlagPac;
            }
        }

        private static readonly byte[] Columns = {
            0x61,0x51,0x19,0x45,0x43,0x31,0x29,0x13,0x62,0x52,0x4A,0x46,
            0x32,0x2A,0x23,0x1A,0x2C,0x64,0x26,0x25,0x34,0x16,0x15,0x54,
            0x0B,0x58,0x1C,0x4C,0x38,0x0E,0x0D,0x49 };

        private static byte Encode(uint data)
        {
            byte code = 0x1F;
            for(var b = 0; b < 32; b++) if((data & (1u << b)) != 0) code ^= Columns[b];
            return code;
        }

        private static void Flip(uint pointer, ref uint data, ref byte code)
        {
            if(pointer < 32) data ^= 1u << (int)pointer;
            else if(pointer < 39) code ^= (byte)(1u << (int)(pointer - 32));
        }

        private void Inject(long aligned, ref uint data, ref byte code)
        {
            if(Field("FLTCTRL", "FLTEN") == 0 || (uint)aligned != Reg32("FLTADR")) return;
            var mode = Field("FLTCTRL", "FLTMD");
            if(mode != 1 && mode != 2) return;
            Flip(Field("FLTPTR", "FLT1PTR"), ref data, ref code);
            if(mode == 2) Flip(Field("FLTPTR", "FLT2PTR"), ref data, ref code);
        }

        private static uint Slice(uint word, long offset, int size) =>
            (word >> (int)((offset & 3) * 8)) & (size == 4 ? uint.MaxValue : (1u << (size * 8)) - 1);

        private void StoreWord(long aligned, uint data, bool propagateDoubleError = false)
        {
            // Observed C0 narrow RMW: propagate DERR with ECC[6:5] flipped,
            // so the updated raw bytes still fault on a later checked read.
            var code = (byte)(Encode(data) ^ (propagateDoubleError ? 0x60 : 0));
            Inject(aligned, ref data, ref code);
            if(code == Encode(data)) codes.Remove(aligned);
            else codes[aligned] = code;
            ram.WriteDoubleWord(aligned, data); // direct backing access, no recursive bus hook
        }

        private uint WriteData(long offset, uint value, int size)
        {
            var aligned = offset & ~3L;
            var injecting = Field("FLTCTRL", "FLTEN") != 0 && Reg32("FLTADR") == (uint)aligned;
            if(size == 4 && !injecting) { codes.Remove(aligned); return value; }
            if(!injecting && !codes.ContainsKey(aligned)) return value;
            uint word; var propagateDoubleError = false;
            if(size == 4) word = value;
            else
            {
                // C0: an internal RMW read logs DERR but the write commits.
                // Unmodified corrupt bytes remain and the new ECC is poisoned.
                propagateDoubleError = !ReadWord(aligned, out word);
                var shift = (int)((offset & 3) * 8);
                var mask = ((1u << (size * 8)) - 1) << shift;
                word = (word & ~mask) | ((value << shift) & mask);
            }
            StoreWord(aligned, word, propagateDoubleError);
            return Slice(ram.ReadDoubleWord(aligned), offset, size);
        }

        private bool ReadWord(long aligned, out uint data)
        {
            data = ram.ReadDoubleWord(aligned);
            if(Field("CTRLA", "ENABLE") == 0 || !codes.TryGetValue(aligned, out var stored)) return true;
            var syndrome = (byte)(Encode(data) ^ stored);
            if(syndrome == 0) return true;
            var bit = Array.IndexOf(Columns, syndrome);
            var single = bit >= 0 || (syndrome & (syndrome - 1)) == 0;
            var old = Reg32("INTSTA");
            if(single && bit >= 0) data ^= 1u << bit;
            if((old & 2) == 0 && (!single || (old & 1) == 0))
            {
                SetReg32("ERRCADR", (uint)aligned);
                SetReg32("ERRCPAR", single ? Encode(data) : stored);
                SetReg32("ERRCSYN", (single ? 0x4000u : 0x8000u) | syndrome);
            }
            SetReg32("INTSTA", old | (single ? 1u : 2u));
            if(single) StoreWord(aligned, data); // scrub can re-inject if FLTEN was left active
            UpdateIrq();
            return single;
        }

        public bool Contains(ulong address, int size) => size > 0 && size <= ramSize &&
            address >= (ulong)ramBase && address - (ulong)ramBase <= (ulong)(ramSize - size);

        private bool MasterAccess(ulong address, int size)
        {
            if(!Contains(address, size)) return false;
            if((size != 1 && size != 2 && size != 4) || (address & (ulong)(size - 1)) != 0)
            {
                this.Log(LogLevel.Warning, "mcramc: unimplemented unaligned/unsupported-width peripheral master access");
                return false;
            }
            if(ram == null) ram = Peer<IPeripheral>(memoryName) as MappedMemory;
            return ram != null;
        }

        public bool ReadForMaster(ulong address, int size, out uint value)
        {
            value = 0;
            if(!MasterAccess(address, size)) return false;
            var offset = (long)address - ramBase;
            var ok = ReadWord(offset & ~3L, out var word);
            value = Slice(word, offset, size);
            return ok;
        }

        public bool WriteForMaster(ulong address, int size, uint value)
        {
            if(!MasterAccess(address, size)) return false;
            var offset = (long)address - ramBase;
            var stored = WriteData(offset, value, size);
            switch(size)
            {
                case 1: ram.WriteByte(offset, (byte)stored); break;
                case 2: ram.WriteWord(offset, (ushort)stored); break;
                default: ram.WriteDoubleWord(offset, stored); break;
            }
            return true;
        }

        private uint ReadData(long offset, uint normal, int size)
        {
            var aligned = offset & ~3L;
            if(!codes.ContainsKey(aligned)) return normal;
            // Use Renode's bus-error contract: requesting a CPU exception from
            // an after-read hook can lose delivery after master traffic.
            if(!ReadWord(aligned, out var data))
                throw new Antmicro.Renode.Peripherals.Bus.BusAccessException(Antmicro.Renode.Peripherals.Bus.BusAccessError.GenericError);
            return Slice(data, offset, size);
        }

        private void Hook()
        {
            if(hooked) return;
            TranslationCPU cpu = null;
            foreach(var c in machine.SystemBus.GetCPUs()) if(c is TranslationCPU t) cpu = t;
            if(cpu == null || (ram = Peer<IPeripheral>(memoryName) as MappedMemory) == null) return;
            hooked = true;
            for(long p = 0; p < ramSize; p += 0x400) cpu.SetPageAccessViaIo((ulong)(ramBase + p));
            machine.SystemBus.SetHookBeforePeripheralWrite<uint>(ram, (v,o) => WriteData(o,v,4), null);
            machine.SystemBus.SetHookBeforePeripheralWrite<ushort>(ram, (v,o) => (ushort)WriteData(o,v,2), null);
            machine.SystemBus.SetHookBeforePeripheralWrite<byte>(ram, (v,o) => (byte)WriteData(o,v,1), null);
            machine.SystemBus.SetHookAfterPeripheralRead<uint>(ram, (v,o) => ReadData(o,v,4), null);
            machine.SystemBus.SetHookAfterPeripheralRead<ushort>(ram, (v,o) => (ushort)ReadData(o,v,2), null);
            machine.SystemBus.SetHookAfterPeripheralRead<byte>(ram, (v,o) => (byte)ReadData(o,v,1), null);
        }

        protected override bool AllowBusWrite(long offset, int size, uint value)
        {
            var pac = Peer<PP_Pac>("pac");
            var r = Lookup((int)offset, out _);
            if(r == null) return true;
            var protectedWrite = pac != null && pac.IsWriteProtected(pacId) && (r.Flags & FlagPac) != 0;
            if(Field("FLTCTRL", "FLTEN") != 0)
            {
                protectedWrite |= r.Name == "FLTPTR" || r.Name == "FLTADR";
                if(r.Name == "FLTCTRL")
                {
                    var shift = (int)((offset - r.Offset) % r.Stride) * 8;
                    var lanes = (size == 4 ? uint.MaxValue : (1u << (size * 8)) - 1) << shift;
                    protectedWrite |= (((value << shift) ^ Reg32("FLTCTRL")) & lanes & Mask("FLTCTRL", "FLTMD")) != 0;
                }
            }
            if(!protectedWrite) return true;
            pac?.PeripheralError(pacId); return false; // observed C0: no CPU abort
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects) { Hook(); return stored; }
        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we) { Hook(); }
        protected override bool IrqPending() => (Reg32("INTSTA") & Reg32("INTENSET") & 3) != 0;

        // A controller interface reset does not erase SRAM or its stored ECC.
        private readonly Dictionary<long,byte> codes = new Dictionary<long,byte>();
        private readonly string memoryName;
        private readonly long ramBase, ramSize;
        private readonly int pacId;
        private MappedMemory ram;
        private bool hooked;
    }
}
