//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// Microchip EMC2301 RPM-based PWM fan controller, with a fan on it (the
// Fan Click) for Renode: a port of pp-qemu's hw/misc/emc2301.c, which
// follows the EMC2301/2/3/5 data sheet (DS20006532A), fan 1 only. SMBus
// registers with an auto-incrementing pointer; undefined registers read 0.
//
// The drive (0-255, the PWM duty in 255ths, inverted by PLRTY1) comes
// from Fan Setting in Direct Setting mode, or, with EN_ALGO, from the
// RPM-based algorithm: every update period (UDT) the TACH Reading is
// compared with the TACH Target and the drive steps toward it (gain
// GPR, at most Max Step, never below Minimum Drive; a target high byte
// of 0xFF turns the drive off; nothing moves inside the error window);
// Fan Setting then reads the drive and ignores writes. Spin-up (100 %
// for a quarter of the spin-up time unless NKCK, then the spin-up level)
// runs when the drive leaves 0, or in RPM mode when the fan reads slower
// than Valid TACH; still slow after it, FNSPIN sets and it tries again.
// Outside spin-up, a TACH Reading above Valid TACH with drive on sets
// FNSTL; at full drive slower than the target by the drive fail band for
// DFC update periods sets DRIVE_FAIL. Status bits clear on read once
// their cause is gone. Four seconds after power-up without a Fan Setting
// write or EN_ALGO, the watchdog sets WATCH and drives 100 % (WD_EN: the
// watchdog runs on, restarted by every access). ALERT# is low while MASK
// is clear and WATCH or an enabled fan status bit is set. LOCK makes the
// SWL registers read-only until reset.
//
// TACH Reading = (edges - 1) * m * 32768 * 60 / (poles * rpm), saturating
// at 8191 (0xFF 0xF8 for a stopped fan); the data sheet's equation 4-2
// with the fan's real poles, so a wrong EDGES setting reads wrong as on
// silicon. Reading 0x3E latches 0x3F.
//
// The fan: its speed follows MaxRpm times the duty (0 below MinDuty or
// while Blocked) with a first-order lag of TauMs, on virtual time. The
// PID details of the real algorithm are not documented; this one is
// proportional on the drive (integral on the speed). No physical part
// checked it.
//
// On a SERCOM's I2C bus: "ext1_fan: Miscellaneous.PP_Emc2301 @ sercom2
// 0x2F". ALERT# (open drain) drives pad @alertPin while low and is
// released to the Click's pull-up (@pullUp) or left floating. The fan on
// its PWM and TACH: MaxRpm at full drive (default 4000), MinDuty in per
// mille below which it stops (200), TauMs its time constant (700), Poles
// (2), Blocked (holds it still); read-only Rpm and Duty (per mille, the
// PWM it gets).
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Emc2301 : PP_PadDevice, IPP_I2CDevice
    {
        public PP_Emc2301(IMachine machine, int address = 0x2F, int alertPin = -1,
            bool pullUp = true, int maxRpm = 4000, int minDuty = 200, int tauMs = 700,
            int poles = 2, string port = "port") : base(machine, port)
        {
            I2CAddress = address;
            this.alertPin = alertPin;
            this.pullUp = pullUp;
            MaxRpm = (uint)maxRpm;
            MinDuty = (uint)minDuty;
            TauMs = (uint)tauMs;
            Poles = (uint)poles;
            update = new PadTimer(this, "emc2301-update", UpdateTick);
            spinup = new PadTimer(this, "emc2301-spinup", SpinupStep);
            watchdog = new PadTimer(this, "emc2301-watchdog", WatchdogFire);
            Reset();
        }

        public int I2CAddress { get; }

        // The fan: RPM at full drive, the duty (per mille) below which it
        // stops, its time constant, its poles
        public uint MaxRpm { get; set; }
        public uint MinDuty { get; set; }
        public uint TauMs { get; set; }
        public uint Poles { get; set; }

        // Held still
        public bool Blocked
        {
            get => blocked;
            set
            {
                lock(sync)
                {
                    FanAnchor();
                    blocked = value;
                }
            }
        }

        public uint Rpm
        {
            get
            {
                lock(sync)
                {
                    return (uint)(long)Math.Round(FanRpm(), MidpointRounding.AwayFromZero);
                }
            }
        }

        // per mille, the PWM the fan gets
        public uint Duty => FanDuty();

        // The fan itself (its top speed, a hand on it) stays as the bench set it
        public override void Reset()
        {
            lock(sync)
            {
                Array.Clear(regs, 0, regs.Length);
                regs[RegConfig] = 0x40;
                regs[RegDivide] = 0x01;
                regs[RegFancfg1] = 0x2B;
                regs[RegFancfg2] = 0x28;
                regs[RegGain] = 0x2A;
                regs[RegSpinup] = 0x19;
                regs[RegMaxstep] = 0x10;
                regs[RegMindrive] = 0x66;
                regs[RegValid] = 0xF5;
                regs[RegTargetL] = 0xF8;
                regs[RegTargetH] = 0xFF;
                targetL = 0xF8;
                readL = 0xF8;
                ptr = 0;
                ptrSet = false;
                cond = 0;
                status = 0;
                spin = SpinOff;
                failPeriods = 0;
                drive = 0;
                rpm0 = 0;
                t0 = NowNs();
                spinup.Del();
                watchdogArmed = true;
                watchdog.After(WatchdogNs);
                update.After(400 * ScaleMs);
                UpdateAlert();
            }
        }

        protected override void OnConnect()
        {
            Drive(alertPin, alertLevel);
        }

        // -- I2C ---------------------------------------------------------------

        public bool I2CStart(bool read)
        {
            lock(sync)
            {
                if(!read) ptrSet = false;
                if((regs[RegConfig] & CfgWdEn) != 0) watchdog.After(WatchdogNs);
                return true;
            }
        }

        public bool I2CSend(byte data)
        {
            lock(sync)
            {
                if(!ptrSet)
                {
                    ptr = data;
                    ptrSet = true;
                }
                else
                {
                    Write(ptr++, data);
                }
                return true;
            }
        }

        public byte I2CRecv()
        {
            lock(sync)
            {
                return Read(ptr++);
            }
        }

        public void I2CNack()
        {
            lock(sync)
            {
                if((regs[RegConfig] & CfgWdEn) != 0) watchdog.After(WatchdogNs);
            }
        }

        public void I2CStop() { }

        // -- the fan -----------------------------------------------------------

        private uint FanDuty()
        {
            uint d = drive;

            if((regs[RegPolarity] & 1) != 0) d = 255 - d;
            return d * 1000 / 255;
        }

        private double FanTarget()
        {
            var duty = FanDuty();

            if(blocked || duty < MinDuty || duty == 0) return 0;
            return (double)MaxRpm * duty / 1000;
        }

        private double FanRpm()
        {
            var tgt = FanTarget();
            var dt = (NowNs() - t0) / 1e6 / Math.Max(TauMs, 1);

            if(blocked) return 0;
            return tgt + (rpm0 / 1000.0 - tgt) * Math.Exp(-dt);
        }

        // Fix the speed now, before the drive or the fan changes
        private void FanAnchor()
        {
            rpm0 = (long)Math.Round(FanRpm() * 1000, MidpointRounding.AwayFromZero);
            t0 = NowNs();
        }

        private uint TachCount()
        {
            var c1 = regs[RegFancfg1];
            var edges = 3 + 2 * ((c1 >> 3) & 3);
            var m = 1 << ((c1 >> 5) & 3);
            var rpm = FanRpm();

            if(rpm < 1) return CountMax;
            var c = (edges - 1) * m * 32768.0 * 60 / (Math.Max(Poles, 1) * rpm);
            return c >= CountMax ? CountMax : (uint)c;
        }

        private uint CountToRpm(uint count)
        {
            var c1 = regs[RegFancfg1];
            var edges = (uint)(3 + 2 * ((c1 >> 3) & 3));
            var m = 1u << ((c1 >> 5) & 3);

            // the firmware's view: 2 poles
            return count != 0 ? (edges - 1) * m * 32768u * 60 / (2 * count) : 0;
        }

        // -- the controller ----------------------------------------------------

        private void UpdateAlert()
        {
            var on = false;

            if((regs[RegConfig] & CfgMask) == 0)
            {
                on = (status & StWatch) != 0 ||
                     ((regs[RegIntEn] & 1) != 0 && (status & (StFnstl | StFnspin | StDvfail)) != 0);
            }
            // Open drain: driven low, or released
            alertLevel = on ? 0 : pullUp ? 1 : -1;
            Drive(alertPin, alertLevel);
        }

        private void RaiseStatus(byte bits)
        {
            cond |= bits;
            status |= bits;
            UpdateAlert();
        }

        private void SetDrive(int d)
        {
            FanAnchor();
            drive = (byte)d;
        }

        private bool RpmMode => (regs[RegFancfg1] & Fc1EnAlgo) != 0;

        private uint TargetCount => (uint)(regs[RegTargetH] << 5 | regs[RegTargetL] >> 3);

        private uint ValidCount => (uint)(regs[RegValid] << 5 | 0x1F);

        private int SpinLevelDrive => (30 + 5 * ((regs[RegSpinup] >> 2) & 7)) * 255 / 100;

        // The drive outside spin-up
        private byte BaseDrive()
        {
            if(!RpmMode) return regs[RegSetting];
            if(regs[RegTargetH] == 0xFF) return 0;
            return Math.Max(drive, regs[RegMindrive]);
        }

        private void StartSpinup()
        {
            long t = SptMs[regs[RegSpinup] & 3];

            if((regs[RegSpinup] & SpinNkck) != 0)
            {
                spin = SpinLevel;
                SetDrive(SpinLevelDrive);
            }
            else
            {
                spin = SpinKick;
                SetDrive(255);
                t /= 4;
            }
            spinup.After(t * ScaleMs);
        }

        private void SpinupStep()
        {
            lock(sync)
            {
                if(spin == SpinKick)
                {
                    spin = SpinLevel;
                    SetDrive(SpinLevelDrive);
                    spinup.After((long)SptMs[regs[RegSpinup] & 3] * 3 / 4 * ScaleMs);
                    return;
                }
                spin = SpinOff;
                if(RpmMode && TachCount() > ValidCount)
                {
                    RaiseStatus(StFnspin);          // did not start: again
                    StartSpinup();
                    return;
                }
                cond = (byte)(cond & ~StFnspin);
                if(RpmMode) SetDrive(BaseDrive());
                else SetDrive(regs[RegSetting]);
            }
        }

        private void Algorithm()
        {
            uint tc = TargetCount, c = TachCount();
            int err, delta, step = regs[RegMaxstep] & 0x3F;
            var gpr = 1 << (regs[RegGain] & 3);
            int d;

            if(regs[RegTargetH] == 0xFF)
            {
                SetDrive(0);
                return;
            }
            if(tc > ValidCount) return;             // a target it cannot see
            if(c > ValidCount && spin == SpinOff)
            {
                RaiseStatus(StFnstl);               // stalled: spin it up again
                StartSpinup();
                return;
            }
            err = (int)CountToRpm(tc) - (int)CountToRpm(c);
            if((uint)Math.Abs(err) <= ErgRpm[(regs[RegFancfg2] >> 1) & 3]) return;
            delta = ((int)c - (int)tc) * gpr / 16;
            if(delta == 0) delta = c > tc ? 1 : -1;
            delta = Math.Max(Math.Min(delta, step), -step);
            d = drive + delta;
            d = Math.Max(Math.Min(d, 255), regs[RegMindrive]);
            SetDrive(d);
        }

        private void UpdateTick()
        {
            lock(sync)
            {
                uint c, dfc = DfcPeriods[regs[RegSpinup] >> 6];

                FanAnchor();
                if(RpmMode && spin == SpinOff) Algorithm();
                c = TachCount();
                if(spin == SpinOff && drive != 0 && c > ValidCount)
                {
                    RaiseStatus(StFnstl);
                }
                else if(c <= ValidCount || drive == 0)
                {
                    cond = (byte)(cond & ~StFnstl);
                }
                if(RpmMode && dfc != 0 && drive == 255)
                {
                    var band = (uint)(regs[RegBandH] << 5 | regs[RegBandL] >> 3);

                    if(c > TargetCount + band)
                    {
                        if(++failPeriods >= dfc) RaiseStatus(StDvfail);
                    }
                    else
                    {
                        failPeriods = 0;
                        cond = (byte)(cond & ~StDvfail);
                    }
                }
                else
                {
                    failPeriods = 0;
                    cond = (byte)(cond & ~StDvfail);
                }
                update.After((long)UdtMs[regs[RegFancfg1] & 7] * ScaleMs);
            }
        }

        private void WatchdogFire()
        {
            lock(sync)
            {
                watchdogArmed = false;
                status |= StWatch;
                regs[RegFancfg1] = (byte)(regs[RegFancfg1] & ~Fc1EnAlgo);
                regs[RegSetting] = 0xFF;
                if(drive == 0 && spin == SpinOff)
                {
                    StartSpinup();                  // ends at Fan Setting, 100 %
                }
                else if(spin == SpinOff)
                {
                    SetDrive(0xFF);
                }
                UpdateAlert();
                if((regs[RegConfig] & CfgWdEn) != 0)
                {
                    watchdogArmed = true;
                    watchdog.After(WatchdogNs);
                }
            }
        }

        private void WatchdogStop()
        {
            if(watchdogArmed && (regs[RegConfig] & CfgWdEn) == 0)
            {
                watchdogArmed = false;
                watchdog.Del();
            }
        }

        // Registers SWL makes read-only
        private static bool Lockable(byte reg) =>
            reg == RegConfig || reg == RegFancfg2 || (reg >= RegGain && reg <= RegBandH);

        private void Write(byte reg, byte v)
        {
            if((regs[RegLock] & 1) != 0 && Lockable(reg)) return;
            switch(reg)
            {
                case RegConfig:
                    regs[reg] = (byte)(v & 0xE3);
                    if((v & CfgWdEn) != 0)
                    {
                        watchdogArmed = true;
                        watchdog.After(WatchdogNs);
                    }
                    UpdateAlert();
                    break;
                case RegIntEn:
                case RegPolarity:
                case RegOutcfg:
                    regs[reg] = (byte)(v & 1);
                    if(reg == RegPolarity) FanAnchor();
                    UpdateAlert();
                    break;
                case RegBasefreq:
                    regs[reg] = (byte)(v & 3);
                    break;
                case RegSetting:
                    WatchdogStop();
                    if(RpmMode) break;              // the algorithm owns it
                    regs[reg] = v;
                    if(drive == 0 && v != 0 && spin == SpinOff) StartSpinup();
                    else if(spin == SpinOff) SetDrive(v);
                    break;
                case RegDivide:
                    regs[reg] = v;
                    break;
                case RegFancfg1:
                    regs[reg] = v;
                    if((v & Fc1EnAlgo) != 0) WatchdogStop();
                    update.After((long)UdtMs[v & 7] * ScaleMs);
                    break;
                case RegFancfg2:
                    regs[reg] = (byte)(v & 0x7E);
                    break;
                case RegGain:
                    regs[reg] = (byte)(v & 0x3F);
                    break;
                case RegMaxstep:
                    regs[reg] = (byte)(v & 0x3F);
                    break;
                case RegSpinup:
                case RegMindrive:
                case RegValid:
                case RegBandH:
                    regs[reg] = v;
                    break;
                case RegBandL:
                    regs[reg] = (byte)(v & 0xF8);
                    break;
                case RegTargetL:
                    targetL = (byte)(v & 0xF8);
                    break;
                case RegTargetH:
                    if(RpmMode && regs[RegTargetH] == 0xFF && v != 0xFF && spin == SpinOff)
                    {
                        regs[RegTargetL] = targetL;
                        regs[RegTargetH] = v;
                        StartSpinup();
                        break;
                    }
                    regs[RegTargetL] = targetL;
                    regs[RegTargetH] = v;
                    break;
                case RegLock:
                    regs[reg] |= (byte)(v & 1);     // only a reset clears it
                    break;
                default:
                    break;                          // read-only
            }
        }

        private byte Read(byte reg)
        {
            byte v;

            switch(reg)
            {
                case RegStatus:
                    v = status;
                    status = (byte)((status & ~StWatch & ~7) | (cond & 7));
                    UpdateAlert();
                    return v;
                case RegStall:
                case RegSpin:
                case RegDrvfail:
                {
                    var bit = 1 << (reg - RegStall);

                    v = (byte)((status & bit) != 0 ? 1 : 0);
                    status = (byte)((status & ~bit) | (cond & bit));
                    UpdateAlert();
                    return v;
                }
                case RegSetting:
                    return RpmMode ? drive : regs[reg];
                case RegReadH:
                {
                    var c = TachCount();

                    readL = (byte)((c & 0x1F) << 3);
                    return (byte)(c >> 5);
                }
                case RegReadL:
                    return readL;
                case RegProduct:
                    return 0x37;
                case RegManuf:
                    return 0x5D;
                case RegRevision:
                    return 0x80;
                case RegFeatures:
                    return 0;
                default:
                    return regs[reg];
            }
        }

        private const byte RegConfig = 0x20, RegStatus = 0x24, RegStall = 0x25, RegSpin = 0x26,
            RegDrvfail = 0x27, RegIntEn = 0x29, RegPolarity = 0x2A, RegOutcfg = 0x2B,
            RegBasefreq = 0x2D, RegSetting = 0x30, RegDivide = 0x31, RegFancfg1 = 0x32,
            RegFancfg2 = 0x33, RegGain = 0x35, RegSpinup = 0x36, RegMaxstep = 0x37,
            RegMindrive = 0x38, RegValid = 0x39, RegBandL = 0x3A, RegBandH = 0x3B,
            RegTargetL = 0x3C, RegTargetH = 0x3D, RegReadH = 0x3E, RegReadL = 0x3F,
            RegLock = 0xEF, RegFeatures = 0xFC, RegProduct = 0xFD, RegManuf = 0xFE,
            RegRevision = 0xFF;
        private const byte CfgMask = 1 << 7, CfgWdEn = 1 << 5, Fc1EnAlgo = 1 << 7,
            StWatch = 1 << 7, StDvfail = 1 << 2, StFnspin = 1 << 1, StFnstl = 1 << 0,
            SpinNkck = 1 << 5;
        private const uint CountMax = 8191;
        private const long ScaleMs = 1000000, WatchdogNs = 4 * 1000000000L;
        private const int SpinOff = 0, SpinKick = 1, SpinLevel = 2;

        private static readonly uint[] UdtMs = { 100, 200, 300, 400, 500, 800, 1200, 1600 };
        private static readonly uint[] SptMs = { 250, 500, 1000, 2000 };
        private static readonly uint[] ErgRpm = { 0, 50, 100, 200 };
        private static readonly uint[] DfcPeriods = { 0, 16, 32, 64 };

        private readonly object sync = new object();
        private readonly int alertPin;
        private readonly bool pullUp;
        private readonly byte[] regs = new byte[256];
        private readonly PadTimer update;       // UDT: algorithm and checks
        private readonly PadTimer spinup, watchdog;
        private byte ptr;
        private bool ptrSet;
        private byte readL;                     // 0x3F as latched by reading 0x3E
        private byte targetL;                   // TACH Target low, until the high byte
        private byte cond;                      // stall/spin/drive-fail causes, now
        private byte status;                    // latched Fan Status bits
        private byte drive;
        private int spin;                       // Spin*
        private bool watchdogArmed;
        private uint failPeriods;
        private int alertLevel = -1;
        // The fan
        private bool blocked;
        private long rpm0;                      // speed at t0, milli-RPM
        private long t0;
    }
}
