//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The PIC18 CPU for Renode: a TranslationCPU over tlib's PIC18 core
// (translate-pic18-le.so, ported from pp-qemu's target/pic18; see
// playbooks/renode-cores.md). Renode finds the core by Architecture:
// platform-lib/<rid>/translate-pic18-le.so next to Renode, which the renode
// engine pack carries. Loaded with "include @PP_Pic18Cpu.cs" before the
// platform; nothing in Renode itself changes.
//
// cpuType: the core, as pp-qemu names it: "pic18" (12-bit data addresses,
// the legacy high/low priority interrupts: PIC18F47Q10, K40) or "pic18v6"
// (the K42 and Q-series: 14-bit data addresses, MOVFFL, the vectored
// interrupt controller). The layout of data memory (pp-qemu's CPU
// properties): ramBase/ramEnd, the GPRs; accessRam, the data address of
// access offset 0; accessSfr, that of access offset 0x60, less 0x60;
// stackDepth. xinst: the extended instruction set, for a platform without
// PP_Pic18Soc (which takes it from the configuration bits).
//
// The address spaces on the system bus, as pp-qemu has them: program
// memory at 0, data memory at 0x800000, the GPRs again at 0xC00000 (page
// aligned). The core registers (WREG, STATUS, BSR, FSRs, PROD, TBLPTR,
// PCL, the stack...) live in the core: CoreRead/CoreWrite are data
// memory's view of them, for the SoC model and debuggers.
//
// Interrupts: the SoC model is the interrupt controller. GPIO input 0 is
// its request line (an enabled flag is set); the core asks IrqResolve
// which vector to take, and tells IrqTaken and Retfie (pp-qemu's
// PIC18IntcOps). IrqRecheck: GIE was set while the line was high.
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
    [GPIO(NumberOfInputs = 1)]
    public class PP_Pic18Cpu : TranslationCPU
    {
        public PP_Pic18Cpu(string cpuType, IMachine machine, uint ramBase = 0, uint ramEnd = 0,
                           uint accessRam = 0, uint accessSfr = 0xF00, uint stackDepth = 31,
                           bool xinst = false)
            : base(cpuType, machine, Endianess.LittleEndian)
        {
            SetState(StateRamBase, ramBase);
            SetState(StateRamEnd, ramEnd);
            SetState(StateAccLo, accessRam);
            SetState(StateAccHi, accessSfr);
            SetState(StateStackDepth, stackDepth);
            // The SoC sets it from the configuration (XINST) at power-on; a
            // platform without the SoC says it here
            Xinst = xinst;
        }

        // -- the SoC's view ----------------------------------------------------

        // The interrupt controller: the vector to take in INTCON1.STAT @stat,
        // packed (address bits 0-20, priority 21-22, vector 23-30), 0: none
        public Func<int, uint> IrqResolve { get; set; }

        public event Action<int, int> IrqTaken;      // priority, vector
        public event Action<int> Retfie;             // priority left
        public event Action<int> ResetRequested;     // PIC18ResetCause
        public event Action Clrwdt;
        public event Action SleepEntered;
        public event Action<uint, byte> TableWrite;  // TBLWT: address, TABLAT
        public event Action PowerOn;                 // the first run

        public const int ResetInstruction = 0, ResetStackOverflow = 1, ResetStackUnderflow = 2;

        public void IrqRecheck() => TlibPic18IrqRecheck();

        public byte CoreRead(int offset) => (byte)TlibPic18CoreRead(offset);

        public void CoreWrite(int offset, byte value) => TlibPic18CoreWrite(offset, value);

        public byte ShadowRead(int context, int reg) => (byte)TlibPic18ShadowRead(context, reg);

        public void ShadowWrite(int context, int reg, byte value) => TlibPic18ShadowWrite(context, reg, value);

        public bool Xinst { get => GetState(StateXinst) != 0; set => SetState(StateXinst, value ? 1u : 0); }
        public bool Stvren { get => GetState(StateStvren) != 0; set => SetState(StateStvren, value ? 1u : 0); }
        public bool StackOverflow { get => GetState(StateStkovf) != 0; set => SetState(StateStkovf, value ? 1u : 0); }
        public bool StackUnderflow { get => GetState(StateStkunf) != 0; set => SetState(StateStkunf, value ? 1u : 0); }
        public bool TimeOut { get => GetState(StateTo) != 0; set => SetState(StateTo, value ? 1u : 0); }
        public bool PowerDown { get => GetState(StatePd) != 0; set => SetState(StatePd, value ? 1u : 0); }
        public uint Stat { get => GetState(StateStat); set => SetState(StateStat, value); }
        public uint CallShadowStatus { get => GetState(StateCshadStatus); set => SetState(StateCshadStatus, value); }
        public uint CallShadowWreg { get => GetState(StateCshadWreg); set => SetState(StateCshadWreg, value); }
        public uint CallShadowBsr { get => GetState(StateCshadBsr); set => SetState(StateCshadBsr, value); }
        public uint RamBase => GetState(StateRamBase);
        public uint RamEnd => GetState(StateRamEnd);
        public uint AccessSfr => GetState(StateAccHi);
        public uint AddressMask => GetState(StateAddrMask);
        public bool Vectored => (GetState(StateFeatures) & 2) != 0;

        public override void OnGPIO(int number, bool value)
        {
            base.OnGPIO(number, value);
        }

        // -- TranslationCPU ----------------------------------------------------

        public override string Architecture => "pic18";

        public override string GDBArchitecture => "pic18";

        public override List<GDBFeatureDescriptor> GDBFeatures => new List<GDBFeatureDescriptor>();

        // LLVM has no PIC18: the disassembler is never asked (it is lazy)
        public override string[] AllLLVMTriples => new[] { "pic18" };

        public override string GetLLVMTriple(uint flags) => "pic18";

        public override string LLVMModel => Model;

        public override Endianess DisassemblyHexFormatting => Endianess.LittleEndian;

        public override void SetRegister(int register, RegisterValue value)
        {
            if(!Mapping.ContainsKey((Pic18Registers)register))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            SetRegisterValue32(register, checked((uint)value));
        }

        public override RegisterValue GetRegister(int register)
        {
            if(!Mapping.TryGetValue((Pic18Registers)register, out var r))
            {
                throw new RecoverableException($"Wrong register index: {register}");
            }
            // At its own width: pp-qemu's 'g' packet is PC (four bytes),
            // WREG, STATUS and BSR (a byte each)
            return RegisterValue.Create(GetRegisterValue32(register), (uint)r.Width);
        }

        public override IEnumerable<CPURegister> GetRegisters()
        {
            return Mapping.Values.OrderBy(x => x.Index);
        }

        [Register]
        public override RegisterValue PC
        {
            get => GetRegisterValue32((int)Pic18Registers.PC);
            set => SetRegisterValue32((int)Pic18Registers.PC, value);
        }

        [Register]
        public RegisterValue WREG
        {
            get => GetRegisterValue32((int)Pic18Registers.WREG);
            set => SetRegisterValue32((int)Pic18Registers.WREG, value);
        }

        [Register]
        public RegisterValue STATUS
        {
            get => GetRegisterValue32((int)Pic18Registers.STATUS);
            set => SetRegisterValue32((int)Pic18Registers.STATUS, value);
        }

        [Register]
        public RegisterValue BSR
        {
            get => GetRegisterValue32((int)Pic18Registers.BSR);
            set => SetRegisterValue32((int)Pic18Registers.BSR, value);
        }

        protected override Interrupt DecodeInterrupt(int number)
        {
            return Interrupt.Hard;
        }

        // -- callbacks from tlib -----------------------------------------------

        [Export]
        private uint Pic18IrqResolve(int stat)
        {
            return IrqResolve?.Invoke(stat) ?? 0;
        }

        [Export]
        private void Pic18IrqTaken(int prio, int vector)
        {
            IrqTaken?.Invoke(prio, vector);
        }

        [Export]
        private void Pic18Retfie(int prio)
        {
            Retfie?.Invoke(prio);
        }

        [Export]
        private void Pic18Reset(int cause)
        {
            if(ResetRequested != null)
            {
                ResetRequested(cause);
            }
            else
            {
                machine.RequestReset();
            }
        }

        [Export]
        private void Pic18Clrwdt()
        {
            Clrwdt?.Invoke();
        }

        [Export]
        private void Pic18Sleep()
        {
            SleepEntered?.Invoke();
        }

        [Export]
        private void Pic18Tblwt(uint address, uint data)
        {
            if(TableWrite != null)
            {
                TableWrite(address, (byte)data);
            }
            else
            {
                this.Log(LogLevel.Warning, "TBLWT to 0x{0:X6} not modelled", address);
            }
        }

        [Export]
        private void Pic18PowerOn()
        {
            PowerOn?.Invoke();
        }

        private uint GetState(int which) => TlibPic18GetState(which);

        private void SetState(int which, uint value) => TlibPic18SetState(which, value);

        private static readonly Dictionary<Pic18Registers, CPURegister> Mapping = BuildMapping();

        private static Dictionary<Pic18Registers, CPURegister> BuildMapping()
        {
            var map = new Dictionary<Pic18Registers, CPURegister>();
            foreach(Pic18Registers r in Enum.GetValues(typeof(Pic18Registers)))
            {
                // the registers pp-qemu's 'g' packet carries
                var general = r <= Pic18Registers.BSR;
                var width = r == Pic18Registers.PC || r == Pic18Registers.TBLPTR || r == Pic18Registers.TOS ? 32
                    : r >= Pic18Registers.FSR0 && r <= Pic18Registers.FSR2 ? 16 : 8;
                map[r] = new CPURegister((int)r, width, isGeneral: general, isReadonly: false,
                    aliases: new[] { r.ToString() });
            }
            return map;
        }

        // arch/pic18/arch_exports.h in tlib
        private const int StateXinst = 0;
        private const int StateStvren = 1;
        private const int StateStkovf = 2;
        private const int StateStkunf = 3;
        private const int StateTo = 4;
        private const int StatePd = 5;
        private const int StateStat = 6;
        private const int StateCshadStatus = 7;
        private const int StateCshadWreg = 8;
        private const int StateCshadBsr = 9;
        private const int StateRamBase = 10;
        private const int StateRamEnd = 11;
        private const int StateAccLo = 12;
        private const int StateAccHi = 13;
        private const int StateStackDepth = 14;
        private const int StateAddrMask = 15;
        private const int StateFeatures = 16;

#pragma warning disable 649
        [Import(Name = "tlib_set_register_value_32")]
        protected Action<int, uint> SetRegisterValue32;

        [Import(Name = "tlib_get_register_value_32")]
        protected Func<int, uint> GetRegisterValue32;

        [Import]
        private Func<int, uint> TlibPic18GetState;

        [Import]
        private Action<int, uint> TlibPic18SetState;

        [Import]
        private Func<int, uint> TlibPic18CoreRead;

        [Import]
        private Action<int, uint> TlibPic18CoreWrite;

        [Import]
        private Func<int, int, uint> TlibPic18ShadowRead;

        [Import]
        private Action<int, int, uint> TlibPic18ShadowWrite;

        [Import]
        private Action TlibPic18IrqRecheck;
#pragma warning restore 649

        // tlib's arch/pic18/cpu_registers.h (pp-qemu's gdbstub order, then the rest)
        public enum Pic18Registers
        {
            PC = 0,
            WREG = 1,
            STATUS = 2,
            BSR = 3,
            FSR0 = 4,
            FSR1 = 5,
            FSR2 = 6,
            PRODL = 7,
            PRODH = 8,
            TABLAT = 9,
            TBLPTR = 10,
            PCLATH = 11,
            PCLATU = 12,
            STKPTR = 13,
            TOS = 14,
            STAT = 15,
        }
    }
}

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    using Antmicro.Renode.Peripherals.Bus;
    using Antmicro.Renode.Peripherals.CPU;

    // The core registers (STATUS..TOSU, access offsets 0xD8-0xFF) on the
    // bus, for debuggers and tools: the core's own view of them, without
    // side effects (PCL does not latch, INDFn and friends read 0). The
    // instructions never come here: the core has them. A platform with the
    // SoC model (PP_Pic18Soc) has them there; this is for one without.
    public class PP_Pic18CoreRegs : IBytePeripheral, IKnownSize
    {
        public PP_Pic18CoreRegs(PP_Pic18Cpu cpu)
        {
            this.cpu = cpu;
        }

        public long Size => 0x28;

        public byte ReadByte(long offset) => cpu.CoreRead(0xD8 + (int)offset);

        public void WriteByte(long offset, byte value) => cpu.CoreWrite(0xD8 + (int)offset, value);

        public void Reset()
        {
        }

        private readonly PP_Pic18Cpu cpu;
    }
}
