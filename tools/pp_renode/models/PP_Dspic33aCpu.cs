//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip dsPIC33A (33Axxx / dsPIC33AK / PIC32AK) CPU for MIT Renode 1.17:
// a TranslationCPU wrapper over tlib's native dsPIC33A core
// (platform-lib/<rid>/translate-dspic33a-le.so).
//
// Loaded via "include @PP_Dspic33aCpu.cs" before the platform .repl.
// Exposes 16x 32-bit working registers W0..W15 (W15 = upward-growing SP),
// 32-bit PC, SR, SPLIM, CORCON, INTCON, RCOUNT, DCOUNT, 64-bit accumulators
// ACCA/ACCB (as 32-bit low/high halves), FCR, DISIIPL, and 256 GPIO vector
// interrupt inputs.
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
    [GPIO(NumberOfInputs = 256)]
    public class PP_Dspic33aCpu : TranslationCPU
    {
        public PP_Dspic33aCpu(string cpuType, IMachine machine,
            uint resetPc = 0x800000, uint ivtBase = 0x800000, uint initSp = 0x4020,
            bool bootFromVector = false)
            : base(cpuType, machine, Endianess.LittleEndian)
        {
            ResetPc = resetPc;
            IvtBase = ivtBase;
            InitSp = initSp;
            BootFromVector = bootFromVector;
            SetRegisterValue32((int)Dspic33aRegisters.PC, resetPc);
            SetRegisterValue32((int)Dspic33aRegisters.W15, initSp);
        }

        public uint ResetPc
        {
            get => TlibDspic33aGetState(StateResetPc);
            set => TlibDspic33aSetState(StateResetPc, value);
        }

        public uint IvtBase
        {
            get => TlibDspic33aGetState(StateIvtBase);
            set => TlibDspic33aSetState(StateIvtBase, value);
        }

        public uint InitSp
        {
            get => TlibDspic33aGetState(StateSpReset);
            set => TlibDspic33aSetState(StateSpReset, value);
        }

        public bool BootFromVector
        {
            get => TlibDspic33aGetState(StateBootFromVec) != 0;
            set => TlibDspic33aSetState(StateBootFromVec, value ? 1u : 0u);
        }

        public uint Ipl => TlibDspic33aGetState(StateIpl);

        public void SetPendingIrq(int vector, int level)
        {
            TlibDspic33aSetPendingIrq(vector, level);
        }

        public override void OnGPIO(int number, bool value)
        {
            if(number >= 0 && number < 256)
            {
                TlibDspic33aSetIrqLine(number, value ? 1 : 0);
            }
            base.OnGPIO(number, value);
        }

        public event Action<int, int> CoreEvent;

        public override string Architecture => "dspic33a";

        public override string GDBArchitecture => "dspic33a";

        public override List<GDBFeatureDescriptor> GDBFeatures => new List<GDBFeatureDescriptor>();

        public override string[] AllLLVMTriples => new[] { "dspic33a" };

        public override string GetLLVMTriple(uint flags) => "dspic33a";

        public override string LLVMModel => Model;

        public override Endianess DisassemblyHexFormatting => Endianess.LittleEndian;

        public override void SetRegister(int register, RegisterValue value)
        {
            if(!Mapping.ContainsKey((Dspic33aRegisters)register))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            SetRegisterValue32(register, checked((uint)value));
        }

        public override RegisterValue GetRegister(int register)
        {
            if(!Mapping.TryGetValue((Dspic33aRegisters)register, out var r))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            return RegisterValue.Create(GetRegisterValue32(register), (uint)r.Width);
        }

        public override IEnumerable<CPURegister> GetRegisters()
        {
            return Mapping.Values.OrderBy(x => x.Index);
        }

        [Register]
        public override RegisterValue PC
        {
            get => GetRegisterValue32((int)Dspic33aRegisters.PC);
            set => SetRegisterValue32((int)Dspic33aRegisters.PC, checked((uint)(ulong)value));
        }

        [Register]
        public RegisterValue SR
        {
            get => GetRegisterValue32((int)Dspic33aRegisters.SR);
            set => SetRegisterValue32((int)Dspic33aRegisters.SR, checked((uint)(ulong)value));
        }

        [Register]
        public RegisterValue SPLIM
        {
            get => GetRegisterValue32((int)Dspic33aRegisters.SPLIM);
            set => SetRegisterValue32((int)Dspic33aRegisters.SPLIM, checked((uint)(ulong)value));
        }

        [Register]
        public RegisterValue CORCON
        {
            get => GetRegisterValue32((int)Dspic33aRegisters.CORCON);
            set => SetRegisterValue32((int)Dspic33aRegisters.CORCON, checked((uint)(ulong)value));
        }

        [Register]
        public RegisterValue INTCON
        {
            get => GetRegisterValue32((int)Dspic33aRegisters.INTCON);
            set => SetRegisterValue32((int)Dspic33aRegisters.INTCON, checked((uint)(ulong)value));
        }

        [Register]
        public RegisterValue RCOUNT
        {
            get => GetRegisterValue32((int)Dspic33aRegisters.RCOUNT);
            set => SetRegisterValue32((int)Dspic33aRegisters.RCOUNT, checked((uint)(ulong)value));
        }

        [Register]
        public RegisterValue DCOUNT
        {
            get => GetRegisterValue32((int)Dspic33aRegisters.DCOUNT);
            set => SetRegisterValue32((int)Dspic33aRegisters.DCOUNT, checked((uint)(ulong)value));
        }

        public RegistersGroup W { get; private set; }

        [Register]
        public RegisterValue W0 { get => GetRegisterValue32(0); set => SetRegisterValue32(0, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W1 { get => GetRegisterValue32(1); set => SetRegisterValue32(1, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W2 { get => GetRegisterValue32(2); set => SetRegisterValue32(2, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W3 { get => GetRegisterValue32(3); set => SetRegisterValue32(3, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W4 { get => GetRegisterValue32(4); set => SetRegisterValue32(4, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W5 { get => GetRegisterValue32(5); set => SetRegisterValue32(5, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W6 { get => GetRegisterValue32(6); set => SetRegisterValue32(6, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W7 { get => GetRegisterValue32(7); set => SetRegisterValue32(7, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W8 { get => GetRegisterValue32(8); set => SetRegisterValue32(8, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W9 { get => GetRegisterValue32(9); set => SetRegisterValue32(9, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W10 { get => GetRegisterValue32(10); set => SetRegisterValue32(10, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W11 { get => GetRegisterValue32(11); set => SetRegisterValue32(11, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W12 { get => GetRegisterValue32(12); set => SetRegisterValue32(12, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W13 { get => GetRegisterValue32(13); set => SetRegisterValue32(13, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W14 { get => GetRegisterValue32(14); set => SetRegisterValue32(14, checked((uint)(ulong)value)); }
        [Register]
        public RegisterValue W15 { get => GetRegisterValue32(15); set => SetRegisterValue32(15, checked((uint)(ulong)value)); }

        protected override void InitializeRegisters()
        {
            W = new RegistersGroup(
                Enumerable.Range(0, 16),
                i => GetRegister(i),
                (i, v) => SetRegister(i, v));
        }

        protected override Interrupt DecodeInterrupt(int number)
        {
            return Interrupt.Hard;
        }

        [Export]
        private void Dspic33aEvent(int ev, int arg)
        {
            CoreEvent?.Invoke(ev, arg);
            if(ev == 3)
            {
                this.Log(LogLevel.Warning, "dsPIC33A illegal/unimplemented opcode 0x{0:X8} at PC=0x{1:X8}",
                    (uint)arg, (uint)PC);
            }
        }

        private static readonly Dictionary<Dspic33aRegisters, CPURegister> Mapping = BuildMapping();

        private static Dictionary<Dspic33aRegisters, CPURegister> BuildMapping()
        {
            var map = new Dictionary<Dspic33aRegisters, CPURegister>();
            foreach(Dspic33aRegisters r in Enum.GetValues(typeof(Dspic33aRegisters)))
            {
                var general = r <= Dspic33aRegisters.SR;
                map[r] = new CPURegister((int)r, 32, isGeneral: general, isReadonly: false,
                    aliases: new[] { r.ToString() });
            }
            return map;
        }

        private const int StateResetPc = 0;
        private const int StateIvtBase = 1;
        private const int StateSpReset = 2;
        private const int StateIpl = 3;
        private const int StateBootFromVec = 4;
        private const int StateIrqVector = 5;
        private const int StateIrqLevel = 6;

#pragma warning disable 649
        [Import(Name = "tlib_set_register_value_32")]
        protected Action<int, uint> SetRegisterValue32;

        [Import(Name = "tlib_get_register_value_32")]
        protected Func<int, uint> GetRegisterValue32;

        [Import]
        private Action<int, int> TlibDspic33aSetIrqLine;

        [Import]
        private Action<int, int> TlibDspic33aSetPendingIrq;

        [Import]
        private Func<int, uint> TlibDspic33aGetState;

        [Import]
        private Action<int, uint> TlibDspic33aSetState;
#pragma warning restore 649

        public enum Dspic33aRegisters
        {
            W0 = 0, W1, W2, W3, W4, W5, W6, W7, W8, W9, W10, W11, W12, W13, W14, W15,
            PC = 16,
            SR = 17,
            SPLIM = 18,
            CORCON = 19,
            INTCON = 20,
            RCOUNT = 21,
            DCOUNT = 22,
            ACCAL = 23,
            ACCAH = 24,
            ACCBL = 25,
            ACCBH = 26,
            FCR = 27,
            DISIIPL = 28,
        }
    }
}
