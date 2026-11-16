//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// The co-simulation port for Renode: the twin's side of a circuit simulated
// outside it (the analog host, tools/pp_analog, running ngspice:
// docs/design/analog.md), in lockstep with the machine's virtual time. It
// speaks the protocol of pp-qemu's pp-cosim device (hw/misc/pp_cosim.c)
// word for word, so the host does not know which engine it serves.
//
// A message, in either direction, is a 4-byte little-endian length and
// that many bytes of text lines. The twin always speaks first and waits
// for the reply, on the thread that runs the machine (a register access, a
// timer): virtual time stands still meanwhile, the host never steps the
// circuit past the twin's latest request, and the result does not depend
// on host timing.
//
//   hello 1 <machine> <vdd mV> <chip>   at Connect; the host answers with
//                                "watch <pad>" (send that pad's changes),
//                                "pad <id> <pad>" (an analog input on that
//                                pad reads the circuit, as probe <id>; the
//                                "probe <id> <QOM path> <channel>" lines
//                                are pp-qemu's, which finds its ADCs by
//                                path and skips "pad"; the models here
//                                ask by pad, and skip "probe"), "tick
//                                <ns>" (0: none) and "ok"
//   init <t>                     after the watched pads' states; "ok"
//   e <t> <pad> <state>          a watched pad changed, sent with the next
//                                request: h or l (driven), u or d (pulled
//                                up or down, not driven), z (floating)
//   s <t> <id>                   the voltage of probe <id> at <t>; the
//                                host answers "v <microvolts>"
//   t <t>                        a tick; the host answers "in <group>
//                                <mask> <level>" lines (hex: the pads the
//                                circuit drives and their levels:
//                                PP_Port.Bench) and "ok"
//   f <t>                        a flush of many events; "ok"
//
// Times are virtual nanoseconds; pads are named as in the data sheet
// (PA05). The PORT tells of its pads (PP_Port.Observe) and asks for the
// analog inputs (IPP_PadCircuit.Sample, from the ADC models through
// IPP_CircuitPads). If the host goes away the port stops, and analog inputs
// fall back to their models' own inputs.
//
// On the PORT: "cosim: Miscellaneous.PP_Cosim @ port", then "sysbus.port.
// cosim Connect <tcp port> <machine> <chip> <vdd mV>" before the machine
// starts (tools/pp_renode/run.py does both for a run with a circuit).
// Stats: "samples ticks events late lateNs": a request or a pad change
// stamped before one already sent counts as late (none in a sound run:
// the lockstep's own check).
//

