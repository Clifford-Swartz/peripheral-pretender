//
// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
//
// TCC (U2213) for Renode: a port of pp-qemu's hw/timer/mchp_tcc.c, which
// follows DS60001638E chapter 31 (PIC32CM MC00): counting from GCLK_TCC
// through the prescaler, up or down, in the single-slope (NFRQ, MFRQ, NPWM)
// and dual-slope (DSCRITICAL, DSBOTTOM, DSBOTH, DSTOP) waveform modes, TOP
// from PER (CC0 in MFRQ), the overflow and compare-match flags, one-shot,
// the RETRIGGER/STOP/UPDATE/READSYNC commands, double buffering of PER and
// CCx (updated at the wrap, or at ZERO in dual slope), the waveform output
// state in STATUS.CMPx, and the events: OVF, TRG, CNT and MCx out;
// RETRIGGER, COUNTEV, START, INC, COUNT, DIR, STOP and DEC in. COUNT reads
// return the last synchronized value (READSYNC first).
//
// Behaviour the data sheet leaves open follows PIC32CM MC00 silicon
// (firmware/hello/tests/tccprobe.c):
//  - MCx is set on the tick the counter becomes CCx; NPWM never flags
//    CCx = 0, dual slope flags only on the up-count for 0 < CCx < TOP.
//  - STATUS.CMPx changes on the tick the counter leaves the value of the
//    event (one tick after the waveform event of the data sheet), and reads
//    0 until the first tick after a start and while stopped.
//  - The dual-slope direction (CTRLBSET.DIR) and the OVF at TOP or ZERO
//    change on the tick that leaves TOP or ZERO.
//  - A PERBUF or CCBUFx write keeps SYNCBUSY.PER or SYNCBUSY.CCx set until
//    the buffer is copied (UPDATE condition or command); with CTRLB.LUPD
//    set it stays set. PERBUF written in NFRQ/MFRQ or when counting down in
//    PWM goes to PER at once (DS 31.6.2.6).
//  - STOP clears COUNT (TOP when counting down). STATUS.CMPx keeps its
//    state, but with PRESCALER DIV1 reads 0 from 5-10 GCLK_TCC cycles after
//    the command; one-shot stops with STATUS.CMPx cleared.
//  - CNT (EVCTRL.CNTSEL): START at the first tick after a start (single
//    slope only) and at each new cycle; END at each cycle end; BETWEEN at
//    each cycle end but the last (one-shot); BOUNDARY at the first tick and
//    at a stop.
//  - With EVACT0 COUNTEV or INC the prescaled clock never moves the
//    counter, whatever TCEI0 says. INC counts up from COUNT without the TOP
//    wrap when CTRLB.DIR is set, except that from ZERO it loads TOP. The
//    EV1 STOP action sets STATUS.STOP. The start's CNT comes at once in
//    NFRQ, MFRQ and NPWM counting down.
// The waveform outputs drive the pads muxed to them (PP_Port), and the
// counter only stops coasting over output changes while a pad selects one.
// Each output goes through the waveform extension as on a PIC32CM MC00
// (tccprobe2.c, tccprobe3.c): the output matrix (WEXCTRL.OTMX) routes the
// channels' STATUS.CMPx to the outputs; dead time (DTIENx) turns slice x
// into WO[x], the low side, and WO[x + outputs/2], the inverted high side,
// each rising DTLS or DTHS GCLK_TCC cycles after its edge, both off before
// the first tick; SWAPx exchanges the slice's outputs; PATT forces outputs
// (PATTBUF copied at an update); DRVCTRL.INVENx inverts last. A STOP
// command or the end of a one-shot puts each output in its non-recoverable
// state (DS 31.6.2.4): NRVx when DRVCTRL.NREx is set, else floating
// (silicon: the pads stop being driven); the EV1 STOP action (pause) keeps
// the outputs. DSCRITICAL sets channel x (x < channels/2) on CCx counting
// up and clears it on CC(x + channels/2) counting down; the other channels
// count as DSBOTTOM. RAMP2 enables even channels in cycle A and odd ones in
// cycle B; RAMP2A drives WO[0] and WO[1] from CC0; RAMP2C counts cycle A to
// CC0 and cycle B to PER, WO[0] high in cycle A until CC2. STATUS.IDX is
// the cycle. Dithering (CTRLA.RESOLUTION) adds the extra ticks of PER and
// CCx the data sheet's algorithm gives, cycle by cycle. The units an
// instance lacks (@channels, @outputs, @features: the ATDF parameters
// CC_NUM, OW_NUM, DTI, SWAP, OTMX, PG, DITHERING; @counterBits: SIZE) keep
// their bits at zero, as on silicon. WAVE and PATT synchronize for 4
// GCLK_TCC cycles, and silicon drops a write made meanwhile.
//
// Faults as on a PIC32CM MC00 (tccprobe8.c, tccprobe9.c). Recoverable
// fault A (B) takes the MC0 (MC1) event input, which needs EVCTRL.MCEIx as
// well as FCTRLx.SRC, through the FILTERVAL filter (and 2 cycles); QUAL
// ignores it while channel 0's (1's) waveform is low, and BLANK for
// BLANKVAL GCLK_TCC cycles from the selected waveform edge or from each
// cycle start (not the first one after the enable). While it acts, the
// channel's waveform is clamped low ahead of the output matrix (STATUS.CMPx
// still shows it), to the end of the cycle with KEEP; RESTART retriggers
// the counter, HALT holds it (SW: until software clears STATUS.FAULTx),
// CAPTURE CAPT captures COUNT into a CPTENx channel. A non-recoverable
// fault (EV0/EV1 FAULT action through DRVCTRL.FILTERVALn, or FCTRLx.HALT =
// NR) holds the counter and puts the outputs in the non-recoverable state
// until software clears its STATUS.FAULTx with the input gone; counting
// then goes on from where it stopped. STATUS reads are immediate (silicon:
// 5-8 GCLK_TCC cycles late).
//
// Capture and circular buffers as on a PIC32CM MC00 (tccprobe10.c to
// tccprobe12.c). A CPTENx channel captures COUNT on the rising edge of its
// MCx event (EVCTRL.MCEIx); EV1's PPW (PWP) action captures the period into
// CC0 (CC1) and restarts the counter on the rising edge (falling with
// TCINV1), and the pulse width into CC1 (CC0) on the other. Each capture
// channel is a FIFO: CCx (INTFLAG.MCx), then CCBUFx (STATUS.CCBUFVx), then
// INTFLAG.ERR and the capture is lost; reading CCx clears MCx and moves
// CCBUFx up 2 GCLK_TCC cycles later. In dual slope with TOP below MAX/2 the
// capture's MSB is set on the down ramp. Buffers are not copied at the
// enable, only at update conditions and commands. With circular buffering
// (WAVE.CIPEREN, CICCENx) each update swaps the register and its buffer:
// every cycle in single slope (RAMP2: cycle A takes one value, B the
// other), at TOP and ZERO for CCx and at ZERO for PER in DSBOTH; the valid
// flag clears at the first update, in RAMP2 and DSBOTH at the first that
// starts cycle A (ZERO). PER and CCx writes reach their buffers too, and
// reads show the buffer while it is valid or circular.
//
// DMA requests (PP_Dmac): OVF pulses DMAC_ID_OVF at each update condition
// and retrigger, MCx pulses DMAC_ID_MCx at each compare match, or for a
// capture channel each time CCx takes a capture. While the DMAC says a
// channel waits for one, the counter steps through every such event.
//
// Counting is event driven on virtual time, as in pp-qemu: the timer fires
// at the next tick that can change something and jumps over the rest. Tick
// instants are exact: t_base plus t_frac (2^-32 ns) is the instant of the
// tick last counted. GCLK_TCC's period comes from PP_Gclk; a change is
// counted at the old rate up to the moment PP_Gclk tells (or the TCC finds
// it at an access), then at the new one.
//
// Not modelled, as in pp-qemu: the ALTFAULT source, fault capture modes but
// CAPT, the STAMP event action, the debug and update faults (DFS, UFS),
// CTRLBSET.IDXCMD, CTRLA.DMAOS and the circular buffers' DMA rules, sleep.
// Not on Renode: pp-qemu's log messages (LOG_UNIMP for those, LOG_GUEST_ERROR
// for a WAVE/PATT write dropped while synchronizing) and trace events, the
// CCL's taps of WO[0..2], and migration.
//

