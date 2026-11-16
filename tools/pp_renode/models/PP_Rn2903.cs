//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip RN2903 LoRa(WAN) module on a UART (the LR 2 Click) for Renode:
// a port of pp-qemu's hw/misc/rn2903.c.
//
// A module on the UART it sits on (57600 8N1). Commands end in CR LF, as
// every reply does. Modelled after the RN2903 command reference
// (DS40001811A) as firmware drives it:
//
//   sys get ver / sys reset / sys factoryRESET   the version line
//   sys get hweui | vdd, sys sleep <ms>          ("ok" when it wakes)
//   mac reset, mac get/set deveui appeui devaddr dr adr pwridx ...,
//   mac set appkey nwkskey appskey, mac save, mac pause, mac resume
//   mac join otaa|abp      "ok", then "accepted" or "denied" (OTAA after
//                          the 5 s join-accept window, ABP at once)
//   mac tx cnf|uncnf <port> <hex>  "ok", then "mac_tx_ok", or "mac_rx
//                          <port> <hex>" when the network has a downlink,
//                          after the 1 s receive window
//   radio set/get mod freq pwr sf bw cr crc iqi sync prlen wdt
//   radio tx <hex>         "ok", then "radio_tx_ok" after the time on air
//                          (the LoRa formula with the radio settings)
//   radio rx <n>           "ok", then "radio_rx  <hex>" (two spaces, as
//                          the module sends it) when the other radio
//                          sends, or "radio_err" when the watchdog (wdt
//                          ms; 0: never) runs out
//
// with the documented errors: "invalid_param" (unknown commands, bad
// arguments), "busy", "not_joined", "keys_not_init", "mac_paused" (MAC
// commands while paused), "invalid_data_len" (US902-928 payload limits
// per data rate), and "busy" for radio commands until "mac pause". The
// version line goes out after a reset pulse (@resetPin, active low), sys
// reset and factoryRESET; the power-on one goes out while the MCU is in
// reset, so it is not sent.
//
// The network and the other radio are the bench's: "JoinAccept" (bool,
// default true: OTAA joins are accepted), "Downlink" (set text: it comes
// back once, as hex on port 1, on the next uplink), "PeerSend" (set text:
// the other radio sends it, received by a pending radio rx or the next
// one), and "Air" (read: the last lines of what went over the air, for
// front ends), "AirGen" (bumped per line). Not modelled: autobaud, the
// break, channels and their duty cycle, ADR, the frame counters' effect,
// retransmissions, the GPIOs and the EEPROM.
//
// Where it differs from the QEMU model: a reply's characters arrive one
// frame apart at the rate the MCU's UART is set to (PP_Sercom); QEMU's
// chardev hands them over as fast as firmware reads. The board's reset
// (machine Reset) leaves the module as it is, as the MCU's reset leaves a
// QEMU chardev. No physical Click checked it.
//