using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Net.Sockets;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.GPIOPort;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Cosim : IPP_PadCircuit, IDisposable
    {
        public PP_Cosim(IMachine machine)
        {
            this.machine = machine;
            tickHandler = Tick;
        }

        // The circuit's state lives outside; the PORT's reset tells of its
        // pads itself
        public void Reset()
        {
            if(up && tickNs > 0) ArmTick();
        }

        public void Dispose() => Disconnect();

        // Let go of the host: it ends its run and reports
        public void Disconnect()
        {
            lock(sync) Down(null);
        }

        public void Attach(IPP_Port port)
        {
            this.port = port as PP_Port;
        }

        public bool Up => up;

        public string Stats => $"{samples} {ticks} {events} {late} {lateNs}";

        // Hello, configuration, and the watched pads' states (pp-qemu's
        // pp_cosim_connect()), with the host listening on 127.0.0.1:@tcpPort
        public void Connect(int tcpPort, string machineName, string chip = "?", int vddMv = 3300)
        {
            if(port == null) throw new RecoverableException("cosim: no PORT to observe");
            lock(sync)
            {
                Down(null);
                var client = new TcpClient { NoDelay = true };
                try
                {
                    client.Connect("127.0.0.1", tcpPort);
                }
                catch(SocketException e)
                {
                    client.Dispose();
                    throw new RecoverableException($"cosim: no circuit host on port {tcpPort} ({e.Message})");
                }
                socket = client;
                stream = client.GetStream();
                watch.Clear();
                probes.Clear();
                pending.Clear();
                tickNs = 0;
                samples = ticks = events = late = lateNs = frontier = 0;
                up = true;
                var now = NowNs();
                var reply = Exchange($"hello 1 {machineName} {vddMv} {chip}");
                if(reply == null) throw new RecoverableException("cosim: the circuit host does not answer");
                foreach(var line in reply)
                {
                    if(!Config(line))
                    {
                        Down("configuration refused: " + line);
                        throw new RecoverableException("cosim: the circuit host refused: " + line);
                    }
                }
                port.Observe(Pad);
                foreach(var pin in watch) AppendPad(now, pin, port.PadChar(pin));
                frontier = now;
                if(Exchange($"init {now}") == null) return;
                if(tickNs > 0) ArmTick();
            }
        }

        // The voltage of the circuit's node on pad @pin at @whenNs
        public bool Sample(int pin, long whenNs, out long microvolts)
        {
            microvolts = 0;
            lock(sync)
            {
                if(!up || !probes.TryGetValue(pin, out var id)) return false;
                var reply = Exchange($"s {whenNs} {id}");
                if(reply == null) return false;
                foreach(var line in reply)
                {
                    if(line.StartsWith("v ", StringComparison.Ordinal) &&
                       long.TryParse(line.Substring(2), NumberStyles.Integer, CultureInfo.InvariantCulture, out microvolts))
                    {
                        samples++;
                        return true;
                    }
                }
                return false;
            }
        }

        // -- the PORT's pad observer ---------------------------------------------

        private void Pad(int pin, char state, long t)
        {
            lock(sync)
            {
                if(!up || !watch.Contains(pin)) return;
                t = Stamp(t);
                events++;
                AppendPad(t, pin, state);
                if(pending.Length > FlushBytes) Exchange($"f {t}");
            }
        }

        private void AppendPad(long t, int pin, char state)
        {
            pending.Append("e ").Append(t.ToString(CultureInfo.InvariantCulture)).Append(" P")
                   .Append((char)('A' + pin / 32)).Append((pin % 32).ToString("D2", CultureInfo.InvariantCulture))
                   .Append(' ').Append(state).Append('\n');
        }

        // The lockstep's check: what is sent at @t comes after everything
        // sent before it (a sample's instant may lie before now, and is
        // not counted). One that does not is counted and sent at the time
        // of the last, so that the host's record of a pad stays in order
        private long Stamp(long t)
        {
            if(t < frontier)
            {
                late++;
                lateNs = Math.Max(lateNs, frontier - t);
                return frontier;
            }
            frontier = t;
            return t;
        }

        // -- the tick ------------------------------------------------------------

        private void ArmTick()
        {
            var entry = new ClockEntry((ulong)tickNs, 1000000000, tickHandler, this, "cosim-tick", true,
                                       Direction.Ascending, WorkMode.OneShot, 1);
            machine.ClockSource.ExchangeClockEntryWith(tickHandler, _ => entry, () => entry);
        }

        private void Tick()
        {
            var inputs = new List<uint[]>();
            long now;
            lock(sync)
            {
                if(!up || tickNs <= 0) return;
                now = Stamp(NowNs());
                var reply = Exchange($"t {now}");
                if(reply == null) return;
                ticks++;
                foreach(var line in reply)
                {
                    var f = line.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
                    if(f.Length == 4 && f[0] == "in" && f[1].Length == 1 &&
                       uint.TryParse(f[2], NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var mask) &&
                       uint.TryParse(f[3], NumberStyles.HexNumber, CultureInfo.InvariantCulture, out var level))
                    {
                        inputs.Add(new[] { (uint)(char.ToLowerInvariant(f[1][0]) - 'a'), mask, level });
                    }
                }
                ArmTick();
            }
            // A group this device lacks: nothing to drive
            foreach(var i in inputs) port.Bench((int)i[0], i[1], i[2]);
        }

        // -- the link ------------------------------------------------------------

        // One line of the hello's reply (pp-qemu's pp_cosim_config())
        private bool Config(string line)
        {
            var f = line.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
            if(f.Length == 0) return true;
            switch(f[0])
            {
                case "watch":
                {
                    var pin = f.Length > 1 ? Pin(f[1]) : -1;
                    if(pin < 0) this.Log(LogLevel.Warning, "cosim: no pad {0}", line);
                    else watch.Add(pin);
                    return true;
                }
                case "pad":
                {
                    var pin = f.Length > 2 ? Pin(f[2]) : -1;
                    if(pin < 0 || !int.TryParse(f[1], NumberStyles.Integer, CultureInfo.InvariantCulture, out var id))
                    {
                        this.Log(LogLevel.Warning, "cosim: no pad in '{0}'", line);
                    }
                    else
                    {
                        probes[pin] = id;
                    }
                    return true;
                }
                case "tick":
                    if(f.Length > 1 && long.TryParse(f[1], NumberStyles.Integer, CultureInfo.InvariantCulture, out var t))
                    {
                        tickNs = Math.Max(t, 0);
                    }
                    return true;
                case "error":
                    return false;
                default:
                    return true;
            }
        }

        // "PA05" -> 5, "PB10" -> 42; -1 if @name is not a pad of this PORT
        private int Pin(string name)
        {
            if(name.Length < 3 || name.Length > 4 || name[0] != 'P' || name[1] < 'A' ||
               !int.TryParse(name.Substring(2), NumberStyles.None, CultureInfo.InvariantCulture, out var n) || n >= 32)
            {
                return -1;
            }
            var g = name[1] - 'A';
            return g < port.Groups ? g * 32 + n : -1;
        }

        // Send the pending events and the request @req, and read the reply;
        // null if the host is gone (pp-qemu's pp_cosim_exchange())
        private string[] Exchange(string req)
        {
            pending.Append(req).Append('\n');
            var body = Encoding.ASCII.GetBytes(pending.ToString());
            pending.Clear();
            try
            {
                var msg = new byte[4 + body.Length];
                msg[0] = (byte)body.Length;
                msg[1] = (byte)(body.Length >> 8);
                msg[2] = (byte)(body.Length >> 16);
                msg[3] = (byte)(body.Length >> 24);
                Buffer.BlockCopy(body, 0, msg, 4, body.Length);
                stream.Write(msg, 0, msg.Length);
                var hdr = ReadAll(4);
                var len = hdr[0] | hdr[1] << 8 | hdr[2] << 16 | hdr[3] << 24;
                if(len < 0 || len > MaxReply) throw new IOException("bad reply from the circuit host");
                return Encoding.ASCII.GetString(ReadAll(len))
                               .Split(new[] { '\n' }, StringSplitOptions.RemoveEmptyEntries);
            }
            catch(Exception e) when(e is IOException || e is SocketException || e is ObjectDisposedException)
            {
                Down("the circuit host stopped answering (" + e.Message + ")");
                return null;
            }
        }

        private byte[] ReadAll(int n)
        {
            var buf = new byte[n];
            for(var got = 0; got < n;)
            {
                var k = stream.Read(buf, got, n - got);
                if(k <= 0) throw new IOException("closed");
                got += k;
            }
            return buf;
        }

        private void Down(string why)
        {
            if(up && why != null)
            {
                this.Log(LogLevel.Warning, "cosim: {0}; the circuit no longer drives the pads", why);
            }
            up = false;
            machine.ClockSource.TryRemoveClockEntry(tickHandler);
            pending.Clear();
            try
            {
                stream?.Dispose();
                socket?.Dispose();
            }
            catch(Exception)
            {
                // already gone
            }
            stream = null;
            socket = null;
        }

        // Virtual time now, in nanoseconds: the CPU's progress through its
        // current block counted in (PP_RegBlock.NowNs)
        private long NowNs()
        {
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu) && cpu is TranslationCPU tcpu)
            {
                tcpu.SyncTime();
            }
            return (long)machine.ElapsedVirtualTime.TimeElapsed.TotalNanoseconds;
        }

        private const int FlushBytes = 65536;   // bytes of events before a flush
        private const int MaxReply = 65536;

        private readonly IMachine machine;
        private readonly object sync = new object();
        private readonly Action tickHandler;
        private readonly SortedSet<int> watch = new SortedSet<int>();
        private readonly Dictionary<int, int> probes = new Dictionary<int, int>();   // pad -> id
        private readonly StringBuilder pending = new StringBuilder();   // event lines for the next request
        private PP_Port port;
        private TcpClient socket;
        private NetworkStream stream;
        private bool up;                // configured, and the host answers
        private long tickNs, frontier, samples, ticks, events, late, lateNs;
    }
}
