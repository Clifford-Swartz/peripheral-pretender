//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The PIC32 MIPS CPU for Renode: a TranslationCPU over tlib's MIPS core
// (translate-mips-le.so, ported from QEMU 11's target/mips with pp-qemu's
// M4K, shadow register sets and EIC mode; see playbooks/renode-cores.md).
// Renode finds the core by Architecture: platform-lib/<rid>/
// translate-mips-le.so next to Renode, which the renode engine pack
// carries. Loaded with "include @PP_MipsCpu.cs" before the platform.
//
// cpuType: the core, as pp-qemu names it: "M4K" (PIC32MX: MIPS32 Release
// 2, MIPS16e, one GPR shadow set, EIC mode, the fixed mapping MMU).
//
// The CPU starts at the MIPS32 reset vector, 0xBFC00000 (kseg1, physical
// 0x1FC00000: the PIC32's boot flash). Addresses on the system bus are
// physical: kseg0/kseg1 map to the low 512 MB.
//
// Interrupts: in EIC mode (the PIC32's EVIC) the interrupt controller
// model calls EicRequest(level, vector, shadow set). The core timer
// (Count/Compare, at countFrequency: the PIC32's is half SYSCLK) and the
// two software interrupts (Cause.IP0/IP1) are the controller's inputs:
// CoreTimerChanged and SoftwareInterruptChanged report them. Without EIC
// GPIO input n (2..7) is Cause.IPn.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.CPU.Registers;
using Antmicro.Renode.Time;
using Antmicro.Renode.Utilities.Binding;

using Endianess = ELFSharp.ELF.Endianess;

namespace Antmicro.Renode.Peripherals.CPU
{
    [GPIO(NumberOfInputs = 8)]
    public class PP_MipsCpu : TranslationCPU
    {
        public PP_MipsCpu(string cpuType, IMachine machine, ulong countFrequency = 24000000)
            : base(cpuType, machine, Endianess.LittleEndian)
        {
            countHz = countFrequency == 0 ? 1 : countFrequency;
            compareHandler = CompareDue;
            built = true;
            Rearm();
        }

        // The Count register's rate (PIC32: SYSCLK / 2; the oscillator model
        // sets it as SYSCLK changes). The count so far is kept.
        public ulong CountFrequency
        {
            get => countHz;
            set
            {
                if(value == 0 || value == countHz)
                {
                    return;
                }
                var now = NowNs();
                countBase = CountAt(now);
                countBaseNs = now;
                countHz = value;
                Rearm();
            }
        }

        public override void Reset()
        {
            base.Reset();
            CoreTimer = false;
        }

        // EIC mode: the controller requests @level (0 none) for @vector
        // with shadow set @srs (pp-qemu's cpu_mips_eic_request)
        public void EicRequest(uint level, uint vector, uint srs)
        {
            TlibMipsEicRequest(level, vector, srs);
            base.OnGPIO(0, level != 0);
        }

        // The same with the vector's offset from EBase, which the controller
        // computes (PIC32MM: EBase + 0x200 + vector * (INTCON.VS << 3))
        public void EicRequestOffset(uint level, uint vector, uint offset, uint srs)
        {
            TlibMipsEicRequestOffset(level, vector, offset, srs);
            base.OnGPIO(0, level != 0);
        }

        public override void OnGPIO(int number, bool value)
        {
            // Without EIC: Cause.IPn (IP0 and IP1 are the software ones)
            TlibMipsSetIrqLine(number, value ? 1 : 0);
            var pending = (GetRegisterValue32((int)MipsRegisters.Cause) & 0xFF00) != 0;
            base.OnGPIO(0, pending);
        }

        // The core timer interrupt request (Count reached Compare; cleared
        // by a write to Compare): the EVIC's input
        public bool CoreTimer
        {
            get => coreTimer;
            private set
            {
                if(coreTimer == value)
                {
                    return;
                }
                coreTimer = value;
                CoreTimerChanged?.Invoke(value);
            }
        }

        public event Action<bool> CoreTimerChanged;

        // Cause.IP0/IP1 written: (which, level), the EVIC's CS0/CS1
        public event Action<int, bool> SoftwareInterruptChanged;

        // An interrupt taken: its vector (for a recorder)
        public event Action<int> InterruptEntered;

        public uint Count
        {
            get => MipsCountRead();
            set => TlibSetCount(value);
        }

        public uint ShadowRegister(int set, int reg) => TlibMipsGetShadowGpr(set, reg);

        public override string Architecture => "mips";

        public override string GDBArchitecture => "mips";

        public override List<GDBFeatureDescriptor> GDBFeatures => new List<GDBFeatureDescriptor>();

        public override string[] AllLLVMTriples => new[] { "mipsel" };

        public override string GetLLVMTriple(uint flags) => "mipsel";

        public override string LLVMModel => "mips32r2";

        public override Endianess DisassemblyHexFormatting => Endianess.LittleEndian;

        public override void SetRegister(int register, RegisterValue value)
        {
            if(!Mapping.ContainsKey(register))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            SetRegisterValue32(register, checked((uint)value));
        }

        public override RegisterValue GetRegister(int register)
        {
            if(!Mapping.ContainsKey(register))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            return RegisterValue.Create(GetRegisterValue32(register), 32);
        }

        public override IEnumerable<CPURegister> GetRegisters()
        {
            return Mapping.Values.OrderBy(x => x.Index);
        }

        // Bit 0 is the MIPS16e mode, as GDB's mips PC
        [Register]
        public override RegisterValue PC
        {
            get => GetRegisterValue32((int)MipsRegisters.PC);
            set => SetRegisterValue32((int)MipsRegisters.PC, value);
        }

