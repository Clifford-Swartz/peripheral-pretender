//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// AC (U2245, PIC32CM JH/MC) for Renode: a port of pp-qemu's
// hw/misc/mchp_ac_u2245.c, checked on PIC32CM MC00 silicon (firmware/hello
// APP=ac; acprobe, acprobe2). Two comparators on the MC00, four on the JH01
// (COMPCTRL's count), a window per pair. Comparator n compares MUXPOS (AIN0-3
// of its pair, VSCALE) with MUXNEG (AIN0-3, GND, VSCALE, INTREF, DAC); STATE
// is 1 while the positive input is the higher. Inputs:
//   - AINx: VDDANA or 0 while the MCU drives the pad (a GPIO output, whatever
//     its PMUX; silicon), else Ain ("channel=millivolts,...", the board's
//     voltages), else @ainDefaultMv; @ainPads names each AIN's PORT pin;
//   - VSCALE: VDDANA * (SCALERn + 1) / 64; INTREF: the SUPC's VREF.SEL level
//     (1.024, 2.048, 4.096 V); DAC: the DAC's output while it has
//     CTRLB.IOEN, else high (VDDANA, silicon).
// As silicon showed it:
//   - COMPCTRL is locked by its own ENABLE: a write then changes ENABLE only
//     (a disable keeps the fields); EVCTRL ignores writes while CTRLA is
//     enabled; SCALER and WINCTRL are live.
//   - READY after the start-up time, 7.5 us (2.8 us at SPEED 3); a single
//     shot (CTRLB.STARTn, the SOC event with COMPEIn) clears READY and
//     completes after 7 us (2.6 us). Disabling clears READY, keeps STATE.
//   - The first comparison after an enable raises no TOGGLE, RISING or
//     FALLING flag; INTSEL EOC flags it once in continuous mode, every shot
//     in single-shot mode. Hysteresis (HYSTEN, continuous): 60 mV either side.
//   - The window (WINCTRL.WENx): both STATEs 1 ABOVE, both 0 BELOW, else
//     INSIDE; WINx sets on entering the WINTSEL region, not while one of
//     the pair is single-shot and the other continuous.
//   - The COMP event copies STATE (COMPEOn); the CMP pad follows STATE and
//     is driven 0 with OUT OFF.
// Continuous comparators compare again at every AC access and when the
// DAC's output or a watched AIN pad changes. Not modelled: offset and scaler
// error, the filter (FLEN), standby, SYNCBUSY, the WIN event as a pulse (it
// is the INSIDE level).
// Exact JH01 C0 opt-in: OUT=SYNC/FLEN=OFF retains its last driven level
// across local/global comparator disable, independently checked low/high.
// ASYNC still drops low. This adds no filter/phase/clock-loss promise.
//

