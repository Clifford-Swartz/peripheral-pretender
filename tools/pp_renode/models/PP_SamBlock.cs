//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The base of the classic SAM models (SAM E7x/V7x, PIC32CZ CA70, SAM G5x)
// for Renode: a PP_RegBlock with the PMC's peripheral clock gate(s) and
// clocks, as pp-qemu's mchp_sam_soc.c wires them (hw/arm/mchp_sam_soc.c:
// "pclk" from the PMC by PID, the host clock MCK as the block's clock).
//
// pp-qemu pushes clock rates and gate levels into its models (QEMU Clocks
// and GPIO lines); here a model asks the PMC (IPP_SamPmc, the peripheral
// "pmc") for them when it needs them, and the PMC tells every
// IPP_SamClockUser of a change, before (pre: a counter brings itself up to
// date at the old rate, QEMU's ClockPreUpdate) and after it. A gate that
// changed is reported per line to OnPclk. @pid: the first PID of the
// instance (a TC has one per channel, @pids of them); -1: no gate, the
// clock runs. Loaded with "include @PP_SamBlock.cs" after PP_RegBlock.cs.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The PMC (PP_SamPmc): clock rates in Hz by name ("slck", "mainck",
    // "mck", "hclk", "systick", "pck0" to "pck7"), and peripheral PID's gate
    public interface IPP_SamPmc : IPeripheral
    {
        ulong Hz(string clock);

        bool PeripheralClock(int pid);
    }

    // Told of a change of the PMC's clocks or gates, before (@pre) and after
    public interface IPP_SamClockUser : IPeripheral
    {
        void SamClocks(bool pre);
    }

    // The XDMAC (PP_SamXdmac): peripheral request line @perid (the ATDF's
    // DMAC_ID_*) at @level, as pp-qemu's "request" GPIO inputs
    public interface IPP_SamXdmac : IPeripheral
    {
        void Request(int perid, bool level);
    }

    public class PP_SamBlock : PP_RegBlock, IPP_SamClockUser
    {
        public PP_SamBlock(IMachine machine, string table, long size = 0x400,
            int pid = -1, int pids = 1)
            : base(machine, table, size)
        {
            this.pid = pid;
            pclkSeen = new bool[Math.Max(1, pids)];
        }

        public override void Reset()
        {
            Array.Clear(pclkSeen, 0, pclkSeen.Length);
            base.Reset();
        }

        public void SamClocks(bool pre)
        {
            if(pre)
            {
                OnClockPre();
                return;
            }
            OnClockChange();
            for(var k = 0; k < pclkSeen.Length; k++)
            {
                var on = Pclk(k);
                if(on == pclkSeen[k]) continue;
                pclkSeen[k] = on;
                OnPclk(k, on);
            }
        }

        // The clocks are about to change: bring counters up to date
        protected virtual void OnClockPre() { }

        // Gate @k (PID pid + k) turned on or off
        protected virtual void OnPclk(int k, bool on) { }

        protected IPP_SamPmc Pmc => pmc ?? (pmc = Peer<IPP_SamPmc>("pmc"));

        // Whether gate @k's clock runs (no PMC, no PID: it does)
        protected bool Pclk(int k = 0)
        {
            if(pid < 0) return true;
            var p = Pmc;
            return p == null || p.PeripheralClock(pid + k);
        }

        // A clock of the PMC, in Hz (0: stopped)
        protected ulong Hz(string clock)
        {
            var p = Pmc;
            return p == null ? 0 : p.Hz(clock);
        }

        // The host clock, the peripherals' clock
        protected ulong MckHz() => Hz("mck");

        // Request line @perid of the XDMAC at @level (none: -1, or no XDMAC),
        // set at every update as pp-qemu's qemu_set_irq() does
        protected void DmaRequest(int perid, bool level)
        {
            if(perid < 0) return;
            var x = xdmac ?? (xdmac = Peer<IPP_SamXdmac>("xdmac"));
            x?.Request(perid, level);
        }

        private IPP_SamXdmac xdmac;

        protected readonly int pid;
        private readonly bool[] pclkSeen;
        private IPP_SamPmc pmc;
    }
}
