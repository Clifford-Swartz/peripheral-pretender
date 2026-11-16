//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// USB (U2222, SAM D5x/E5x) for Renode: a port of pp-qemu's
// hw/misc/mchp_usb.c, the device controller with a built-in host.
// Device mode as in DS60001507 (USB chapter): each endpoint has two banks
// (bank 0 OUT, bank 1 IN) described in RAM at DESCADD (16 bytes per bank:
// ADDR, PCKSIZE with BYTE_COUNT [13:0], MULTI_PACKET_SIZE [27:14] and SIZE
// [30:28]). Firmware arms an OUT bank by clearing EPSTATUS.BK0RDY and fills
// an IN bank before setting EPSTATUS.BK1RDY; the controller moves the data
// and raises EPINTFLAG.TRCPT0/TRCPT1. A SETUP lands in bank 0 of endpoint 0
// with RXSTP.
//
// There is no USB bus, so the controller carries its own host, polling
// every 125 us of virtual time while the device is attached (SOF and FNUM
// every 1 ms): a bus reset (EORST), enumeration (device descriptor,
// SET_ADDRESS, configuration descriptor, product string,
// SET_CONFIGURATION), then for the first CDC ACM interface
// SET_LINE_CODING (115200 8N1) and SET_CONTROL_LINE_STATE (DTR | RTS), as
// a terminal opening the port would. After that it moves one transfer per
// poll and direction between the CDC data endpoints and Renode's UART
// interface (CharReceived out, WriteChar in): CreateFileBackend or a
// socket terminal on "usb" is the host's serial port. Other interfaces are
// enumerated but never used. Interrupt lines: 0 = everything but SOF and
// transfer completes, 1 = SOF, 2 = TRCPT0, 3 = TRCPT1.
// EPSTATUS.BK0RDY and BK1RDY are the firmware's and the host's (stored:
// PP_RegBlock reads no ready bit of a model as 1). HostState, Product, Interfaces, Vid and
// Pid tell what the host found. Not modelled: host mode, isochronous
// timing, LPM, suspend/resume, remote wake-up.
//

