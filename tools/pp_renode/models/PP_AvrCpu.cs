//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The AVR CPU for Renode: a TranslationCPU over tlib's AVR core
// (translate-avr-le.so, ported from pp-qemu's target/avr; see
// playbooks/renode-cores.md). Renode finds the core by Architecture:
// platform-lib/<rid>/translate-avr-le.so next to Renode, which the renode
// engine pack carries. Loaded with "include @PP_AvrCpu.cs" before the
// platform; nothing in Renode itself changes.
//
// cpuType: the core, as pp-qemu names it: "avr5", "avr51", "avr6",
// "avrxt" (AVR Dx/Ex, tinyAVR 0/1/2, megaAVR 0 up to 64 KB), "avrxt128"
// (AVR128Dx), "avrxt8k" (8 KB parts without JMP/CALL). initSp: SP after
// reset (the end of SRAM, as the data sheet's SP reset value).
//
// The address spaces on the system bus: flash (code) at 0, the data
// space at 0x800000 (pp-qemu's OFFSET_CODE and OFFSET_DATA). The CPU's
// own registers in the data space (SP, SREG, RAMPx, CPU.CCP on AVRxt)
// live in the core, never on the bus.
//
// Interrupts: GPIO input n is interrupt source n; on AVRxt that is the
// vector number, which the core arbitrates as CPUINT does (two levels,
// LVL0PRI round robin, LVL1VEC). The CPUINT registers are the core's:
// a CPUINT model reads and writes them through CpuintCtrla etc.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.CPU.Registers;
using Antmicro.Renode.Utilities.Binding;

using Endianess = ELFSharp.ELF.Endianess;

namespace Antmicro.Renode.Peripherals.CPU
{
    // Input n: interrupt source n (on AVRxt, vector n; 64-pin DB parts reach 64+)
    [GPIO(NumberOfInputs = 128)]
    public class PP_AvrCpu : TranslationCPU
    {
        public PP_AvrCpu(string cpuType, IMachine machine, uint initSp = 0)
            : base(cpuType, machine, Endianess.LittleEndian)
        {
            InitSp = initSp;
        }

        // SP after reset; applied now and at every reset
        public uint InitSp
        {
            get => TlibAvrGetState(StateInitSp);
            set
            {
                TlibAvrSetState(StateInitSp, value);
                SetRegisterValue32((int)AvrRegisters.SP, value);
            }
        }

        public override void OnGPIO(int number, bool value)
        {
            if(number >= 0 && number < 64)
            {
                TlibAvrSetIrq(number, value ? 1 : 0);
            }
            base.OnGPIO(number, value);
        }

        // The open CCP window: 1 IOREG, 2 SPM, 0 closed (CPU.CCP as read)
        public uint CcpStatus => TlibAvrGetState(StateCcp);

        public uint CpuintCtrla
        {
            get => TlibAvrGetState(StateCpuintCtrla);
            set => TlibAvrSetState(StateCpuintCtrla, value);
        }

        public uint CpuintStatus
        {
            get => TlibAvrGetState(StateCpuintStatus);
            set => TlibAvrSetState(StateCpuintStatus, value);
        }

        public uint CpuintLvl0Pri
        {
            get => TlibAvrGetState(StateCpuintLvl0Pri);
            set => TlibAvrSetState(StateCpuintLvl0Pri, value);
        }

        public uint CpuintLvl1Vec
        {
            get => TlibAvrGetState(StateCpuintLvl1Vec);
            set => TlibAvrSetState(StateCpuintLvl1Vec, value);
        }

        // Byte address of the vector table (CPUINT.CTRLA.IVSEL)
        public uint VectorBase
        {
            get => TlibAvrGetState(StateVectorBase);
            set => TlibAvrSetState(StateVectorBase, value);
        }

        public ulong PendingSources =>
            TlibAvrGetState(StateIntsrcLo) | (ulong)TlibAvrGetState(StateIntsrcHi) << 32;

        // The WDR instruction (a watchdog model restarts on it)
        public event Action WatchdogRestart;

        // AVRxt interrupts as they progress: (0 pend, 1 enter, 2 exit, vector)
        public event Action<int, int> InterruptEvent;

        public override string Architecture => "avr";

        public override string GDBArchitecture => "avr";

