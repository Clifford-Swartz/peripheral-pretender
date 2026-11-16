//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The classic SAM serial hosts and MEM2MEM for Renode: a port of pp-qemu's
// hw/misc/mchp_sam_bus.c (DS60001527J 41, 43; Atmel-11289F 22, 34, 35),
// and the AT24C EEPROM the kits carry (QEMU's hw/nvram/eeprom_at24c.c).
// PP_SamSpi (6088, 11279): host mode. A word moves from SPI_TDR through the
//   shift register, on the serial clock SCBR gives, to SPI_RDR, MISO from
//   the bus (IPP_SpiDevice, "name: Type @ spi0 <cs>") or from MOSI in local
//   loopback (MR.LLB). OVRES when RDR was full. Chip selects are not
//   driven. Not modelled: target mode, PCSDEC, FIFO, write protection.
// PP_SamTwi (TWIHS 11210, TWI 11280): host mode on an I2C bus
//   (IPP_I2CDevice, "name: Type @ twihs0 <address>"), a byte at a time on
//   the clock CWGR gives: TXRDY, RXRDY, TXCOMP and NACK as firmware sees
//   them. The internal device address (IADRSZ) goes out as a write before
//   the data. Not modelled: target mode, SMBus, quick command, arbitration.
// PP_SamMem2mem (the G55): the PDC's transmit channel fills THR from the
//   source and its receive channel empties it to the destination.
// On a G55 FLEXCOM (@pdc), the SPI and the TWI have their PDC; its flags
// show in their status registers. Not on Renode: the event recorder.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_SamSpi : PP_SamBlock,
        IPeripheralContainer<IPP_SpiDevice, NumberRegistrationPoint<int>>
    {
        public PP_SamSpi(IMachine machine, string table, long size = 0x400, int pid = -1,
            int dmaTx = -1, int dmaRx = -1, bool pdc = false, long address = 0)
            : base(machine, table, size, pid)
        {
            this.dmaTx = dmaTx;
            this.dmaRx = dmaRx;
            timer = new VTimer(this, "spi", _ => Done());
            this.pdc = new Pdc(this, pdc, address + 0x08, address + 0x0C, Update);
        }

        private const uint Rdrf = 1u << 0, Tdre = 1u << 1, Ovres = 1u << 3;
        private const uint Txempty = 1u << 9, Spiens = 1u << 16;
        private const int Cr = 0x00, Mr = 0x04, Rdr = 0x08, Tdr = 0x0C, Imr = 0x1C, Csr = 0x30;

        // -- the bus's devices -------------------------------------------------

        public void Register(IPP_SpiDevice device, NumberRegistrationPoint<int> cs)
        {
            devices[device] = cs.Address;
            machine.RegisterAsAChildOf(this, device, cs);
        }

        public void Unregister(IPP_SpiDevice device)
        {
            devices.Remove(device);
            machine.UnregisterAsAChildOf(this, device);
        }

        public IEnumerable<NumberRegistrationPoint<int>> GetRegistrationPoints(IPP_SpiDevice device)
        {
            if(devices.TryGetValue(device, out var cs)) yield return new NumberRegistrationPoint<int>(cs);
        }

        public IEnumerable<IRegistered<IPP_SpiDevice, NumberRegistrationPoint<int>>> Children
        {
            get
            {
                foreach(var kv in devices)
                {
                    yield return new Registered<IPP_SpiDevice, NumberRegistrationPoint<int>>(
                        kv.Key, new NumberRegistrationPoint<int>(kv.Value));
                }
            }
        }

        // QEMU's ssi_transfer: every device's reply OR-ed, 0 with none
        private uint Transfer(uint tx)
        {
            uint rx = 0;
            foreach(var d in devices.Keys) rx |= d.SpiTransfer(tx);
            return rx;
        }

        // -- the host --------------------------------------------------------------

        private void Update()
        {
            DmaRequest(dmaTx, (sr & Tdre) != 0);
            DmaRequest(dmaRx, (sr & Rdrf) != 0);
            pdc?.Request(false, (sr & Tdre) != 0);
            pdc?.Request(true, (sr & Rdrf) != 0);
            UpdateIrq();
        }

        // The chip select in use: fixed in MR, or none of the CSRs picked
        private uint CsrNow()
        {
            var pcs = (Peek(Mr, 4) >> 16) & 0xF;
            var n = 0;
            while(n < 3 && ((pcs >> n) & 1) != 0) n++;
            return Peek(Csr + n * 4, 4);
        }

        private long FrameNs()
        {
            var csr = CsrNow();
            var bits = 8 + ((csr >> 4) & 0xF);
            var scbr = (csr >> 8) & 0xFF;
            if(scbr == 0) scbr = 1;
            var hz = MckHz();
            return hz == 0 ? 0 : (long)(bits * scbr * 1000000000UL / hz);
        }

        private void Start()
        {
            shift = tdr;
            tdrFull = false;
            shifting = true;
            sr |= Tdre;
            sr &= ~Txempty;
            timer.Mod(NowNs() + FrameNs());
        }

        private void Done()
        {
            var mr = Peek(Mr, 4);
            var inv = Transfer(shift);
            if((mr & (1u << 7)) != 0) inv = shift;          // LLB
            if((sr & Rdrf) != 0 && (mr & (1u << 5)) == 0) sr |= Ovres;   // WDRBT
            rdr = (ushort)inv;
            sr |= Rdrf;
            shifting = false;
            if(tdrFull) Start();
            else sr |= Txempty;
            Update();
        }

        private void SoftReset()
        {
            timer?.Del();
            sr = 0;
            rdr = 0;
            tdrFull = false;
            shifting = false;
        }

        // The status with the PDC's flags at the SPI's places (Atmel-11289F 34.8)
        private uint Status()
        {
            var f = pdc == null ? 0 : pdc.Flags();
            return sr | ((f & Pdc.EndRx) != 0 ? 1u << 4 : 0) | ((f & Pdc.EndTx) != 0 ? 1u << 5 : 0) |
                   ((f & Pdc.RxBuff) != 0 ? 1u << 6 : 0) | ((f & Pdc.TxBufe) != 0 ? 1u << 7 : 0);
        }

        protected override bool ReadsHaveEffects => true;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(pdc.Owns(r.Offset))
            {
                // Data of 9 bits and more are half-words (DS 34.7.3.6)
                pdc.Width = ((CsrNow() >> 4) & 0xF) != 0 ? 2 : 1;
                pdc.Write(r.Offset, written);
                Update();
                return;
            }
            switch(r.Offset)
            {
                case Cr:
                    if((written & (1u << 7)) != 0)              // SWRST
                    {
                        SoftReset();
                        Poke(Mr, 4, 0);
                    }
                    if((written & 2) != 0) sr &= ~(Spiens | Tdre | Txempty);       // SPIDIS
                    else if((written & 1) != 0 && Pclk()) sr |= Spiens | Tdre | Txempty;
                    break;
                case Tdr:
                    if((sr & Spiens) == 0) break;
                    tdr = (ushort)written;
                    tdrFull = true;
                    sr &= ~Tdre;
                    if(!shifting) Start();
                    break;
            }
            Update();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(pdc.Owns(r.Offset)) return pdc.Read(r.Offset);
            if(r.Offset == Rdr)
            {
                if(sideEffects)
                {
                    sr &= ~Rdrf;
                    Update();
                }
                return rdr;
            }
            var v = Status();
            if(sideEffects) sr &= ~Ovres;
            return v;
        }

        protected override bool IrqPending() => (Status() & Peek(Imr, 4)) != 0;

        protected override void ResetHold()
        {
            SoftReset();
            pdc?.Reset();
        }

        private readonly int dmaTx, dmaRx;
        private readonly VTimer timer;
        private readonly Pdc pdc;
        private readonly Dictionary<IPP_SpiDevice, int> devices = new Dictionary<IPP_SpiDevice, int>();
        private uint sr;
        private ushort rdr, tdr, shift;
        private bool tdrFull, shifting;
    }

    public class PP_SamTwi : PP_SamBlock,
        IPeripheralContainer<IPP_I2CDevice, NumberRegistrationPoint<int>>
    {
        public PP_SamTwi(IMachine machine, string table, long size = 0x400, int pid = -1,
            int dmaTx = -1, int dmaRx = -1, bool pdc = false, long address = 0)
            : base(machine, table, size, pid)
        {
            this.dmaTx = dmaTx;
            this.dmaRx = dmaRx;
            timer = new VTimer(this, "twi", _ => Done());
            this.pdc = new Pdc(this, pdc, address + 0x30, address + 0x34, Update);
        }

        private const uint Txcomp = 1u << 0, Rxrdy = 1u << 1, Txrdy = 1u << 2;
        private const uint Ovre = 1u << 6, Nack = 1u << 8, ClearOnRead = Nack | Ovre;
        private const uint Lines = (1u << 24) | (1u << 25);        // SCL, SDA high
        private const int Cr = 0x00, Mmr = 0x04, Iadr = 0x0C, Cwgr = 0x10, Imr = 0x2C;
        private const int Rhr = 0x30, Thr = 0x34;

        private enum State { Idle, Write, Read }

        // -- the bus's devices -------------------------------------------------

        public void Register(IPP_I2CDevice device, NumberRegistrationPoint<int> address)
        {
            devices[address.Address] = device;
            machine.RegisterAsAChildOf(this, device, address);
        }

        public void Unregister(IPP_I2CDevice device)
        {
            foreach(var a in new List<int>(devices.Keys))
            {
                if(devices[a] == device) devices.Remove(a);
            }
            machine.UnregisterAsAChildOf(this, device);
        }

        public IEnumerable<NumberRegistrationPoint<int>> GetRegistrationPoints(IPP_I2CDevice device)
        {
            foreach(var kv in devices)
            {
                if(kv.Value == device) yield return new NumberRegistrationPoint<int>(kv.Key);
            }
        }

        public IEnumerable<IRegistered<IPP_I2CDevice, NumberRegistrationPoint<int>>> Children
        {
            get
            {
                foreach(var kv in devices)
                {
                    yield return new Registered<IPP_I2CDevice, NumberRegistrationPoint<int>>(
                        kv.Value, new NumberRegistrationPoint<int>(kv.Key));
                }
            }
        }

        // QEMU's I2C bus: a START to an address nobody answers is a NACK
        // (true); a byte a device does not take likewise
        private bool BusStart(int addr, bool read)
        {
            if(!devices.TryGetValue(addr, out current))
            {
                current = null;
                return true;
            }
            return !current.I2CStart(read);
        }

        private bool BusSend(byte b) => current == null || !current.I2CSend(b);

        private byte BusRecv() => current?.I2CRecv() ?? 0xFF;

        private void BusEnd()
        {
            current?.I2CStop();
            current = null;
        }

        // -- the host --------------------------------------------------------------

        private void Update()
        {
            DmaRequest(dmaTx, (sr & Txrdy) != 0);
            DmaRequest(dmaRx, (sr & Rxrdy) != 0);
            pdc?.Request(false, (sr & Txrdy) != 0);
            pdc?.Request(true, (sr & Rxrdy) != 0);
            UpdateIrq();
        }

        // The status with the PDC's flags at the TWI's places (Atmel-11289F 35.8)
        private uint Status()
        {
            var f = pdc == null ? 0 : pdc.Flags();
            return sr | ((f & Pdc.EndRx) != 0 ? 1u << 12 : 0) | ((f & Pdc.EndTx) != 0 ? 1u << 13 : 0) |
                   ((f & Pdc.RxBuff) != 0 ? 1u << 14 : 0) | ((f & Pdc.TxBufe) != 0 ? 1u << 15 : 0);
        }

        // Nine bits of the clock CWGR gives (DS 43.7.5), with its START
        private void Arm()
        {
            var cwgr = Peek(Cwgr, 4);
            var ckdiv = (int)((cwgr >> 16) & 7);
            ulong ticks = ((ulong)(cwgr & 0xFF) << ckdiv) + ((ulong)((cwgr >> 8) & 0xFF) << ckdiv) + 6;
            var hz = MckHz();
            var ns = hz != 0 ? (long)(ticks * (start ? 19UL : 9UL) * 1000000000UL / hz) : 1000;
            timer.Mod(NowNs() + ns);
        }

        private void Stop()
        {
            BusEnd();
            state = State.Idle;
            stop = false;
            sr |= Txcomp;
        }

        // START: the address and the internal address; false on a NACK
        private bool StartTransfer(bool read)
        {
            var mmr = Peek(Mmr, 4);
            var iadr = Peek(Iadr, 4);
            var addr = (int)((mmr >> 16) & 0x7F);
            var isize = (int)((mmr >> 8) & 3);
            start = false;
            var nack = BusStart(addr, read && isize == 0);
            for(var i = isize; !nack && i > 0; i--) nack = BusSend((byte)(iadr >> ((i - 1) * 8)));
            if(!nack && read && isize != 0) nack = BusStart(addr, true);
            if(nack)
            {
                sr |= Nack | Txrdy;
                thrFull = false;
                Stop();
                return false;
            }
            state = read ? State.Read : State.Write;
            return true;
        }

        // The byte under way is done
        private void Done()
        {
            var read = !thrFull && (state == State.Read || (start && (Peek(Mmr, 4) & (1u << 12)) != 0));
            if(start && !StartTransfer(read))
            {
                Update();
                return;
            }
            if(read)
            {
                if((sr & Rxrdy) != 0) sr |= Ovre;
                rhr = BusRecv();
                sr |= Rxrdy;
                if(stop)
                {
                    current?.I2CNack();
                    Stop();
                }
            }
            else if(thrFull)
            {
                thrFull = false;
                if(BusSend(thr))
                {
                    sr |= Nack;
                    stop = true;
                }
                sr |= Txrdy;
                if(restart && (sr & Nack) == 0)
                {
                    start = true;
                    Arm();
                }
                else if(stop)
                {
                    Stop();
                }
                restart = false;
            }
            Update();
        }

        private void WriteCr(uint v)
        {
            if((v & (1u << 7)) != 0)            // SWRST
            {
                timer.Del();
                sr = Txcomp;
                state = State.Idle;
                host = false;
                stop = false;
                restart = false;
                thrFull = false;
            }
            if((v & (1u << 2)) != 0)            // MSEN
            {
                host = true;
                sr |= Txrdy;
            }
            if((v & (1u << 3)) != 0)            // MSDIS
            {
                host = false;
                sr &= ~Txrdy;
            }
            if((v & (1u << 1)) != 0)            // STOP
            {
                if(timer.Armed || (v & 1) != 0 || state == State.Read) stop = true;
                else if(state == State.Write) Stop();
            }
            if((v & 1) != 0 && host)            // START
            {
                sr &= ~Txcomp;
                if(thrFull)
                {
                    // Harmony writes the last byte and START back to back
                    restart = true;
                }
                else
                {
                    start = true;
                    Arm();
                }
            }
        }

        protected override bool ReadsHaveEffects => true;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(pdc.Owns(r.Offset))
            {
                pdc.Write(r.Offset, written);
                Update();
                return;
            }
            switch(r.Offset)
            {
                case Cr:
                    WriteCr(written);
                    break;
                case Thr:
                    if(!host) break;
                    thr = (byte)written;
                    thrFull = true;
                    sr &= ~(Txrdy | Txcomp);
                    start = state != State.Write;
                    Arm();
                    break;
            }
            Update();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(pdc.Owns(r.Offset)) return pdc.Read(r.Offset);
            uint v;
            if(r.Offset == Rhr)
            {
                v = rhr;
                if(sideEffects)
                {
                    sr &= ~Rxrdy;
                    if(state == State.Read) Arm();
                    Update();
                }
                return v;
            }
            v = Status() | Lines;
            if(sideEffects) sr &= ~ClearOnRead;
            return v;
        }

        protected override bool IrqPending() => (Status() & Peek(Imr, 4)) != 0;

        protected override void ResetHold()
        {
            timer?.Del();
            sr = Txcomp;
            state = State.Idle;
            stop = start = restart = thrFull = host = false;
            pdc?.Reset();
        }

        private readonly int dmaTx, dmaRx;
        private readonly VTimer timer;
        private readonly Pdc pdc;
        private readonly Dictionary<int, IPP_I2CDevice> devices = new Dictionary<int, IPP_I2CDevice>();
        private IPP_I2CDevice current;
        private uint sr;
        private byte rhr, thr;
        private State state;
        private bool thrFull, start, restart, stop, host;
    }

    public class PP_SamMem2mem : PP_SamBlock
    {
        public PP_SamMem2mem(IMachine machine, string table, long size = 0x400, int pid = -1,
            long address = 0)
            : base(machine, table, size, pid)
        {
            pdc = new Pdc(this, true, address, address, Update);
            pdc.Request(false, true);
        }

        private const uint IsrRxend = 1u << 0, IsrRxbuff = 1u << 1;

        private void Update()
        {
            pdc.Request(false, !full);
            pdc.Request(true, full);
            UpdateIrq();
        }

        private uint Status()
        {
            var f = pdc == null ? 0 : pdc.Flags();
            return ((f & Pdc.EndRx) != 0 ? IsrRxend : 0) | ((f & Pdc.RxBuff) != 0 ? IsrRxbuff : 0);
        }

        protected override bool ReadsHaveEffects => true;

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(pdc.Owns(r.Offset))
            {
                pdc.Write(r.Offset, written);
            }
            else if(r.Offset == 0x00)           // THR
            {
                thr = written;
                full = true;
            }
            else
            {
                pdc.Width = 1 << (int)(written & 3);       // MR.TSIZE
            }
            Update();
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(pdc.Owns(r.Offset)) return pdc.Read(r.Offset);
            if(r.Offset == 0x14) return Status();          // ISR
            if(sideEffects)
            {
                full = false;
                Update();
            }
            return thr;
        }

        protected override bool IrqPending() => (Status() & Peek(0x10, 4)) != 0;   // IMR

        protected override void ResetHold()
        {
            if(pdc == null) return;
            pdc.Reset();
            full = false;
            pdc.Width = 1;
            pdc.Request(false, true);
        }

        private readonly Pdc pdc;
        private uint thr;
        private bool full;
    }

    // An AT24C serial EEPROM on an I2C bus (QEMU's at24c-eeprom): @size bytes
    // behind a one-byte (two above 256 bytes) word address; a write's first
    // bytes set the address, the next ones store, a read sends from the
    // address on, each wrapping at the end. Zeroed at first, as QEMU's is
    // without a backing file
    public class PP_At24c : IPP_I2CDevice
    {
        public PP_At24c(int address = 0x50, int size = 256)
        {
            I2CAddress = address;
            mem = new byte[size];
            asize = size > 256 ? 2 : 1;
        }

        public int I2CAddress { get; }

        public void Reset()
        {
            cur = 0;
            haveAddr = 0;
        }

        public bool I2CStart(bool read)
        {
            if(!read) haveAddr = 0;
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(haveAddr < asize)
            {
                cur = (cur << 8) | data;
                haveAddr++;
                if(haveAddr == asize) cur %= mem.Length;
                return true;
            }
            mem[cur] = data;
            cur = (cur + 1) % mem.Length;
            return true;
        }

        public byte I2CRecv()
        {
            var v = mem[cur];
            cur = (cur + 1) % mem.Length;
            return v;
        }

        public void I2CNack() { }

        public void I2CStop() => haveAddr = 0;

        private readonly byte[] mem;
        private readonly int asize;
        private int cur, haveAddr;
    }
}