using System;
using System.Collections.Generic;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.UART;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Usb : PP_RegBlock, IUART
    {
        public PP_Usb(IMachine machine, string table, long size = 0x400, int gclkChannel = -1)
            : base(machine, table, size, gclkChannel)
        {
            frame = new VTimer(this, "usb", _ => Frame());
            cdcCommIf = cdcInEp = cdcOutEp = -1;
        }

        private const int Nep = 8;
        private const int EpBase = 0x100, EpStride = 0x20;
        private const int REpcfg = 0, REpstatus = 6, REpintflag = 7, REpintenset = 9;
        private const int ACtrla = 0x00, ASyncbusy = 0x02, ACtrlb = 0x08, ADadd = 0x0A,
            AFnum = 0x10, AIntenset = 0x18, AIntflag = 0x1C, AEpintsmry = 0x20, ADescadd = 0x24;
        private const long TickNs = 125000;
        private const int TicksPerFrame = 8, Ep0Size = 64, RxFifo = 512, CtlBuf = 1024;
        private const uint PckByteCount = 0x3FFF, PckMpsMask = 0x3FFF << 14;
        private const int PckMpsShift = 14, PckSizeShift = 28;
        private const byte EpsStallrq0 = 0x10, EpsStallrq1 = 0x20, EpsBk0rdy = 0x40, EpsBk1rdy = 0x80;
        private const byte EpiTrcpt0 = 0x01, EpiTrcpt1 = 0x02, EpiRxstp = 0x10;
        private const uint IntSof = 0x04, IntEorst = 0x08;
        private const int HostAddress = 9;

        private enum Host { Detached, Attaching, Reset, Enum, Configured, Failed }
        private enum Ctl { Idle, Setup, DataIn, DataOut, StatusIn, StatusOut, Done, Stalled }
        private enum Step { DeviceDesc, SetAddress, ConfigHead, ConfigAll, Product, SetConfig, LineCoding, LineState, Done }

        // -- what the host found ---------------------------------------------------

        public string HostState => host.ToString().ToLowerInvariant();

        public string Product => product;

        public string Interfaces => interfaces;

        public uint Vid => (uint)(devDesc[8] | (devDesc[9] << 8));

        public uint Pid => (uint)(devDesc[10] | (devDesc[11] << 8));

        // -- IUART: the host's serial port -----------------------------------------

        public event Action<byte> CharReceived;

        public void WriteChar(byte value)
        {
            if(rx.Count < RxFifo) rx.Enqueue(value);
        }

        public uint BaudRate => 115200;

        public Bits StopBits => Bits.One;

        public Parity ParityBit => Parity.None;

        // -- registers and RAM -------------------------------------------------------

        private static int Ep(int ep, int r) => EpBase + ep * EpStride + r;

        private byte EpStatus(int ep) => (byte)Peek(Ep(ep, REpstatus), 1);

        private void EpStatusSet(int ep, byte set, byte clr) =>
            Poke(Ep(ep, REpstatus), 1, (uint)((EpStatus(ep) & ~clr) | set));

        private void EpintRaise(int ep, byte flags) =>
            Poke(Ep(ep, REpintflag), 1, Peek(Ep(ep, REpintflag), 1) | flags);

        private byte EpCfg(int ep) => (byte)Peek(Ep(ep, REpcfg), 1);

        private ulong Bank(int ep, int bank) => Peek(ADescadd, 4) + (ulong)(ep * 32 + bank * 16);

        private Antmicro.Renode.Peripherals.Bus.IBusController Bus => machine.SystemBus;

        private static uint PacketSize(uint pck) => 8u << (int)((pck >> PckSizeShift) & 7);

        // Host to device: @len bytes into the armed bank 0 of @ep; the
        // transfer completes (TRCPT0) on a short packet or a full
        // MULTI_PACKET_SIZE
        private int Out(int ep, byte[] data, int offset, int len, bool setup)
        {
            var bank = Bank(ep, 0);
            var addr = Bus.ReadDoubleWord(bank);
            var pck = Bus.ReadDoubleWord(bank + 4);
            var count = (int)(pck & PckByteCount);
            var mps = (int)((pck & PckMpsMask) >> PckMpsShift);
            var psize = (int)PacketSize(pck);
            int n;
            if(setup)
            {
                count = 0;
                n = len;
            }
            else
            {
                n = Math.Min(Math.Min(len, psize), mps > count ? mps - count : 0);
            }
            for(var i = 0; i < n; i++) Bus.WriteByte(addr + (ulong)(count + i), data[offset + i]);
            count += n;
            Bus.WriteDoubleWord(bank + 4, (pck & ~PckByteCount) | (uint)count);
            if(setup || n < psize || count >= mps)
            {
                EpStatusSet(ep, EpsBk0rdy, setup ? (byte)(EpsStallrq0 | EpsStallrq1) : (byte)0);
                EpintRaise(ep, setup ? EpiRxstp : EpiTrcpt0);
            }
            return n;
        }

        // Device to host: the whole filled bank 1 of @ep; TRCPT1
        private int In(int ep, byte[] buf, int offset, int max)
        {
            var bank = Bank(ep, 1);
            var addr = Bus.ReadDoubleWord(bank);
            var pck = Bus.ReadDoubleWord(bank + 4);
            var n = Math.Min((int)(pck & PckByteCount), max);
            for(var i = 0; i < n; i++) buf[offset + i] = Bus.ReadByte(addr + (ulong)i);
            // MULTI_PACKET_SIZE counts the bytes sent
            pck = (pck & ~PckMpsMask) | (((pck & PckByteCount) << PckMpsShift) & PckMpsMask);
            Bus.WriteDoubleWord(bank + 4, pck);
            EpStatusSet(ep, 0, EpsBk1rdy);
            EpintRaise(ep, EpiTrcpt1);
            return n;
        }

        // Interrupt lines: 0 misc, 1 SOF, 2 TRCPT0, 3 TRCPT1
        protected override uint IrqLines(int n)
        {
            var pend = Peek(AIntflag, 2) & Peek(AIntenset, 2);
            uint lines = 0;
            if((pend & ~IntSof) != 0) lines |= 1;
            if((pend & IntSof) != 0) lines |= 2;
            for(var ep = 0; ep < Nep; ep++)
            {
                var f = Peek(Ep(ep, REpintflag), 1) & Peek(Ep(ep, REpintenset), 1);
                if((f & EpiTrcpt0) != 0) lines |= 4;
                if((f & EpiTrcpt1) != 0) lines |= 8;
                if((f & ~(uint)(EpiTrcpt0 | EpiTrcpt1)) != 0) lines |= 1;
            }
            return lines;
        }

        protected override bool IrqPending() => IrqLines(4) != 0;

        private bool Attached()
        {
            var ctrla = Peek(ACtrla, 1);
            return (ctrla & 0x02) != 0 && (ctrla & 0x80) == 0 && (Peek(ACtrlb, 2) & 1) == 0;
        }

        // -- control transfers -------------------------------------------------------

        private void Control(byte type, byte req, int value, int index, int len, byte[] outData)
        {
            setup[0] = type;
            setup[1] = req;
            setup[2] = (byte)value;
            setup[3] = (byte)(value >> 8);
            setup[4] = (byte)index;
            setup[5] = (byte)(index >> 8);
            setup[6] = (byte)len;
            setup[7] = (byte)(len >> 8);
            ctlLen = Math.Min(len, CtlBuf);
            ctlPos = 0;
            if(outData != null) Array.Copy(outData, ctlBuf, ctlLen);
            ctl = Ctl.Setup;
        }

        // One step of the control transfer in progress; true: it moved
        private bool ControlStep()
        {
            var st = EpStatus(0);
            var input = (setup[0] & 0x80) != 0;
            int n;
            switch(ctl)
            {
                case Ctl.Setup:
                    Out(0, setup, 0, 8, true);
                    ctl = ctlLen == 0 ? Ctl.StatusIn : input ? Ctl.DataIn : Ctl.DataOut;
                    return true;
                case Ctl.DataIn:
                    if((st & EpsStallrq1) != 0) { ctl = Ctl.Stalled; return true; }
                    if((st & EpsBk1rdy) == 0) return false;
                    n = In(0, ctlBuf, ctlPos, ctlLen - ctlPos);
                    ctlPos += n;
                    if(n < Ep0Size || ctlPos >= ctlLen)
                    {
                        ctlLen = ctlPos;
                        ctl = Ctl.StatusOut;
                    }
                    return true;
                case Ctl.DataOut:
                    if((st & EpsStallrq0) != 0) { ctl = Ctl.Stalled; return true; }
                    if((st & EpsBk0rdy) != 0) return false;        // not armed yet
                    n = Math.Min(ctlLen - ctlPos, Ep0Size);
                    n = Out(0, ctlBuf, ctlPos, n, false);
                    ctlPos += n;
                    if(ctlPos >= ctlLen) ctl = Ctl.StatusIn;
                    return true;
                case Ctl.StatusIn:
                    if((st & EpsStallrq1) != 0) { ctl = Ctl.Stalled; return true; }
                    if((st & EpsBk1rdy) == 0) return false;
                    In(0, ctlBuf, 0, 0);
                    ctl = Ctl.Done;
                    return true;
                case Ctl.StatusOut:
                    if((st & EpsStallrq0) != 0) { ctl = Ctl.Stalled; return true; }
                    if((st & EpsBk0rdy) != 0) return false;
                    Out(0, ctlBuf, 0, 0, false);
                    ctl = Ctl.Done;
                    return true;
                default:
                    return false;
            }
        }

        // Interfaces and endpoints of the configuration descriptor
        private void ParseConfig()
        {
            var ifs = new List<string>();
            int iface = -1, cls = -1;
            cdcCommIf = cdcInEp = cdcOutEp = -1;
            for(var i = 0; i + 1 < configLen && config[i] >= 2; i += config[i])
            {
                if(config[i + 1] == 4 && config[i] >= 9)
                {
                    iface = config[i + 2];
                    cls = config[i + 5];
                    if(config[i + 3] == 0) ifs.Add($"{config[i + 5]:x2}:{config[i + 6]:x2}:{config[i + 7]:x2}");
                    if(cls == 0x02 && config[i + 6] == 0x02 && cdcCommIf < 0) cdcCommIf = iface;
                }
                else if(config[i + 1] == 5 && config[i] >= 7 && cls == 0x0A && (config[i + 3] & 3) == 2)
                {
                    // Bulk endpoints of the first CDC data interface
                    var a = config[i + 2];
                    if((a & 0x80) != 0 && cdcInEp < 0) cdcInEp = a & 0x0F;
                    else if((a & 0x80) == 0 && cdcOutEp < 0) cdcOutEp = a & 0x0F;
                }
            }
            interfaces = string.Join(" ", ifs);
        }

        private void SetProduct()
        {
            var sb = new StringBuilder();
            for(var i = 2; i + 1 < ctlLen && i + 1 < ctlBuf[0]; i += 2)
            {
                var c = ctlBuf[i] | (ctlBuf[i + 1] << 8);
                sb.Append(c < 0x80 ? (char)c : '?');
            }
            product = sb.ToString();
        }

        private void EnumNext(Step s)
        {
            step = s;
            wait = 2;
            switch(s)
            {
                case Step.DeviceDesc: Control(0x80, 6, 1 << 8, 0, 18, null); break;
                case Step.SetAddress: Control(0x00, 5, HostAddress, 0, 0, null); break;
                case Step.ConfigHead: Control(0x80, 6, 2 << 8, 0, 9, null); break;
                case Step.ConfigAll: Control(0x80, 6, 2 << 8, 0, Math.Min(configLen, CtlBuf), null); break;
                case Step.Product:
                    if(devDesc[15] == 0)
                    {
                        EnumNext(Step.SetConfig);
                        return;
                    }
                    Control(0x80, 6, (3 << 8) | devDesc[15], 0x0409, 255, null);
                    break;
                case Step.SetConfig: Control(0x00, 9, 1, 0, 0, null); break;
                case Step.LineCoding:
                    if(cdcCommIf < 0)
                    {
                        EnumNext(Step.Done);
                        return;
                    }
                    Control(0x21, 0x20, 0, cdcCommIf, 7, new byte[] { 0x00, 0xC2, 0x01, 0x00, 0, 0, 8 });
                    break;
                case Step.LineState: Control(0x21, 0x22, 0x0003, cdcCommIf, 0, null); break;
                case Step.Done:
                    ctl = Ctl.Idle;
                    host = Host.Configured;
                    break;
            }
        }

        // A control transfer of the enumeration finished (or stalled)
        private void EnumResult()
        {
            var ok = ctl == Ctl.Done;
            switch(step)
            {
                case Step.DeviceDesc:
                    if(!ok || ctlLen < 18) break;
                    Array.Copy(ctlBuf, devDesc, 18);
                    EnumNext(Step.SetAddress);
                    return;
                case Step.SetAddress:
                    if(!ok) break;
                    EnumNext(Step.ConfigHead);
                    return;
                case Step.ConfigHead:
                    if(!ok || ctlLen < 9) break;
                    configLen = Math.Min(ctlBuf[2] | (ctlBuf[3] << 8), CtlBuf);
                    EnumNext(Step.ConfigAll);
                    return;
                case Step.ConfigAll:
                    if(!ok) break;
                    configLen = ctlLen;
                    Array.Copy(ctlBuf, config, configLen);
                    ParseConfig();
                    EnumNext(Step.Product);
                    return;
                case Step.Product:
                    if(ok) SetProduct();
                    EnumNext(Step.SetConfig);
                    return;
                case Step.SetConfig:
                    if(!ok) break;
                    EnumNext(Step.LineCoding);
                    return;
                case Step.LineCoding:
                    EnumNext(Step.LineState);           // a stall is tolerated
                    return;
                case Step.LineState:
                    EnumNext(Step.Done);
                    return;
                default:
                    return;
            }
            ctl = Ctl.Idle;
            host = Host.Failed;
        }

        // CDC data: device output to the UART, UART input to the device
        private void CdcStep()
        {
            if(cdcInEp > 0 && (EpStatus(cdcInEp) & EpsBk1rdy) != 0 && (EpStatus(cdcInEp) & EpsStallrq1) == 0)
            {
                var buf = new byte[1024];
                var n = In(cdcInEp, buf, 0, buf.Length);
                for(var i = 0; i < n; i++) CharReceived?.Invoke(buf[i]);
            }
            if(cdcOutEp > 0 && rx.Count > 0 && (EpCfg(cdcOutEp) & 0x07) != 0 &&
               (EpStatus(cdcOutEp) & (EpsBk0rdy | EpsStallrq0)) == 0)
            {
                var data = rx.ToArray();
                var len = Math.Min(data.Length, Ep0Size);
                var n = Out(cdcOutEp, data, 0, len, false);
                for(var i = 0; i < n; i++) rx.Dequeue();
            }
        }

        private void BusReset()
        {
            Poke(ADadd, 1, 0);
            Poke(AIntflag, 2, Peek(AIntflag, 2) | IntEorst);
            host = Host.Reset;
            ctl = Ctl.Idle;
            wait = 5;
            UpdateIrq();
        }

        private void Frame()
        {
            if(!Attached())
            {
                host = Host.Detached;
                return;                         // the timer restarts on attach
            }
            if(++tick >= TicksPerFrame)
            {
                tick = 0;
                fnum = (fnum + 1) & 0x7FF;
                Poke(AIntflag, 2, Peek(AIntflag, 2) | IntSof);
            }
            if(wait > 0)
            {
                wait--;
            }
            else
            {
                switch(host)
                {
                    case Host.Detached:
                        host = Host.Attaching;
                        wait = 8;               // debounce, as a hub does (short)
                        break;
                    case Host.Attaching:
                        BusReset();
                        break;
                    case Host.Reset:
                        // Firmware configured endpoint 0 after EORST
                        if((EpCfg(0) & 0x07) != 0)
                        {
                            host = Host.Enum;
                            EnumNext(Step.DeviceDesc);
                        }
                        break;
                    case Host.Enum:
                        while(ControlStep())
                        {
                            if(ctl == Ctl.Done || ctl == Ctl.Stalled)
                            {
                                EnumResult();
                                break;
                            }
                            if(ctl == Ctl.DataIn || ctl == Ctl.StatusIn || ctl == Ctl.StatusOut || ctl == Ctl.DataOut)
                            {
                                break;                  // one stage per frame
                            }
                        }
                        break;
                    case Host.Configured:
                        CdcStep();
                        break;
                }
            }
            UpdateIrq();
            frame.Mod(NowNs() + TickNs);
        }

        private void Kick()
        {
            if(Attached() && !frame.Armed) frame.Mod(NowNs() + TickNs);
        }

        // -- register hooks ----------------------------------------------------

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            switch(r.Offset)
            {
                case ASyncbusy:
                    if(swrstBusy)
                    {
                        if(sideEffects) swrstBusy = false;
                        return 1;
                    }
                    return 0;
                case AFnum:
                    return (uint)fnum << 3;
                case AEpintsmry:
                    uint smry = 0;
                    for(var ep = 0; ep < Nep; ep++)
                    {
                        if((Peek(Ep(ep, REpintflag), 1) & Peek(Ep(ep, REpintenset), 1)) != 0) smry |= 1u << ep;
                    }
                    return smry;
                default:
                    return stored;
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Offset == ACtrla && (written & we & 1) != 0) swrstBusy = true;
            if(!Attached()) host = Host.Detached;
            Kick();
        }

        protected override void ResetHold()
        {
            frame?.Del();
            host = Host.Detached;
            ctl = Ctl.Idle;
            wait = 0;
            fnum = 0;
            cdcCommIf = cdcInEp = cdcOutEp = -1;
            rx?.Clear();
        }

        private readonly VTimer frame;
        private readonly Queue<byte> rx = new Queue<byte>();
        private readonly byte[] setup = new byte[8];
        private readonly byte[] ctlBuf = new byte[CtlBuf];
        private readonly byte[] devDesc = new byte[18];
        private readonly byte[] config = new byte[CtlBuf];
        private Host host;
        private Ctl ctl;
        private Step step;
        private int fnum, tick, wait, ctlLen, ctlPos, configLen;
        private int cdcCommIf, cdcInEp, cdcOutEp;
        private bool swrstBusy;
        private string product = "", interfaces = "";
    }
}
