// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
// Partial JH01 U2003 integration of Renode's built-in M_CAN engine.
// The device table supplies implemented bits, CREL and Microchip MRCFG;
// the engine supplies message RAM, FIFOs and interrupt state. Initial scope
// is exact-C0 internal classic/FD loopback, not bus electrical behavior or
// complete clock, reset, error, sleep, DMA-debug and timing qualification.
using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Core.CAN;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CAN;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Can : PP_RegBlock, IGPIOReceiver, ICAN
    {
        public PP_Can(IMachine machine, string table, IMultibyteWritePeripheral messageRAM,
            long size = 0x400, int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
            core = new MCAN(machine, messageRAM);
            core.Line0.Connect(this, 0);
            core.Line1.Connect(this, 1);
            foreach(var name in ("CREL ENDN MRCFG DBTP TEST RWD CCCR NBTP TSCC TSCV TOCC TOCV ECR PSR TDCR IR IE ILS ILE GFC SIDFC XIDFC XIDAM HPMS NDAT1 NDAT2 RXF0C RXF0S RXF0A RXBC RXF1C RXF1S RXF1A RXESC TXBC TXFQS TXESC TXBRP TXBAR TXBCR TXBTO TXBCF TXBTIE TXBCIE TXEFC TXEFS TXEFA").Split(' '))
            {
                var r = Find(name);
                if(r != null) r.Flags |= FlagHookPreRead | FlagHookPostWrite;
            }
        }

        public event Action<CANMessageFrame> FrameSent
        {
            add { core.FrameSent += value; }
            remove { core.FrameSent -= value; }
        }

        public void OnFrameReceived(CANMessageFrame frame) => core.OnFrameReceived(frame);

        public void OnGPIO(int number, bool value)
        {
            if(number == 0) line0 = value;
            else if(number == 1) line1 = value;
            UpdateIrq();
        }

        protected override bool IrqPending() => line0 || line1;

        protected override void ResetHold()
        {
            core?.Reset();
            core?.Line0.Unset();
            core?.Line1.Unset();
            line0 = line1 = false;
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            // CREL is the actual device core revision; MRCFG is its Microchip
            // wrapper register, not the generic engine's reserved CUST word.
            if(core == null || Local(r.Name)) return stored;
            return core.ReadDoubleWord(r.Offset + idx * r.Stride);
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(core == null || r.Name == "CREL" || r.Name == "MRCFG" || (r.Wmask & we) == 0) return;
            var offset = r.Offset + idx * r.Stride;
            var cccr = core.ReadDoubleWord(0x18);
            if(Protected(offset) && (cccr & 3) != 3)
            {
                SetReg32(r.Name, oldValue);
                return;
            }
            // The built-in engine tags these fields but does not consume
            // them for bit scheduling. Implement their real device masks,
            // storage and CCE protection here; bit-rate timing remains open.
            if(r.Name == "NBTP" || r.Name == "DBTP") return;
            if(offset == 0x10 && (cccr & 0x80) == 0) return; // TEST enable
            if((offset == 0xD0 || offset == 0xD4) && (cccr & 2) != 0) return;
            uint value;
            if(we == uint.MaxValue) value = written & r.Wmask;
            else
            {
                value = (core.ReadDoubleWord(offset) & ~(r.Wmask & we)) | (written & r.Wmask & we);
                value &= ~(r.W1c & ~we); // untouched W1C lanes must not clear
            }
            core.WriteDoubleWord(offset, value);
        }

        private static bool Protected(int offset)
        {
            switch(offset)
            {
                case 0x0C: case 0x10: case 0x14: case 0x1C: case 0x20:
                case 0x28: case 0x48: case 0x80: case 0x84: case 0x88:
                case 0x90: case 0xA0: case 0xAC: case 0xB0: case 0xBC:
                case 0xC0: case 0xC8: case 0xF0: return true;
                default: return false;
            }
        }

        private static bool Local(string name) => name == "CREL" || name == "MRCFG" || name == "NBTP" || name == "DBTP";

        private readonly MCAN core;
        private bool line0, line1;
    }
}
