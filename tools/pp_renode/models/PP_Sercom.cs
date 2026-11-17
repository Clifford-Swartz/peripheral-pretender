//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// SERCOM (U2201) for Renode: a port of pp-qemu's hw/char/mchp_sercom.c,
// checked on PIC32CM MC00 silicon (firmware/hello APP=sercom).
//
// The USART follows DS60001632H chapter 30: a one-character DATA buffer in
// front of the transmit shift register, a two-character receive buffer,
// and the INTFLAG rules: DRE is cleared only by writing DATA, TXC by W1C or
// by writing DATA, RXC only by reading DATA or disabling the receiver.
// Characters go out on Renode's UART interface (CharReceived) at once;
// characters in (WriteChar) wait until the receiver takes them.
//
// The SPI host (MODE 3) shifts each DATA write out on the instance's bus
// at once and takes the reply into a two-character receive buffer
// (CTRLB.RXEN). With DIPO on the pad DOPO drives, the input is the output;
// with no device on the bus the line reads all ones. A character arriving
// with the buffer full is lost. IBON=0 carries an overflow marker after the
// unread data; IBON=1 reports STATUS.BUFOVF/INTFLAG.ERROR immediately without
// an in-band marker. RX disable flushes unread data and overflow state.
//
// The I2C host (MODE 5) runs transfers on the instance's bus: ADDR starts
// one (write: MB; read: the first byte and SB, or MB on a NACK), DATA
// writes send a byte (MB, STATUS.RXNACK), DATA reads in smart mode
// acknowledge and fetch the next byte, CTRLB.CMD gives repeated start,
// byte read and stop. STATUS.BUSSTATE is UNKNOWN after enable until
// software forces IDLE, OWNER during a transfer and for 10 us after the
// stop (silicon). Transfers complete at once. As on QEMU's I2C bus, a
// repeated start goes to the device of the transfer in progress.
//
// The bus's devices register on it, as Renode's I2C devices do on their
// controller: "name: Type @ sercom2 0x28" (an I2C address) for an
// IPP_I2CDevice, or a chip select number for an IPP_SpiDevice. Not on
// Renode: the event recorder, the injected faults.
//
// A module on the USART's lines (a UART Click) registers with no address,
// "name: Type @ sercom3", as an IPP_UartDevice: pp-qemu's chardev between
// the SERCOM and the module. It gets each character the MCU sends as its
// frame starts (as the terminal does, if one is connected: both are on the
// line). A character it sends takes one frame on the line at the baud rate
// of BAUD and the GCLK channel (FrameNs; no time where there is no such
// rate) and is then in the receive buffer; the device is told when the
// next one can go (the line free and room in the buffer), so, as with a
// chardev, nothing overruns while firmware does not read. A character
// whose frame ends with the receiver off or full is lost.
//
// renode/pic32cm: pp-qemu's bench properties. SpiLoopback ("spi-loopback"):
// a wire from the SPI host's MOSI to its MISO. PaceTx ("pace-tx"): a USART
// character takes its frame time on the wire at the baud rate of BAUD and
// the GCLK channel (DS 30.6.2.3: arithmetic or fractional, start, data,
// parity and stop bits) before the next one moves into the shift register
// and TXC sets; an SPI host's character takes 2 (BAUD + 1) clocks per bit,
// with DRE low meanwhile, and its frame end kicks the DMAC.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Peripherals.UART;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Sercom : PP_RegBlock, IUART,
        IPeripheralContainer<IPP_I2CDevice, NumberRegistrationPoint<int>>,
        IPeripheralContainer<IPP_SpiDevice, NumberRegistrationPoint<int>>,
        IPeripheralContainer<IPP_UartDevice, NullRegistrationPoint>, IPP_UartHost
    {
        public PP_Sercom(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, bool paceTx = false, bool observedCclTransmit = false)
            : base(machine, table, size, gclkChannel)
        {
            stopTimer = new VTimer(this, "i2c-stop", _ => StopDone());
            frameTimer = new VTimer(this, "frame", _ => FrameEnd());     // renode/pic32cm
            lineTimer = new VTimer(this, "rx-line", _ => LineEnd());
            cclBitTimer = new VTimer(this, "ccl-tx-bit", _ => CclBit());
            this.observedCclTransmit = observedCclTransmit;
            // [bz] pp-qemu's pace-tx as a constructor parameter (the BZ SoC's);
            // integration: one implementation, renode/pic32cm's PaceTx
            PaceTx = paceTx;
        }

        // -- renode/pic32cm: the bench's wire and paced transmission ----------

        public bool SpiLoopback { get; set; }

        public bool PaceTx { get; set; }

        // Oversampling per CTRLA.SAMPR (DS 30.6.2.3); larger values are reserved
        private static readonly uint[] Samples = { 16, 16, 8, 8, 3 };

        private ulong GclkHz()
        {
            var p = GclkPeriod();
            return p == 0 ? 0 : (ulong)Math.Round(1e9 * 4294967296.0 / p);
        }

        // One frame's time on the wire, 0 when there is no such rate (no
        // clock, synchronous mode, a reserved SAMPR): pp-qemu's
        // mchp_sercom_frame_ns()
        private long FrameNs()
        {
            var sampr = Field("CTRLA", "SAMPR");
            var refHz = GclkHz();
            if(refHz == 0 || Field("CTRLA", "CMODE") != 0 || sampr >= Samples.Length) return 0;
            var baud = Value("BAUD") & 0xFFFF;
            ulong num, den;
            if((sampr & 1) != 0)
            {
                // Fractional: f = ref / (S * (BAUD + FP / 8))
                num = Samples[sampr] * (8 * (baud & 0x1FFF) + (baud >> 13));
                den = 8 * refHz;
            }
            else
            {
                // Arithmetic: f = ref / S * (1 - BAUD / 65536)
                num = Samples[sampr] * 65536UL;
                den = refHz * (65536 - baud);
            }
            var form = Field("CTRLA", "FORM");
            var bits = (ulong)(2 + CharBits() + (form == 1 || form == 5 ? 1 : 0) + Field("CTRLB", "SBMODE"));
            return (long)(bits * 1000000000UL * num / den);
        }

        // The frame is over: the USART's character is out, or the SPI host's
        // character out and the reply in
        private void FrameEnd()
        {
            FinishCclFrame();
            if(ModeNow() == ModeSpim)
            {
                txBusy = false;
                SpiDone(txShift);
                Update();
                DmaKick();
                return;
            }
            TxDone();
        }
        // -- end renode/pic32cm

        // Exact C0 internal PAD0 tap. Logical byte delivery remains unchanged;
        // an observing CCL additionally needs start/data/parity/stop or MOSI
        // cells on virtual time. No physical pin waveform is asserted here.
        private const string CclTxGroup = "CCLTX";
        private bool CclObserved => observedCclTransmit && PadActive(CclTxGroup, 0);
        private bool CclPad0Selected() => ModeNow() == ModeSpim ? SpiDoPad() == 0 :
            IsUsart(ModeNow()) && Field("CTRLA", "TXPO") != 1;

        private void RefreshCclTransmit()
        {
            if(!observedCclTransmit) return;
            var level = CclPad0Selected() ? (cclFrameActive || ModeNow() == ModeSpim ? cclLevel : 1) : 0;
            DrivePad(CclTxGroup, 0, level);
        }

        protected override void OnPadActive(string group, int index, bool active)
        {
            if(group == CclTxGroup && index == 0) RefreshCclTransmit();
        }

        private void StartCclFrame(uint value, int bits, long duration, bool spi, long start)
        {
            if(!CclObserved || duration <= 0) return;
            cclBits = 0;
            var shift = spi ? 0 : 1;
            var parity = 0;
            var lsb = Field("CTRLA", "DORD") != 0;
            for(var k = 0; k < bits; k++)
            {
                var bit = (value >> (lsb ? k : bits - 1 - k)) & 1u;
                cclBits |= bit << (shift + k);
                parity ^= (int)bit;
            }
            cclCount = shift + bits;
            if(!spi)
            {
                var form = Field("CTRLA", "FORM");
                if(form == 1 || form == 5)
                {
                    cclBits |= (uint)(parity ^ (int)Field("CTRLB", "PMODE")) << cclCount++;
                }
                for(var k = 0; k < 1 + Field("CTRLB", "SBMODE"); k++) cclBits |= 1u << cclCount++;
            }
            cclSpi = spi;
            cclHalfStart = spi && Field("CTRLA", "CPHA") != 0;
            cclCell = cclHalfStart ? -1 : 0;
            cclStart = start;
            cclDuration = duration;
            cclFrameActive = true;
            if(cclCell == 0) cclLevel = (int)(cclBits & 1);
            RefreshCclTransmit();
            ArmCclBit();
        }

        private void ArmCclBit()
        {
            var next = cclCell + 1;
            // Do not schedule a second callback at frame completion: FrameEnd
            // may already have loaded a queued USART character at that instant.
            if(next >= cclCount) { cclBitTimer.Del(); return; }
            var numerator = cclHalfStart ? 2 * next + 1 : 2 * next;
            cclBitTimer.Mod(cclStart + cclDuration * numerator / (2 * cclCount));
        }

        private void CclBit()
        {
            if(!cclFrameActive) return;
            cclCell++;
            cclLevel = (int)((cclBits >> cclCell) & 1);
            RefreshCclTransmit();
            ArmCclBit();
        }

        private void FinishCclFrame()
        {
            if(!observedCclTransmit) return;
            cclBitTimer?.Del();
            cclFrameActive = false;
            if(!cclSpi) cclLevel = 1;
            RefreshCclTransmit();
        }

        // -- the bus's devices -------------------------------------------------

        public void Register(IPP_I2CDevice device, NumberRegistrationPoint<int> address)
        {
            i2cDevices[address.Address] = device;
            machine.RegisterAsAChildOf(this, device, address);
        }

        public void Unregister(IPP_I2CDevice device)
        {
            foreach(var a in new List<int>(i2cDevices.Keys))
            {
                if(i2cDevices[a] == device) i2cDevices.Remove(a);
            }
            machine.UnregisterAsAChildOf(this, device);
        }

        public void Register(IPP_SpiDevice device, NumberRegistrationPoint<int> chipSelect)
        {
            spiDevices.Add(device);
            spiSelect[device] = chipSelect.Address;
            machine.RegisterAsAChildOf(this, device, chipSelect);
        }

        public void Unregister(IPP_SpiDevice device)
        {
            spiDevices.Remove(device);
            spiSelect.Remove(device);
            machine.UnregisterAsAChildOf(this, device);
        }

        public void Register(IPP_UartDevice device, NullRegistrationPoint point)
        {
            uartDevices.Add(device);
            machine.RegisterAsAChildOf(this, device, point);
            device.UartAttach(this);
        }

        public void Unregister(IPP_UartDevice device)
        {
            uartDevices.Remove(device);
            machine.UnregisterAsAChildOf(this, device);
        }

        public IEnumerable<NullRegistrationPoint> GetRegistrationPoints(IPP_UartDevice device)
        {
            if(uartDevices.Contains(device)) yield return NullRegistrationPoint.Instance;
        }

        IEnumerable<IRegistered<IPP_UartDevice, NullRegistrationPoint>>
            IPeripheralContainer<IPP_UartDevice, NullRegistrationPoint>.Children
        {
            get
            {
                foreach(var d in uartDevices)
                {
                    yield return new Registered<IPP_UartDevice, NullRegistrationPoint>(
                        d, NullRegistrationPoint.Instance);
                }
            }
        }

        public IEnumerable<NumberRegistrationPoint<int>> GetRegistrationPoints(IPP_I2CDevice device)
        {
            foreach(var kv in i2cDevices)
            {
                if(kv.Value == device) yield return new NumberRegistrationPoint<int>(kv.Key);
            }
        }

        public IEnumerable<NumberRegistrationPoint<int>> GetRegistrationPoints(IPP_SpiDevice device)
        {
            if(spiSelect.TryGetValue(device, out var cs)) yield return new NumberRegistrationPoint<int>(cs);
        }

        IEnumerable<IRegistered<IPP_I2CDevice, NumberRegistrationPoint<int>>>
            IPeripheralContainer<IPP_I2CDevice, NumberRegistrationPoint<int>>.Children
        {
            get
            {
                foreach(var kv in i2cDevices)
                {
                    yield return new Registered<IPP_I2CDevice, NumberRegistrationPoint<int>>(
                        kv.Value, new NumberRegistrationPoint<int>(kv.Key));
                }
            }
        }

        IEnumerable<IRegistered<IPP_SpiDevice, NumberRegistrationPoint<int>>>
            IPeripheralContainer<IPP_SpiDevice, NumberRegistrationPoint<int>>.Children
        {
            get
            {
                foreach(var kv in spiSelect)
                {
                    yield return new Registered<IPP_SpiDevice, NumberRegistrationPoint<int>>(
                        kv.Key, new NumberRegistrationPoint<int>(kv.Value));
                }
            }
        }

        // -- IUART ---------------------------------------------------------------

        public event Action<byte> CharReceived;

        // A character from the terminal: it waits until the receiver takes it
        public void WriteChar(byte value)
        {
            inject.Enqueue(value);
            Drain();
            UpdateIrq();
        }

        public uint BaudRate => 115200;

        // -- a module on the lines (IPP_UartHost) --------------------------------

        public int UartCanReceive() => !lineBusy && CanReceive() > 0 ? 1 : 0;

        // A character from a module: on the line for one frame, then received
        public void UartSend(byte value)
        {
            if(lineBusy) return;        // two at once collide: lost
            var ns = FrameNs();
            if(ns <= 0)
            {
                if(CanReceive() > 0) Receive(value);
                return;
            }
            lineChar = value;
            lineBusy = true;
            lineTimer.Mod(NowNs() + ns);
        }

        private void LineEnd()
        {
            lineBusy = false;
            if(CanReceive() > 0) Receive(lineChar);
            UartReady();
        }

        // The line is free and the receiver has room: the modules may send
        private void UartReady()
        {
            if(uartDevices.Count == 0 || UartCanReceive() == 0) return;
            foreach(var d in uartDevices) d.UartAcceptInput();
        }

        public Bits StopBits => Field("CTRLB", "SBMODE") != 0 ? Bits.Two : Bits.One;

        public Parity ParityBit => Parity.None;

        // -- modes -------------------------------------------------------------

        private const uint ModeUsartExt = 0, ModeUsartInt = 1, ModeSpim = 3, ModeI2cm = 5;
        private const int RxDepth = 2;
        private const uint BusUnknown = 0, BusIdle = 1, BusOwner = 2;
        private const long StopNs = 10000;              // stop, then IDLE (silicon)

        private uint Ctrla => Value("CTRLA");
        private uint Ctrlb => Value("CTRLB");

        private uint ModeOf(uint ctrla) => (ctrla >> 2) & 7;

        private uint ModeNow() => ModeOf(Ctrla);

        private static bool IsUsart(uint mode) => mode == ModeUsartExt || mode == ModeUsartInt;

        private bool EnabledNow() => (Ctrla & CtrlEnable) != 0;

        private bool RxOn(uint ctrla, uint ctrlb) =>
            IsUsart(ModeOf(ctrla)) && (ctrla & CtrlEnable) != 0 && (ctrlb & Mask("CTRLB", "RXEN")) != 0;

        private bool RxEnabled() => RxOn(Ctrla, Ctrlb);

        private bool TxEnabled() =>
            IsUsart(ModeNow()) && EnabledNow() && (Ctrlb & Mask("CTRLB", "TXEN")) != 0;

        // CTRLB.CHSIZE: 0 is 8 bits, 1 is 9 bits, 5 to 7 are 5 to 7 bits
        private int CharBits()
        {
            var chsize = Field("CTRLB", "CHSIZE");
            return chsize >= 5 ? (int)chsize : 8 + (chsize == 1 ? 1 : 0);
        }

        private uint Flags
        {
            get => Value("INTFLAG");
            set => SetReg32("INTFLAG", value);
        }

        private void SetFlag(string name, bool on)
        {
            var m = Mask("INTFLAG", name);
            Flags = on ? Flags | m : Flags & ~m;
        }

        // INTFLAG.DRE and RXC mirror the buffers; the IRQ follows INTFLAG
        private void Update()
        {
            var mode = ModeNow();
            if(mode == ModeSpim)
            {
                SetFlag("DRE", EnabledNow() && !txBusy);
                SetFlag("RXC", rxCount != 0);
            }
            else if(IsUsart(mode))
            {
                SetFlag("DRE", TxEnabled() && !txBufFull);
                SetFlag("RXC", rxCount != 0);
            }
            UpdateIrq();
        }

        // -- USART -------------------------------------------------------------

        // The shift register is empty: take the next character or set TXC
        private void TxDone()
        {
            txBusy = false;
            if(txBufFull) TxLoad();
            else SetFlag("TXC", true);
            Update();
        }

        private void TxLoad()
        {
            txShift = txBuf;
            txBufFull = false;
            txBusy = true;
            CharReceived?.Invoke((byte)txShift);
            foreach(var d in uartDevices) d.UartReceive((byte)txShift);
            var ns = PaceTx || CclObserved ? FrameNs() : 0;
            if(ns > 0)
            {
                var start = NowNs();
                StartCclFrame(txShift, CharBits(), ns, false, start);
                frameTimer.Mod(start + ns);
            }
            else TxDone();
        }


        private void DataWrite(uint data)
        {
            if(!TxEnabled() || txBufFull) return;       // DRE is 0: ignored
            txBuf = (ushort)(data & ((1u << CharBits()) - 1));
            txBufFull = true;
            SetFlag("TXC", false);
            if(!txBusy) TxLoad();
        }

        private int CanReceive() => RxEnabled() ? RxDepth - rxCount : 0;

        private void Receive(byte b)
        {
            rxBuf[rxCount++] = (ushort)(b & ((1u << CharBits()) - 1));
            // Start-of-frame detection flags every start bit (DS 30.6.3.7)
            if(Field("CTRLB", "SFDE") != 0) SetFlag("RXS", true);
            Update();
        }

        // Give the receiver the characters it can take
        private void Drain()
        {
            var n = Math.Min(inject.Count, CanReceive());
            for(var i = 0; i < n; i++) Receive(inject.Dequeue());
        }

        // Reading DATA pops the receive buffer
        private uint DataRead(bool sideEffects)
        {
            if(rxCount == 0) return 0;
            uint data = rxBuf[0];
            if(sideEffects)
            {
                rxBuf[0] = rxBuf[1];
                rxCount--;
                Update();
                Drain();
                UartReady();
            }
            return data;
        }

        // Disabling the receiver flushes it (DS 30.7.2, CTRLB.RXEN)
        private void RxSwitched(bool wasOn)
        {
            var on = RxEnabled();
            if(wasOn && !on)
            {
                rxCount = 0;
                var errors = Mask("STATUS", "PERR") | Mask("STATUS", "FERR") | Mask("STATUS", "BUFOVF");
                SetReg32("STATUS", Value("STATUS") & ~errors);
            }
            else if(!wasOn && on)
            {
                Drain();
                UartReady();
            }
        }

        // -- SPI host ----------------------------------------------------------

        // The pad CTRLA.DOPO puts the data output on (DS 32.8.1)
        private uint SpiDoPad()
        {
            uint[] pad = { 0, 2, 3, 0 };
            return pad[Field("CTRLA", "DOPO") & 3];
        }

        private void SpiWrite(uint data)
        {
            var bits = Field("CTRLB", "CHSIZE") != 0 ? 9 : 8;
            var mask = (1u << bits) - 1;
            uint tx = data & mask, rx;
            if(!EnabledNow()) return;
            var spi = spiDevices;
            if(SpiLoopback || Field("CTRLA", "DIPO") == SpiDoPad())
            {
                rx = tx;                    // the input pad is the output pad
            }
            else if(spi.Count == 0)
            {
                rx = mask;                  // nothing drives MISO
            }
            else
            {
                rx = 0;
                foreach(var d in spi) rx |= d.SpiTransfer(tx);
                rx &= mask;
            }
            var hz = PaceTx || CclObserved ? GclkHz() : 0;
            if(hz != 0)
            {
                // f = ref / (2 * (BAUD + 1)): DRE stays low for the character
                txBusy = true;
                txShift = (ushort)rx;
                var duration = (long)(2UL * ((Value("BAUD") & 0xFF) + 1) * (ulong)bits * 1000000000UL / hz);
                var start = NowNs();
                StartCclFrame(tx, bits, duration, true, start);
                frameTimer.Mod(start + duration);
                return;
            }
            SpiDone(rx);
        }

        // The character is out and the one that came back is in
        private void SpiDone(uint rx)
        {
            if(Field("CTRLB", "RXEN") != 0)
            {
                if(rxCount < RxDepth) rxBuf[rxCount++] = (ushort)rx;
                else if(Field("CTRLA", "IBON") != 0)
                {
                    // DS60001632H 31.6.2.7: immediate overflow is out-of-band;
                    // keep the two unread characters, without a zero marker.
                    SetReg32("STATUS", Value("STATUS") | Mask("STATUS", "BUFOVF"));
                    SetFlag("ERROR", true);
                }
                else rxOverflow = true;
            }
            SetFlag("TXC", true);
        }

        // DATA read: the oldest character; a lost one is flagged when emptied
        private uint SpiRead(bool sideEffects)
        {
            if(rxCount == 0) return 0;
            uint data = rxBuf[0];
            if(sideEffects)
            {
                rxBuf[0] = rxBuf[1];
                if(--rxCount == 0 && rxOverflow)
                {
                    // The lost character leaves a 0 behind, with RXC (silicon)
                    rxOverflow = false;
                    rxBuf[rxCount++] = 0;
                    SetReg32("STATUS", Value("STATUS") | Mask("STATUS", "BUFOVF"));
                    SetFlag("ERROR", true);
                }
                Update();
            }
            return data;
        }

        // -- I2C host ----------------------------------------------------------

        // STATUS.BUSSTATE, CLKHOLD and RXNACK (@nack < 0: unchanged)
        private void I2cStatus(uint bus, bool clkhold, int nack)
        {
            var st = Value("STATUS");
            i2cBus = bus;
            var bm = Mask("STATUS", "BUSSTATE");
            st = (st & ~bm) | ((bus << (int)Ctz(bm)) & bm);
            var ch = Mask("STATUS", "CLKHOLD");
            st = clkhold ? st | ch : st & ~ch;
            if(nack >= 0)
            {
                var rn = Mask("STATUS", "RXNACK");
                st = nack != 0 ? st | rn : st & ~rn;
            }
            SetReg32("STATUS", st);
        }

        private void I2cFlag(uint flag)
        {
            var f = Flags & ~(Mask("INTFLAG", "MB") | Mask("INTFLAG", "SB"));
            Flags = f | flag;
        }

        // The device a transfer is with (QEMU's current_devs: kept until the
        // stop, so a repeated start goes to it)
        private IPP_I2CDevice FindDevice(int address) =>
            i2cDevices.TryGetValue(address, out var d) ? d : null;

        // ADDR: start (or repeat) a transfer to the address in ADDR
        private void I2cStart()
        {
            var addr = Value("ADDR");
            var dev = (int)((addr >> 1) & 0x7F);
            if(!EnabledNow()) return;
            stopTimer.Del();
            i2cRead = (addr & 1) != 0;
            i2cActive = true;
            if(current == null) current = FindDevice(dev);
            var nack = current == null || !current.I2CStart(i2cRead);
            if(i2cRead)
            {
                if(!nack) i2cRx = current.I2CRecv();
                I2cFlag(nack ? Mask("INTFLAG", "MB") : Mask("INTFLAG", "SB"));
            }
            else
            {
                I2cFlag(Mask("INTFLAG", "MB"));
            }
            I2cStatus(BusOwner, true, nack ? 1 : 0);
        }

        private void I2cWrite(byte data)
        {
            if(!i2cActive || i2cRead) return;
            var nack = current == null || !current.I2CSend(data);
            I2cFlag(Mask("INTFLAG", "MB"));
            I2cStatus(BusOwner, true, nack ? 1 : 0);
        }

        // Receive the next byte (after the ACK of the last one)
        private void I2cNext()
        {
            i2cRx = current != null ? current.I2CRecv() : (byte)0xFF;
            I2cFlag(Mask("INTFLAG", "SB"));
            I2cStatus(BusOwner, true, -1);
        }

        private void EndTransfer()
        {
            current?.I2CStop();
            current = null;
        }

        private void StopDone()
        {
            if(!i2cActive && i2cBus == BusOwner) I2cStatus(BusIdle, false, -1);
        }

        // CTRLB.CMD: the acknowledge action, then repeated start/read/stop
        private void I2cCommand(uint cmd)
        {
            var nack = Field("CTRLB", "ACKACT") != 0;
            if(!i2cActive) return;
            if(i2cRead && nack && cmd != 2) current?.I2CNack();
            switch(cmd)
            {
                case 1:
                    I2cStart();
                    break;
                case 2:
                    if(i2cRead) I2cNext();
                    break;
                case 3:
                    EndTransfer();
                    i2cActive = false;
                    I2cFlag(0);
                    I2cStatus(BusOwner, false, -1);
                    stopTimer.Mod(NowNs() + StopNs);
                    break;
            }
        }

        // DATA read: the received byte; smart mode acknowledges and goes on
        private uint I2cRead(bool sideEffects)
        {
            uint data = i2cRx;
            if(sideEffects && i2cActive && i2cRead)
            {
                I2cFlag(0);
                if(Field("CTRLB", "SMEN") != 0)
                {
                    if(Field("CTRLB", "ACKACT") != 0)
                    {
                        current?.I2CNack();
                    }
                    else
                    {
                        I2cNext();
                        sbUnseen = true;
                    }
                }
                UpdateIrq();
            }
            return data;
        }

        // The next byte arrives at once on the twin, but on silicon only after
        // nine bit times: firmware that clears SB right after reading DATA
        // clears the old byte's SB there. Until INTFLAG is read, such a clear
        // leaves the new SB alone.
        private void I2cIntflagWrite(uint old, uint written)
        {
            var sb = Mask("INTFLAG", "SB");
            if(sbUnseen && (written & sb) != 0 && (old & sb) != 0) Flags |= sb;
            sbUnseen = false;
        }

        // -- register hooks ----------------------------------------------------

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(r.Name == "DATA")
            {
                var mode = ModeNow();
                if(mode == ModeSpim) return SpiRead(sideEffects);
                if(mode == ModeI2cm) return I2cRead(sideEffects);
                if(IsUsart(mode)) return DataRead(sideEffects);
            }
            if(r.Name == "INTFLAG" && sideEffects) sbUnseen = false;    // flags seen
            return stored;                  // SYNCBUSY: synchronization is instant
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var ctrla = Ctrla;
            var ctrlb = Ctrlb;
            var mode = ModeOf(ctrla);
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & CtrlSwrst) != 0) return;     // the block resets next
                    if(((ctrla ^ oldValue) & CtrlEnable) != 0 && mode == ModeI2cm)
                    {
                        // Enabled: the bus state is unknown until software says
                        if(i2cActive)
                        {
                            EndTransfer();
                            i2cActive = false;
                        }
                        I2cStatus(BusUnknown, false, 0);
                    }
                    RxSwitched(RxOn(oldValue, ctrlb));
                    break;
                case "CTRLB":
                    if(mode == ModeI2cm)
                    {
                        var cmdMask = Mask("CTRLB", "CMD");
                        var cmd = (written & we & cmdMask) >> (int)Ctz(cmdMask);
                        SetReg32("CTRLB", ctrlb & ~cmdMask);
                        if(cmd != 0) I2cCommand(cmd);
                        break;
                    }
                    if(mode == ModeSpim && (oldValue & Mask("CTRLB", "RXEN")) != 0 &&
                            (ctrlb & Mask("CTRLB", "RXEN")) == 0)
                    {
                        // RX disable flushes unread data and overflow state.
                        // ERROR is a separate W1C latch and is not cleared here.
                        rxCount = 0;
                        rxOverflow = false;
                        SetReg32("STATUS", Value("STATUS") & ~Mask("STATUS", "BUFOVF"));
                    }
                    RxSwitched(RxOn(ctrla, oldValue));
                    break;
                case "INTFLAG":
                    if(mode == ModeI2cm) I2cIntflagWrite(oldValue, written & we);
                    break;
                case "STATUS":
                    if(mode == ModeI2cm)
                    {
                        // Writing BUSSTATE = IDLE forces it (only from UNKNOWN/IDLE)
                        var bus = i2cBus;
                        var bm = Mask("STATUS", "BUSSTATE");
                        if(((written & we & bm) >> (int)Ctz(bm)) == BusIdle && EnabledNow() &&
                           bus != BusOwner)
                        {
                            bus = BusIdle;
                        }
                        I2cStatus(bus, (oldValue & Mask("STATUS", "CLKHOLD")) != 0, -1);
                    }
                    break;
                case "DATA":
                    if(mode == ModeSpim)
                    {
                        SetFlag("TXC", false);
                        SpiWrite(Get(r, idx));
                    }
                    else if(mode == ModeI2cm)
                    {
                        I2cWrite((byte)Get(r, idx));
                    }
                    else if(IsUsart(mode))
                    {
                        DataWrite(Get(r, idx));
                    }
                    break;
                case "ADDR":
                    if(mode == ModeI2cm) I2cStart();
                    break;
            }
            RefreshCclTransmit();
            Update();
        }

        // After the registers are reset (system reset or CTRLA.SWRST)
        protected override void ResetHold()
        {
            stopTimer?.Del();
            frameTimer?.Del();      // renode/pic32cm
            lineTimer?.Del();
            cclBitTimer?.Del();
            cclFrameActive = false;
            cclLevel = 0;
            lineBusy = false;
            txBufFull = false;
            txBusy = false;
            rxCount = 0;
            rxOverflow = false;
            if(i2cActive) EndTransfer();
            i2cActive = false;
            i2cBus = BusUnknown;
            RefreshCclTransmit();
        }

        private readonly Dictionary<int, IPP_I2CDevice> i2cDevices = new Dictionary<int, IPP_I2CDevice>();
        private readonly List<IPP_SpiDevice> spiDevices = new List<IPP_SpiDevice>();
        private readonly Dictionary<IPP_SpiDevice, int> spiSelect = new Dictionary<IPP_SpiDevice, int>();
        private readonly VTimer stopTimer;
        private readonly VTimer frameTimer;     // renode/pic32cm
        private readonly Queue<byte> inject = new Queue<byte>();
        private readonly List<IPP_UartDevice> uartDevices = new List<IPP_UartDevice>();
        private readonly VTimer lineTimer;
        private readonly VTimer cclBitTimer;
        private readonly bool observedCclTransmit;
        private bool cclFrameActive, cclSpi, cclHalfStart;
        private uint cclBits;
        private int cclCell, cclCount, cclLevel;
        private long cclStart, cclDuration;
        private bool lineBusy;
        private byte lineChar;
        private readonly ushort[] rxBuf = new ushort[RxDepth];
        private ushort txBuf, txShift;
        private bool txBufFull, txBusy, rxOverflow;
        private int rxCount;
        private uint i2cBus;
        private bool i2cActive, i2cRead, sbUnseen;
        private byte i2cRx;
        private IPP_I2CDevice current;
    }
}
