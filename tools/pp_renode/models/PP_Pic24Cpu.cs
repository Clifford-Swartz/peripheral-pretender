//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The PIC24 / dsPIC CPU for Renode: a TranslationCPU over tlib's PIC24
// core (translate-pic24-le.so, ported from pp-qemu's target/pic24; see
// playbooks/renode-cores.md). Renode finds the core by Architecture:
// platform-lib/<rid>/translate-pic24-le.so next to Renode, which the
// renode engine pack carries. Loaded with "include @PP_Pic24Cpu.cs" before
// the platform; nothing in Renode itself changes.
//
// cpuType: the core, as pp-qemu names it: "pic24f" (PIC24F, PIC24H),
// "pic24e" (PIC24E: the E encodings, the stack from 0x1000), "dspic33"
// (dsPIC33E/C: PIC24E and the DSP engine). coreRegsEnd: the end of the
// CPU's own registers in the data space (0x80 on PIC24F; the device's
// first SFR on the others). sfrEnd: the end of the SFRs.
//
// The address spaces on the system bus, as pp-qemu lays them out: program
// word P at 2 * P (four bytes, the fourth the phantom byte), the data
// space at 0x04000000. The CPU's own registers in the data space (W0-W15,
// SPLIM, SR, CORCON, ..., the dsPIC's accumulators and DO registers) live
// in the core, never on the bus. PC is the program address P (pp-qemu's
// gdbstub); a breakpoint's address is the bus address 2 * P.
//
// Interrupts: the SoC's interrupt controller (PP_Pic24Soc) arbitrates
// IFS/IEC/IPC and pushes its best request with SetPendingIrq(vector,
// level); the core compares it with the CPU's level, as pp-qemu's
// pic24_cpu_set_irq() does. Traps are the core's. What the SoC must know
// of (a trap's INTCON1 flag, RESET, PWRSAV, the vector taken) comes back
// as CoreEvent; TBLWTL/TBLWTH as TableWrite.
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
    public class PP_Pic24Cpu : TranslationCPU
    {
        public PP_Pic24Cpu(string cpuType, IMachine machine, uint coreRegsEnd = 0x80, uint sfrEnd = 0)
            : base(cpuType, machine, Endianess.LittleEndian)
        {
            CoreRegsEnd = coreRegsEnd;
            SfrEnd = sfrEnd;
        }

        // The end of the SFRs: an instruction that reaches them ends its
        // translation block, as in pp-qemu (0: no such boundaries)
        public uint SfrEnd
        {
            get => TlibPic24GetState(StateIoEnd);
            set => TlibPic24SetState(StateIoEnd, value);
        }

        // The end of the CPU's registers in the data space
        public uint CoreRegsEnd
        {
            get => TlibPic24GetState(StateCoreRegsEnd);
            set => TlibPic24SetState(StateCoreRegsEnd, value);
        }

        // W15 after reset (0x0800 PIC24F, 0x1000 PIC24E/dsPIC)
        public uint SpReset => TlibPic24GetState(StateSpReset);

        // The interrupt controller's best request: IRQ @vector (-1: none)
        // at priority @level
        public void SetPendingIrq(int vector, int level)
        {
            TlibPic24SetIrq(vector, level);
        }

        public int PendingVector => (int)TlibPic24GetState(StateIrqVector);

        public int PendingLevel => (int)TlibPic24GetState(StateIrqLevel);

        public void RaiseTrap(int n)
        {
            TlibPic24RaiseTrap(n);
        }

        // DISICNT (INTCON2.DISI reads it), SR.IPL (INTTREG.ILR)
        public uint DisiCount => TlibPic24GetState(StateDisicnt);

        public uint Ipl => TlibPic24GetState(StateIpl);

        // tlib's PIC24CpuEvent (arch/pic24/cpu.h) and its argument
        public event Action<int, int> CoreEvent;

        // TBLWTL/TBLWTH: program address, value, the high word, size
        public event Action<uint, uint, bool, int> TableWrite;

        public override string Architecture => "pic24";

        public override string GDBArchitecture => "pic24";

        public override List<GDBFeatureDescriptor> GDBFeatures => new List<GDBFeatureDescriptor>();

        // LLVM has no PIC24: Renode cannot disassemble it
        public override string[] AllLLVMTriples => new[] { "pic24" };

        public override string GetLLVMTriple(uint flags) => "pic24";

        public override string LLVMModel => Model;

        public override Endianess DisassemblyHexFormatting => Endianess.LittleEndian;

        public override void SetRegister(int register, RegisterValue value)
        {
            if(!Mapping.ContainsKey((Pic24Registers)register))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            SetRegisterValue32(register, checked((uint)value));
        }

        public override RegisterValue GetRegister(int register)
        {
            if(!Mapping.TryGetValue((Pic24Registers)register, out var r))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            // At its own width: pp-qemu's 'g' packet is W0-W15 two bytes
            // each, PC four, SR two
            return RegisterValue.Create(GetRegisterValue32(register), (uint)r.Width);
        }

        public override IEnumerable<CPURegister> GetRegisters()
        {
            return Mapping.Values.OrderBy(x => x.Index);
        }

        [Register]
        // The bus address of the instruction (2 * P), as tlib's translation
        // blocks and breakpoints (Renode runs a breakpoint's hooks by PC);
        // register PC (GDB's, GetRegister) is the program address P
        public override RegisterValue PC
        {
            get => GetRegisterValue32((int)Pic24Registers.PC) * 2;
            set => SetRegisterValue32((int)Pic24Registers.PC, (uint)(ulong)value / 2);
        }

        [Register]
        public RegisterValue SR
        {
            get => GetRegisterValue32((int)Pic24Registers.SR);
            set => SetRegisterValue32((int)Pic24Registers.SR, value);
        }

        [Register]
        public RegisterValue CORCON
        {
            get => GetRegisterValue32((int)Pic24Registers.CORCON);
            set => SetRegisterValue32((int)Pic24Registers.CORCON, value);
        }

        public RegistersGroup W { get; private set; }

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
        private void Pic24Event(int ev, int arg)
        {
            CoreEvent?.Invoke(ev, arg);
        }

        [Export]
        private void Pic24Tblwt(uint addr, uint value, int high, int size)
        {
            if(TableWrite == null)
            {
                this.Log(LogLevel.Warning, "TBLWT{0} to 0x{1:X6} (no NVM controller)", high != 0 ? "H" : "L", addr);
                return;
            }
            TableWrite(addr, value, high != 0, size);
        }

        private static readonly Dictionary<Pic24Registers, CPURegister> Mapping = BuildMapping();

        private static Dictionary<Pic24Registers, CPURegister> BuildMapping()
        {
            var map = new Dictionary<Pic24Registers, CPURegister>();
            foreach(Pic24Registers r in Enum.GetValues(typeof(Pic24Registers)))
            {
                // the registers pp-qemu's 'g' packet carries
                var general = r <= Pic24Registers.SR;
                var width = r == Pic24Registers.PC || r == Pic24Registers.ACCAL || r == Pic24Registers.ACCBL
                    || r == Pic24Registers.DOSTART || r == Pic24Registers.DOEND ? 32 : 16;
                map[r] = new CPURegister((int)r, width, isGeneral: general, isReadonly: false,
                    aliases: new[] { r.ToString() });
            }
            return map;
        }

        // arch/pic24/arch_exports.h in tlib
        private const int StateSpReset = 0;
        private const int StateCoreRegsEnd = 1;
        private const int StateIvtBase = 2;
        private const int StateDisicnt = 3;
        private const int StateIpl = 4;
        private const int StateIrqVector = 5;
        private const int StateIrqLevel = 6;
        private const int StateTraps = 7;
        private const int StateIoEnd = 8;

#pragma warning disable 649
        [Import(Name = "tlib_set_register_value_32")]
        protected Action<int, uint> SetRegisterValue32;

        [Import(Name = "tlib_get_register_value_32")]
        protected Func<int, uint> GetRegisterValue32;

        [Import]
        private Action<int, int> TlibPic24SetIrq;

        [Import]
        private Action<int> TlibPic24RaiseTrap;

        [Import]
        private Func<int, uint> TlibPic24GetState;

        [Import]
        private Action<int, uint> TlibPic24SetState;
#pragma warning restore 649

        // tlib's arch/pic24/cpu_registers.h (pp-qemu's gdbstub numbering,
        // then the rest)
        public enum Pic24Registers
        {
            W0 = 0, W1, W2, W3, W4, W5, W6, W7, W8, W9, W10, W11, W12, W13, W14, W15,
            PC = 16,
            SR = 17,
            SPLIM = 18,
            CORCON = 19,
            RCOUNT = 20,
            TBLPAG = 21,
            DSRPAG = 22,
            DSWPAG = 23,
            DISICNT = 24,
            ACCAL = 25,
            ACCAU = 26,
            ACCBL = 27,
            ACCBU = 28,
            DCOUNT = 29,
            DOSTART = 30,
            DOEND = 31,
        }
    }
}