using System;
using System.Collections.Generic;
using System.Globalization;
using System.Text;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Rn2903 : PP_UartDevice
    {
        public PP_Rn2903(IMachine machine, int resetPin = -1, string port = "port")
            : base(machine, port, OutSize)
        {
            this.resetPin = resetPin;
            txTimer = new PadTimer(this, "rn2903-tx", Flush);
            opTimer = new PadTimer(this, "rn2903-op", OpDone);
            wdtTimer = new PadTimer(this, "rn2903-wdt", WdtDone);
            Version = "RN2903 1.0.5 Nov 06 2018 10:45:27";
            Defaults();
        }

        // -- the bench: the network and the other radio --------------------------

        public bool JoinAccept { get; set; } = true;

        public string Downlink
        {
            get => "";
            set
            {
                var text = Unescape(value);
                downlink = text.Length != 0 ? text : null;
            }
        }

        public string PeerSend
        {
            get => "";
            set
            {
                var text = Unescape(value);
                if(text.Length == 0) return;
                if(op == Op.RadioRx) RadioRxDone(text);
                else peerPending = text;
            }
        }

        public string Air => string.Join("\n", air);

        public uint AirGen { get; private set; }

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

        // One reply line, CR LF added
        private void Say(string text)
        {
            if(inReset || Encoding.UTF8.GetByteCount(text) + 2 > OutRoom) return;
            Put(text + "\r\n");
            if(!txTimer.Armed) txTimer.After(ReplyNs);
        }

        private void OnAir(string text)
        {
            air.Enqueue(text);
            while(air.Count > AirLines) air.Dequeue();
            AirGen++;
        }

        // -- hex and text --------------------------------------------------------

        private static bool IsHexDigit(char c) =>
            (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F');

        private static int HexValue(char c) =>
            c >= '0' && c <= '9' ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 :
            c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;

        private static bool IsHex(string p, int len)
        {
            if(p.Length != len) return false;
            foreach(var c in p)
            {
                if(!IsHexDigit(c)) return false;
            }
            return true;
        }

        private static bool IsHexBytes(string p) => p.Length % 2 == 0 && IsHex(p, p.Length);

        private static string TextToHex(string t)
        {
            var g = new StringBuilder();
            foreach(var b in Encoding.UTF8.GetBytes(t)) g.Append(b.ToString("X2"));
            return g.ToString();
        }

        // For the air log: printable as text, else the hex
        private static string HexToText(string h)
        {
            var g = new StringBuilder();
            for(var i = 0; i + 1 < h.Length; i += 2)
            {
                var v = HexValue(h[i]) << 4 | HexValue(h[i + 1]);
                if(v == '\r' || v == '\n') continue;
                g.Append(v >= 0x20 && v < 0x7F ? (char)v : '.');
            }
            return g.ToString();
        }

        // -- the radio -----------------------------------------------------------

        // LoRa time on air (Semtech AN1200.13) in ns, for @bytes of payload
        private long Airtime(int bytes)
        {
            if(fsk) return (long)(bytes + 8) * 8 * 20 * 1000;      // 50 kbps
            var ts = (double)(1 << (int)sf) / (bw * 1000.0);        // s
            var ldro = ts > 0.016;
            var sym = Math.Ceiling((8.0 * bytes - 4 * sf + 28 + (crc ? 16 : 0)) /
                                   (4.0 * (sf - (ldro ? 2 : 0))));
            var payload = 8 + Math.Max(sym * cr, 0);
            return (long)(((prlen + 4.25) + payload) * ts * 1e9);
        }

        private void Defaults()
        {
            deveui = new string('0', 16);
            appeui = new string('0', 16);
            devaddr = new string('0', 8);
            appkeySet = nwkskeySet = appskeySet = false;
            dr = 3;
            pwridx = 8;
            adr = ar = false;
            upctr = dnctr = 0;
            joined = false;
            fsk = false;
            freq = 923300000;
            pwr = 2;
            sf = 12;
            bw = 125;
            cr = 5;
            crc = true;
            iqi = false;
            sync = 0x34;
            prlen = 8;
            wdt = 15000;
        }

        private void StopOps()
        {
            op = Op.None;
            opTimer.Del();
            wdtTimer.Del();
        }

        private void Reboot()
        {
            StopOps();
            line.Clear();
            paused = false;
            joined = false;
            Say(Version);
        }

        private void After(Op what, long ns)
        {
            op = what;
            opTimer.After(ns);
        }

        private void RadioRxDone(string text)
        {
            wdtTimer.Del();
            op = Op.None;
            OnAir($"P2P in: {text}");
            Say($"radio_rx  {TextToHex(text)}");
        }

        private void OpDone()
        {
            var done = op;
            op = Op.None;
            switch(done)
            {
                case Op.Join:
                    if(!joinOtaa || JoinAccept)
                    {
                        joined = true;
                        if(joinOtaa) devaddr = "260B1A2C";
                        OnAir($"join ({(joinOtaa ? "OTAA" : "ABP")}): accepted");
                        Say("accepted");
                    }
                    else
                    {
                        OnAir("join (OTAA): denied");
                        Say("denied");
                    }
                    break;
                case Op.MacTx:
                    upctr++;
                    if(downlink != null)
                    {
                        var reply = $"mac_rx 1 {TextToHex(downlink)}";
                        OnAir($"downlink (port 1): {downlink}");
                        downlink = null;
                        dnctr++;
                        Say(reply);
                    }
                    else
                    {
                        Say("mac_tx_ok");
                    }
                    break;
                case Op.RadioTx:
                    wdtTimer.Del();
                    Say("radio_tx_ok");
                    break;
                case Op.Sleep:
                    Say("ok");
                    break;
            }
        }

        private void WdtDone()
        {
            if(op == Op.RadioRx || op == Op.RadioTx)
            {
                StopOps();
                Say("radio_err");
            }
        }

        private void ArmWdt()
        {
            if(wdt != 0) wdtTimer.After((long)wdt * 1000000);
        }

        // -- commands ------------------------------------------------------------

        // US902-928 maximum application payload per data rate
        private static int MaxLen(uint rate)
        {
            int[] max = { 11, 53, 125, 242, 242 };
            return rate < 5 ? max[rate] : 0;
        }

        // A decimal number and nothing else
        private static bool Uint(string p, out ulong v) =>
            ulong.TryParse(p, NumberStyles.None, CultureInfo.InvariantCulture, out v);

        private static bool OnOff(string p, out bool on)
        {
            on = string.Equals(p, "on", StringComparison.OrdinalIgnoreCase);
            return on || string.Equals(p, "off", StringComparison.OrdinalIgnoreCase);
        }

        private string MacSet(string[] a)
        {
            ulong v;
            bool on;
            if(a.Length < 4) return "invalid_param";
            switch(a[2])
            {
                case "deveui":
                case "appeui":
                    if(!IsHex(a[3], 16)) return "invalid_param";
                    if(a[2] == "deveui") deveui = a[3];
                    else appeui = a[3];
                    break;
                case "devaddr":
                    if(!IsHex(a[3], 8)) return "invalid_param";
                    devaddr = a[3];
                    break;
                case "appkey":
                case "nwkskey":
                case "appskey":
                    if(!IsHex(a[3], 32)) return "invalid_param";
                    if(a[2] == "nwkskey") nwkskeySet = true;
                    else if(a[2] == "appkey") appkeySet = true;
                    else appskeySet = true;
                    break;
                case "dr":
                    if(!Uint(a[3], out v) || v > 4) return "invalid_param";
                    dr = (uint)v;
                    break;
                case "pwridx":
                    if(!Uint(a[3], out v) || v < 5 || v > 10 || v == 6) return "invalid_param";
                    pwridx = (uint)v;
                    break;
                case "adr":
                case "ar":
                    if(!OnOff(a[3], out on)) return "invalid_param";
                    if(a[2] == "adr") adr = on;
                    else ar = on;
                    break;
                case "upctr":
                case "dnctr":
                    if(!Uint(a[3], out v) || v > uint.MaxValue) return "invalid_param";
                    if(a[2] == "upctr") upctr = (uint)v;
                    else dnctr = (uint)v;
                    break;
                case "retx":
                case "rxdelay1":
                case "linkchk":
                case "rx2":
                case "ch":
                case "sync":
                case "bat":
                    return "ok";            // accepted, not modelled
                default:
                    return "invalid_param";
            }
            return "ok";
        }

        private string MacGet(string[] a)
        {
            if(a.Length < 3) return null;
            switch(a[2])
            {
                case "deveui": return deveui;
                case "appeui": return appeui;
                case "devaddr": return devaddr;
                case "dr": return dr.ToString();
                case "pwridx": return pwridx.ToString();
                case "adr": return adr ? "on" : "off";
                case "ar": return ar ? "on" : "off";
                case "upctr": return upctr.ToString();
                case "dnctr": return dnctr.ToString();
                case "status": return (joined ? 1 : 0).ToString("X4");
            }
            return null;
        }

        private string RadioSet(string[] a)
        {
            ulong v;
            bool on;
            if(a.Length < 4) return "invalid_param";
            switch(a[2])
            {
                case "mod":
                    if(a[3] != "lora" && a[3] != "fsk") return "invalid_param";
                    fsk = a[3] == "fsk";
                    break;
                case "freq":
                    if(!Uint(a[3], out v) || v < 902000000 || v > 928000000) return "invalid_param";
                    freq = (uint)v;
                    break;
                case "pwr":
                    if(!Uint(a[3], out v) || v < 2 || v > 20) return "invalid_param";
                    pwr = (int)v;
                    break;
                case "sf":
                    if(!a[3].StartsWith("sf", StringComparison.Ordinal) ||
                       !Uint(a[3].Substring(2), out v) || v < 7 || v > 12)
                    {
                        return "invalid_param";
                    }
                    sf = (uint)v;
                    break;
                case "bw":
                    if(!Uint(a[3], out v) || (v != 125 && v != 250 && v != 500)) return "invalid_param";
                    bw = (uint)v;
                    break;
                case "cr":
                    if(!a[3].StartsWith("4/", StringComparison.Ordinal) ||
                       !Uint(a[3].Substring(2), out v) || v < 5 || v > 8)
                    {
                        return "invalid_param";
                    }
                    cr = (uint)v;
                    break;
                case "crc":
                case "iqi":
                    if(!OnOff(a[3], out on)) return "invalid_param";
                    if(a[2] == "crc") crc = on;
                    else iqi = on;
                    break;
                case "sync":
                    if(!IsHexBytes(a[3]) || a[3].Length > 16) return "invalid_param";
                    // no digits: what the QEMU model's arithmetic leaves
                    sync = a[3].Length == 0 ? (byte)0xFF : (byte)(HexValue(a[3][0]) << 4 | HexValue(a[3][1]));
                    break;
                case "prlen":
                    if(!Uint(a[3], out v) || v > 65535) return "invalid_param";
                    prlen = (uint)v;
                    break;
                case "wdt":
                    if(!Uint(a[3], out v) || v > uint.MaxValue) return "invalid_param";
                    wdt = (uint)v;
                    break;
                case "bitrate":
                case "fdev":
                case "rxbw":
                case "afcbw":
                case "bt":
                    return "ok";            // FSK: accepted, not modelled
                default:
                    return "invalid_param";
            }
            return "ok";
        }

        private string RadioGet(string[] a)
        {
            if(a.Length < 3) return null;
            switch(a[2])
            {
                case "mod": return fsk ? "fsk" : "lora";
                case "freq": return freq.ToString();
                case "pwr": return pwr.ToString();
                case "sf": return $"sf{sf}";
                case "bw": return bw.ToString();
                case "cr": return $"4/{cr}";
                case "crc": return crc ? "on" : "off";
                case "iqi": return iqi ? "on" : "off";
                case "sync": return sync.ToString("X2");
                case "prlen": return prlen.ToString();
                case "wdt": return wdt.ToString();
                case "snr": return "10";
            }
            return null;
        }

        private string Mac(string[] a)
        {
            ulong port;
            if(a.Length < 2) return "invalid_param";
            if(a[1] == "pause")
            {
                if(op == Op.Join || op == Op.MacTx) return "0";
                paused = true;
                return "4294967295";
            }
            if(a[1] == "resume")
            {
                paused = false;
                return "ok";
            }
            if(paused && a[1] != "get") return "mac_paused";
            if(a[1] == "reset")
            {
                Defaults();
                return "ok";
            }
            if(a[1] == "save") return "ok";
            if(a[1] == "set") return MacSet(a);
            if(a[1] == "join")
            {
                if(a.Length < 3) return "invalid_param";
                var otaa = string.Equals(a[2], "otaa", StringComparison.OrdinalIgnoreCase);
                if(!otaa && !string.Equals(a[2], "abp", StringComparison.OrdinalIgnoreCase)) return "invalid_param";
                if(op != Op.None) return "busy";
                if(otaa ? !appkeySet : !(nwkskeySet && appskeySet)) return "keys_not_init";
                joinOtaa = otaa;
                joined = false;
                After(Op.Join, (otaa ? JoinNs : 0) + Airtime(otaa ? 23 : 0));
                return "ok";
            }
            if(a[1] == "tx")
            {
                if(a.Length < 5 || (a[2] != "cnf" && a[2] != "uncnf") ||
                   !Uint(a[3], out port) || port < 1 || port > 223 || !IsHexBytes(a[4]))
                {
                    return "invalid_param";
                }
                if(!joined) return "not_joined";
                if(op != Op.None) return "busy";
                var len = a[4].Length / 2;
                if(len > MaxLen(dr)) return "invalid_data_len";
                OnAir($"uplink ({a[2]}, port {port}): {HexToText(a[4])}");
                After(Op.MacTx, Airtime(len + 13) + Rx1Ns);
                return "ok";
            }
            return "invalid_param";
        }

        private string Radio(string[] a)
        {
            ulong v;
            if(a.Length < 2) return "invalid_param";
            if(a[1] == "set") return RadioSet(a);
            if(a[1] == "cw")
            {
                if(a.Length < 3) return "invalid_param";
                if(a[2] == "off")
                {
                    Reboot();
                    return null;
                }
                return a[2] != "on" ? "invalid_param" : "ok";
            }
            if(a[1] == "tx")
            {
                if(a.Length < 3 || !IsHexBytes(a[2]) || a[2].Length > 510) return "invalid_param";
                if(!paused || op != Op.None) return "busy";
                OnAir($"P2P out: {HexToText(a[2])}");
                After(Op.RadioTx, Airtime(a[2].Length / 2));
                ArmWdt();
                return "ok";
            }
            if(a[1] == "rx")
            {
                if(a.Length < 3 || !Uint(a[2], out v) || v > 65535) return "invalid_param";
                if(!paused || op != Op.None) return "busy";
                op = Op.RadioRx;
                ArmWdt();
                if(peerPending != null)
                {
                    var text = peerPending;
                    peerPending = null;
                    Say("ok");
                    RadioRxDone(text);
                    return null;
                }
                return "ok";
            }
            return "invalid_param";
        }

        private void Command(string cmd)
        {
            if(cmd.Length == 0) return;
            var a = cmd.Split(new[] { ' ' }, 6);
            var n = a.Length;
            var reply = "invalid_param";
            ulong ms;
            if(a[0].Length == 0) return;
            if(a[0] == "sys")
            {
                if(n >= 3 && a[1] == "get" && a[2] == "ver")
                {
                    reply = Version;
                }
                else if(n >= 3 && a[1] == "get" && a[2] == "hweui")
                {
                    reply = "0004A30B001A2B3C";
                }
                else if(n >= 3 && a[1] == "get" && a[2] == "vdd")
                {
                    reply = "3300";
                }
                else if(n >= 2 && a[1] == "reset")
                {
                    Reboot();
                    return;
                }
                else if(n >= 2 && a[1] == "factoryRESET")
                {
                    Defaults();
                    Reboot();
                    return;
                }
                else if(n >= 3 && a[1] == "sleep")
                {
                    if(Uint(a[2], out ms) && ms >= 100 && ms <= uint.MaxValue)
                    {
                        After(Op.Sleep, (long)ms * 1000000);
                        return;
                    }
                }
            }
            else if(a[0] == "mac")
            {
                reply = n >= 2 && a[1] == "get" ? MacGet(a) ?? "invalid_param" : Mac(a);
            }
            else if(a[0] == "radio")
            {
                reply = n >= 2 && a[1] == "get" ? RadioGet(a) ?? "invalid_param" : Radio(a);
            }
            if(reply != null) Say(reply);
        }

        // MCU to module
        public override void UartReceive(byte value)
        {
            if(inReset) return;
            var c = (char)value;
            if(c == '\n')
            {
                var text = line.ToString();
                line.Clear();
                Command(text);
            }
            else if(c != '\r' && line.Length < LineSize - 1)
            {
                line.Append(c);
            }
        }

        // RESET, active low
        private void ResetPin(bool low)
        {
            if(inReset && !low)
            {
                inReset = false;
                Reboot();
            }
            else if(low && !inReset)
            {
                inReset = true;
                DropOutput();
                StopOps();
            }
        }

        private enum Op { None, Join, MacTx, RadioTx, RadioRx, Sleep }

        private const int LineSize = 600, OutSize = 2048, AirLines = 12;
        private const long ReplyNs = 50000, JoinNs = 5000000000, Rx1Ns = 1000000000;

        private readonly int resetPin;
        private readonly PadTimer txTimer, opTimer, wdtTimer;
        private readonly StringBuilder line = new StringBuilder();
        private bool inReset;

        // MAC
        private string deveui, appeui, devaddr;
        private bool appkeySet, nwkskeySet, appskeySet;
        private uint dr, pwridx;
        private bool adr, ar;
        private uint upctr, dnctr;
        private bool joined, paused, joinOtaa;

        // Radio
        private bool fsk;
        private uint freq, bw, wdt;
        private int pwr;
        private uint sf, cr, prlen;     // cr: 5..8 for 4/5..4/8
        private bool crc, iqi;
        private byte sync;

        // What runs
        private Op op;

        // The network and the other radio
        private string downlink;        // text for the next uplink, or null
        private string peerPending;     // text sent before a radio rx
        private readonly Queue<string> air = new Queue<string>();
    }
}
