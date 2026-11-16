//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// DIVAS (U2258) for Renode: a port of the DIVAS of pp-qemu's
// hw/misc/mchp_sysctrl.c. Operations complete at once (STATUS.BUSY stays
// 0): a DIVISOR write divides (DS 21.5.4.3-21.5.4.5; by zero sets DBZ and
// gives 0, remainder DIVIDEND; INT_MIN / -1 gives INT_MIN without a flag),
// a SQRNUM write takes the integer square root and its remainder.
// The opt-in observedC0 path is exact-part/revision scoped by the platform:
// shared DIVISOR/SQRNUM latch, asynchronous results, AHB wait/fault behavior
// and the separate non-stalling IOBUS view. Sub-microsecond CPU/bus timing,
// clock gating, sleep and invalid IOBUS SQRNUM-while-busy side effects remain
// unqualified; the timer is a nominal 2-16-cycle functional approximation.
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.IRQControllers;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Divas : PP_RegBlock
    {
        public PP_Divas(IMachine machine, string table, long size = 0x400, bool observedC0 = false)
            : base(machine, table, size)
        {
            this.observedC0 = observedC0;
            if(observedC0)
            {
                timer = new VTimer(this, "divas", _ => Finish());
                foreach(var name in new[] { "CTRLA", "STATUS", "DIVIDEND", "DIVISOR", "RESULT", "REM", "SQRNUM" })
                {
                    var r = Find(name);
                    if(r != null) r.Flags |= FlagHookPreRead | FlagHookPostWrite;
                }
            }
        }

        private void Result(uint result, uint rem)
        {
            SetReg32("RESULT", result);
            SetReg32("REM", rem);
        }

        private const uint BusyMask = 1, DbzMask = 2;
        private readonly bool observedC0;
        private readonly VTimer timer;
        private bool busy, localBus, pendingDbz, faultHooked, faultPending;
        private uint pendingResult, pendingRem;
        private ulong faultPc;

        protected override void ResetHold()
        {
            timer?.Del();
            busy = false;
            faultPending = false;
        }

        private void Finish()
        {
            if(!busy) return;
            busy = false;
            timer.Del();
            Result(pendingResult, pendingRem);
            SetReg32("STATUS", (Reg32("STATUS") & ~BusyMask) | (pendingDbz ? DbzMask : 0));
        }

        private void Start(bool square)
        {
            // Arithmetic is computed at the trigger but committed at completion.
            // Legal SQRNUM and DIVISOR accesses share the physical input latch.
            var previousResult = Reg32("RESULT");
            var previousRem = Reg32("REM");
            var previousStatus = Reg32("STATUS");
            if(square)
            {
                var num = Reg32("SQRNUM");
                var root = Isqrt(num);
                Result(root, num - root * root);
            }
            else Divide();
            if(!observedC0) return;
            pendingResult = Reg32("RESULT"); pendingRem = Reg32("REM");
            pendingDbz = !square && Reg32("DIVISOR") == 0;
            Result(previousResult, previousRem);
            SetReg32("STATUS", previousStatus | BusyMask);
            busy = true;
            var cycles = 16;
            if(!square && Field("CTRLA", "DLZ") == 0)
            {
                var value = Reg32("DIVIDEND");
                if(Field("CTRLA", "SIGNED") != 0 && (value & 0x80000000u) != 0) value = ~value;
                var bits = 0;
                while(value != 0) { bits++; value >>= 1; }
                cycles = Math.Max(2, (bits + 1) / 2);
            }
            var hz = Peer<NVIC>("nvic")?.Frequency ?? 48000000UL;
            timer.Mod(NowNs() + (long)(((ulong)cycles * 1000000000UL + hz - 1) / hz));
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(observedC0 && busy && !localBus && sideEffects)
            {
                // The AHB view waits for the accelerator; IOBUS cannot wait.
                // Quantize upwards to a whole number of Renode CPU cycles to
                // avoid SkipTime's fractional-cycle warning and truncation.
                var remaining = Math.Max(0, timer.At - NowNs());
                if(remaining > 0 && machine.SystemBus.TryGetCurrentCPU(out var cpu) && cpu is TranslationCPU tcpu)
                {
                    ulong a = tcpu.PerformanceInMips, b = 1000;
                    while(b != 0) { var next = a % b; a = b; b = next; }
                    var quantum = 1000 / a;
                    tcpu.SkipTime(TimeInterval.FromNanoseconds(((ulong)remaining + quantum - 1) / quantum * quantum));
                }
                Finish();
                return Get(r, idx);
            }
            return stored;
        }

        private void BusError()
        {
            if(!machine.SystemBus.TryGetCurrentCPU(out var c) || !(c is TranslationCPU cpu)) return;
            if(!faultHooked)
            {
                faultHooked = true;
                cpu.AddHookAtInterruptBegin(n =>
                {
                    if(n != 4 || !faultPending) return;
                    faultPending = false;
                    cpu.PC = faultPc | 1UL;
                });
            }
            faultPc = cpu.PC; faultPending = true;
            cpu.RaiseException(4);
        }

        internal uint LocalRead(long offset, int width)
        {
            localBus = true;
            try { return width == 1 ? base.ReadByte(offset) : width == 2 ? base.ReadWord(offset) : base.ReadDoubleWord(offset); }
            finally { localBus = false; }
        }
        internal void LocalWrite(long offset, int width, uint value)
        {
            localBus = true;
            try
            {
                if(width == 1) base.WriteByte(offset, (byte)value);
                else if(width == 2) base.WriteWord(offset, (ushort)value);
                else base.WriteDoubleWord(offset, value);
            }
            finally { localBus = false; }
        }

        private void Divide()
        {
            uint dividend = Reg32("DIVIDEND"), divisor = Reg32("DIVISOR");
            int sdividend = (int)dividend, sdivisor = (int)divisor;
            if(divisor == 0)
            {
                SetReg32("STATUS", Reg32("STATUS") | Mask("STATUS", "DBZ"));
                Result(0, dividend);
            }
            else if(Field("CTRLA", "SIGNED") == 0)
            {
                Result(dividend / divisor, dividend % divisor);
            }
            else if(sdividend == int.MinValue && sdivisor == -1)
            {
                Result(unchecked((uint)int.MinValue), 0);   // no flag
            }
            else
            {
                Result((uint)(sdividend / sdivisor), (uint)(sdividend % sdivisor));
            }
        }

        // Integer square root, one result bit per step
        private static uint Isqrt(uint x)
        {
            uint root = 0;
            for(var bit = 1u << 30; bit != 0; bit >>= 2)
            {
                if(x >= root + bit)
                {
                    x -= root + bit;
                    root = (root >> 1) + bit;
                }
                else
                {
                    root >>= 1;
                }
            }
            return root;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(observedC0 && busy && (r.Name == "CTRLA" || r.Name == "DIVIDEND" || r.Name == "DIVISOR" || r.Name == "SQRNUM"))
            {
                Set(r, idx, oldValue);
                if(!localBus) BusError();
                else if(r.Name == "SQRNUM")
                    this.Log(LogLevel.Warning, "IOBUS SQRNUM write while BUSY: unimplemented invalid-operation side effects; do not rely on its result");
                return;
            }
            if(observedC0 && r.Name == "STATUS")
                SetReg32("STATUS", (Reg32("STATUS") & ~BusyMask) | (busy ? BusyMask : 0));
            if(r.Name == "DIVISOR")
            {
                if(observedC0) SetReg32("SQRNUM", Reg32("DIVISOR"));
                Start(false);
            }
            else if(r.Name == "SQRNUM")
            {
                if(observedC0) SetReg32("DIVISOR", Reg32("SQRNUM"));
                Start(true);
            }
        }
    }

    // A distinct view keeps IOBUS's non-stalling/no-error behavior separate
    // from the AHB view while preserving one shared accelerator state.
    public class PP_DivasIOBus : IBytePeripheral, IWordPeripheral, IDoubleWordPeripheral, IKnownSize
    {
        public PP_DivasIOBus(PP_Divas divas) { this.divas = divas; }
        public long Size => 0x20;
        public void Reset() { } // the owner resets the shared state
        public byte ReadByte(long offset) => (byte)divas.LocalRead(offset, 1);
        public ushort ReadWord(long offset) => (ushort)divas.LocalRead(offset, 2);
        public uint ReadDoubleWord(long offset) => divas.LocalRead(offset, 4);
        public void WriteByte(long offset, byte value) => divas.LocalWrite(offset, 1, value);
        public void WriteWord(long offset, ushort value) => divas.LocalWrite(offset, 2, value);
        public void WriteDoubleWord(long offset, uint value) => divas.LocalWrite(offset, 4, value);
        private readonly PP_Divas divas;
    }
}
