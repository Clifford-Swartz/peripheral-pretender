//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The enhanced mid-range PIC16 CPU for Renode: a TranslationCPU over
// tlib's PIC16 core (translate-pic16-le.so, ported from pp-qemu's
// target/pic16; see playbooks/renode-cores.md). Renode finds the core by
// Architecture: platform-lib/<rid>/translate-pic16-le.so next to Renode,
// which the renode engine pack carries. Loaded with "include
// @PP_Pic16Cpu.cs" before the platform; nothing in Renode itself changes.
//
// cpuType: "pic16f1", the one core of every enhanced mid-range part (the
// parts differ in their device, PP_Pic16Soc).
//
// The address spaces on the system bus: program memory at 0, two bytes a
// word (the PC is a byte address here, as in pp-qemu's GDB stub), the
// 13-bit data space at 0x10000 (pp-qemu's OFFSET_CODE and OFFSET_DATA).
// The core registers (x00h-x0Bh of every bank: W, STATUS, BSR, FSRs...)
// live in the core and never reach the bus from the CPU. The device
// shares its data memory with the core (SetMemory): GPRs are read and
// written there without a bus access, SFRs go to the bus.
//
// Interrupts: input 0 is PIR0 & PIE0 (not gated by PEIE), input 1 any
// other PIRn & PIEn; the core takes them with INTCON.GIE (and PEIE).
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
    [GPIO(NumberOfInputs = 2)]
    public class PP_Pic16Cpu : TranslationCPU
    {
        public PP_Pic16Cpu(string cpuType, IMachine machine)
            : base(cpuType, machine, Endianess.LittleEndian)
        {
        }

        public override void OnGPIO(int number, bool value)
        {
            TlibPic16SetIrq(number, value ? 1 : 0);
            base.OnGPIO(number, TlibPic16GetState(StateIrqLevel) != 0);
        }

        // The device's properties (pp-qemu's PIC16CPU properties)
        public bool Stvren
        {
            get => TlibPic16GetState(StateStvren) != 0;
            set => TlibPic16SetState(StateStvren, value ? 1u : 0u);
        }

        public uint IntconImpl
        {
            get => TlibPic16GetState(StateIntconImpl);
            set => TlibPic16SetState(StateIntconImpl, value);
        }

        public uint TrisBase
        {
            get => TlibPic16GetState(StateTrisBase);
            set => TlibPic16SetState(StateTrisBase, value);
        }

        public uint EepromSize
        {
            get => TlibPic16GetState(StateEepromSize);
            set => TlibPic16SetState(StateEepromSize, value);
        }

        public uint FlashWords
        {
            get => TlibPic16GetState(StateFlashWords);
            set => TlibPic16SetState(StateFlashWords, value);
        }

        // The device's data memory and its GPR map (8 KB each, unmanaged,
        // owned by the device for the machine's life)
        public void SetMemory(IntPtr mem, IntPtr kind)
        {
            TlibPic16SetMemory((ulong)mem.ToInt64(), (ulong)kind.ToInt64());
        }

        // A core register as data memory shows it (offset in a bank)
        public byte CoreRead(uint offset) => (byte)TlibPic16CoreRead(offset);

        public void CoreWrite(uint offset, byte value) => TlibPic16CoreWrite(offset, value);

        // CLRWDT (false) or SLEEP (true): a watchdog model restarts
        public event Action<bool> WatchdogRestart;

        // A reset cause for PCON0 (0 RESET, 1 stack overflow, 2 underflow);
        // true: the device resets for it
        public event Action<int, bool> ResetCause;

        // A data EEPROM byte through an FSR
        public Func<uint, byte> EepromRead { get; set; }

        public override string Architecture => "pic16";

        public override string GDBArchitecture => "pic16";

        public override List<GDBFeatureDescriptor> GDBFeatures => new List<GDBFeatureDescriptor>();

        // LLVM has no PIC16: no disassembly
        public override string[] AllLLVMTriples => new string[0];

        public override string GetLLVMTriple(uint flags) => "pic16";

        public override string LLVMModel => "pic16";

        public override Endianess DisassemblyHexFormatting => Endianess.LittleEndian;

        public override void SetRegister(int register, RegisterValue value)
        {
            if(!Mapping.ContainsKey((Pic16Registers)register))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            SetRegisterValue32(register, checked((uint)value));
        }

        public override RegisterValue GetRegister(int register)
        {
            if(!Mapping.TryGetValue((Pic16Registers)register, out var r))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            // At its own width: pp-qemu's 'g' packet is W, STATUS, BSR and
            // PCLATH a byte each, FSR0 and FSR1 two bytes, STKPTR a byte, PC
            // four
            return RegisterValue.Create(GetRegisterValue32(register), (uint)r.Width);
        }

        public override IEnumerable<CPURegister> GetRegisters()
        {
            return Mapping.Values.OrderBy(x => x.Index);
        }

        [Register]
        public override RegisterValue PC
        {
            get => GetRegisterValue32((int)Pic16Registers.PC);
            set => SetRegisterValue32((int)Pic16Registers.PC, value);
        }

        [Register]
        public RegisterValue W
        {
            get => GetRegisterValue32((int)Pic16Registers.W);
            set => SetRegisterValue32((int)Pic16Registers.W, value);
        }

        [Register]
        public RegisterValue STATUS
        {
            get => GetRegisterValue32((int)Pic16Registers.STATUS);
            set => SetRegisterValue32((int)Pic16Registers.STATUS, value);
        }

        [Register]
        public RegisterValue BSR
        {
            get => GetRegisterValue32((int)Pic16Registers.BSR);
            set => SetRegisterValue32((int)Pic16Registers.BSR, value);
        }

        [Register]
        public RegisterValue STKPTR
        {
            get => GetRegisterValue32((int)Pic16Registers.STKPTR);
            set => SetRegisterValue32((int)Pic16Registers.STKPTR, value);
        }

        [Register]
        public RegisterValue TOS
        {
            get => GetRegisterValue32((int)Pic16Registers.TOS);
            set => SetRegisterValue32((int)Pic16Registers.TOS, value);
        }

        protected override Interrupt DecodeInterrupt(int number)
        {
            return Interrupt.Hard;
        }

        [Export]
        private void Pic16Clrwdt(int sleep)
        {
            WatchdogRestart?.Invoke(sleep != 0);
        }

        [Export]
        private void Pic16ResetCause(int cause, int reset)
        {
            ResetCause?.Invoke(cause, reset != 0);
            if(reset != 0 && ResetCause == null)
            {
                // No device to make it: the machine resets anyway
                machine.RequestReset();
            }
        }

        [Export]
        private uint Pic16EepromRead(uint addr)
        {
            return EepromRead?.Invoke(addr) ?? 0;
        }

        private static readonly Dictionary<Pic16Registers, CPURegister> Mapping = BuildMapping();

        private static Dictionary<Pic16Registers, CPURegister> BuildMapping()
        {
            var map = new Dictionary<Pic16Registers, CPURegister>();
            foreach(Pic16Registers r in Enum.GetValues(typeof(Pic16Registers)))
            {
                // the registers pp-qemu's 'g' packet carries
                var general = r <= Pic16Registers.PC;
                var width = r == Pic16Registers.PC ? 32
                    : (r == Pic16Registers.FSR0 || r == Pic16Registers.FSR1
                       || r == Pic16Registers.TOS || r == Pic16Registers.SHAD_FSR0
                       || r == Pic16Registers.SHAD_FSR1) ? 16 : 8;
                map[r] = new CPURegister((int)r, width, isGeneral: general, isReadonly: false,
                    aliases: new[] { r.ToString() });
            }
            return map;
        }

        // arch/pic16/arch_exports.h in tlib
        private const int StateStvren = 0;
        private const int StateIntconImpl = 1;
        private const int StateTrisBase = 2;
        private const int StateEepromSize = 3;
        private const int StateFlashWords = 4;
        private const int StateIrqLevel = 5;

#pragma warning disable 649
        [Import(Name = "tlib_set_register_value_32")]
        protected Action<int, uint> SetRegisterValue32;

        [Import(Name = "tlib_get_register_value_32")]
        protected Func<int, uint> GetRegisterValue32;

        [Import]
        private Action<int, int> TlibPic16SetIrq;

        [Import]
        private Func<int, uint> TlibPic16GetState;

        [Import]
        private Action<int, uint> TlibPic16SetState;

        [Import]
        private Action<ulong, ulong> TlibPic16SetMemory;

        [Import]
        private Func<uint, uint> TlibPic16CoreRead;

        [Import]
        private Action<uint, uint> TlibPic16CoreWrite;
#pragma warning restore 649

        // tlib's arch/pic16/cpu_registers.h (pp-qemu's GDB numbering, then
        // the rest of the core)
        public enum Pic16Registers
        {
            W = 0,
            STATUS = 1,
            BSR = 2,
            PCLATH = 3,
            FSR0 = 4,
            FSR1 = 5,
            STKPTR = 6,
            PC = 7,
            INTCON = 8,
            TOS = 9,
            SHAD_STATUS = 10,
            SHAD_W = 11,
            SHAD_BSR = 12,
            SHAD_PCLATH = 13,
            SHAD_FSR0 = 14,
            SHAD_FSR1 = 15,
        }
    }
}
