// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
// A separately named stable tlib core. Stock CortexM users keep arm-m.
using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Peripherals.IRQControllers;
using Antmicro.Renode.Utilities.Binding;

namespace Antmicro.Renode.Peripherals.CPU
{
    public class PP_ArmV6M : CortexM
    {
        public PP_ArmV6M(string cpuType, IMachine machine, NVIC nvic)
            : base(cpuType, machine, nvic)
        {
            if(cpuType != "cortex-m0+" || TlibPpArmv6mContract() != 2)
            {
                Dispose();
                throw new RecoverableException("PP ARMv6-M requires the reviewed Cortex-M0+ native contract v2");
            }
            MpuControl = 0;
        }

        public override string Architecture => "pp-armv6m-v2";

        public uint MpuControl
        {
            get => TlibPpGetMpuControl();
            set => TlibPpSetMpuControl(value & 7);
        }

        public override void Reset()
        {
            base.Reset();
            // Reset can also be called while the base constructor initializes.
            if(TlibPpSetMpuControl != null) TlibPpSetMpuControl(0);
        }

        [Import] private readonly Func<uint> TlibPpArmv6mContract;
        [Import] private readonly Func<uint> TlibPpGetMpuControl;
        [Import] private readonly Action<uint> TlibPpSetMpuControl;
    }
}
