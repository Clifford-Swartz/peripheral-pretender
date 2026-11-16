//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Quectel L86 GNSS module on a UART (the GNSS Click) for Renode: a port of
// pp-qemu's hw/misc/quectel_l86.c.
//
// A module on the UART it sits on (a MediaTek MT3333 inside): 9600 baud
// 8N1. After power-up or a RESET pulse (@resetPin, active low) it sends
// "$PMTK011,MTKGPS*08", "$PMTK010,001*2E", 0.8 s later "$PMTK011,MTKGPS*08",
// "$PMTK010,002*2D", then once per fix interval (1 s; PMTK220) NMEA 4.10
// sentences in the module's order: RMC, VTG, GGA, GSA (GPS), GSA (GLONASS),
// GPGSV, GLGSV, GLL, GPTXT ANTSTATUS. Talkers as an L86 sends them: with a
// fix GNRMC, GPVTG, GPGGA (GGA keeps GP, which MikroElektronika's driver
// relies on), GNGSA, GNGLL; without one every sentence is GP and the clock
// runs from 1980-01-05 23:59:42 (the GPS epoch minus 18 s) since power-up,
// as a module without its backup supply does. Sentences follow the formats
// of real L86 captures (time hhmmss.sss, latitude ddmm.mmmm, longitude
// dddmm.mmmm, HDOP with two decimals, altitude with one).
//
// PMTK commands ($PMTKnnn,...*CS, checksum checked): 220 (fix interval
// 100-10000 ms), 314 (output rate per sentence: GLL, RMC, VTG, GGA, GSA,
// GSV; -1 restores the defaults), 251 (baud rate), 161 (standby: no output
// until the next byte the MCU sends) answer $PMTK001,<cmd>,3; 101-104
// (restarts) answer with the boot lines; other commands $PMTK001,<cmd>,1,
// a bad checksum $PMTK001,<cmd>,0.
//
// The receiver's situation is the bench's: "Fix" (bool), "LatUdeg",
// "LonUdeg" (micro-degrees, north and east positive), "AltDm" (decimetres
// above mean sea level), "Satellites" (GPS satellites in use, 0-12: below 4
// there is no fix, whatever "Fix" says), "SpeedCkn" (centi-knots),
// "CourseCdeg" (centi-degrees). The date and time with a fix are the
// machine's real-time clock (Renode's "machine RealTimeClockMode"; the
// platform sets HostTimeUTC with this Click, pp-qemu's default -rtc base).
// Defaults: a fix at Microchip in Chandler, Arizona. Not modelled: time to
// first fix, signal levels as measured, GLONASS satellites in view,
// FORCE_ON and backup mode, 1PPS (it only lights an LED on the Click),
// settings kept across resets.
//
// Where it differs from the QEMU model: characters go out on the UART's
// line one frame apart at the rate the MCU's UART is set to (PP_Sercom),
// not at the module's own 10 bits a character, so PMTK251 is acknowledged
// and changes nothing here. The board's reset (machine Reset) leaves the
// module running, as the MCU's reset leaves a QEMU chardev. No physical
// Click checked it.
//

