//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// QSPI (U2008, SAM D5x/E5x and PIC32CX SG) for Renode: a port of pp-qemu's
// hw/ssi/mchp_qspi.c. Serial memory mode (CTRLB.MODE = MEMORY), as
// CircuitPython and Harmony drive it (DS60001507 QSPI chapter):
//   - Writing INSTRFRAME starts an instruction frame. Without DATAEN the
//     instruction (and INSTRADDR, option code, dummy cycles) goes out at
//     once and the frame ends (INSTREND, CSRISE). With DATAEN the frame
//     starts at the first access to the memory window (PP_QspiWindow at
//     0x04000000): READ/WRITE frames address with INSTRADDR and move data
//     at each access; READMEMORY/WRITEMEMORY frames address with the window
//     offset, and a non-sequential access restarts the frame there.
//   - Writing CTRLA.LASTXFER raises chip select and sets INTFLAG.INSTREND
//     and CSRISE.
// The serial memory (an IPP_SerialFlash registered on the controller:
// "qspi_flash: Miscellaneous.PP_N25q @ qspi") takes one byte per transfer
// whatever INSTRFRAME.WIDTH says; dummy cycles become DUMMYLEN * (lines of
// the address phase) / 8 bytes. SPI mode (TXDATA, RXDATA) does single-byte
// transfers, chip select low until LASTXFER. Not modelled: scrambling, DDR,
// continuous read mode.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Qspi : PP_RegBlock, IPeripheralContainer<IPP_SerialFlash, NullRegistrationPoint>
    {
        public PP_Qspi(IMachine machine, string table, long size = 0x400, int csPad = -1)
            : base(machine, table, size)
        {
            this.csPad = csPad;
        }

        // -- the bus ---------------------------------------------------------------

        public void Register(IPP_SerialFlash peripheral, NullRegistrationPoint registrationPoint)
        {
            if(flash != null) throw new ArgumentException("one serial memory on the QSPI bus");
            flash = peripheral;
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);
        }

        public void Unregister(IPP_SerialFlash peripheral)
        {
            if(flash == peripheral) flash = null;
            machine.UnregisterAsAChildOf(this, peripheral);
        }

        public IEnumerable<NullRegistrationPoint> GetRegistrationPoints(IPP_SerialFlash peripheral) =>
            flash == peripheral ? new[] { NullRegistrationPoint.Instance } : new NullRegistrationPoint[0];

        public IEnumerable<IRegistered<IPP_SerialFlash, NullRegistrationPoint>> Children
        {
            get
            {
                if(flash != null)
                {
                    yield return new Registered<IPP_SerialFlash, NullRegistrationPoint>(flash, NullRegistrationPoint.Instance);
                }
            }
        }

        private byte Xfer(byte b) => flash?.Transfer(b) ?? 0xFF;

        // -- frames ----------------------------------------------------------------

        private const uint TfrReadMemory = 1, TfrWriteMemory = 3;

        private void Raise(uint flags)
        {
            SetReg32("INTFLAG", Reg32("INTFLAG") | flags);
            UpdateIrq();
        }

        private void Select(bool on)
        {
            selected = on;
            UpdateCs();
        }

        // The flash's chip select, as pp-qemu's mchp-kit wires it: the
        // controller's while its pad (@csPad) is muxed to QSPI, and also the
        // pad's own level while it is not (a GPIO chip select)
        private void UpdateCs()
        {
            var on = selected;
            if(!on && csPad >= 0)
            {
                var port = Peer<IPP_Port>("port");
                if(port != null)
                {
                    if(!watching)
                    {
                        watching = true;
                        port.Watch(csPad, UpdateCs);
                    }
                    on = !port.SignalActive(Name, "CS", 0) && port.PadDriven(csPad, out var level) && !level;
                }
            }
            if(on == flashSelected) return;
            flashSelected = on;
            flash?.Select(on);
        }

        // Lines used by the address phase of INSTRFRAME.WIDTH
        private static uint AddrLines(uint width)
        {
            switch(width)
            {
                case 3: case 5: return 2;       // DUAL_IO, DUAL_CMD
                case 4: case 6: return 4;       // QUAD_IO, QUAD_CMD
                default: return 1;
            }
        }

        // Chip select low, then instruction, address, option code, dummy bytes
        private void StartFrame(uint addr)
        {
            Select(false);
            Select(true);
            if(Field("INSTRFRAME", "INSTREN") != 0) Xfer((byte)Field("INSTRCTRL", "INSTR"));
            if(Field("INSTRFRAME", "ADDREN") != 0)
            {
                var bytes = Field("INSTRFRAME", "ADDRLEN") != 0 ? 4 : 3;
                for(var i = bytes - 1; i >= 0; i--) Xfer((byte)(addr >> (8 * i)));
            }
            if(Field("INSTRFRAME", "OPTCODEEN") != 0) Xfer((byte)Field("INSTRCTRL", "OPTCODE"));
            var dummy = Field("INSTRFRAME", "DUMMYLEN") * AddrLines(Field("INSTRFRAME", "WIDTH")) / 8;
            while(dummy-- > 0) Xfer(0xFF);
            next = addr;
        }

        private void EndFrame()
        {
            pending = false;
            Select(false);
        }

        private bool Enabled() => Field("CTRLA", "ENABLE") != 0;

        // Bring the frame to window offset @off; false: no data phase there
        private bool WindowFrame(uint off)
        {
            var tfr = Field("INSTRFRAME", "TFRTYPE");
            var memory = tfr == TfrReadMemory || tfr == TfrWriteMemory;
            if(!Enabled() || Field("INSTRFRAME", "DATAEN") == 0) return false;
            if(memory)
            {
                if(pending || !selected || off != next) StartFrame(off);
            }
            else if(pending)
            {
                StartFrame(Value("INSTRADDR"));
            }
            pending = false;
            return true;
        }

        public uint WindowRead(long off, int size)
        {
            if(!WindowFrame((uint)off)) return 0;
            uint val = 0;
            for(var i = 0; i < size; i++) val |= (uint)Xfer(0xFF) << (8 * i);
            next = (uint)off + (uint)size;
            return val;
        }

        public void WindowWrite(long off, int size, uint val)
        {
            if(!WindowFrame((uint)off)) return;
            for(var i = 0; i < size; i++) Xfer((byte)(val >> (8 * i)));
            next = (uint)off + (uint)size;
        }

        // -- register hooks ----------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            switch(r.Name)
            {
                case "STATUS":
                    return (Enabled() ? Mask("STATUS", "ENABLE") : 0) |
                           (selected ? 0 : Mask("STATUS", "CSSTATUS"));
                case "RXDATA":
                    if(sideEffects)
                    {
                        SetReg32("INTFLAG", Reg32("INTFLAG") & ~Mask("INTFLAG", "RXC"));
                        UpdateIrq();
                    }
                    return rxdata;
                default:
                    return stored;              // INSTRFRAME: the dummy read syncs
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & Mask("CTRLA", "LASTXFER")) != 0)
                    {
                        EndFrame();
                        Raise(Mask("INTFLAG", "INSTREND") | Mask("INTFLAG", "CSRISE"));
                    }
                    break;
                case "INSTRFRAME":
                    EndFrame();
                    if(!Enabled()) break;
                    if(Field("INSTRFRAME", "DATAEN") != 0)
                    {
                        pending = true;
                    }
                    else
                    {
                        // Harmony's QSPI_CommandWrite() waits for INSTREND with
                        // no LASTXFER: a frame without data ends by itself
                        StartFrame(Value("INSTRADDR"));
                        EndFrame();
                        Raise(Mask("INTFLAG", "INSTREND") | Mask("INTFLAG", "CSRISE"));
                    }
                    break;
                case "TXDATA":
                    // SPI mode: one byte; chip select stays low until LASTXFER
                    Select(true);
                    rxdata = Xfer((byte)written);
                    Raise(Mask("INTFLAG", "RXC") | Mask("INTFLAG", "TXC") | Mask("INTFLAG", "DRE"));
                    break;
            }
        }

        protected override void ResetHold()
        {
            pending = false;
            selected = false;
            if(flashSelected)
            {
                flashSelected = false;
                flash?.Select(false);
            }
            rxdata = 0;
        }

        private readonly int csPad;
        private IPP_SerialFlash flash;
        private bool selected, flashSelected, pending, watching;
        private uint next, rxdata;
    }

    // The QSPI's memory window (memory segment QSPI, 16 MiB)
    public class PP_QspiWindow : IBytePeripheral, IWordPeripheral, IDoubleWordPeripheral, IKnownSize
    {
        public PP_QspiWindow(IMachine machine, long size = 0x1000000)
        {
            this.machine = machine;
            Size = size;
        }

        public long Size { get; }

        public void Reset() { }

        private PP_Qspi Qspi =>
            qspi ?? (qspi = machine.TryGetByName<IPeripheral>("sysbus.qspi", out var p) ? p as PP_Qspi : null);

        public byte ReadByte(long offset) => (byte)(Qspi?.WindowRead(offset, 1) ?? 0);
        public ushort ReadWord(long offset) => (ushort)(Qspi?.WindowRead(offset, 2) ?? 0);
        public uint ReadDoubleWord(long offset) => Qspi?.WindowRead(offset, 4) ?? 0;
        public void WriteByte(long offset, byte value) => Qspi?.WindowWrite(offset, 1, value);
        public void WriteWord(long offset, ushort value) => Qspi?.WindowWrite(offset, 2, value);
        public void WriteDoubleWord(long offset, uint value) => Qspi?.WindowWrite(offset, 4, value);

        private readonly IMachine machine;
        private PP_Qspi qspi;
    }
}