using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Ac : PP_RegBlock
    {
        public PP_Ac(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, string ainPads = "", int vddMv = 3300, int ainDefaultMv = 0,
            bool observedSyncOutputHold = false)
            : base(machine, table, size, gclkChannel)
        {
            this.vddMv = vddMv;
            this.ainDefaultMv = ainDefaultMv;
            this.observedSyncOutputHold = observedSyncOutputHold;
            for(var i = 0; i < Nain; i++)
            {
                ainMv[i] = -1;
                ainPad[i] = -1;
            }
            var pads = ainPads.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries);
            for(var i = 0; i < pads.Length && i < Nain; i++) ainPad[i] = int.Parse(pads[i]);
            ncmp = Math.Min(Find("COMPCTRL")?.Count ?? 0, MaxCmp);
            for(var n = 0; n < MaxCmp; n++)
            {
                var k = n;
                startTimer[n] = new VTimer(this, "ac" + n, _ => Started(k));
            }
        }

        // The bench's voltages: "channel=millivolts,..." (a channel=-1 unsets it)
        public string Ain
        {
            get
            {
                var parts = new List<string>();
                for(var i = 0; i < Nain; i++)
                {
                    if(ainMv[i] >= 0) parts.Add($"{i}={ainMv[i]}");
                }
                return string.Join(",", parts);
            }
            set
            {
                foreach(var item in value.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    var kv = item.Split('=');
                    var ch = int.Parse(kv[0]);
                    var mv = int.Parse(kv[1]);
                    if(ch < 0 || ch >= Nain) throw new ArgumentException("ain channel 0-7");
                    ainMv[ch] = mv < 0 ? -1 : mv;
                }
                Update();
            }
        }

        private const int MaxCmp = 4, Nain = 8, MuxPins = 4, HystMv = 60;
        private const int WsAbove = 0, WsInside = 1, WsBelow = 2;

        private bool On() => Field("CTRLA", "ENABLE") != 0;

        private uint Cmp(int n, string field)
        {
            var m = Mask("COMPCTRL", field);
            return (compctrl[n] & m) >> (int)Ctz(m);
        }

        private bool CmpOn(int n) => On() && Cmp(n, "ENABLE") != 0;

        private bool Single(int n) => Cmp(n, "SINGLE") != 0;

        private bool Bit(string reg, string field) => (Reg32(reg) & Mask(reg, field)) != 0;

        // -- the inputs --------------------------------------------------------

        // AIN code @code of comparator @n's pair
        private int AinMv(int n, uint code)
        {
            var ain = (n / 2) * MuxPins + (int)code;
            if(ain >= Nain) return 0;
            var port = Peer<IPP_Port>("port");
            if(port != null && ainPad[ain] >= 0 && port.PadDriven(ainPad[ain], out var level))
            {
                return level ? vddMv : 0;
            }
            // a source off the chip on the pad (IPP_AnalogPads: a Click's AN)
            var pad = ainPad[ain] >= 0 ? (port as IPP_AnalogPads)?.PadMv(ainPad[ain]) ?? -1 : -1;
            if(pad >= 0) return pad;
            return ainMv[ain] >= 0 ? ainMv[ain] : ainDefaultMv;
        }

        private int VscaleMv(int n) =>
            (int)((long)vddMv * ((Get(Find("SCALER"), n) & 0x3F) + 1) / 64);

        private int IntrefMv()
        {
            var sel = Peer<PP_RegBlock>("supc")?.Field("VREF", "SEL") ?? 0;
            return sel == 2 ? 2048 : sel == 3 ? 4096 : 1024;
        }

        private int DacMv()
        {
            var dac = Peer<IPP_DacOutput>("dac");
            if(!(dac is PP_RegBlock rb) || rb.Field("CTRLB", "IOEN") == 0)
            {
                return vddMv;                       // silicon: high without IOEN
            }
            return dac.InternalMv();
        }

        private int PosMv(int n)
        {
            var m = Cmp(n, "MUXPOS");
            return m < MuxPins ? AinMv(n, m) : m == 4 ? VscaleMv(n) : 0;
        }

        private int NegMv(int n)
        {
            var m = Cmp(n, "MUXNEG");
            switch(m)
            {
                case 4: return 0;
                case 5: return VscaleMv(n);
                case 6: return IntrefMv();
                case 7: return DacMv();
                default: return AinMv(n, m);
            }
        }

        // The comparator's output now; hysteresis around the previous state
        private bool Compare(int n, bool hyst)
        {
            int pos = PosMv(n), neg = NegMv(n);
            if(hyst && evaluated[n] && Cmp(n, "HYSTEN") != 0)
            {
                return state[n] ? pos >= neg - HystMv : pos > neg + HystMv;
            }
            return pos > neg;
        }

        // -- results -------------------------------------------------------------

        private void Flag(uint bits) => SetReg32("INTFLAG", Reg32("INTFLAG") | bits);

        private void Outputs(int n)
        {
            SetComp(n, Bit("EVCTRL", $"COMPEO{n}") && state[n]);
            // Keep the measured synchronous output register when comparison
            // stops. ResetHold explicitly clears it; OUT=OFF still drives 0.
            if(!(observedSyncOutputHold && !CmpOn(n) && Cmp(n, "OUT") == 2 && Cmp(n, "FLEN") == 0))
            {
                SetCmp(n, CmpOn(n) && Cmp(n, "OUT") != 0 && state[n]);
            }
        }

        // Window pair @w: its state, and the flag on entering the WINTSEL region
        private void Window(int w)
        {
            var winctrl = Reg32("WINCTRL");
            var wen = (winctrl & Mask("WINCTRL", $"WEN{w}")) != 0;
            var selMask = Mask("WINCTRL", $"WINTSEL{w}");
            var sel = (winctrl & selMask) >> (int)Ctz(selMask);
            int a = 2 * w, b = 2 * w + 1;
            if(!wen || !ready[a] || !ready[b])
            {
                wvalid[w] = false;
                SetWin(w, false);
                return;
            }
            var ws = state[a] && state[b] ? WsAbove : !state[a] && !state[b] ? WsBelow : WsInside;
            // Silicon: no flag while one is single-shot and the other is not
            if(wvalid[w] && ws != wstate[w] && Single(a) == Single(b))
            {
                if(sel == 3 ? ws != WsInside : ws == sel) Flag(Mask("INTFLAG", $"WIN{w}"));
            }
            wstate[w] = ws;
            wvalid[w] = true;
            SetWin(w, Bit("EVCTRL", $"WINEO{w}") && ws == WsInside);
        }

        // A comparison of @n with result @st: flags, outputs
        private void Result(int n, bool st)
        {
            var intsel = Cmp(n, "INTSEL");
            var first = !evaluated[n];
            var changed = st != state[n];
            if(intsel == 3)
            {
                if(first || Single(n)) Flag(Mask("INTFLAG", $"COMP{n}"));      // EOC
            }
            else if(!first && changed)
            {
                if(intsel == 0 || (intsel == 1 && st) || (intsel == 2 && !st))
                {
                    Flag(Mask("INTFLAG", $"COMP{n}"));
                }
            }
            state[n] = st;
            evaluated[n] = true;
            Outputs(n);
            Window(n / 2);
        }

        private long StartupNs(int n, bool isShot)
        {
            var fast = Cmp(n, "SPEED") == 3;
            return isShot ? (fast ? 2600 : 7000) : (fast ? 2800 : 7500);
        }

        // Start-up over (continuous: ready) or a single shot done
        private void Started(int n)
        {
            if(!CmpOn(n)) return;
            ready[n] = true;
            if(shot[n] || !Single(n))
            {
                shot[n] = false;
                Result(n, Compare(n, !Single(n)));
            }
            UpdateIrq();
        }

        // Bring the comparators up to now: the continuous ones compare again
        private void Update()
        {
            Hook();
            var now = NowNs();
            for(var n = 0; n < ncmp; n++)
            {
                if(startTimer[n].Armed && startTimer[n].At <= now)
                {
                    startTimer[n].Del();
                    Started(n);
                }
                if(CmpOn(n) && ready[n] && !Single(n)) Result(n, Compare(n, true));
            }
            UpdateIrq();
        }

        // The DAC's output and the AIN pads change without an AC access: hear
        // of them; the CMP pads are driven from here on
        private void Hook()
        {
            if(hooked) return;
            hooked = true;
            Peer<IPP_DacOutput>("dac")?.Listen(Update);
            var port = Peer<IPP_Port>("port");
            for(var i = 0; port != null && i < Nain; i++)
            {
                if(ainPad[i] >= 0) port.Watch(ainPad[i], Update);
                if(ainPad[i] >= 0) (port as IPP_AnalogPads)?.WatchMv(ainPad[i], Update);
            }
            for(var n = 0; n < MaxCmp; n++) cmpSig[n] = -1;
            for(var n = 0; n < ncmp; n++) Outputs(n);
        }

        private void PowerUp(int n)
        {
            ready[n] = false;
            evaluated[n] = false;
            shot[n] = false;
            startTimer[n].Mod(NowNs() + StartupNs(n, false));
        }

        private void PowerDown(int n)
        {
            ready[n] = false;
            shot[n] = false;
            startTimer[n].Del();
            Outputs(n);
            Window(n / 2);
        }

        // A single-shot start of @n
        private void Shoot(int n)
        {
            if(!CmpOn(n) || !Single(n)) return;
            ready[n] = false;
            shot[n] = true;
            startTimer[n].Mod(NowNs() + StartupNs(n, true));
        }

        private void Start(int n)
        {
            Shoot(n);
            if(n / 2 < MaxCmp / 2 && (Reg32("WINCTRL") & Mask("WINCTRL", $"WEN{n / 2}")) != 0)
            {
                Shoot(n ^ 1);                       // a window starts both
            }
        }

        // -- outputs, as last signalled ------------------------------------------

        private void SetComp(int n, bool level)
        {
            if(compSig[n] == level) return;
            compSig[n] = level;
            EventOut("COMP", n, level);
        }

        private void SetWin(int w, bool level)
        {
            if(winSig[w] == level) return;
            winSig[w] = level;
            EventOut("WIN", w, level);
        }

        private void SetCmp(int n, bool level)
        {
            var v = level ? 1 : 0;
            if(cmpSig[n] == v) return;
            cmpSig[n] = v;
            DrivePad("CMP", n, v);
        }

        // -- hooks ----------------------------------------------------------------

        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal != "SOC" || index >= ncmp) return;
            var lvl = level ^ Bit("EVCTRL", $"INVEI{index}");
            var rose = lvl && !socLevel[index];
            socLevel[index] = lvl;
            if(Bit("EVCTRL", $"COMPEI{index}") && rose) Start(index);
        }

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            if(sideEffects) Update();
            uint v = 0;
            switch(r.Name)
            {
                case "STATUSA":
                    for(var n = 0; n < ncmp; n++) v |= state[n] ? 1u << n : 0;
                    for(var w = 0; w < ncmp / 2; w++)
                    {
                        if(wvalid[w]) v |= (uint)wstate[w] << (4 + 2 * w);
                    }
                    return v;
                case "STATUSB":
                    for(var n = 0; n < ncmp; n++) v |= ready[n] ? 1u << n : 0;
                    return v;
                case "SYNCBUSY":
                    return 0;
                case "COMPCTRL":
                    return idx < ncmp ? compctrl[idx] : 0;
                default:
                    return Get(r, idx);             // INTFLAG, as the update left it
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var enable = Mask("CTRLA", "ENABLE");
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & enable) != 0 && (oldValue & enable) == 0)
                    {
                        for(var n = 0; n < ncmp; n++)
                        {
                            if(CmpOn(n)) PowerUp(n);
                        }
                    }
                    else if(!On() && (oldValue & enable) != 0)
                    {
                        for(var n = 0; n < ncmp; n++) PowerDown(n);
                    }
                    break;
                case "CTRLB":
                    for(var n = 0; n < ncmp; n++)
                    {
                        if((written & we & (1u << n)) != 0) Start(n);
                    }
                    break;
                case "COMPCTRL":
                    if(idx < ncmp) CompctrlWrite(r, idx, written, we);
                    break;
            }
            Update();
            for(var n = 0; n < ncmp; n++) Outputs(n);
        }

        private void CompctrlWrite(Reg r, int n, uint written, uint we)
        {
            var old = compctrl[n];
            var en = Mask("COMPCTRL", "ENABLE");
            var wasOn = CmpOn(n);
            uint val;
            if((old & en) != 0)
            {
                // Locked: only ENABLE changes
                val = (old & ~en) | (((old & ~we) | (written & we)) & en);
            }
            else
            {
                val = ((old & ~we) | (written & we)) & r.Wmask;
            }
            compctrl[n] = val;
            Set(r, n, val);
            if(CmpOn(n) && !wasOn) PowerUp(n);
            else if(!CmpOn(n) && wasOn) PowerDown(n);
        }

        protected override void ResetHold()
        {
            for(var n = 0; n < MaxCmp; n++)
            {
                compctrl[n] = 0;
                state[n] = ready[n] = evaluated[n] = shot[n] = socLevel[n] = false;
                startTimer[n]?.Del();
                SetComp(n, false);
                SetCmp(n, false);
            }
            for(var w = 0; w < MaxCmp / 2; w++)
            {
                wvalid[w] = false;
                wstate[w] = 0;
                SetWin(w, false);
            }
        }

        private readonly int vddMv, ainDefaultMv, ncmp;
        private readonly bool observedSyncOutputHold;
        private readonly int[] ainMv = new int[Nain], ainPad = new int[Nain];
        private readonly uint[] compctrl = new uint[MaxCmp];
        private readonly bool[] state = new bool[MaxCmp], ready = new bool[MaxCmp],
            evaluated = new bool[MaxCmp], shot = new bool[MaxCmp], socLevel = new bool[MaxCmp],
            compSig = new bool[MaxCmp];
        private readonly int[] cmpSig = { -1, -1, -1, -1 };
        private readonly int[] wstate = new int[MaxCmp / 2];
        private readonly bool[] wvalid = new bool[MaxCmp / 2], winSig = new bool[MaxCmp / 2];
        private readonly VTimer[] startTimer = new VTimer[MaxCmp];
        private bool hooked;
    }
}