using System;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_QuectelL86 : PP_UartDevice
    {
        public PP_QuectelL86(IMachine machine, int resetPin = -1, string port = "port")
            : base(machine, port, OutSize)
        {
            this.resetPin = resetPin;
            fixTimer = new PadTimer(this, "l86-fix", FixTick);
            bootTimer = new PadTimer(this, "l86-boot", Boot2);
            DefaultRates();
            Boot();                     // powered with the board
        }

        // -- the bench -----------------------------------------------------------

        // Microchip Technology, Chandler, Arizona
        public bool Fix { get; set; } = true;

        public int LatUdeg
        {
            get => latUdeg;
            set
            {
                if(Math.Abs((long)value) > 90000000) throw new RecoverableException("lat-udeg is out of range");
                latUdeg = value;
            }
        }

        public int LonUdeg
        {
            get => lonUdeg;
            set
            {
                if(Math.Abs((long)value) > 180000000) throw new RecoverableException("lon-udeg is out of range");
                lonUdeg = value;
            }
        }

        public int AltDm { get; set; } = 3700;

        public uint Satellites
        {
            get => satellites;
            set
            {
                if(value > 12) throw new RecoverableException("satellites must be 0-12");
                satellites = value;
            }
        }

        public uint SpeedCkn { get; set; }

        public uint CourseCdeg
        {
            get => courseCdeg;
            set
            {
                if(value >= 36000) throw new RecoverableException("course-cdeg must be below 36000");
                courseCdeg = value;
            }
        }

        // What PMTK251 set (see above: the line's rate is the MCU's)
        public uint Baud => baud;

        // The board's reset is not the module's: it runs on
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
            if(inReset || standby) return;
            if(!Put(text))
            {
                this.Log(LogLevel.Warning, "the MCU is not reading its UART: output dropped");
            }
            Flush();
        }

        // "$<body>*CS\r\n": the checksum is the XOR of the body's bytes
        private void Sentence(string body)
        {
            byte cs = 0;
            foreach(var c in body) cs ^= (byte)c;
            Say($"${body}*{cs:X2}\r\n");
        }

        private void BootLines(int stage)
        {
            Sentence("PMTK011,MTKGPS");
            Sentence(stage == 1 ? "PMTK010,001" : "PMTK010,002");
        }

        private void Boot()
        {
            DropOutput();
            line.Clear();
            standby = false;
            fixes = 0;
            bootNs = NowNs();
            fixTimer.Del();
            BootLines(1);
            bootTimer.After(Boot2Ns);
        }

        private void Boot2()
        {
            BootLines(2);
            fixTimer.After(FirstFixNs);
        }

        // "ddmm.mmmm,N" or "dddmm.mmmm,E"
        private static string Coord(int udeg, bool lon)
        {
            long a = Math.Abs((long)udeg);
            var deg = a / 1000000;
            var minE4 = a % 1000000 * 60 / 100;     // minutes x 10^4
            var hemi = lon ? (udeg < 0 ? 'W' : 'E') : (udeg < 0 ? 'S' : 'N');
            return (lon ? $"{deg:D3}" : $"{deg:D2}") + $"{minE4 / 10000:D2}.{minE4 % 10000:D4},{hemi}";
        }

        private static uint Isqrt(uint v)
        {
            uint r = 0;
            while((r + 1) * (r + 1) <= v) r++;
            return r;
        }

        private bool Due(int kind) => rates[kind] != 0 && fixes % rates[kind] == 0;

        private static string Hundredths(uint v) => $"{v / 100}.{v % 100:D2}";

        private void SendFix()
        {
            var fix = Fix && satellites >= 4;
            var sats = Math.Min(Math.Max(satellites, 4), 12);
            // A plausible DOP for the satellites used
            uint hdop = 80 + 400 / sats, vdop = 90 + 300 / sats;
            var pdop = Isqrt(hdop * hdop + vdop * vdop);
            var lat = Coord(latUdeg, false);
            var lon = Coord(lonUdeg, true);
            var upMs = (NowNs() - bootNs) / 1000000;
            var gn = fix ? "GN" : "GP";
            string time, date;

            if(fix)
            {
                var now = machine.RealTimeClockDateTime;
                time = $"{now.Hour:D2}{now.Minute:D2}{now.Second:D2}.{upMs % 1000:D3}";
                date = $"{now.Day:D2}{now.Month:D2}{now.Year % 100:D2}";
            }
            else
            {
                // 1980-01-05 23:59:42 at power-up, then the receiver's clock
                var t = 23 * 3600 + 59 * 60 + 42 + upMs / 1000;
                time = $"{t / 3600 % 24:D2}{t / 60 % 60:D2}{t % 60:D2}.{upMs % 1000:D3}";
                date = $"{5 + t / 86400:D2}0180";
            }
            var used = new StringBuilder();
            for(var i = 0; i < sats; i++) used.Append(i != 0 ? "," : "").Append($"{Sky[i, 0]:D2}");
            for(var i = sats; i < 12; i++) used.Append(",");

            if(Due(Rmc))
            {
                Sentence(fix ?
                    $"GNRMC,{time},A,{lat},{lon},{Hundredths(SpeedCkn)},{Hundredths(courseCdeg)},{date},,,A,V" :
                    $"GPRMC,{time},V,,,,,0.00,0.00,{date},,,N,V");
            }
            if(Due(Vtg))
            {
                var kmh = SpeedCkn * 1852 / 1000;       // centi-km/h
                Sentence(fix ?
                    $"GPVTG,{Hundredths(courseCdeg)},T,,M,{Hundredths(SpeedCkn)},N,{Hundredths(kmh)},K,A" :
                    "GPVTG,0.00,T,,M,0.00,N,0.00,K,N");
            }
            if(Due(Gga))
            {
                var a = AltDm;
                var abs = Math.Abs((long)a);
                Sentence(fix ?
                    $"GPGGA,{time},{lat},{lon},1,{sats},{Hundredths(hdop)},{(a < 0 ? "-" : "")}{abs / 10}.{abs % 10},M,0.0,M,," :
                    $"GPGGA,{time},,,,,0,0,,,M,,M,,");
            }
            if(Due(Gsa))
            {
                var dop = $"{Hundredths(pdop)},{Hundredths(hdop)},{Hundredths(vdop)}";
                Sentence(fix ? $"GNGSA,A,3,{used},{dop},1" : "GPGSA,A,1,,,,,,,,,,,,,,,,1");
                Sentence(fix ? $"GNGSA,A,3,,,,,,,,,,,,,{dop},2" : "GPGSA,A,1,,,,,,,,,,,,,,,,2");
            }
            if(Due(Gsv))
            {
                var n = fix ? sats : 0;
                var msgs = Math.Max((n + 3) / 4, 1);
                for(uint m = 0; m < msgs; m++)
                {
                    var b = new StringBuilder($"GPGSV,{msgs},{m + 1},{n:D2}");
                    for(var i = m * 4; i < Math.Min(n, m * 4 + 4); i++)
                    {
                        b.Append($",{Sky[i, 0]:D2},{Sky[i, 1]:D2},{Sky[i, 2] * 10:D3},{Sky[i, 3]:D2}");
                    }
                    b.Append(",0");
                    Sentence(b.ToString());
                }
                Sentence("GLGSV,1,1,00,1");
            }
            if(Due(Gll))
            {
                Sentence(fix ? $"{gn}GLL,{lat},{lon},{time},A,A" : $"GPGLL,,,,,{time},V,N");
            }
            Sentence("GPTXT,01,01,02,ANTSTATUS=OPEN");
        }

        private void FixTick()
        {
            if(!inReset && !standby) SendFix();
            fixes++;
            fixTimer.After((long)intervalMs * 1000000);
        }

        // -- commands ------------------------------------------------------------

        private void Ack(ulong cmd, int flag)
        {
            Sentence($"PMTK001,{cmd},{flag}");
        }

        private void DefaultRates()
        {
            for(var i = 0; i < Kinds; i++) rates[i] = 1;
        }

        // "$PMTKnnn,args*CS" (without CR LF)
        private void Command(string text)
        {
            var star = text.LastIndexOf('*');
            if(!text.StartsWith("$PMTK", StringComparison.Ordinal) || star < 0)
            {
                this.Log(LogLevel.Warning, "not a PMTK command: \"{0}\"", text);
                return;
            }
            var end = 5;
            while(end < text.Length && text[end] >= '0' && text[end] <= '9') end++;
            var cmd = Leading(text.Substring(5));
            var args = text.Substring(end < text.Length && text[end] == ',' ? end + 1 : end);
            byte cs = 0;
            for(var i = 1; i < star; i++) cs ^= (byte)text[i];
            if(Leading(text.Substring(star + 1), 16) != cs)
            {
                Ack(cmd, 0);
                return;
            }
            switch(cmd)
            {
                case 101:
                case 102:
                case 103:
                case 104:               // hot .. full cold start
                    DefaultRates();
                    intervalMs = 1000;
                    Boot();
                    return;
                case 220:
                {
                    var ms = Leading(args);
                    if(ms < 100 || ms > 10000)
                    {
                        Ack(cmd, 0);
                        return;
                    }
                    intervalMs = (uint)ms;
                    break;
                }
                case 251:
                {
                    var b = Leading(args);
                    baud = b != 0 ? (uint)b : 9600;
                    break;
                }
                case 314:
                {
                    var f = args.Split(',');
                    if(f[0].StartsWith("-1", StringComparison.Ordinal))
                    {
                        DefaultRates();
                        break;
                    }
                    for(var i = 0; i < Kinds && i < f.Length; i++)
                    {
                        rates[i] = (uint)Math.Min(Leading(f[i]), 5);
                    }
                    break;
                }
                case 161:
                    Ack(cmd, 3);
                    standby = true;     // after the acknowledgement
                    return;
                default:
                    this.Log(LogLevel.Warning, "PMTK{0} not modelled", cmd);
                    Ack(cmd, 1);
                    return;
            }
            Ack(cmd, 3);
        }

        // MCU to module
        public override void UartReceive(byte value)
        {
            if(inReset) return;
            standby = false;            // any byte wakes it
            var c = (char)value;
            if(c == '$') line.Clear();
            if(c == '\n' || c == '\r')
            {
                var text = line.ToString();
                line.Clear();
                if(text.Length != 0) Command(text);
            }
            else if(line.Length < LineSize - 1)
            {
                line.Append(c);
            }
        }

        // RESET, active low
        private void ResetPin(bool low)
        {
            if(low && !inReset)
            {
                inReset = true;
                DropOutput();
                fixTimer.Del();
                bootTimer.Del();
            }
            else if(!low && inReset)
            {
                inReset = false;
                Boot();
            }
        }

        private const int OutSize = 4096, LineSize = 128;
        private const long Boot2Ns = 800000000, FirstFixNs = 200000000;
        // PMTK314 fields the model sends, in their order there
        private const int Gll = 0, Rmc = 1, Vtg = 2, Gga = 3, Gsa = 4, Gsv = 5, Kinds = 6;

        // GPS satellites in view: PRN, elevation, azimuth, SNR (from a capture)
        private static readonly uint[,] Sky =
        {
            { 26, 60, 27, 36 }, { 29, 51, 8, 30 }, { 16, 37, 30, 40 },
            { 5, 32, 6, 34 }, { 20, 45, 21, 38 }, { 27, 28, 12, 31 },
            { 18, 22, 25, 29 }, { 13, 15, 33, 27 }, { 15, 40, 16, 35 },
            { 24, 12, 10, 25 }, { 10, 55, 23, 37 }, { 23, 18, 2, 28 },
        };

        private readonly int resetPin;
        private readonly PadTimer fixTimer, bootTimer;
        private readonly StringBuilder line = new StringBuilder();
        private readonly uint[] rates = new uint[Kinds];
        private bool inReset, standby;
        private int latUdeg = 33296500, lonUdeg = -111897000;
        private uint satellites = 8, courseCdeg;
        private uint intervalMs = 1000, baud = 9600;
        private uint fixes;             // intervals since boot
        private long bootNs;            // virtual time of the boot
    }
}
