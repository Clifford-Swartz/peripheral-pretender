//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip RNBD451 and RN4871 Bluetooth Low Energy modules on a UART (the
// RN4871 Click) for Renode: a port of pp-qemu's hw/misc/rnbd451.c.
//
// PP_Rnbd451: a module on the UART it sits on: what the MCU sends reaches
// the module, what the module answers reaches the MCU. Modelled after the
// RNBD451 user's guide (DS50003253) as firmware drives it: "%REBOOT%"
// after a reset pulse (@resetPin, active low) or R,1 (the power-on one goes
// out while the MCU is still in reset, so it is not sent); "$$$" enters
// command mode ("CMD> " prompt), "---" leaves it ("END"); V answers the
// firmware version ("Version"), D the device information (name, SA, SR and
// SS as last set); set commands (S..., U,Z, A, Y, ...) answer "AOK";
// unknown commands "Err". Replies as from the kit on the desk (firmware
// V1.0.0.10, read through its REPL on 2026-10-14). In data mode bytes go to
// the connected central, if any.
//
// The central (a phone, for the web board view) is the bench's:
// "Connected" (set true: %CONNECT% and %STREAM_OPEN%, false:
// %DISCONNECT%), "CentralRx" (the last data-mode bytes the module sent to
// it), "CentralRxGen" (bumped per chunk) and "CentralTx" (set: bytes the
// central sends, delivered to the MCU while connected). Not modelled:
// radio timing, bonding, scanning, GATT services, settings that persist
// across resets.
//
// Also as in the RN4870/71 user's guide (DS50002466C): "$$$" counts only
// '$' that follow each other closely (a pause over 50 ms starts over, so
// "$", a pause, "$$$" enters command mode once), leading '$' of a command
// line are dropped; SF,1/SF,2 answer "Reboot after Factory Reset", restore
// the defaults and reboot; C,<0|1>,<address> answers "Trying" and
// connects to that peer 0.3 s later (%CONNECT,<type>,<address>%); K,1
// disconnects, I opens the stream, B secures the link, &... and GN answer;
// %STREAM_OPEN% comes only with the Transparent UART service (SS 0x40),
// and then the module leaves command mode on a connection.
//
// PP_Rn4871 is the RN4871 (the RN4871 Click): the same command set with
// its own version string, name (RN4871-<last MAC bytes>) and no services
// by default; its RST_N is the Click's RST (10 kOhm pull-up).
//
// Where it differs from the QEMU model: a reply's characters arrive one
// frame apart at the rate the MCU's UART is set to (PP_Sercom); QEMU's
// chardev hands them over as fast as firmware reads. The board's reset
// (machine Reset) leaves the module as it is, as the MCU's reset leaves a
// QEMU chardev. No physical Click checked it.
//

