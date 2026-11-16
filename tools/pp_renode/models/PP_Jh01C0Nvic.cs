// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
// Exact measured JH01 C0 SysTick integration. Forward MPU_CTRL to the
// separately named stable native contract when paired with PP_ArmV6M.
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;

namespace Antmicro.Renode.Peripherals.IRQControllers
{
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class PP_Jh01C0Nvic : NVIC, IDoubleWordPeripheral, IPeripheral
    {
        public PP_Jh01C0Nvic(IMachine machine, ulong systickFrequency = 50 * 0x800000,
            byte priorityMask = 0xFF, bool haltSystickOnDeepSleep = true)
            : base(machine, systickFrequency, priorityMask, haltSystickOnDeepSleep)
        {
            this.machine = machine;
        }

        public new uint ReadDoubleWord(long offset)
        {
            // ARMv6-M requires every unaligned data access to fault. The
            // separately selected v2 core checks before any bus transaction.
            if(offset == 0xD14) return base.ReadDoubleWord(offset) | 8U;
            // A stopped CVR clear reads zero, not the counter's next reload.
            // Do not read CSR here: that would consume COUNTFLAG as a side effect.
            if(offset == 0x18 && clearedWhileStopped) return 0;
            // Measured C0: SKEW=1, TENMS=0, NOREF=0. No calibrated reference
            // rate or CLKSOURCE=0 functional behavior is inferred from it.
            if(offset == 0x1C) return 0x40000000;
            return base.ReadDoubleWord(offset);
        }

        public new void WriteDoubleWord(long offset, uint value)
        {
            // UNALIGN_TRP is read-as-one/write-ignored. Leave other CCR bits
            // to the existing controller; its old trap bit has no effect.
            if(offset == 0xD14) value &= ~8U;
            if(offset == 0x18) clearedWhileStopped = !counterEnabled;
            if(offset == 0x10)
            {
                counterEnabled = (value & 1) != 0;
                if(counterEnabled && clearedWhileStopped)
                {
                    // LOAD may have changed since CVR was cleared. Start from
                    // its current value, preserving the architectural init order.
                    base.WriteDoubleWord(0x18, 0);
                    clearedWhileStopped = false;
                }
            }
            base.WriteDoubleWord(offset, value);
            if(offset == 0xD94)
            {
                foreach(var cpu in machine.SystemBus.GetCPUs())
                {
                    if(cpu is PP_ArmV6M core) core.MpuControl = value;
                }
            }
        }

        public new void Reset()
        {
            base.Reset();
            counterEnabled = clearedWhileStopped = false;
        }

        private bool counterEnabled, clearedWhileStopped;
        private readonly IMachine machine;
    }
}
