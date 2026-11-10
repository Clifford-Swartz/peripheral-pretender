//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// MCLK (U2234) for Renode: a port of the MCLK of pp-qemu's
// hw/misc/mchp_clock.c (DS60001632H chapter 15). CPUDIV takes powers of two
// up to 128 (another value is ignored) and sets INTFLAG.CKRDY again. The
// CPU clock is GCLK generator 0 / CPUDIV; on QEMU it is the armv7m cpuclk,
// which SysTick counts. Renode's CPU runs at its own MIPS whatever the
// clock, so here the CPU clock reaches SysTick: the NVIC's frequency
// follows it, so that SysTick periods are the firmware's at every clock
// configuration (a SAM L22 at 32 MHz, a PIC32CM at 4 MHz from reset).
// Stored only: the APB/AHB masks, the low-power divider.
//

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.IRQControllers;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mclk : PP_RegBlock
    {
        public PP_Mclk(IMachine machine, string table, long size = 0x400)
            : base(machine, table, size)
        {
        }

        private const uint MaxDiv = 128;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name != "CPUDIV") return;
            var div = Get(r, idx);
            if(div == 0 || (div & (div - 1)) != 0 || div > MaxDiv) Set(r, idx, oldValue);
            SetReg32("INTFLAG", Value("INTFLAG") | Mask("INTFLAG", "CKRDY"));
            Update();
        }

        protected override void OnClockChange() => Update();

        protected override void ResetExit() => Update();

        // SysTick at the CPU clock: GCLK generator 0 / CPUDIV
        private void Update()
        {
            var div = Value("CPUDIV");
            var gens = Clocks as IPP_Generators;
            var nvic = Peer<IPeripheral>("nvic") as NVIC;
            if(gens == null || nvic == null || div == 0) return;
            var period = gens.GeneratorPeriod(0);
            if(period == 0) return;             // stopped: SysTick keeps its rate
            var hz = (ulong)System.Math.Round(1e9 * 4294967296.0 / period) / div;
            if(hz > 0 && nvic.Frequency != hz) nvic.Frequency = hz;
        }
    }
}