using System;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Rnbd451 : PP_UartDevice
    {
        public PP_Rnbd451(IMachine machine, int resetPin = -1, string port = "port")
            : base(machine, port, OutSize)
        {
            this.resetPin = resetPin;
            txTimer = new PadTimer(this, "rnbd-tx", Flush);
            connectTimer = new PadTimer(this, "rnbd-connect", LinkUp);
            // The kit on the desk answers V with this (2026-10-14)
            Version = "RNBD451 V1.0.0.10 Jul 20 2022 (c)Microchip Technology Inc";
            DefaultName = "RNBD451_0001";
            DefaultServices = 0xC0;
            name = DefaultName;
            services = DefaultServices;
        }

        // -- the bench: the central ----------------------------------------------

        public bool Connected
        {
            get => connected;
            set
            {
                if(value == connected) return;
                if(value)
                {
                    peerType = 0;
                    peer = "D88039FA0001";
                    LinkUp();
                }
                else
                {
                    connected = false;
                    Say("%DISCONNECT%");
                }
            }
        }

        public string CentralRx => centralRx.ToString();

        public uint CentralRxGen { get; private set; }

        public string CentralTx
        {
            get => "";
            set
            {
                if(connected && !cmdMode) Say(Unescape(value));
            }
        }

        public string Version { get; set; }

        // The board's reset is not the module's
        public override void Reset()
        {
        }

        protected override void OnConnect()
        {
            Input(resetPin, high => ResetPin(!high));
        }

        // -- output --------------------------------------------------------------

        private void Say(string text)
        {
            if(inReset) return;
            Put(text);
            // Not from inside the UART model's own write: a little later
            if(!txTimer.Armed) txTimer.After(ReplyNs);
        }

        private void Reboot()
        {
            cmdMode = false;
            line.Clear();
            dollars = 0;
            connected = false;
            Say("%REBOOT%");
        }

        private void LinkUp()
        {
            var stream = (services & 0x40) != 0;
            connected = true;
            if(stream) cmdMode = false;         // transparent UART: data mode
            Say($"%CONNECT,{peerType},{peer}%{(stream ? "%STREAM_OPEN%" : "")}");
        }

        // What SF (factory reset) restores; set by each module
        protected string DefaultName;
        protected byte DefaultServices;

        protected void Factory()
        {
            name = DefaultName;
            services = DefaultServices;
            features = 0;
            authen = 2;
        }

        // -- commands ------------------------------------------------------------

        private void Command(string cmd)
        {
            cmd = cmd.TrimStart('$');           // an escape sent again
            if(cmd.Length == 0) return;
            if(cmd == "SF,1" || cmd == "SF,2")
            {
                Say("Reboot after Factory Reset\r\n");
                Factory();
                Reboot();
                return;
            }
            if(cmd.StartsWith("C,", StringComparison.Ordinal) && cmd.Length >= 16)
            {
                peerType = cmd[2] == '1' ? 1 : 0;
                peer = cmd.Substring(4, Math.Min(cmd.Length - 4, 15));
                Say("Trying\r\n");
                connectTimer.After(ConnectNs);
                return;
            }
            if(cmd == "K,1")
            {
                if(!connected)
                {
                    Say("Err\r\nCMD> ");
                    return;
                }
                connected = false;
                Say("AOK\r\nCMD> %DISCONNECT%");
                return;
            }
            if(cmd == "---")
            {
                cmdMode = false;
                Say("END\r\n");
                return;
            }
            if(cmd == "R,1")
            {
                Say("Rebooting\r\n");
                Reboot();
                return;
            }
            string reply;
            if(cmd == "V")
            {
                reply = $"{Version}\r\nCMD> ";
            }
            else if(cmd == "D")
            {
                reply = $"BTA=D88039FA0000\r\nName={name}\r\nConnected={(connected ? "yes" : "no")}\r\n" +
                        $"Authen={authen}\r\nFeatures={features:X4}\r\nServices={services:X2}\r\nCMD> ";
            }
            else if(cmd.StartsWith("SN,", StringComparison.Ordinal))
            {
                name = cmd.Substring(3, Math.Min(cmd.Length - 3, 20));
                reply = "AOK\r\nCMD> ";
            }
            else if(cmd.StartsWith("SR,", StringComparison.Ordinal))
            {
                features = (ushort)Leading(cmd.Substring(3), 16);
                reply = "AOK\r\nCMD> ";
            }
            else if(cmd.StartsWith("SS,", StringComparison.Ordinal))
            {
                services = (byte)Leading(cmd.Substring(3), 16);
                reply = "AOK\r\nCMD> ";
            }
            else if(cmd.StartsWith("SA,", StringComparison.Ordinal))
            {
                authen = (byte)Leading(cmd.Substring(3));
                reply = "AOK\r\nCMD> ";
            }
            else if(cmd[0] == 'S' || cmd[0] == 'U' || cmd[0] == 'A' ||
                    cmd[0] == 'Y' || cmd[0] == 'N' || cmd[0] == 'Z')
            {
                reply = "AOK\r\nCMD> ";
            }
            else if(cmd == "I")
            {
                reply = connected ? "AOK\r\nCMD> %STREAM_OPEN%" : "Err\r\nCMD> ";
            }
            else if(cmd == "B")
            {
                reply = connected ? "AOK\r\nCMD> %SECURED%%BONDED%" : "Err\r\nCMD> ";
            }
            else if(cmd[0] == '&')
            {
                reply = "AOK\r\nCMD> ";
            }
            else if(cmd == "GN")
            {
                reply = $"{name}\r\nCMD> ";
            }
            else if(cmd == "GK")
            {
                reply = $"{(connected ? "1,0,D88039FA0001" : "none")}\r\nCMD> ";
            }
            else
            {
                this.Log(LogLevel.Warning, "command \"{0}\" not modelled", cmd);
                reply = "Err\r\nCMD> ";
            }
            Say(reply);
        }

        // MCU to module
        public override void UartReceive(byte value)
        {
            if(inReset) return;
            var c = (char)value;
            if(!cmdMode)
            {
                var now = NowNs();
                if(c == '$' && now - lastDollarNs > DollarGapNs) dollars = 0;   // a pause: a new escape
                if(c == '$') lastDollarNs = now;
                dollars = c == '$' ? dollars + 1 : 0;
                if(dollars == 3)
                {
                    dollars = 0;
                    cmdMode = true;
                    line.Clear();
                    Say("CMD> ");
                    return;
                }
                if(connected && c != '$')
                {
                    centralRx.Append(c);
                    if(centralRx.Length > CentralRxSize) centralRx.Remove(0, centralRx.Length - CentralRxSize);
                    CentralRxGen++;
                }
                return;
            }
            if(c == '\r' || c == '\n')
            {
                var text = line.ToString();
                line.Clear();
                Command(text);
            }
            else if(line.Length < LineSize - 1)
            {
                line.Append(c);
            }
        }

        // RST_N
        private void ResetPin(bool low)
        {
            if(inReset && !low)
            {
                inReset = false;
                Reboot();               // released: boots
            }
            else if(low)
            {
                inReset = true;
                DropOutput();
            }
        }

        private const int LineSize = 128, CentralRxSize = 512, OutSize = 1024;
        private const long DollarGapNs = 50000000, ConnectNs = 300000000, ReplyNs = 50000;

        private readonly int resetPin;
        private readonly PadTimer txTimer;          // answers go out after the access
        private readonly PadTimer connectTimer;     // C,..: the link comes up
        private readonly StringBuilder line = new StringBuilder();
        private readonly StringBuilder centralRx = new StringBuilder();
        private bool cmdMode, connected, inReset;
        private int dollars;            // consecutive '$' in data mode
        private string name;
        private ushort features;        // SR
        private byte services;          // SS
        private byte authen = 2;        // SA
        private long lastDollarNs;
        private string peer = "";       // the connected peer's address
        private int peerType;           // 0 public, 1 random
    }

    // The RN4871: the same command set, its own identity and defaults
    public class PP_Rn4871 : PP_Rnbd451
    {
        public PP_Rn4871(IMachine machine, int resetPin = -1, string port = "port")
            : base(machine, resetPin, port)
        {
            Version = "RN4871 V1.40 7/9/2019 (c)Microchip Technology Inc";
            DefaultName = "RN4871-0001";
            DefaultServices = 0x00;
            Factory();
        }
    }
}
