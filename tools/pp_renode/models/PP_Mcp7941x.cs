//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip MCP79410/MCP79411/MCP79412 I2C RTCC with SRAM and EEPROM (the
// RTC 6 Click) for Renode: a port of pp-qemu's hw/rtc/mchp_mcp7941x.c,
// which follows the MCP7941X data sheet DS20002266H, modelled as the
// MCP79411:
//
// - Control byte 1101111 (0x6F): RTCC registers 0x00-0x1F (Table 5-1) and
//   64 bytes of SRAM 0x20-0x5F; sequential access wraps from 0x1F to 0x00
//   and from 0x5F to 0x20; other addresses are not acknowledged. Reset
//   values from the register descriptions (2001-01-01, day 1, CONTROL
//   0x80, oscillator stopped).
// - Timekeeping: with RTCSEC.ST set the counters advance once a second of
//   virtual time, in BCD, 12- or 24-hour, with weekday 1-7, month lengths
//   and leap years (year % 4, LPYR read-only); OSCRUN follows ST. EXTOSC
//   needs a clock on X1 that the Click does not have: the counters stop.
// - Alarms 0 and 1: ALMxMSK selects seconds, minutes, hours, weekday, date
//   or all fields; a match sets ALMxIF, writing ALMxWKDAY clears it and it
//   is set again while the match persists. ALM1WKDAY.ALMPOL and the ALMx
//   12/24 bits read the values they reflect.
// - MFP (open drain): the 1 Hz square wave (SQWEN, SQWFS = 00 as Register
//   5-14 gives it; Table 5-8 lists the codes the other way round, and the
//   other frequencies are not modelled), else the alarm output (single
//   alarm: ALMPOL ? IF : !IF; both: ALMPOL ? IF0 | IF1 : !(IF0 & IF1)),
//   else CONTROL.OUT.
// - Control byte 1010111 (0x57): 128 bytes of EEPROM (erased, 0xFF), the
//   protected block 0xF0-0xF7 with the EUI-48 at 0xF2-0xF7, and STATUS
//   (BP1:BP0 block protection) at 0xFF. Writes go through an 8-byte page
//   buffer and are programmed at STOP; the device then does not
//   acknowledge its EEPROM control byte for 5 ms. The protected block is
//   written only right after 0x55, 0xAA to EEUNLOCK (0x09), one write
//   command per unlock.
//
// Not modelled: digital trimming, power-fail time-stamps and the battery
// switch-over (VBATEN is stored), 4.096/8.192/32.768 kHz outputs. The
// EEPROM and SRAM do not persist across runs. Not checked against a
// physical part or Click.
//
// On a SERCOM's I2C bus at 0x6F (RTCC registers and SRAM), with a
// PP_I2CAlias at 0x57 (EEPROM): "ext1_rtc6: Miscellaneous.PP_Mcp7941x @
// sercom2 0x6F". "Time" is pp-qemu's "time" ("YYYY-MM-DD HH:MM:SS",
// 24-hour, years 2000-2099; reading gives the counters, writing loads
// them), "Running" its "running" (the oscillator runs); @eui48 is the
// pre-programmed node address ("xx:xx:xx:xx:xx:xx"; the default is
// Microchip's OUI with a made-up extension). MFP drives pad @mfpPin: low
// while driven, released to the Click's pull-up (@pullUp) or left
// floating.
//

