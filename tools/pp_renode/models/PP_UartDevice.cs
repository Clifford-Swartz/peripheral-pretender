//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// A module on a UART's lines (a UART Click's GNSS, Bluetooth or LoRa
// module): what pp-qemu models as a chardev between the SERCOM and the
// module (hw/misc/quectel_l86.c, rnbd451.c, rn2903.c). It registers on the
// UART with no address ("ext1_gnss: Miscellaneous.PP_QuectelL86 @ sercom3",
// platform.py click_entries) and the UART attaches itself (IPP_UartHost).
//
//   MCU to module   UartReceive(character), as its frame starts (QEMU's
//                   chr_write)
//   module to MCU   Put(text) queues it (QEMU's "out" buffer: at most
//                   @outSize characters wait), Flush() gives the UART the
//                   next character when it can take one. The UART puts it
//                   on the line for one frame at the baud rate it is set to
//                   and calls UartAcceptInput() when the next can go (QEMU's
//                   chr_accept_input), so a reply arrives a character time
//                   apart and waits while firmware does not read.
//
// The module's other pins (RESET, status lines) are pads, as any
// PP_PadDevice's: Input() and Drive().
//
// The bench sets text through the monitor, which takes one line: CR, LF
// and the backslash come as \r, \n and \\ (RenodeSession.set_click);
// Unescape() undoes it.
//

using System;
using System.Collections.Generic;
using System.Text;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public abstract class PP_UartDevice : PP_PadDevice, IPP_UartDevice
    {
        protected PP_UartDevice(IMachine machine, string port, int outSize) : base(machine, port)
        {
            this.outSize = outSize;
        }

        public void UartAttach(IPP_UartHost host)
        {
            this.host = host;
        }

        public abstract void UartReceive(byte value);

        public virtual void UartAcceptInput()
        {
            Flush();
        }

        // The room left for characters waiting for the MCU
        protected int OutRoom
        {
            get
            {
                lock(output) return outSize - output.Count;
            }
        }

        // Queue @text for the MCU; what does not fit is dropped (false).
        // The bench's text comes on the monitor's thread: the queue is
        // locked
        protected bool Put(string text)
        {
            lock(output)
            {
                foreach(var b in Encoding.UTF8.GetBytes(text))
                {
                    if(output.Count >= outSize) return false;
                    output.Enqueue(b);
                }
            }
            return true;
        }

        protected void DropOutput()
        {
            lock(output) output.Clear();
        }

        // Give the UART what it takes now; the rest at UartAcceptInput()
        protected void Flush()
        {
            lock(output)
            {
                while(output.Count > 0 && host != null && host.UartCanReceive() > 0)
                {
                    host.UartSend(output.Dequeue());
                }
            }
        }

        public static string Unescape(string text)
        {
            if(text == null) return "";
            var sb = new StringBuilder();
            for(var i = 0; i < text.Length; i++)
            {
                var c = text[i];
                if(c == '\\' && i + 1 < text.Length)
                {
                    var n = text[++i];
                    sb.Append(n == 'r' ? '\r' : n == 'n' ? '\n' : n);
                }
                else
                {
                    sb.Append(c);
                }
            }
            return sb.ToString();
        }

        // C's strtoul on the start of @text: the digits it begins with
        protected static ulong Leading(string text, int radix = 10)
        {
            ulong v = 0;
            foreach(var c in text.TrimStart())
            {
                var d = c >= '0' && c <= '9' ? c - '0' :
                        c >= 'a' && c <= 'f' ? c - 'a' + 10 :
                        c >= 'A' && c <= 'F' ? c - 'A' + 10 : 99;
                if(d >= radix) break;
                v = v * (ulong)radix + (ulong)d;
            }
            return v;
        }

        private readonly Queue<byte> output = new Queue<byte>();
        private readonly int outSize;
        private IPP_UartHost host;
    }
}