        public override List<GDBFeatureDescriptor> GDBFeatures => new List<GDBFeatureDescriptor>();

        public override string[] AllLLVMTriples => new[] { "avr" };

        public override string GetLLVMTriple(uint flags) => "avr";

        public override string LLVMModel => Model.StartsWith("avrxt") ? "avrxmega3" : Model;

        public override Endianess DisassemblyHexFormatting => Endianess.LittleEndian;

        public override void SetRegister(int register, RegisterValue value)
        {
            if(!Mapping.ContainsKey((AvrRegisters)register))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            SetRegisterValue32(register, checked((uint)value));
        }

        public override RegisterValue GetRegister(int register)
        {
            if(!Mapping.TryGetValue((AvrRegisters)register, out var r))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            // At its own width: GDB's 'g' packet for avr is r0-r31 and SREG
            // a byte each, SP two bytes, PC four
            return RegisterValue.Create(GetRegisterValue32(register), (uint)r.Width);
        }

        public override IEnumerable<CPURegister> GetRegisters()
        {
            return Mapping.Values.OrderBy(x => x.Index);
        }

        [Register]
        public override RegisterValue PC
        {
            get => GetRegisterValue32((int)AvrRegisters.PC);
            set => SetRegisterValue32((int)AvrRegisters.PC, value);
        }

        [Register]
        public RegisterValue SP
        {
            get => GetRegisterValue32((int)AvrRegisters.SP);
            set => SetRegisterValue32((int)AvrRegisters.SP, value);
        }

        [Register]
        public RegisterValue SREG
        {
            get => GetRegisterValue32((int)AvrRegisters.SREG);
            set => SetRegisterValue32((int)AvrRegisters.SREG, value);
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

        [Export]
        private void AvrWdr()
        {
            WatchdogRestart?.Invoke();
        }

        [Export]
        private void AvrIrqEvent(int ev, int vector)
        {
            InterruptEvent?.Invoke(ev, vector);
        }

        private static readonly Dictionary<AvrRegisters, CPURegister> Mapping = BuildMapping();

        private static Dictionary<AvrRegisters, CPURegister> BuildMapping()
        {
            var map = new Dictionary<AvrRegisters, CPURegister>();
            foreach(AvrRegisters r in Enum.GetValues(typeof(AvrRegisters)))
            {
                // the registers GDB's 'g' packet carries
                var general = r <= AvrRegisters.PC;
                var width = r == AvrRegisters.PC ? 32 : r == AvrRegisters.SP ? 16 : 8;
                map[r] = new CPURegister((int)r, width, isGeneral: general, isReadonly: false,
                    aliases: new[] { r.ToString() });
            }
            return map;
        }

        // arch/avr/arch_exports.h in tlib
        private const int StateCpuintCtrla = 0;
        private const int StateCpuintStatus = 1;
        private const int StateCpuintLvl0Pri = 2;
        private const int StateCpuintLvl1Vec = 3;
        private const int StateVectorBase = 4;
        private const int StateCcp = 5;
        private const int StateInitSp = 6;
        private const int StateIntsrcLo = 7;
        private const int StateIntsrcHi = 8;

#pragma warning disable 649
        [Import(Name = "tlib_set_register_value_32")]
        protected Action<int, uint> SetRegisterValue32;

        [Import(Name = "tlib_get_register_value_32")]
        protected Func<int, uint> GetRegisterValue32;

        [Import]
        private Action<int, int> TlibAvrSetIrq;

        [Import]
        private Func<int, uint> TlibAvrGetState;

        [Import]
        private Action<int, uint> TlibAvrSetState;
#pragma warning restore 649

        // tlib's arch/avr/cpu_registers.h (GDB's avr numbering, then the rest)
        public enum AvrRegisters
        {
            R0 = 0, R1, R2, R3, R4, R5, R6, R7, R8, R9, R10, R11, R12, R13, R14, R15,
            R16, R17, R18, R19, R20, R21, R22, R23, R24, R25, R26, R27, R28, R29, R30, R31,
            SREG = 32,
            SP = 33,
            PC = 34,
            RAMPD = 35,
            RAMPX = 36,
            RAMPY = 37,
            RAMPZ = 38,
            EIND = 39,
        }
    }
}