        [Register]
        public RegisterValue SR
        {
            get => GetRegisterValue32((int)MipsRegisters.SR);
            set => SetRegisterValue32((int)MipsRegisters.SR, value);
        }

        [Register]
        public RegisterValue Cause
        {
            get => GetRegisterValue32((int)MipsRegisters.Cause);
            set => SetRegisterValue32((int)MipsRegisters.Cause, value);
        }

        public RegistersGroup R { get; private set; }

        protected override void InitializeRegisters()
        {
            R = new RegistersGroup(
                Enumerable.Range(0, 32),
                i => GetRegister(i),
                (i, v) => SetRegister(i, v));
        }

        protected override Interrupt DecodeInterrupt(int number)
        {
            return Interrupt.Hard;
        }

        // Virtual time now (ns), the CPU's progress in its block counted in
        private long NowNs()
        {
            // only from this CPU's own thread: Renode refuses it elsewhere (a
            // clock entry's callback, the monitor), with an [ERROR] in its log
            if(machine.SystemBus.TryGetCurrentCPU(out var current) && ReferenceEquals(current, this))
            {
                SyncTime();
            }
            return (long)machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;
        }

        private uint CountAt(long nowNs)
        {
            var ticks = (UInt128)(ulong)Math.Max(0, nowNs - countBaseNs) * countHz / 1000000000UL;
            return countBase + (uint)ticks;
        }

        private void TlibSetCount(uint value)
        {
            if(!built)
            {
                // the reset in the base constructor, before time is known
                countBase = value;
                return;
            }
            countBaseNs = NowNs();
            countBase = value;
            Rearm();
        }

        // The next match: Compare - Count ticks away (2^32 when equal), as a
        // one-shot clock entry at 1 GHz (the CPU stops at its instant)
        private void Rearm()
        {
            if(!built)
            {
                return;
            }
            var now = NowNs();
            var wait = (ulong)(uint)(compare - CountAt(now));
            if(wait == 0)
            {
                wait = 0x100000000UL;
            }
            var delay = (ulong)Math.Max(1, (long)((wait * 1000000000UL + countHz - 1) / countHz));
            var entry = new ClockEntry(delay, 1000000000, compareHandler, this, "compare", true,
                                       Direction.Ascending, WorkMode.OneShot, 1);
            machine.ClockSource.ExchangeClockEntryWith(compareHandler, _ => entry, () => entry);
        }

        private void CompareDue()
        {
            TlibMipsTimerExpired();
            CoreTimer = true;
            // QEMU's timer re-arms a full period on
            Rearm();
        }

        [Export]
        private uint MipsCountRead()
        {
            return built ? CountAt(NowNs()) : countBase;
        }

        [Export]
        private void MipsCountWrite(uint value)
        {
            TlibSetCount(value);
        }

        [Export]
        private void MipsCompareWrite(uint value)
        {
            compare = value;
            CoreTimer = false;
            Rearm();
        }

        [Export]
        private void MipsSoftIrq(int irq, int level)
        {
            SoftwareInterruptChanged?.Invoke(irq, level != 0);
        }

        [Export]
        private void MipsIrqEvent(int ev, int vector)
        {
            if(ev == 1)
            {
                InterruptEntered?.Invoke(vector);
            }
        }

        private readonly Action compareHandler;
        private readonly bool built;
        private ulong countHz;
        private uint countBase;
        private long countBaseNs;
        private uint compare;
        private bool coreTimer;

        private static readonly Dictionary<int, CPURegister> Mapping = BuildMapping();

        private static Dictionary<int, CPURegister> BuildMapping()
        {
            var map = new Dictionary<int, CPURegister>();
            // GDB's 'g' packet for mips: r0-r31, sr, lo, hi, bad, cause, pc,
            // the FPU's 32 + fsr, fir, then fp: 73 registers of 32 bits
            for(var i = 0; i <= 72; i++)
            {
                var name = i < 32 ? $"R{i}" : i <= 37 ? ((MipsRegisters)i).ToString() : $"G{i}";
                map[i] = new CPURegister(i, 32, isGeneral: true, isReadonly: false, aliases: new[] { name });
            }
            foreach(MipsRegisters r in Enum.GetValues(typeof(MipsRegisters)))
            {
                if((int)r >= 100)
                {
                    map[(int)r] = new CPURegister((int)r, 32, isGeneral: false, isReadonly: false,
                        aliases: new[] { r.ToString() });
                }
            }
            return map;
        }

#pragma warning disable 649
        [Import(Name = "tlib_set_register_value_32")]
        protected Action<int, uint> SetRegisterValue32;

        [Import(Name = "tlib_get_register_value_32")]
        protected Func<int, uint> GetRegisterValue32;

        [Import]
        private Action<uint, uint, uint> TlibMipsEicRequest;

        [Import]
        private Action<uint, uint, uint, uint> TlibMipsEicRequestOffset;

        [Import]
        private Action<int, int> TlibMipsSetIrqLine;

        [Import]
        private Action TlibMipsTimerExpired;

        [Import]
        private Func<int, int, uint> TlibMipsGetShadowGpr;
#pragma warning restore 649

        // tlib's arch/mips/cpu_registers.h (GDB's mips numbering, then CP0)
        public enum MipsRegisters
        {
            SR = 32,
            LO = 33,
            HI = 34,
            BadVAddr = 35,
            Cause = 36,
            PC = 37,
            EPC = 100,
            EBase = 101,
            IntCtl = 102,
            SRSCtl = 103,
            SRSMap = 104,
            Config0 = 105,
            Config1 = 106,
            Config2 = 107,
            Config3 = 108,
            PRId = 109,
            CountReg = 110,
            Compare = 111,
            ErrorEPC = 112,
            Debug = 113,
            DEPC = 114,
            HWREna = 115,
            HFlags = 116,
        }
    }
}