using System;
using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Tcc : PP_RegBlock
    {
        public PP_Tcc(IMachine machine, string table, long size = 0x400,
            int gclkChannel = -1, int counterBits = 0, int channels = 0, int outputs = 0,
            string features = "", bool bufferCommandWait = false,
            int observedMissingRegisterPacId = -1)
            : base(machine, table, size, gclkChannel)
        {
            this.counterBits = counterBits;
            this.channels = channels;
            this.outputs = outputs;
            this.bufferCommandWait = bufferCommandWait;
            this.observedMissingRegisterPacId = observedMissingRegisterPacId;
            foreach(var f in features.Split(new[] { ',' }, StringSplitOptions.RemoveEmptyEntries))
            {
                switch(f.Trim())
                {
                    case "DTI": feat |= FeatDti; break;
                    case "SWAP": feat |= FeatSwap; break;
                    case "OTMX": feat |= FeatOtmx; break;
                    case "PG": feat |= FeatPg; break;
                    case "DITHERING": feat |= FeatDithering; break;
                }
            }
            OlderNames();       // samdc: the SAM D21/DA1/R21/HA1/D11 TCC
            BindTable();
            if(bufferCommandWait)
            {
                Find("CTRLBSET").Rdz &= ~mCmd;
                Find("CTRLBCLR").Rdz &= ~mCmd;
            }
            timer = new VTimer(this, "tcc", at => { Fired(at); Sync(); });
            dtiTimer = new VTimer(this, "tcc-dti", at => { Fired(at); UpdateWo(); });
            faultTimer = new VTimer(this, "tcc-fault", OnFaultTimer);
            captTimer = new VTimer(this, "tcc-capture", OnCaptureTimer);
            ResetHold();        // the base class's constructor ran it too early
        }

        // Exact C0 holdouts cover native WEXCTRL/PATT accesses only. Internal
        // waveform reads and other access widths keep the generic behavior.
        private bool MissingRegisterAccess(long offset, int size)
        {
            return observedMissingRegisterPacId >= 0 &&
                ((offset == aWexctrl && size == 4 && (feat & (FeatOtmx | FeatDti)) == 0) ||
                 (offset == aPatt && size == 2 && (feat & FeatPg) == 0));
        }

        protected override bool AllowBusRead(long offset, int size)
        {
            if(!MissingRegisterAccess(offset, size)) return base.AllowBusRead(offset, size);
            Peer<PP_Pac>("pac")?.PeripheralError(observedMissingRegisterPacId);
            return false;
        }

        protected override bool AllowBusWrite(long offset, int size, uint value)
        {
            if(!MissingRegisterAccess(offset, size)) return base.AllowBusWrite(offset, size, value);
            Peer<PP_Pac>("pac")?.PeripheralError(observedMissingRegisterPacId);
            return false;
        }

        // The event inputs (EVSYS users TCCn_EV_0/1 and TCCn_MC_x)
        protected override void OnEventIn(string signal, int index, bool level)
        {
            if(signal == "EV" && index >= 0 && index < 2) SetEvent(index, level);
            else if(signal == "MC" && index >= 0 && index < MaxChannels) SetMcEvent(index, level);
        }

        // A DMAC channel waits for (or no longer for) DMAC_ID_OVF or _MCx
        protected override void OnDmaWanted(string param, bool wanted)
        {
            if(param == "DMAC_ID_OVF")
            {
                SetDmaWanted(0, wanted);
            }
            else if(param.StartsWith("DMAC_ID_MC", StringComparison.Ordinal) &&
                    int.TryParse(param.Substring(10), out var x) && x >= 0 && x < MaxChannels)
            {
                SetDmaWanted(1 + x, wanted);
            }
        }

        private const int MaxChannels = 4;      // MCHP_TCC_CHANNELS
        private const int MaxOutputs = 8;
        private const int MaxSteps = 64;
        private const int Slices = 4;
        private const ulong WsyncCycles = 4;    // GCLK_TCC cycles a WAVE/PATT write
        private const ulong Never = ulong.MaxValue;
        private const uint Ramp1 = 0, Ramp2A = 1, Ramp2 = 2, Ramp2C = 3;
        // MCHP_TCC_FEAT_*: the optional units of an instance
        private const uint FeatDti = 1u << 0, FeatSwap = 1u << 1, FeatOtmx = 1u << 2,
            FeatPg = 1u << 3, FeatDithering = 1u << 4;
        private static readonly ulong[] Prescale = { 1, 2, 4, 8, 16, 64, 256, 1024 };

        // -- registers ---------------------------------------------------------

        private uint R(int offset, int size) => Peek(offset, size);

        private void W(int offset, int size, uint v) => Poke(offset, size, v);

        private void ModReg(int offset, int size, uint clear, uint set) =>
            W(offset, size, (R(offset, size) & ~clear) | set);

        private static uint Fx(uint v, uint mask) => mask == 0 ? 0 : (v & mask) >> (int)Ctz(mask);

        private static uint Bit(int n) => 1u << n;

        // MAKE_64BIT_MASK(0, @len) for @len <= 32
        private static uint LowMask(int len) => (uint)((1UL << len) - 1);

        private static uint Extract(uint v, int shift, int len) => (v >> shift) & LowMask(len);

        private static uint Deposit(uint v, int shift, int len, uint f)
        {
            var m = LowMask(len) << shift;
            return (v & ~m) | ((f << shift) & m);
        }

        private int Off(string name) => Find(name).Offset;

        // A register an instance may lack, at its U2213 offset (pp-qemu's
        // model works by those offsets, where an absent register reads 0):
        // the PIC32CM SG00/GC00's TCC 03610 has no WEXCTRL, PATT or PATTBUF
        // (no output matrix, dead time or pattern generation)
        private int OffOr(string name, int u2213) => Find(name)?.Offset ?? u2213;

        // samdc: the SAM D21's TCC (the same U2213 at its older version)
        // names the buffers PATTB, WAVEB, PERB, CCB, their flags PATTBV,
        // WAVEBV, PERBV, CCBVx and FCTRLx.BLANK value 0 NONE. pp-qemu's model
        // works by offset and the merged per-IP masks, where these are
        // PATTBUF, PERBUF, CCBUF at the same offsets and bits: rename them
        private void OlderNames()
        {
            foreach(var pair in new[] { new[] { "PATTB", "PATTBUF" }, new[] { "WAVEB", "WAVEBUF" },
                                        new[] { "PERB", "PERBUF" }, new[] { "CCB", "CCBUF" } })
            {
                var r = Find(pair[0]);
                if(r != null && Find(pair[1]) == null) r.Name = pair[1];
            }
            var status = Find("STATUS");
            if(status != null)
            {
                foreach(var name in new System.Collections.Generic.List<string>(status.Fields.Keys))
                {
                    var m = System.Text.RegularExpressions.Regex.Match(name, @"^(PATT|WAVE|PER|CC)BV(\d*)$");
                    var newer = m.Groups[1].Value + "BUFV" + m.Groups[2].Value;
                    if(m.Success && !status.Fields.ContainsKey(newer))
                    {
                        status.Fields[newer] = status.Fields[name];
                    }
                }
            }
            foreach(var reg in new[] { "FCTRLA", "FCTRLB" })
            {
                var r = Find(reg);
                if(r != null && r.Values.TryGetValue("BLANK.NONE", out var v) &&
                   !r.Values.ContainsKey("BLANK.START"))
                {
                    r.Values["BLANK.START"] = v;
                }
            }
        }

        private static int Shift(uint mask) => (int)Ctz(mask);

        // The offsets, fields and named values the model uses, from the table
        private void BindTable()
        {
            aCtrla = Off("CTRLA");
            aCtrlbset = Off("CTRLBSET");
            aFctrla = Off("FCTRLA");
            aFctrlb = Off("FCTRLB");
            aWexctrl = OffOr("WEXCTRL", 0x14);
            aDrvctrl = Off("DRVCTRL");
            aEvctrl = Off("EVCTRL");
            aIntflag = Off("INTFLAG");
            aStatus = Off("STATUS");
            aCount = Off("COUNT");
            aPatt = OffOr("PATT", 0x38);
            aWave = Off("WAVE");
            aPer = Off("PER");
            aCc = Off("CC");
            aPattbuf = OffOr("PATTBUF", 0x64);
            aPerbuf = Off("PERBUF");
            aCcbuf = Off("CCBUF");

            mSwrst = Mask("CTRLA", "SWRST");
            mEnable = Mask("CTRLA", "ENABLE");
            mResolution = Mask("CTRLA", "RESOLUTION");
            mPrescaler = Mask("CTRLA", "PRESCALER");
            cpten0Shift = Shift(Mask("CTRLA", "CPTEN0"));

            mDir = Mask("CTRLBSET", "DIR");
            dirShift = Shift(mDir);
            mLupd = Mask("CTRLBSET", "LUPD");
            mOneshot = Mask("CTRLBSET", "ONESHOT");
            mCmd = Mask("CTRLBSET", "CMD");
            cmdRetrigger = EnumOf("CTRLBSET", "CMD", "RETRIGGER");
            cmdStop = EnumOf("CTRLBSET", "CMD", "STOP");
            cmdUpdate = EnumOf("CTRLBSET", "CMD", "UPDATE");
            cmdReadsync = EnumOf("CTRLBSET", "CMD", "READSYNC");

            syncPer = Mask("SYNCBUSY", "PER");
            syncCc0 = Mask("SYNCBUSY", "CC0");
            syncWave = Mask("SYNCBUSY", "WAVE");
            syncPatt = Mask("SYNCBUSY", "PATT");

            // FCTRLB has FCTRLA's layout
            fSrc = Mask("FCTRLA", "SRC");
            fKeep = Mask("FCTRLA", "KEEP");
            fQual = Mask("FCTRLA", "QUAL");
            fBlank = Mask("FCTRLA", "BLANK");
            fRestart = Mask("FCTRLA", "RESTART");
            fHalt = Mask("FCTRLA", "HALT");
            fChsel = Mask("FCTRLA", "CHSEL");
            fCapture = Mask("FCTRLA", "CAPTURE");
            fBlankpresc = Mask("FCTRLA", "BLANKPRESC");
            fBlankval = Mask("FCTRLA", "BLANKVAL");
            fFilterval = Mask("FCTRLA", "FILTERVAL");
            srcEnable = EnumOf("FCTRLA", "SRC", "ENABLE");
            srcInvert = EnumOf("FCTRLA", "SRC", "INVERT");
            haltHw = EnumOf("FCTRLA", "HALT", "HW");
            haltSw = EnumOf("FCTRLA", "HALT", "SW");
            haltNr = EnumOf("FCTRLA", "HALT", "NR");
            blankStart = (int)EnumOf("FCTRLA", "BLANK", "START");
            blankRise = (int)EnumOf("FCTRLA", "BLANK", "RISE");
            blankFall = (int)EnumOf("FCTRLA", "BLANK", "FALL");
            blankBoth = (int)EnumOf("FCTRLA", "BLANK", "BOTH");
            captDisable = EnumOf("FCTRLA", "CAPTURE", "DISABLE");
            captCapt = EnumOf("FCTRLA", "CAPTURE", "CAPT");

            mOtmx = Mask("WEXCTRL", "OTMX");
            dtien0Shift = Shift(Mask("WEXCTRL", "DTIEN0"));
            mDtls = Mask("WEXCTRL", "DTLS");
            mDths = Mask("WEXCTRL", "DTHS");

            filterval0Shift = Shift(Mask("DRVCTRL", "FILTERVAL0"));

            mEvact0 = Mask("EVCTRL", "EVACT0");
            mEvact1 = Mask("EVCTRL", "EVACT1");
            mCntsel = Mask("EVCTRL", "CNTSEL");
            mOvfeo = Mask("EVCTRL", "OVFEO");
            mTrgeo = Mask("EVCTRL", "TRGEO");
            mCnteo = Mask("EVCTRL", "CNTEO");
            mTcinv0 = Mask("EVCTRL", "TCINV0");
            mTcei0 = Mask("EVCTRL", "TCEI0");
            mMcei0 = Mask("EVCTRL", "MCEI0");
            mMceo0 = Mask("EVCTRL", "MCEO0");
            ev0Retrigger = EnumOf("EVCTRL", "EVACT0", "RETRIGGER");
            ev0Countev = EnumOf("EVCTRL", "EVACT0", "COUNTEV");
            ev0Start = EnumOf("EVCTRL", "EVACT0", "START");
            ev0Inc = EnumOf("EVCTRL", "EVACT0", "INC");
            ev0Count = EnumOf("EVCTRL", "EVACT0", "COUNT");
            ev0Fault = EnumOf("EVCTRL", "EVACT0", "FAULT");
            ev1Retrigger = EnumOf("EVCTRL", "EVACT1", "RETRIGGER");
            ev1Dir = EnumOf("EVCTRL", "EVACT1", "DIR");
            ev1Stop = EnumOf("EVCTRL", "EVACT1", "STOP");
            ev1Dec = EnumOf("EVCTRL", "EVACT1", "DEC");
            ev1Ppw = EnumOf("EVCTRL", "EVACT1", "PPW");
            ev1Pwp = EnumOf("EVCTRL", "EVACT1", "PWP");
            ev1Fault = EnumOf("EVCTRL", "EVACT1", "FAULT");
            cntStart = EnumOf("EVCTRL", "CNTSEL", "START");
            cntEnd = EnumOf("EVCTRL", "CNTSEL", "END");
            cntBoundary = EnumOf("EVCTRL", "CNTSEL", "BOUNDARY");

            iOvf = Mask("INTFLAG", "OVF");
            iTrg = Mask("INTFLAG", "TRG");
            iCnt = Mask("INTFLAG", "CNT");
            iErr = Mask("INTFLAG", "ERR");
            iFaulta = Mask("INTFLAG", "FAULTA");
            iFault0 = Mask("INTFLAG", "FAULT0");
            iMc0 = Mask("INTFLAG", "MC0");

            sStop = Mask("STATUS", "STOP");
            sIdx = Mask("STATUS", "IDX");
            sPattbufv = Mask("STATUS", "PATTBUFV");
            sPerbufv = Mask("STATUS", "PERBUFV");
            sFaultain = Mask("STATUS", "FAULTAIN");
            sFaultbin = Mask("STATUS", "FAULTBIN");
            sFault0in = Mask("STATUS", "FAULT0IN");
            sFault1in = Mask("STATUS", "FAULT1IN");
            sFaulta = Mask("STATUS", "FAULTA");
            sFault0 = Mask("STATUS", "FAULT0");
            sCcbufv0 = Mask("STATUS", "CCBUFV0");
            cmp0Shift = Shift(Mask("STATUS", "CMP0"));

            mWavegen = Mask("WAVE", "WAVEGEN");
            mRamp = Mask("WAVE", "RAMP");
            ciperenShift = Shift(Mask("WAVE", "CIPEREN"));
            ciccen0Shift = Shift(Mask("WAVE", "CICCEN0"));
            pol0Shift = Shift(Mask("WAVE", "POL0"));
            swap0Shift = Shift(Mask("WAVE", "SWAP0"));
            wNfrq = EnumOf("WAVE", "WAVEGEN", "NFRQ");
            wMfrq = EnumOf("WAVE", "WAVEGEN", "MFRQ");
            wNpwm = EnumOf("WAVE", "WAVEGEN", "NPWM");
            wDscritical = EnumOf("WAVE", "WAVEGEN", "DSCRITICAL");
            wDsboth = EnumOf("WAVE", "WAVEGEN", "DSBOTH");
            wDstop = EnumOf("WAVE", "WAVEGEN", "DSTOP");
        }

        // -- virtual time --------------------------------------------------------

        // Virtual time now; in a timer's handler at least its instant (QEMU's
        // clock in a timer callback), and never earlier than before
        private long Now()
        {
            var n = NowNs();
            if(n < nowFloor) n = nowFloor;
            nowFloor = n;
            return n;
        }

        private void Fired(long at)
        {
            if(at > nowFloor) nowFloor = at;
        }

        // -- the counter's geometry ----------------------------------------------

        // Low bits of COUNT, PER and CCx that dithering takes (DITHERCY)
        private int DithBits()
        {
            var res = Fx(R(aCtrla, 4), mResolution);
            return res != 0 ? (int)res + 3 : 0;
        }

        private uint Max()
        {
            var bits = counterBits != 0 ? counterBits : 32;
            return LowMask(bits - DithBits());
        }

        private uint Ramp() => Fx(R(aWave, 4), mRamp) & 3;

        // The extra tick of cycle @cycle for @dithercy (DS 34.6.3.3)
        private static uint DithExtra(int bits, uint dithercy, uint cycle)
        {
            var mask = LowMask(bits);
            return ((cycle * dithercy) & mask) + dithercy > mask ? 1u : 0u;
        }

        // PER or CCx as the counter uses it this cycle
        private uint TccValue(uint raw)
        {
            var bits = DithBits();
            if(bits == 0) return raw & Max();
            return ((raw >> bits) & Max()) + DithExtra(bits, raw & LowMask(bits), dithCycle);
        }

        private bool Enabled() => (R(aCtrla, 4) & mEnable) != 0;

        private bool Ds() => wavegen >= wDscritical;

        // The direction the clock counts in now
        private bool CountingDown() => Ds() ? down : dir;

        private void Refresh()
        {
            wavegen = Fx(R(aWave, 4), mWavegen);
            dir = (R(aCtrlbset, 1) & mDir) != 0;
            for(var ch = 0; ch < MaxChannels; ch++) cc[ch] = TccValue(R(aCc + 4 * ch, 4));
            top = wavegen == wMfrq ? cc[0] : TccValue(R(aPer, 4));
            // RAMP2C: cycle A counts to CC0, cycle B to PER
            if(wavegen == wNpwm && Ramp() == Ramp2C && !rampIdx) top = cc[0];
        }

        private uint Evact(int n)
        {
            var ev = R(aEvctrl, 4);
            return n != 0 ? Fx(ev, mEvact1) : Fx(ev, mEvact0);
        }

        private bool EvEnabled(int n) => (R(aEvctrl, 4) & (mTcei0 << n)) != 0;

        // The event input level after TCINVn
        private bool EvActive(int n) => evLevel[n] ^ ((R(aEvctrl, 4) & (mTcinv0 << n)) != 0);

        // The prescaled clock moves the counter (not events)
        private bool ClockCounts()
        {
            if(!running || halted || !Hz()) return false;
            var a = Evact(0);
            if(a == ev0Countev || a == ev0Inc) return false;    // events are the clock (silicon)
            if(a == ev0Count) return EvEnabled(0) && EvActive(0);
            return true;
        }

        private ulong Prescaler() => Prescale[Fx(R(aCtrla, 4), mPrescaler)];

        // -- GCLK_TCC ----------------------------------------------------------

        private ulong Period()
        {
            CheckClock();
            return period;
        }

        protected override void OnClockChange() => CheckClock();

        private bool Hz() => Period() != 0;

        // QEMU's clock_ticks_to_ns() of GCLK_TCC
        private long TicksToNs(ulong n)
        {
            var v = ((UInt128)Period() * n) >> 32;
            return v > long.MaxValue ? long.MaxValue : (long)(ulong)v;
        }

        // A GCLK_TCC change (told by PP_Gclk, or found at an access): pp-qemu's
        // ClockPreUpdate at the old rate, then ClockUpdate at the new one
        private void CheckClock()
        {
            var p = GclkPeriod();
            if(p == period || inClockCheck) return;
            inClockCheck = true;
            try
            {
                var now = Now();
                if(period != 0)
                {
                    // Count at the old rate up to now, the ticks since the
                    // last event included
                    Advance(now);
                    Jump(Ticks(now));
                }
                else
                {
                    BaseSet(now);       // stopped (standby): no ticks
                }
                period = p;
                Advance(now);           // reschedule at the new rate
            }
            finally
            {
                inClockCheck = false;
            }
        }

        // -- exact tick instants -------------------------------------------------

        // Tick instants are kept exact: t_base plus t_frac (2^-32 ns) is the
        // instant of the tick last counted, and the instant @n ticks on is
        // t_base + t_frac + @n * prescaler * the GCLK period. Rounding each
        // one to whole nanoseconds would lose up to a nanosecond per event.
        private void TickAt(ulong n, out long ns, out uint frac)
        {
            var total = (UInt128)Period() * (n * Prescaler()) + tFrac;
            frac = (uint)(total & 0xFFFFFFFF);
            ns = tBase + (long)(ulong)(total >> 32);
        }

        // t_base onto the instant of tick @n after it
        private void BaseTick(ulong n) => TickAt(n, out tBase, out tFrac);

        // t_base at @now, a whole nanosecond
        private void BaseSet(long now)
        {
            tBase = now;
            tFrac = 0;
        }

        // Whole counter ticks between t_base and @now
        private ulong Ticks(long now)
        {
            if(!ClockCounts() || now <= tBase) return 0;
            var d = ((UInt128)(ulong)(now - tBase) << 32) - tFrac;
            return (ulong)(d / Period()) / Prescaler();
        }

        // A time by which tick @n after t_base has happened
        private long TickTime(ulong n)
        {
            if(n == 0) return tBase;
            TickAt(n, out var ns, out var frac);
            return ns + (frac != 0 ? 1 : 0);
        }

        // -- counter position ----------------------------------------------------

        // Dual slope: the phase in a period of 2 * TOP ticks (0..TOP counting
        // up, then down), after first coming down from above TOP (@excess ticks)
        private ulong DsPhase(out ulong excess)
        {
            ulong t = top;
            excess = 0;
            if(count > t)
            {
                excess = count - t;
                return t;
            }
            return down && count != 0 ? 2 * t - count : count;
        }

        // The value @k ticks after t_base, and whether the last tick went down
        private uint After(ulong k, out bool dn)
        {
            ulong t = top, c = count, excess, per, p;
            dn = CountingDown();
            if(k == 0)
            {
                dn = down;
                return (uint)c;
            }
            if(!Ds())
            {
                per = t + 1;
                if(dn) return (uint)(k <= c ? c - k : t - (k - c - 1) % per);
                if(c <= t) return (uint)((c + k) % per);
                var wrap = (ulong)Max() - c + 1;
                return (uint)(k < wrap ? c + k : (k - wrap) % per);
            }
            if(t == 0)
            {
                dn = false;
                return 0;
            }
            p = DsPhase(out excess);
            if(k <= excess)
            {
                dn = true;
                return (uint)(c - k);
            }
            per = 2 * t;
            p = (p + k - excess) % per;
            dn = p == 0 || p > t;
            return (uint)(p <= t ? p : per - p);
        }

        // Ticks from t_base until the counter becomes @v, or Never
        private ulong TicksTo(uint v)
        {
            ulong t = top, c = count, max = Max();
            ulong excess, p0, per, best = Never;
            if(!Ds())
            {
                per = t + 1;
                if(CountingDown())
                {
                    if(v < c) return c - v;
                    return v <= t ? c + 1 + t - v : Never;
                }
                if(c <= t) return v <= t ? (v + per - c - 1) % per + 1 : Never;
                if(v > c) return v <= max ? v - c : Never;
                return v <= t ? max - c + 1 + v : Never;
            }
            if(t == 0) return v == 0 ? 1 : Never;
            p0 = DsPhase(out excess);
            if(v > t) return excess != 0 && v < c ? c - v : Never;
            if(excess != 0 && v == t) return excess;
            per = 2 * t;
            for(var i = 0; i < 2; i++)
            {
                ulong tp = i != 0 ? per - v : v, d;
                if(i != 0 && (v == 0 || v == t)) break;
                d = (tp + per - p0) % per;
                best = Math.Min(best, excess + (d != 0 ? d : per));
            }
            return best;
        }

        // Ticks until the counter leaves @v (the tick after it becomes @v)
        private ulong TicksToLeave(uint v)
        {
            if(count == v) return 1;
            var n = TicksTo(v);
            return n == Never ? Never : n + 1;
        }

        // The next tick that can set a flag or change an output
        private ulong Next()
        {
            var n = Never;
            for(var i = 0; i < 2 + MaxChannels; i++)
            {
                var v = i == 0 ? 0 : i == 1 ? top : cc[i - 2];
                n = Math.Min(n, TicksTo(v));
                n = Math.Min(n, TicksToLeave(v));
            }
            return n;
        }

        // -- ticks ---------------------------------------------------------------

        // Whether a tick onto @b from @a sets MCx for compare value @c
        private bool Match(uint a, uint b, uint c)
        {
            if(b != c) return false;
            if(Ds()) return b > a && c > 0 && c < top;
            return !(wavegen == wNpwm && c == 0);
        }

        // Whether MCx can ever be set in the current geometry
        private bool MatchPossible(uint c)
        {
            if(Ds()) return c > 0 && c < top;
            return c <= Math.Max(top, count) && !(wavegen == wNpwm && c == 0);
        }

        // Circular buffering: bit 0 PER (WAVE.CIPEREN), bits 1-4 CC0-3 (CICCENx)
        private uint Circular()
        {
            var w = R(aWave, 4);
            return Extract(w, ciperenShift, 1) | Extract(w, ciccen0Shift, 4) << 1;
        }

        // Channels in capture mode (CTRLA.CPTENx): their CCBUFx is the FIFO
        private uint CaptureChannels() => Extract(R(aCtrla, 4), cpten0Shift, MaxChannels);

        // An update: the valid buffers go into PER, CCx and PATT; circular ones
        // swap with their register. At @atTop (DSBOTH) only circular CCx swap.
        // A circular valid flag stays at @atTop and at the start of RAMP2's
        // cycle B
        private void UpdateCycle(bool atTop)
        {
            uint circ = Circular(), status = R(aStatus, 4), capt = CaptureChannels();
            var keep = atTop || (wavegen == wNpwm && Ramp() != Ramp1 && rampIdx);
            for(var r = 0; r <= MaxChannels; r++)
            {
                var reg = r != 0 ? aCc + 4 * (r - 1) : aPer;
                var buf = r != 0 ? aCcbuf + 4 * (r - 1) : aPerbuf;
                var valid = r != 0 ? sCcbufv0 << (r - 1) : sPerbufv;
                var busy = r != 0 ? syncCc0 << (r - 1) : syncPer;
                var c = (circ & Bit(r)) != 0;
                if((r != 0 && (capt & Bit(r - 1)) != 0) || (atTop && (r == 0 || !c))) continue;
                if(c)
                {
                    var a = R(reg, 4);
                    W(reg, 4, R(buf, 4));
                    W(buf, 4, a);
                }
                else if((status & valid) != 0)
                {
                    W(reg, 4, R(buf, 4));
                }
                if(!(c && keep))
                {
                    ModReg(aStatus, 4, valid, 0);
                    bufBusy &= ~busy;
                }
            }
            if(!atTop && (status & sPattbufv) != 0)
            {
                W(aPatt, 2, R(aPattbuf, 2));
                ModReg(aStatus, 4, sPattbufv, 0);
            }
            if(bufBusy == 0 && pendingBufferCommand != 0)
            {
                var command = pendingBufferCommand;
                pendingBufferCommand = 0;
                ModReg(aCtrlbset, 1, mCmd, 0);
                Command(command);
            }
            Refresh();
        }

        // Copy the valid buffers into PER/CCx (UPDATE command, retrigger)
        private void UpdateBuffers() => UpdateCycle(false);

        private void Flag(uint flags)
        {
            var ev = R(aEvctrl, 4);
            if((flags & iOvf) != 0 && (ev & mOvfeo) != 0) EventPulse("OVF", 0);
            if((flags & iTrg) != 0 && (ev & mTrgeo) != 0) EventPulse("TRG", 0);
            if((flags & iCnt) != 0 && (ev & mCnteo) != 0) EventPulse("CNT", 0);
            for(var ch = 0; ch < MaxChannels; ch++)
            {
                if((flags & (iMc0 << ch)) != 0 && (ev & (mMceo0 << ch)) != 0) EventPulse("MC", ch);
            }
            ModReg(aIntflag, 4, 0, flags);
        }

        private uint Cntsel() => Fx(R(aEvctrl, 4), mCntsel);

        // CNT at a start (first tick), a new cycle, or a stop (silicon)
        private uint CntStart()
        {
            var sel = Cntsel();
            return sel == cntBoundary || (sel == cntStart && !Ds()) ? iCnt : 0;
        }

        // At the end of the last cycle (one-shot) only END: no new cycle starts
        private uint CntCycle(bool last)
        {
            var sel = Cntsel();
            if(sel == cntBoundary || (last && sel != cntEnd)) return 0;
            return iCnt;
        }

        private uint CntStop() => Cntsel() == cntBoundary ? iCnt : 0;

        // Silicon clears STATUS.CMPx this many GCLK_TCC cycles after a STOP
        private const ulong StopClear = 8;

        // Stop counting into the non-recoverable state; CMPx clear for one-shot
        private void Stop(bool oneshot)
        {
            frozenCmp = oneshot ? 0 : Cmp(tBase);
            nrState = true;
            cmpClearAt = long.MaxValue;
            if(!oneshot && Prescaler() == 1 && Hz())
            {
                cmpClearAt = Now() + TicksToNs(StopClear);
            }
            running = false;
            timer.Del();
            ModReg(aStatus, 4, 0, sStop);
            Flag(CntStop());
        }

        // Jump @k ticks without flags or output events (none can happen)
        private void Jump(ulong k)
        {
            if(k == 0) return;
            prev = After(k - 1, out _);
            count = After(k, out var dn);
            down = dn;
            moved = true;
            BaseTick(k);
        }

        // One tick, in the current direction or @forceDown when 0/1
        private void Tick(int forceDown)
        {
            uint a = count, b, flags = 0;
            bool dn, ovf, update, topUpdate = false;
            if(forceDown >= 0 && !Ds())
            {
                var save = dir;
                dir = forceDown != 0;
                b = After(1, out dn);
                dir = save;
            }
            else
            {
                b = After(1, out dn);
            }
            if(Ds())
            {
                var leaveTop = a == top && b < a;
                var leaveZero = a == 0 && b > a;
                // Not when leaving ZERO on the first tick after a start (silicon)
                leaveZero &= moved;
                ovf = (leaveTop && (wavegen == wDstop || wavegen == wDsboth)) ||
                      (leaveZero && wavegen != wDstop);
                update = leaveZero;
                // DSBOTH updates at TOP too for circular CCx (DS 34.6.3.2)
                topUpdate = leaveTop && wavegen == wDsboth && (Circular() & 0x1E) != 0;
            }
            else
            {
                ovf = dn ? a == 0 : b == 0 && (a == top || a == Max());
                update = ovf;
            }
            for(var ch = 0; ch < MaxChannels; ch++)
            {
                // A capture channel (CTRLA.CPTENx) flags captures, not matches
                if(Match(a, b, cc[ch]) && (CaptureChannels() & Bit(ch)) == 0)
                {
                    flags |= iMc0 << ch;
                    if((dmaWanted & Bit(1 + ch)) != 0) DmaPulse("DMAC_ID_MC" + ch);
                }
                if((wavegen == wNfrq || wavegen == wMfrq) && a == cc[ch]) toggle ^= Bit(ch);
            }
            prev = a;
            count = b;
            down = dn;
            moved = true;
            if(cntPending)
            {
                cntPending = false;
                flags |= CntStart();
            }
            if(update) flags |= CntCycle(ovf && (R(aCtrlbset, 1) & mOneshot) != 0);
            if(ovf) flags |= iOvf;
            Flag(flags);
            if(update && (dmaWanted & 1) != 0)
            {
                DmaPulse("DMAC_ID_OVF");        // the DMA request at each update
            }
            if(update)
            {
                if(wavegen == wNpwm && Ramp() != Ramp1)
                {
                    rampIdx = !rampIdx;
                    ModReg(aStatus, 4, sIdx, rampIdx ? sIdx : 0);
                }
                dithCycle++;
                Refresh();
                FaultCycle(tBase);
            }
            if((update || topUpdate) && (R(aCtrlbset, 1) & mLupd) == 0) UpdateCycle(topUpdate);
            if(ovf && (R(aCtrlbset, 1) & mOneshot) != 0) Stop(true);
            FaultEdges(tBase);
            if(woActive != 0) UpdateWo();
        }

        // -- the waveform outputs ------------------------------------------------

        // The waveform extension (DS 34.6.3.7) from STATUS.CMPx at @now: output
        // matrix, dead time, swap, pattern, then DRVCTRL.INVENx
        private uint Extend(uint cmp, long now)
        {
            var nch = channels != 0 ? channels : MaxChannels;
            int nout = outputs != 0 ? outputs : MaxOutputs, half = nout / 2;
            uint wex = R(aWexctrl, 4), wave = R(aWave, 4), patt = R(aPatt, 2);
            var next = long.MaxValue;
            uint o = 0;
            for(var x = 0; x < nout; x++)
            {
                int ch;
                switch(Fx(wex, mOtmx))
                {
                    case 0:
                        ch = x % nch;
                        break;
                    case 1:
                        ch = x % Math.Max(nch / 2, 1);
                        break;
                    case 2:
                        ch = 0;
                        break;
                    default:
                        ch = x != 0 ? 1 : 0;
                        break;
                }
                o |= Extract(cmp, ch, 1) << x;
            }
            for(var sl = 0; sl < Math.Min(Slices, half); sl++)
            {
                var inp = Extract(o, sl, 1) != 0;
                if(Extract(wex, dtien0Shift + sl, 1) == 0) continue;
                if(inp != (Extract(dtiIn, sl, 1) != 0))
                {
                    // An edge: both sides off for DTLS (rising) or DTHS cycles
                    dtiIn = Deposit(dtiIn, sl, 1, inp ? 1u : 0u);
                    dtiUntil[sl] = now + TicksToNs(inp ? Fx(wex, mDtls) : Fx(wex, mDths));
                }
                // Before the first tick both sides are off too (silicon)
                var dead = now < dtiUntil[sl] || (running && !moved);
                if(now < dtiUntil[sl]) next = Math.Min(next, dtiUntil[sl]);
                o = Deposit(o, sl, 1, !dead && inp ? 1u : 0u);
                o = Deposit(o, sl + half, 1, !dead && !inp ? 1u : 0u);
            }
            for(var sl = 0; sl < Math.Min(Slices, half); sl++)
            {
                if(Extract(wave, swap0Shift + sl, 1) != 0)
                {
                    uint a = Extract(o, sl, 1), b = Extract(o, sl + half, 1);
                    o = Deposit(o, sl, 1, b);
                    o = Deposit(o, sl + half, 1, a);
                }
            }
            o = (o & ~patt) | (Extract(patt, 8, 8) & patt);
            o ^= Extract(R(aDrvctrl, 4), 16, 8);
            if(next == long.MaxValue) dtiTimer.Del();
            else dtiTimer.Mod(next);
            return o & 0xFF;
        }

        // Drive the waveform outputs. A disabled TCC leaves its pads floating;
        // stopped into the non-recoverable state, output x drives NRVx if
        // DRVCTRL.NREx is set, else floats.
        private void UpdateWo()
        {
            var now = Now();
            var drv = R(aDrvctrl, 4);
            uint level = 0, hiz = 0xFF;
            if(Enabled())
            {
                // Recoverable faults clamp their channel ahead of the matrix
                level = Extend(Cmp(now) & ~(rfActive | rfKeep), now);
                hiz = 0;
                if(nrState)
                {
                    var nre = Extract(drv, 0, 8);
                    level = (level & ~nre) | (Extract(drv, 8, 8) & nre);
                    hiz = ~nre & 0xFF;
                }
            }
            for(var x = 0; x < MaxOutputs; x++)
            {
                if(Extract((hiz ^ woHiz) | (~hiz & (level ^ woLevel)), x, 1) != 0)
                {
                    DrivePad("WO", x, Extract(hiz, x, 1) != 0 ? PadHiz : (int)Extract(level, x, 1));
                }
            }
            woLevel = level;
            woHiz = hiz;
        }

        // A DMAC channel waits for (or no longer for) request bit @bit
        private void SetDmaWanted(int bit, bool level)
        {
            if((Extract(dmaWanted, bit, 1) != 0) != level)
            {
                Sync();
                dmaWanted = Deposit(dmaWanted, bit, 1, level ? 1u : 0u);
                Sync();
            }
        }

        // A pad is muxed to output WO[@x] (or no longer)
        protected override void OnPadActive(string group, int x, bool active)
        {
            if(group != "WO" || x < 0 || x >= MaxOutputs) return;
            var now = Now();
            woActive = Deposit(woActive, x, 1, active ? 1u : 0u);
            Advance(now);
            UpdateWo();
        }

        // Firing the timer changes nothing: every flag it would set is set,
        // and there is no one-shot, pending buffer, toggling output, event
        // output or waveform output on a pad
        private bool Quiet()
        {
            uint flags = R(aIntflag, 4), want = iOvf, ev = R(aEvctrl, 4);
            for(var ch = 0; ch < MaxChannels; ch++)
            {
                if(MatchPossible(cc[ch]) && (CaptureChannels() & Bit(ch)) == 0) want |= iMc0 << ch;
            }
            return (flags & want) == want && !cntPending && woActive == 0 &&
                   wavegen != wNfrq && wavegen != wMfrq &&
                   DithBits() == 0 && !(wavegen == wNpwm && Ramp() != 0) &&
                   R(aFctrla, 4) == 0 && R(aFctrlb, 4) == 0 &&
                   dmaWanted == 0 &&
                   (R(aCtrlbset, 1) & mOneshot) == 0 &&
                   (R(aStatus, 4) & (sPerbufv | (0xFu << Shift(sCcbufv0)))) == 0 &&
                   (ev & (mOvfeo | (0xFu << Shift(mMceo0)))) == 0;
        }

        // Bring the counter up to @now and schedule the next tick that matters
        private void Advance(long now)
        {
            for(var steps = 0; ClockCounts(); steps++)
            {
                if(Quiet() || steps >= MaxSteps)
                {
                    Jump(Ticks(now));
                    if(steps < MaxSteps) break;
                    // Flags that a long gap set at least once; then go on
                    ModReg(aIntflag, 4, 0, iOvf);
                    steps = 0;
                    continue;
                }
                var n = Next();
                if(n == Never)
                {
                    Jump(Ticks(now));
                    break;
                }
                if(TickTime(n) > now)
                {
                    timer.Mod(TickTime(n));
                    return;
                }
                Jump(n - 1);
                BaseTick(1);
                Tick(-1);
            }
            timer.Del();
        }

        private void Sync()
        {
            Advance(Now());
            if(woActive != 0) UpdateWo();
            UpdateIrq();
        }

        // -- starting, stopping, commands ------------------------------------------

        private uint StartValue() => !Ds() && dir ? top : 0;

        // The start's CNT flag: at once, or with the first tick in NPWM counting
        // up and in dual slope (silicon)
        private uint StartCnt()
        {
            cntPending = Ds() || (wavegen == wNpwm && !dir);
            return cntPending ? 0 : CntStart();
        }

        // Count on from COUNT; a retrigger (@update) is an update condition,
        // the enable and a START event are not (silicon: the buffers wait)
        private void Start(bool update)
        {
            var flags = StartCnt();
            ModReg(aStatus, 4, sStop, 0);
            if(update && (R(aCtrlbset, 1) & mLupd) == 0) UpdateBuffers();
            running = true;
            nrState = nrFault != 0;
            moved = false;
            down = dir;
            BaseSet(Now());
            dtiIn = 0;
            Array.Clear(dtiUntil, 0, dtiUntil.Length);
            rampIdx = false;
            dithCycle = 0;
            ModReg(aStatus, 4, sIdx, 0);
            Refresh();
            // NFRQ/MFRQ: a start on CCx is a match (silicon)
            for(var ch = 0; ch < MaxChannels; ch++)
            {
                if((wavegen == wNfrq || wavegen == wMfrq) && count == cc[ch]) flags |= iMc0 << ch;
            }
            Flag(flags);
        }

        private void Retrigger()
        {
            if(!running)
            {
                Start(true);            // resume from COUNT
                return;
            }
            // The waveform goes on to the first tick (silicon: no glitch)
            count = StartValue();
            down = dir;
            BaseSet(Now());
            if((R(aCtrlbset, 1) & mLupd) == 0) UpdateBuffers();
            Flag(iTrg);
            if((dmaWanted & 1) != 0) DmaPulse("DMAC_ID_OVF");     // a retrigger is an update
        }

        private void Command(uint cmd)
        {
            var now = Now();
            if(!Enabled()) return;      // commands need the TCC enabled
            Advance(now);
            if(cmd == cmdRetrigger)
            {
                Retrigger();
            }
            else if(cmd == cmdStop)
            {
                if(running)
                {
                    Jump(Ticks(now));
                    Stop(false);
                    count = StartValue();       // silicon: not kept
                }
            }
            else if(cmd == cmdUpdate)
            {
                UpdateBuffers();
            }
            else if(cmd == cmdReadsync)
            {
                W(aCount, 4, After(Ticks(now), out _) << DithBits());
            }
            // Other commands are not modelled (pp-qemu logs them)
        }

        // -- events in -------------------------------------------------------------

        // An event user is ready while the TCC is enabled
        private void UpdateBusy()
        {
            for(var n = 0; n < 2; n++) EventBusy("EV", n, !Enabled());
        }

        // -- capture ---------------------------------------------------------------

        // Silicon moves CCBUFx into a read CCx this many GCLK_TCC cycles later
        private const ulong RefillCycles = 2;

        // COUNT at @now as a capture: in dual slope with TOP below MAX/2 the MSB
        // says the down ramp (DS 34.6.2.7)
        private uint CaptureValue(long now)
        {
            var bits = counterBits != 0 ? counterBits : 24;
            var v = After(Ticks(now), out var dn) << DithBits();
            if(Ds() && top < (Max() >> 1) && dn) v |= Bit(bits - 1);
            return v;
        }

        // Capture channel @ch's FIFO takes @v: CCx, then CCBUFx, else ERR
        private void CapturePut(int ch, uint v)
        {
            if((R(aIntflag, 4) & (iMc0 << ch)) == 0 && refillAt[ch] == long.MaxValue)
            {
                W(aCc + 4 * ch, 4, v);
                Flag(iMc0 << ch);
                if((dmaWanted & Bit(1 + ch)) != 0) DmaPulse("DMAC_ID_MC" + ch);    // CCx holds data
            }
            else if((R(aStatus, 4) & (sCcbufv0 << ch)) == 0)
            {
                W(aCcbuf + 4 * ch, 4, v);
                ModReg(aStatus, 4, 0, sCcbufv0 << ch);
            }
            else
            {
                Flag(iErr);
            }
        }

        // Capture COUNT at @now into channel @ch if it is in capture mode
        private void Capture(int ch, long now)
        {
            var nch = channels != 0 ? channels : MaxChannels;
            if(ch < nch && (CaptureChannels() & Bit(ch)) != 0) CapturePut(ch, CaptureValue(now));
        }

        private void CaptureArm()
        {
            var next = long.MaxValue;
            for(var ch = 0; ch < MaxChannels; ch++) next = Math.Min(next, refillAt[ch]);
            if(next == long.MaxValue) captTimer.Del();
            else captTimer.Mod(next);
        }

        // The FIFOs whose time has come move CCBUFx up into CCx
        private void OnCaptureTimer(long at)
        {
            Fired(at);
            var now = Now();
            for(var ch = 0; ch < MaxChannels; ch++)
            {
                var valid = sCcbufv0 << ch;
                if(now < refillAt[ch]) continue;
                refillAt[ch] = long.MaxValue;
                if((R(aStatus, 4) & valid) != 0)
                {
                    W(aCc + 4 * ch, 4, R(aCcbuf + 4 * ch, 4));
                    ModReg(aStatus, 4, valid, 0);
                    Flag(iMc0 << ch);
                    if((dmaWanted & Bit(1 + ch)) != 0) DmaPulse("DMAC_ID_MC" + ch);
                }
            }
            CaptureArm();
            UpdateIrq();
        }

        // -- faults ----------------------------------------------------------------

        private const int FaultInputs = 4;

        private uint Fctrl(int n) => R(n != 0 ? aFctrlb : aFctrla, 4);

        // Fault input @i before its filter: 0 and 1 the recoverable faults A
        // and B (the MC0 and MC1 events), 2 and 3 the EV0 and EV1 FAULT actions
        private bool FaultRaw(int i)
        {
            if(!Enabled()) return false;
            if(i >= 2)
            {
                var n = i - 2;
                return EvEnabled(n) && EvActive(n) && Evact(n) == (n != 0 ? ev1Fault : ev0Fault);
            }
            // EVCTRL.MCEIx is needed as well as FCTRLx.SRC (silicon)
            if((R(aEvctrl, 4) & (mMcei0 << i)) == 0) return false;
            var src = Fx(Fctrl(i), fSrc);
            if(src == srcEnable) return Extract(mcLevel, i, 1) != 0;
            if(src == srcInvert) return Extract(mcLevel, i, 1) == 0;
            return false;
        }

        // Fault input @i's filter, in GCLK_TCC cycles
        private uint FaultFilter(int i)
        {
            if(i < 2) return Fx(Fctrl(i), fFilterval);
            return Extract(R(aDrvctrl, 4), filterval0Shift + 4 * (i - 2), 4);
        }

        // A filtered input is synchronized too: 2 more GCLK_TCC cycles (silicon)
        private const ulong FilterSync = 2;

        // The filters: an input passes a change once it has held for FILTERVAL
        // (and the synchronizer's) GCLK_TCC cycles; a shorter pulse is lost
        private void FaultSample(long now)
        {
            for(var i = 0; i < FaultInputs; i++)
            {
                var raw = FaultRaw(i);
                var fv = FaultFilter(i);
                if(raw == (Extract(fltIn, i, 1) != 0))
                {
                    fltAt[i] = long.MaxValue;
                }
                else if(fv == 0 || !Hz() || now >= fltAt[i])
                {
                    fltIn = Deposit(fltIn, i, 1, raw ? 1u : 0u);
                    fltAt[i] = long.MaxValue;
                }
                else if(fltAt[i] == long.MaxValue)
                {
                    fltAt[i] = now + TicksToNs(fv + FilterSync);
                }
            }
        }

        // Recoverable fault @n's blanking time, ns (0: none)
        private long BlankNs(int n)
        {
            var f = Fctrl(n);
            ulong v = Fx(f, fBlankval);
            if((f & fBlankpresc) != 0) v *= 64;
            return v != 0 ? TicksToNs(v) : 0;
        }

        // Hold the counter while a halt or a non-recoverable fault says so
        private void FaultHold(long t)
        {
            var hold = rfHalt != 0 || nrFault != 0;
            if(hold == halted) return;
            if(hold)
            {
                Jump(Ticks(t));         // the count at @t is kept
                halted = true;
                timer.Del();
            }
            else
            {
                halted = false;
                BaseSet(t);
            }
        }

        // Restart the counter at @t (RESTART)
        private void FaultRestart(long t)
        {
            Retrigger();
            BaseSet(t);
        }

        // CAPTURE: COUNT at @t into the CHSEL channel, if CTRLA.CPTENx (silicon)
        private void FaultCapture(int n, long t)
        {
            var f = Fctrl(n);
            var ch = (int)Fx(f, fChsel);
            var mode = Fx(f, fCapture);
            var nch = channels != 0 ? channels : MaxChannels;
            if(mode == captDisable) return;
            if(mode != captCapt) return;    // not modelled (pp-qemu logs it)
            if(ch < nch) Capture(ch, t);
        }

        // Recoverable fault @n starts acting at @t
        private void RfAssert(int n, long t)
        {
            var f = Fctrl(n);
            rfActive |= Bit(n);
            ModReg(aStatus, 4, 0, sFaulta << n);
            Flag(iFaulta << n);
            FaultCapture(n, t);
            if((f & fKeep) != 0) rfKeep |= Bit(n);
            var halt = Fx(f, fHalt);
            if(halt == haltNr)
            {
                nrFault |= Bit(2 + n);
                nrState = true;
            }
            else if(halt == haltHw || halt == haltSw)
            {
                rfHalt |= Bit(n);
            }
            else if((f & fRestart) != 0)
            {
                // Restarted at the fault (silicon), clamped while it lasts
                FaultRestart(t);
            }
            FaultHold(t);
        }

        // Recoverable fault @n stops acting at @t
        private void RfRelease(int n, long t)
        {
            var f = Fctrl(n);
            var halt = Fx(f, fHalt);
            rfActive &= ~Bit(n);
            if(halt == haltHw)
            {
                rfHalt &= ~Bit(n);
                FaultHold(t);
                // With a halt the restart comes at the end (DS 34.6.3.5)
                if((f & fRestart) != 0) FaultRestart(t);
            }
            // KEEP keeps STATUS.FAULTx to the cycle end, SW and NR to software
            if((rfKeep & Bit(n)) == 0 && halt != haltSw && halt != haltNr)
            {
                ModReg(aStatus, 4, sFaulta << n, 0);
            }
        }

        // Apply the filtered fault inputs at @t
        private void Faults(long t)
        {
            uint cmp = Cmp(t), inBits = 0;
            var ramp = wavegen == wNpwm ? Ramp() : Ramp1;
            for(var n = 0; n < 2; n++)
            {
                var f = Fctrl(n);
                var on = Extract(fltIn, n, 1) != 0;
                var active = (rfActive & Bit(n)) != 0;
                // QUAL: not while the channel's waveform is low (silicon)
                if((f & fQual) != 0 && Extract(cmp, n, 1) == 0) on = false;
                // RAMP2: fault A in cycle A only, B in cycle B (DS 34.6.3.5)
                if(ramp != Ramp1 && rampIdx != (n != 0)) on = false;
                if(on) inBits |= sFaultain << n;
                if(on && !active && t >= blankUntil[n]) RfAssert(n, t);
                else if(!on && active) RfRelease(n, t);
            }
            for(var n = 0; n < 2; n++)
            {
                // FAULTnIN shows an enabled EVn whatever its action (silicon)
                if(Enabled() && EvEnabled(n) && EvActive(n) &&
                   Evact(n) != (n != 0 ? ev1Fault : ev0Fault))
                {
                    inBits |= sFault0in << n;
                }
                if(Extract(fltIn, 2 + n, 1) == 0) continue;
                inBits |= sFault0in << n;
                if((nrFault & Bit(n)) == 0)
                {
                    nrFault |= Bit(n);
                    nrState = true;
                    ModReg(aStatus, 4, 0, sFault0 << n);
                    Flag(iFault0 << n);
                    FaultHold(t);
                }
            }
            ModReg(aStatus, 4, sFaultain | sFaultbin | sFault0in | sFault1in, inBits);
        }

        // The fault timer: the next filter or blanking time to end
        private void FaultArm(long now)
        {
            var next = long.MaxValue;
            for(var i = 0; i < FaultInputs; i++) next = Math.Min(next, fltAt[i]);
            for(var n = 0; n < 2; n++)
            {
                if(Extract(fltIn, n, 1) != 0 && (rfActive & Bit(n)) == 0 && now < blankUntil[n])
                {
                    next = Math.Min(next, blankUntil[n]);
                }
            }
            if(next == long.MaxValue) faultTimer.Del();
            else faultTimer.Mod(next);
        }

        // The fault inputs changed, or a filter or blanking time ended
        private void FaultUpdate(long now)
        {
            FaultSample(now);
            Faults(now);
            FaultArm(now);
        }

        // A new cycle at @t: KEEP lets go of faults gone; BLANK = START blanks
        private void FaultCycle(long t)
        {
            for(var n = 0; n < 2; n++)
            {
                var f = Fctrl(n);
                var halt = Fx(f, fHalt);
                if((rfKeep & Bit(n)) != 0 && (rfActive & Bit(n)) == 0)
                {
                    rfKeep &= ~Bit(n);
                    if(halt != haltSw && halt != haltNr) ModReg(aStatus, 4, sFaulta << n, 0);
                }
                if(Fx(f, fBlank) == (uint)blankStart && BlankNs(n) != 0)
                {
                    blankUntil[n] = t + BlankNs(n);
                }
            }
        }

        // After a tick at @t: blanking from the waveform edges of channels 0
        // and 1, and the faults again (QUAL follows the waveform)
        private void FaultEdges(long t)
        {
            if(R(aFctrla, 4) == 0 && R(aFctrlb, 4) == 0) return;
            var c = Cmp(t) & 3;
            var edge = new uint[4];
            edge[blankStart] = 0;
            edge[blankRise] = c & ~cmpPrev;
            edge[blankFall] = ~c & cmpPrev;
            edge[blankBoth] = c ^ cmpPrev;
            cmpPrev = c;
            for(var n = 0; n < 2; n++)
            {
                var b = Fx(Fctrl(n), fBlank);
                if((edge[b] & Bit(n)) != 0 && BlankNs(n) != 0) blankUntil[n] = t + BlankNs(n);
            }
            Faults(t);
            FaultArm(t);
        }

        // Software cleared STATUS.FAULTx: a software halt or a non-recoverable
        // fault ends if its input is gone (else the bit stays set)
        private void FaultCleared(long t)
        {
            var st = R(aStatus, 4);
            for(var n = 0; n < 2; n++)
            {
                var bit = sFaulta << n;
                if((st & bit) != 0 || !((rfHalt & Bit(n)) != 0 || (nrFault & Bit(2 + n)) != 0 ||
                                        (rfActive & Bit(n)) != 0))
                {
                    continue;
                }
                if((rfActive & Bit(n)) != 0)
                {
                    ModReg(aStatus, 4, 0, bit);
                    continue;
                }
                if((rfHalt & Bit(n)) != 0)
                {
                    rfHalt &= ~Bit(n);
                    if((Fctrl(n) & fRestart) != 0)
                    {
                        FaultHold(t);
                        FaultRestart(t);
                    }
                }
                nrFault &= ~Bit(2 + n);
            }
            for(var n = 0; n < 2; n++)
            {
                var bit = sFault0 << n;
                if((st & bit) != 0 || (nrFault & Bit(n)) == 0) continue;
                if(Extract(fltIn, 2 + n, 1) != 0) ModReg(aStatus, 4, 0, bit);
                else nrFault &= ~Bit(n);
            }
            if(nrFault == 0 && (st & sStop) == 0) nrState = false;
            FaultHold(t);
        }

        // Disabled: no fault acts or waits
        private void FaultReset()
        {
            faultTimer.Del();
            fltIn = 0;
            for(var i = 0; i < FaultInputs; i++) fltAt[i] = long.MaxValue;
            Array.Clear(blankUntil, 0, blankUntil.Length);
            rfActive = 0;
            rfKeep = 0;
            rfHalt = 0;
            nrFault = 0;
            halted = false;
            cmpPrev = 0;
        }

        private void OnFaultTimer(long at)
        {
            Fired(at);
            var now = Now();
            Advance(now);
            FaultUpdate(now);
            Advance(now);
            UpdateWo();
            UpdateIrq();
        }

        // The MCx event inputs (faults A and B)
        private void SetMcEvent(int n, bool level)
        {
            var now = Now();
            if((Extract(mcLevel, n, 1) != 0) == level) return;
            Advance(now);
            mcLevel = Deposit(mcLevel, n, 1, level ? 1u : 0u);
            // A rising edge captures on a CPTENx channel with MCEIx, not a fault
            if(level && Enabled() && (R(aEvctrl, 4) & (mMcei0 << n)) != 0 &&
               !(n < 2 && Fx(Fctrl(n), fSrc) != 0))
            {
                Capture(n, now);
            }
            FaultUpdate(now);
            Advance(now);
            UpdateWo();
            UpdateIrq();
        }

        // TCCx_EV0 and TCCx_EV1
        private void SetEvent(int n, bool level)
        {
            var now = Now();
            if(evLevel[n] == level) return;
            var was = EvActive(n);
            Advance(now);
            evLevel[n] = level;
            if(!EvEnabled(n) || !Enabled()) return;
            if(n == 0)
            {
                var act = Evact(0);
                if(act == ev0Retrigger)
                {
                    if(!was && EvActive(0)) Retrigger();
                }
                else if(act == ev0Countev)
                {
                    if(!was && EvActive(0) && running && Hz())
                    {
                        Tick(-1);
                        BaseSet(now);
                    }
                }
                else if(act == ev0Start)
                {
                    if(!was && EvActive(0) && !running) Start(false);
                }
                else if(act == ev0Inc)
                {
                    if(!was && EvActive(0) && running)
                    {
                        if(!dir || Ds())
                        {
                            Tick(0);
                        }
                        else
                        {
                            // Counting down: up without the TOP wrap (silicon)
                            prev = count;
                            count = count != 0 ? (count + 1) & Max() : top;
                            moved = true;
                        }
                        BaseSet(now);
                    }
                }
                else if(act == ev0Count)
                {
                    BaseSet(now);       // counts while the event is active
                }
            }
            else
            {
                var act = Evact(1);
                if(act == ev1Retrigger)
                {
                    if(!was && EvActive(1)) Retrigger();
                }
                else if(act == ev1Dir)
                {
                    // The event level overrides CTRLB.DIR
                    ModReg(aCtrlbset, 1, mDir, EvActive(1) ? mDir : 0);
                    Refresh();
                    BaseSet(now);
                }
                else if(act == ev1Stop)
                {
                    // Pause: the count and the outputs stay until a START
                    if(!was && EvActive(1) && running)
                    {
                        frozenCmp = Cmp(now);
                        cmpClearAt = long.MaxValue;
                        running = false;
                        timer.Del();
                        ModReg(aStatus, 4, 0, sStop);
                    }
                }
                else if(act == ev1Dec)
                {
                    if(!was && EvActive(1) && running)
                    {
                        Tick(1);
                        BaseSet(now);
                    }
                }
                else if(act == ev1Ppw || act == ev1Pwp)
                {
                    // The period channel (PPW CC0) and restart, then the width
                    var perCh = act == ev1Pwp ? 1 : 0;
                    if(!was && EvActive(1) && running)
                    {
                        Capture(perCh, now);
                        Retrigger();
                    }
                    else if(was && !EvActive(1) && running)
                    {
                        Capture(1 - perCh, now);
                    }
                }
            }
            FaultUpdate(now);
            Advance(now);
            UpdateWo();
            UpdateIrq();
        }

        // -- register hooks ----------------------------------------------------------

        // STATUS.CMPx: the waveform output state of each channel
        private uint Cmp(long now)
        {
            var pol = Extract(R(aWave, 4), pol0Shift, 4);
            var k = Ticks(now);
            uint a, outBits = 0;
            bool dn;
            if((R(aStatus, 4) & sStop) != 0) return now >= cmpClearAt ? 0 : frozenCmp;
            if(!moved && k == 0) return 0;
            if(k != 0)
            {
                a = After(k - 1, out dn);
                After(k, out dn);
            }
            else
            {
                a = prev;
                dn = down;
            }
            var nch = channels != 0 ? channels : MaxChannels;
            var ramp = Ramp();
            for(var ch = 0; ch < MaxChannels; ch++)
            {
                var c = cc[ch];
                bool on;
                if(wavegen == wNfrq || wavegen == wMfrq)
                {
                    on = (toggle & Bit(ch)) != 0;
                }
                else if(wavegen == wNpwm)
                {
                    if(ramp == Ramp2A && ch < 2) c = cc[0];        // CC0 drives WO[0] and WO[1]
                    // Counting down, a CCx above TOP never sets (silicon)
                    on = dir ? a > 0 && a <= c && c <= top : a < c;
                    if(ramp == Ramp2C && ch == 0) on = nch > 2 ? a < cc[2] : true;
                    if(ramp != Ramp1 && (ch & 1) != (rampIdx ? 1 : 0))
                    {
                        on = false;             // not this channel's cycle
                    }
                }
                else
                {
                    var cd = c;
                    if(wavegen == wDscritical && ch < nch / 2)
                    {
                        cd = cc[ch + nch / 2];      // the edge counting down
                    }
                    on = dn ? a > cd : a >= c;
                }
                outBits |= ((on ? 1u : 0u) ^ Extract(pol, ch, 1)) << ch;
            }
            return outBits;
        }

        // The bits an instance has of WEXCTRL, DRVCTRL, PATT(BUF) and WAVE
        private uint Wmask(string name)
        {
            var chm = LowMask(channels != 0 ? channels : MaxChannels);
            var om = LowMask(outputs != 0 ? outputs : MaxOutputs);
            var f = outputs != 0 ? feat : 0xFFu;
            switch(name)
            {
                case "WEXCTRL":
                    return ((f & FeatOtmx) != 0 ? mOtmx : 0) | ((f & FeatDti) != 0 ? 0xFFFF0F00u : 0);
                case "DRVCTRL":
                    return om | om << 8 | om << 16 | 0xFF000000u;
                case "PATT":
                case "PATTBUF":
                    return (f & FeatPg) != 0 ? om | om << 8 : 0;
                case "WAVE":
                    return 0xF7u | chm << 8 | chm << 16 | ((f & FeatSwap) != 0 ? chm << 24 : 0);
            }
            return uint.MaxValue;
        }

        // WAVE (0) and PATT (1): a write while one synchronizes is dropped
        private bool WsyncOk(int which, long now)
        {
            if(now < wsyncUntil[which]) return false;   // pp-qemu logs it
            wsyncUntil[which] = now + (Hz() ? TicksToNs(WsyncCycles) : 0);
            return true;
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            var now = Now();
            if(sideEffects) Sync();     // flags due by now
            switch(r.Name)
            {
                case "CTRLBCLR":
                case "CTRLBSET":
                    if(pendingBufferCommand != 0) stored = (stored & ~mCmd) | (pendingBufferCommand << Shift(mCmd));
                    // In dual slope DIR shows the counting direction (silicon)
                    if(Ds() && running)
                    {
                        After(Ticks(now), out var dn);
                        return Deposit(stored, dirShift, 1, dn ? 1u : 0u);
                    }
                    return stored;
                case "SYNCBUSY":
                    // Synchronization is instant once GCLK_TCC runs
                    if(Hz()) syncPending = 0;
                    return syncPending | bufBusy |
                           (now < wsyncUntil[0] ? syncWave : 0) |
                           (now < wsyncUntil[1] ? syncPatt : 0);
                case "STATUS":
                    return Deposit(stored, cmp0Shift, 4, Cmp(now));
                case "COUNT":
                    return stored;      // the last synchronized value
                case "PER":
                    // While PERBUFV is set or circular, PER reads PERBUF (silicon)
                    if((R(aStatus, 4) & sPerbufv) != 0 || (Circular() & 1) != 0) return R(aPerbuf, 4);
                    return stored;
                case "CC":
                    if((CaptureChannels() & Bit(idx)) != 0)
                    {
                        // Reading a capture clears MCx; CCBUFx moves up (silicon)
                        if(sideEffects && (R(aIntflag, 4) & (iMc0 << idx)) != 0)
                        {
                            ModReg(aIntflag, 4, iMc0 << idx, 0);
                            if((R(aStatus, 4) & (sCcbufv0 << idx)) != 0)
                            {
                                refillAt[idx] = now + (Hz() ? TicksToNs(RefillCycles) : 0);
                                CaptureArm();
                            }
                            UpdateIrq();
                        }
                        return stored;
                    }
                    if((R(aStatus, 4) & (sCcbufv0 << idx)) != 0 || (Circular() & Bit(idx + 1)) != 0)
                    {
                        return R(aCcbuf + 4 * idx, 4);
                    }
                    return stored;
                case "PATT":
                    // Likewise PATT while PATTBUFV (silicon)
                    if((R(aStatus, 4) & sPattbufv) != 0) return R(aPattbuf, 2);
                    return stored;
                default:
                    return stored;
            }
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            var now = Now();
            var val = Get(r, idx);
            var ctrlb = R(aCtrlbset, 1);
            if(r.Syncbusy != 0 && !Hz())
            {
                // CTRLA.SWRST/ENABLE sit at their SYNCBUSY bits; only written ones
                syncPending |= r.Name == "CTRLA" ? written & we & r.Syncbusy :
                               r.Syncbusy << (r.Count > 1 ? idx : 0);
            }
            if((r.Name == "WAVE" || r.Name == "PATT") && !WsyncOk(r.Name == "PATT" ? 1 : 0, now))
            {
                Set(r, idx, oldValue);
                return;
            }
            // A PER or compare CCx write reaches its buffer too (silicon reads)
            if(r.Name == "PER" || (r.Name == "CC" && (CaptureChannels() & Bit(idx)) == 0))
            {
                W(r.Name == "PER" ? aPerbuf : aCcbuf + 4 * idx, 4, Get(r, idx));
            }
            switch(r.Name)
            {
                case "WEXCTRL":
                case "DRVCTRL":
                case "PATT":
                case "PATTBUF":
                case "WAVE":
                    // The units this instance lacks keep their bits at zero
                    val &= Wmask(r.Name);
                    Set(r, idx, val);
                    break;
            }
            // Count up to now with the geometry before the write
            Advance(now);
            switch(r.Name)
            {
                case "CTRLA":
                    if((written & we & mSwrst) != 0) return;   // PP_RegBlock resets the TCC next
                    if((val & ~oldValue & mEnable) != 0)
                    {
                        uint ev0 = Evact(0), ev1 = Evact(1);
                        Refresh();
                        toggle = 0;
                        // RETRIGGER/START event actions wait for an event
                        if(ev0 != ev0Retrigger && ev0 != ev0Start && ev1 != ev1Retrigger) Start(false);
                        FaultUpdate(now);
                    }
                    else if((oldValue & ~val & mEnable) != 0)
                    {
                        Jump(Ticks(now));
                        running = false;
                        timer.Del();
                        FaultReset();
                        nrState = false;
                    }
                    UpdateBusy();
                    break;
                case "CTRLBSET":
                case "CTRLBCLR":
                {
                    var cmd = Fx(ctrlb, mCmd);
                    Jump(Ticks(now));
                    // JH01 silicon: a command cannot finish while an earlier
                    // buffered register write is still waiting for UPDATE.
                    // Keep the command visible; releasing LUPD lets the next
                    // hardware UPDATE complete that write and the command.
                    var wait = bufferCommandWait && bufBusy != 0 && cmd == cmdUpdate;
                    if(wait) pendingBufferCommand = cmd;
                    else ModReg(aCtrlbset, 1, mCmd, 0);
                    if(Ds() && (written & we & mDir) != 0) down = r.Name == "CTRLBSET";
                    Refresh();
                    if(cmd != 0 && !wait) Command(cmd);
                    break;
                }
                case "COUNT":
                    count = (val >> DithBits()) & Max();
                    BaseSet(now);
                    break;
                case "PATTBUF":
                    ModReg(aStatus, 4, 0, sPattbufv);
                    break;
                case "STATUS":
                    FaultCleared(now);
                    break;
                case "PERBUF":
                case "CCBUF":
                    ModReg(aStatus, 4, 0, r.Name == "PERBUF" ? sPerbufv : sCcbufv0 << idx);
                    // Synchronized when copied (silicon)
                    bufBusy |= r.Name == "PERBUF" ? syncPer : syncCc0 << idx;
                    // NFRQ, MFRQ and PWM counting down: copied at once (DS 31.6.2.6)
                    if(r.Name == "PERBUF" && (ctrlb & mLupd) == 0 &&
                       (wavegen == wNfrq || wavegen == wMfrq || (wavegen == wNpwm && dir)))
                    {
                        W(aPer, 4, val);
                        ModReg(aStatus, 4, sPerbufv, 0);
                        bufBusy &= ~syncPer;
                    }
                    goto case "CC";
                case "WAVE":
                case "PER":
                case "CC":
                    // Whole ticks so far: the phase of the current tick is kept
                    Jump(Ticks(now));
                    Refresh();
                    break;
            }
            Advance(now);
            UpdateWo();
            UpdateIrq();
        }

        protected override void ResetHold()
        {
            if(timer == null) return;   // in the base class's constructor: not yet
            timer.Del();
            running = false;
            moved = false;
            cntPending = false;
            frozenCmp = 0;
            nrState = false;
            cmpClearAt = long.MaxValue;
            bufBusy = 0;
            pendingBufferCommand = 0;
            down = false;
            dtiTimer.Del();
            dtiIn = 0;
            Array.Clear(dtiUntil, 0, dtiUntil.Length);
            Array.Clear(wsyncUntil, 0, wsyncUntil.Length);
            rampIdx = false;
            dithCycle = 0;
            FaultReset();
            captTimer.Del();
            for(var ch = 0; ch < MaxChannels; ch++) refillAt[ch] = long.MaxValue;
            toggle = 0;
            count = 0;
            prev = 0;
            tFrac = 0;
            syncPending = 0;
            Refresh();
            UpdateBusy();
            woHiz = 0;                  // signal "undriven" again
            UpdateWo();
        }

        // The instance (constructor parameters)
        private readonly int counterBits, channels, outputs;
        private readonly uint feat;

        private readonly VTimer timer, dtiTimer, faultTimer, captTimer;
        private long nowFloor;
        private ulong period;
        private bool inClockCheck;

        // The table: offsets, fields, named values
        private int aCtrla, aCtrlbset, aFctrla, aFctrlb, aWexctrl, aDrvctrl, aEvctrl, aIntflag,
            aStatus, aCount, aPatt, aWave, aPer, aCc, aPattbuf, aPerbuf, aCcbuf;
        private int cpten0Shift, dirShift, dtien0Shift, filterval0Shift, cmp0Shift, ciperenShift,
            ciccen0Shift, pol0Shift, swap0Shift;
        private int blankStart, blankRise, blankFall, blankBoth;
        private uint mSwrst, mEnable, mResolution, mPrescaler, mDir, mLupd, mOneshot, mCmd;
        private uint cmdRetrigger, cmdStop, cmdUpdate, cmdReadsync;
        private uint syncPer, syncCc0, syncWave, syncPatt;
        private uint fSrc, fKeep, fQual, fBlank, fRestart, fHalt, fChsel, fCapture, fBlankpresc,
            fBlankval, fFilterval;
        private uint srcEnable, srcInvert, haltHw, haltSw, haltNr, captDisable, captCapt;
        private uint mOtmx, mDtls, mDths;
        private uint mEvact0, mEvact1, mCntsel, mOvfeo, mTrgeo, mCnteo, mTcinv0, mTcei0, mMcei0, mMceo0;
        private uint ev0Retrigger, ev0Countev, ev0Start, ev0Inc, ev0Count, ev0Fault;
        private uint ev1Retrigger, ev1Dir, ev1Stop, ev1Dec, ev1Ppw, ev1Pwp, ev1Fault;
        private uint cntStart, cntEnd, cntBoundary;
        private uint iOvf, iTrg, iCnt, iErr, iFaulta, iFault0, iMc0;
        private uint sStop, sIdx, sPattbufv, sPerbufv, sFaultain, sFaultbin, sFault0in, sFault1in,
            sFaulta, sFault0, sCcbufv0;
        private uint mWavegen, mRamp;
        private uint wNfrq, wMfrq, wNpwm, wDscritical, wDsboth, wDstop;

        // The waveform outputs
        private uint woActive;          // outputs a pad is muxed to
        private uint woLevel;           // levels last driven
        private uint woHiz;             // outputs last left floating
        private uint dtiIn;             // output matrix level each slice saw
        private readonly long[] dtiUntil = new long[Slices];        // dead time to, ns
        private readonly long[] wsyncUntil = new long[2];           // WAVE, PATT synchronizing to, ns
        private bool rampIdx;           // RAMP2 cycle: false A, true B
        private byte dithCycle;         // dithering: the cycle in the frame

        // Faults: inputs 0, 1 recoverable A, B; 2, 3 non-recoverable EV0, EV1
        private uint mcLevel;           // MCx event inputs
        private uint fltIn;             // fault inputs after their filters
        private readonly long[] fltAt = new long[FaultInputs];      // the filters pass a change at, ns
        private readonly long[] blankUntil = new long[2];           // faults A, B blanked to, ns
        private uint rfActive;          // recoverable faults acting
        private uint rfKeep;            // clamping to the end of the cycle (KEEP)
        private uint rfHalt;            // holding the counter (HALT HW or SW)
        private uint nrFault;           // non-recoverable: EV0, EV1, A, B (bits)
        private bool halted;            // a fault holds the counter
        private uint cmpPrev;           // channels 0, 1 waveform after a tick
        private uint dmaWanted;         // channels waiting: bit 0 OVF, 1 + x MCx
        private readonly long[] refillAt = new long[MaxChannels];   // CCBUFx to CCx at, ns

        private bool running;           // counting (started, not stopped)
        private bool moved;             // ticked since the start
        private bool cntPending;        // the start's CNT comes with the 1st tick
        private uint frozenCmp;         // STATUS.CMPx while stopped
        private bool nrState;           // stopped into the non-recoverable state
        private long cmpClearAt;        // stopped with DIV1: CMPx read 0 from, ns
        private uint bufBusy;           // SYNCBUSY bits of buffers not yet copied
        private readonly bool bufferCommandWait;
        private readonly int observedMissingRegisterPacId = -1;
        private uint pendingBufferCommand;
        private bool down;              // direction of the last tick
        private readonly bool[] evLevel = new bool[2];              // event inputs
        private uint toggle;            // NFRQ/MFRQ outputs, per channel
        private uint count;             // counter value at t_base
        private uint prev;              // counter value before the last tick
        private uint syncPending;       // SYNCBUSY bits waiting for GCLK_TCC
        private long tBase;             // virtual time, ns
        private uint tFrac;             // and 2^-32 ns (exact tick instants)

        // Counting geometry, refreshed from the registers after each change
        private uint wavegen;
        private bool dir;               // CTRLB.DIR
        private uint top;
        private readonly uint[] cc = new uint[MaxChannels];
    }
}