using System;
using Antmicro.Renode.Core;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Mcp7941x : PP_PadDevice, IPP_I2CMultiAddress
    {
        public PP_Mcp7941x(IMachine machine, int address = 0x6F, int mfpPin = -1,
            bool pullUp = true, string eui48 = "00:04:A3:00:00:01", string port = "port")
            : base(machine, port)
        {
            I2CAddress = address;
            this.mfpPin = mfpPin;
            this.pullUp = pullUp;
            if(!ParseEui48(eui48 ?? "00:04:A3:00:00:01", prot))
            {
                throw new RecoverableException("eui48 must be six hex bytes, xx:xx:xx:xx:xx:xx");
            }
            for(var i = 0; i < eeprom.Length; i++) eeprom[i] = 0xFF;
            timer = new PadTimer(this, "mcp7941x-tick", Tick);
            Reset();
        }

        public int I2CAddress { get; }

        // "2026-10-14 12:00:05": the counters; writing loads them
        public string Time
        {
            get => string.Format("20{0:D2}-{1:D2}-{2:D2} {3:D2}:{4:D2}:{5:D2}",
                Bcd2Bin(regs[RtcYear]), Bcd2Bin((byte)(regs[RtcMth] & 0x1F)),
                Bcd2Bin((byte)(regs[RtcDate] & 0x3F)), Hour24(),
                Bcd2Bin((byte)(regs[RtcMin] & 0x7F)), Bcd2Bin((byte)(regs[RtcSec] & 0x7F)));
            set
            {
                // sscanf(value, "%u-%u-%u %u:%u:%u %c", ...) == 6
                var f = new uint[6];
                var i = 0;
                var ok = value != null;
                for(var n = 0; ok && n < 6; n++)
                {
                    if(n > 0 && n != 3)
                    {
                        ok = i < value.Length && value[i] == (n < 3 ? '-' : ':');
                        i++;
                    }
                    ok = ok && ScanUint(value, ref i, out f[n]);
                }
                if(ok)
                {
                    while(i < value.Length && IsSpace(value[i])) i++;
                    ok = i == value.Length;
                }
                uint y = f[0], mo = f[1], d = f[2], h = f[3], mi = f[4], sec = f[5];
                if(!ok || y < 2000 || y > 2099 || mo < 1 || mo > 12 ||
                   d < 1 || d > Days(mo, y % 100) || h > 23 || mi > 59 || sec > 59)
                {
                    throw new RecoverableException("time must be \"YYYY-MM-DD HH:MM:SS\" (2000-2099)");
                }
                regs[RtcSec] = (byte)((regs[RtcSec] & SecSt) | Bin2Bcd(sec));
                regs[RtcMin] = Bin2Bcd(mi);
                SetHour24(h);
                regs[RtcDate] = Bin2Bcd(d);
                regs[RtcMth] = Bin2Bcd(mo);
                regs[RtcYear] = Bin2Bcd(y % 100);
                UpdateLpyr();
                UpdateMfp();
            }
        }

        public bool Running => (regs[RtcSec] & SecSt) != 0;

        // As pp-qemu's reset: the RTCC registers and the transfer state; the
        // SRAM, the EEPROM, its protected block and STATUS stay
        public override void Reset()
        {
            timer.Del();
            Array.Clear(regs, 0, regs.Length);
            regs[RtcWkday] = 0x01;
            regs[RtcDate] = 0x01;
            regs[RtcMth] = 0x01;
            regs[RtcYear] = 0x01;
            regs[Control] = CtrlOut;
            regs[Alm0 + AWkday] = 0x01;
            regs[Alm0 + ADate] = 0x01;
            regs[Alm0 + AMth] = 0x01;
            regs[Alm1 + AWkday] = 0x01;
            regs[Alm1 + ADate] = 0x01;
            regs[Alm1 + AMth] = 0x01;
            addressed = false;
            rtccPtr = 0;
            eePtr = 0;
            half = false;
            unlock = 0;
            pageValid = 0;
            statusPending = false;
            eeBusyUntil = 0;
            UpdateMfp();
        }

        protected override void OnConnect()
        {
            mfpLevel = int.MinValue;        // the pad has nothing of ours yet
            UpdateMfp();
        }

        // -- I2C ---------------------------------------------------------------

        public bool I2CStart(bool read) => I2CStartAt(I2CAddress, read);

        public bool I2CStartAt(int address, bool read)
        {
            if(address != RtccAddress && address != EepromAddress) return false;
            target = address;
            if(target == EepromAddress && NowNs() < eeBusyUntil)
            {
                return false;               // write cycle: no ACK
            }
            if(!read) addressed = false;
            return true;
        }

        public bool I2CSend(byte data)
        {
            if(target == EepromAddress) return EeSend(data);
            if(!addressed)
            {
                if(!RtccValid(data)) return false;
                rtccPtr = data;
                addressed = true;
                return true;
            }
            RtccWrite(rtccPtr, data);
            rtccPtr = RtccNext(rtccPtr);
            return true;
        }

        public byte I2CRecv()
        {
            if(target == EepromAddress) return EeRecv();
            var val = RtccRead(rtccPtr);
            rtccPtr = RtccNext(rtccPtr);
            return val;
        }

        public void I2CNack() { }

        public void I2CStop()
        {
            if(target == EepromAddress) EeCommit();
        }

        // -- the clock ---------------------------------------------------------

        private static uint Bcd2Bin(byte v) => (uint)(v >> 4) * 10 + (uint)(v & 0xF);

        private static byte Bin2Bcd(uint v) => (byte)((v / 10) << 4 | (v % 10));

        private static uint Days(uint month, uint year)
        {
            if(month == 2 && year % 4 == 0) return 29;
            return DaysIn[(month - 1) % 12];
        }

        private uint Hour24()
        {
            var h = regs[RtcHour];
            if((h & Hour12) != 0)
            {
                return Bcd2Bin((byte)(h & 0x1F)) % 12 + ((h & HourPm) != 0 ? 12u : 0u);
            }
            return Bcd2Bin((byte)(h & 0x3F));
        }

        private void SetHour24(uint h)
        {
            if((regs[RtcHour] & Hour12) != 0)
            {
                var h12 = h % 12 != 0 ? h % 12 : 12;
                regs[RtcHour] = (byte)(Hour12 | (h >= 12 ? HourPm : 0) | Bin2Bcd(h12));
            }
            else
            {
                regs[RtcHour] = Bin2Bcd(h);
            }
        }

        private void UpdateLpyr()
        {
            if(Bcd2Bin(regs[RtcYear]) % 4 == 0) regs[RtcMth] |= MthLpyr;
            else regs[RtcMth] = (byte)(regs[RtcMth] & ~MthLpyr);
        }

        private void Advance()
        {
            var sec = Bcd2Bin((byte)(regs[RtcSec] & 0x7F)) + 1;
            if(sec < 60)
            {
                regs[RtcSec] = (byte)(SecSt | Bin2Bcd(sec));
                return;
            }
            regs[RtcSec] = SecSt;
            var min = Bcd2Bin((byte)(regs[RtcMin] & 0x7F)) + 1;
            if(min < 60)
            {
                regs[RtcMin] = Bin2Bcd(min);
                return;
            }
            regs[RtcMin] = 0;
            var hour = Hour24() + 1;
            if(hour < 24)
            {
                SetHour24(hour);
                return;
            }
            SetHour24(0);
            var wk = regs[RtcWkday] & 7;
            regs[RtcWkday] = (byte)((regs[RtcWkday] & ~7) | (wk >= 7 ? 1 : wk + 1));
            var date = Bcd2Bin((byte)(regs[RtcDate] & 0x3F)) + 1;
            var month = Bcd2Bin((byte)(regs[RtcMth] & 0x1F));
            var year = Bcd2Bin(regs[RtcYear]);
            if(date <= Days(month, year))
            {
                regs[RtcDate] = Bin2Bcd(date);
                return;
            }
            regs[RtcDate] = 1;
            if(++month > 12)
            {
                month = 1;
                regs[RtcYear] = Bin2Bcd((year + 1) % 100);
            }
            regs[RtcMth] = Bin2Bcd(month);
            UpdateLpyr();
        }

        private bool Match(int a)
        {
            var sec = (regs[a + ASec] & 0x7F) == (regs[RtcSec] & 0x7F);
            var min = (regs[a + AMin] & 0x7F) == (regs[RtcMin] & 0x7F);
            var hour = (regs[a + AHour] & 0x3F) == (regs[RtcHour] & 0x3F);
            var wkday = (regs[a + AWkday] & 7) == (regs[RtcWkday] & 7);
            var date = (regs[a + ADate] & 0x3F) == (regs[RtcDate] & 0x3F);
            var mth = (regs[a + AMth] & 0x1F) == (regs[RtcMth] & 0x1F);

            switch((regs[a + AWkday] >> 4) & 7)
            {
                case 0: return sec;
                case 1: return min;
                case 2: return hour;
                case 3: return wkday;
                case 4: return date;
                case 7: return sec && min && hour && wkday && date && mth;
                default: return false;      // reserved masks
            }
        }

        private void CheckAlarms()
        {
            if((regs[Control] & CtrlAlm0En) != 0 && Match(Alm0)) regs[Alm0 + AWkday] |= AlmIf;
            if((regs[Control] & CtrlAlm1En) != 0 && Match(Alm1)) regs[Alm1 + AWkday] |= AlmIf;
        }

        private void UpdateMfp()
        {
            var ctrl = regs[Control];
            bool level;

            if((ctrl & CtrlSqwEn) != 0)
            {
                if((ctrl & 3) != 0 || (ctrl & CtrlCrsTrim) != 0)
                {
                    if(!unimpLogged)
                    {
                        this.Log(LogLevel.Warning, "only the 1 Hz square wave is modelled");
                        unimpLogged = true;
                    }
                    level = true;
                }
                else
                {
                    // 1 Hz: high for the first half of each second
                    level = !Running || !half;
                }
            }
            else if((ctrl & (CtrlAlm0En | CtrlAlm1En)) != 0)
            {
                var pol = (regs[Alm0 + AWkday] & AlmPol) != 0;
                bool any = false, all = true;

                if((ctrl & CtrlAlm0En) != 0)
                {
                    var f = (regs[Alm0 + AWkday] & AlmIf) != 0;
                    any |= f;
                    all &= f;
                }
                if((ctrl & CtrlAlm1En) != 0)
                {
                    var f = (regs[Alm1 + AWkday] & AlmIf) != 0;
                    any |= f;
                    all &= f;
                }
                level = pol ? any : !all;
            }
            else
            {
                level = (ctrl & CtrlOut) != 0;
            }
            // Open drain: driven low, or released
            var drive = level ? (pullUp ? 1 : -1) : 0;
            if(drive == mfpLevel) return;
            mfpLevel = drive;
            Drive(mfpPin, drive);
        }

        private void Schedule(long from)
        {
            if(Running)
            {
                nextTick = from + HalfSecondNs;
                timer.After(nextTick - NowNs());
            }
            else
            {
                timer.Del();
            }
        }

        private void Tick()
        {
            half = !half;
            if(!half)
            {
                Advance();
                CheckAlarms();
            }
            UpdateMfp();
            Schedule(nextTick);
        }

        // -- RTCC registers and SRAM (0x6F) ------------------------------------

        private byte RtccRead(byte addr)
        {
            if(addr >= SramBase) return sram[addr - SramBase];
            switch(addr)
            {
                case EeUnlock:
                case 0x10:
                case 0x17:
                    return 0;
                case Alm0 + AHour:
                case Alm1 + AHour:
                    return (byte)((regs[addr] & 0x3F) | (regs[RtcHour] & Hour12));
                case Alm1 + AWkday:
                    return (byte)((regs[addr] & 0x7F) | (regs[Alm0 + AWkday] & AlmPol));
            }
            return regs[addr];
        }

        private void RtccWrite(byte addr, byte val)
        {
            var wasRunning = Running;

            if(addr >= SramBase)
            {
                sram[addr - SramBase] = val;
                return;
            }
            if(addr == EeUnlock)
            {
                unlock = (byte)(val == 0x55 ? 1 : (val == 0xAA && unlock == 1) ? 2 : 0);
                return;
            }
            if(WMask[addr] == 0)
            {
                this.Log(LogLevel.Warning, "write 0x{0:X2} to read-only or reserved register 0x{1:X2}",
                    val, addr);
                return;
            }
            regs[addr] = (byte)((regs[addr] & ~WMask[addr]) | (val & WMask[addr]));
            switch(addr)
            {
                case RtcSec:
                    if(Running != wasRunning)
                    {
                        if(Running)
                        {
                            regs[RtcWkday] |= WkdayOscRun;
                            half = false;
                            Schedule(NowNs());
                        }
                        else
                        {
                            regs[RtcWkday] = (byte)(regs[RtcWkday] & ~WkdayOscRun);
                            timer.Del();
                        }
                    }
                    break;
                case RtcWkday:
                    regs[RtcWkday] = (byte)(regs[RtcWkday] & ~WkdayPwrFail);   // writing clears it
                    break;
                case RtcYear:
                    UpdateLpyr();
                    break;
                case Control:
                    if((val & 0x08) != 0)
                    {
                        this.Log(LogLevel.Warning, "EXTOSC: the Click has no external clock on X1");
                    }
                    break;
                case Alm0 + AWkday:
                case Alm1 + AWkday:
                    regs[addr] = (byte)(regs[addr] & ~AlmIf);   // writing clears ALMxIF
                    CheckAlarms();                              // ... unless still met
                    break;
            }
            UpdateMfp();
        }

        private static bool RtccValid(byte addr) => addr < SramBase + SramSize;

        private static byte RtccNext(byte addr)
        {
            if(addr == RtccRegs - 1) return 0;
            if(addr == SramBase + SramSize - 1) return SramBase;
            return (byte)(addr + 1);
        }

        // -- EEPROM (0x57) -----------------------------------------------------

        private static bool EeValid(byte addr) =>
            addr < EeSize || (addr >= EeProt && addr < EeProt + 8) || addr == EeStatus;

        private bool EeProtected(byte addr) => addr >= ProtectedFrom[(status >> 2) & 3];

        // STOP after a write: program the page buffer (or STATUS)
        private void EeCommit()
        {
            var wrote = false;

            if(statusPending)
            {
                status = (byte)(statusNew & 0x0C);
                wrote = true;
            }
            for(var i = 0; i < 8 && pageValid != 0; i++)
            {
                var addr = (byte)(pageBase | i);

                if((pageValid & (1 << i)) == 0) continue;
                if(addr >= EeProt)
                {
                    if(unlock == 2)
                    {
                        prot[addr - EeProt] = page[i];
                        wrote = true;
                    }
                }
                else if(!EeProtected(addr))
                {
                    eeprom[addr] = page[i];
                    wrote = true;
                }
            }
            if(pageValid != 0 || statusPending)
            {
                unlock = 0;             // one write command per unlock
            }
            if(wrote) eeBusyUntil = NowNs() + EeWriteNs;
            pageValid = 0;
            statusPending = false;
        }

        private bool EeSend(byte data)
        {
            if(!addressed)
            {
                if(!EeValid(data)) return false;
                eePtr = data;
                addressed = true;
                return true;
            }
            if(eePtr == EeStatus)
            {
                statusNew = data;       // only the last byte counts
                statusPending = true;
                return true;
            }
            if(pageValid == 0) pageBase = (byte)(eePtr & ~7);
            page[eePtr & 7] = data;
            pageValid |= (byte)(1 << (eePtr & 7));
            eePtr = (byte)(pageBase | ((eePtr + 1) & 7));
            return true;
        }

        private byte EeRecv()
        {
            var addr = eePtr;

            if(addr == EeStatus) return status;
            if(addr >= EeProt)
            {
                eePtr = (byte)(EeProt | ((addr + 1) & 7));
                return prot[addr - EeProt];
            }
            eePtr = (byte)((addr + 1) % EeSize);
            return eeprom[addr];
        }

        // -- scanf, as far as the properties use it ----------------------------

        private static bool IsSpace(char c) => c == ' ' || (c >= '\t' && c <= '\r');

        // %u: white space, a sign, decimal digits
        private static bool ScanUint(string s, ref int i, out uint v)
        {
            v = 0;
            while(i < s.Length && IsSpace(s[i])) i++;
            var negative = false;
            if(i < s.Length && (s[i] == '+' || s[i] == '-'))
            {
                negative = s[i] == '-';
                i++;
            }
            var start = i;
            ulong n = 0;
            for(; i < s.Length && s[i] >= '0' && s[i] <= '9'; i++)
            {
                n = Math.Min(n * 10 + (ulong)(s[i] - '0'), uint.MaxValue);
            }
            if(i == start) return false;
            v = negative ? unchecked((uint)(0 - n)) : (uint)n;
            return true;
        }

        // "%x:%x:%x:%x:%x:%x %c" == 6: the EUI-48 into the protected block
        private static bool ParseEui48(string s, byte[] prot)
        {
            var i = 0;
            prot[0] = prot[1] = 0xFF;
            for(var n = 0; n < 6; n++)
            {
                if(n > 0)
                {
                    if(i >= s.Length || s[i] != ':') return false;
                    i++;
                }
                while(i < s.Length && IsSpace(s[i])) i++;
                if(i + 1 < s.Length && s[i] == '0' && (s[i + 1] == 'x' || s[i + 1] == 'X')) i += 2;
                var start = i;
                uint b = 0;
                for(; i < s.Length && Uri.IsHexDigit(s[i]); i++)
                {
                    b = b << 4 | (uint)Uri.FromHex(s[i]);
                }
                if(i == start) return false;
                prot[2 + n] = (byte)b;
            }
            while(i < s.Length && IsSpace(s[i])) i++;
            return i == s.Length;
        }

        private const int RtcSec = 0x00, RtcMin = 0x01, RtcHour = 0x02, RtcWkday = 0x03,
            RtcDate = 0x04, RtcMth = 0x05, RtcYear = 0x06, Control = 0x07, OscTrim = 0x08,
            EeUnlock = 0x09, Alm0 = 0x0A, Alm1 = 0x11, RtccRegs = 0x20, SramBase = 0x20,
            SramSize = 64, EeSize = 128, EeProt = 0xF0, EeStatus = 0xFF;
        // Offsets within an alarm block (ALMxSEC ... ALMxMTH)
        private const int ASec = 0, AMin = 1, AHour = 2, AWkday = 3, ADate = 4, AMth = 5;
        private const byte SecSt = 1 << 7, Hour12 = 1 << 6, HourPm = 1 << 5, WkdayOscRun = 1 << 5,
            WkdayPwrFail = 1 << 4, MthLpyr = 1 << 5, CtrlOut = 1 << 7, CtrlSqwEn = 1 << 6,
            CtrlAlm1En = 1 << 5, CtrlAlm0En = 1 << 4, CtrlCrsTrim = 1 << 2, AlmPol = 1 << 7,
            AlmIf = 1 << 3;
        private const long HalfSecondNs = 500000000, EeWriteNs = 5 * 1000000;
        private const int RtccAddress = 0x6F, EepromAddress = 0x57;

        private static readonly byte[] DaysIn = { 31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31 };
        // The first protected address by STATUS.BP1:BP0
        private static readonly int[] ProtectedFrom = { EeSize, 0x60, 0x40, 0x00 };
        // The writable bits of the RTCC registers; 0: read-only or reserved
        private static readonly byte[] WMask =
        {
            0xFF, 0x7F, 0x7F, 0x0F, 0x3F, 0x1F, 0xFF, 0xFF,     // RTCSEC .. CONTROL
            0xFF, 0x00,                                         // OSCTRIM, EEUNLOCK
            0x7F, 0x7F, 0x3F, 0xF7, 0x3F, 0x1F, 0x00,           // ALM0SEC .. ALM0MTH
            0x7F, 0x7F, 0x3F, 0x77, 0x3F, 0x1F, 0x00,           // ALM1SEC .. ALM1MTH
            0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,     // the power-fail time-stamps
        };

        private readonly int mfpPin;
        private readonly bool pullUp;
        private readonly PadTimer timer;
        private readonly byte[] regs = new byte[RtccRegs];
        private readonly byte[] sram = new byte[SramSize];
        private readonly byte[] eeprom = new byte[EeSize];
        private readonly byte[] prot = new byte[8];
        private readonly byte[] page = new byte[8];
        private byte status;
        private int target;                 // the address of the current transfer
        private bool addressed;             // its address byte came
        private byte rtccPtr, eePtr;
        private bool half;                  // the second half of the current second
        private byte unlock;                // 0, 1 (0x55 seen), 2 (unlocked)
        private byte pageValid;             // bytes of page[] loaded
        private byte pageBase;
        private bool statusPending;
        private byte statusNew;
        private long eeBusyUntil, nextTick;
        private bool unimpLogged;
        private int mfpLevel = int.MinValue;
    }
}
