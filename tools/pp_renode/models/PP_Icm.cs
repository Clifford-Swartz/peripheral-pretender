// Copyright (c) 2026 Clifford Swartz. MIT License (see LICENSE).
// ICM U2010 1.2.0, exact JH01 C0 bounded SHA/list subset. The hardware
// compresses supplied 64-byte blocks; it never adds SHA message padding.
// Finite EOM lists, four RID output strides, secondary gathering and normal
// SRAM/flash access are checked against silicon. Execution is synchronous;
// compare/WBDIS, RHC/RDM/REC suppression/IRQ/clear and C0 SWRST retention
// have additional bounded evidence. Timing, other IRQ sources, custom IV,
// continuous monitoring, faults and complete register/access policy remain
// unqualified. Unsupported
// paths warn explicitly rather than pretending that register storage ran them.
using System;
using System.Collections.Generic;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class PP_Icm : PP_RegBlock
    {
        public PP_Icm(IMachine machine, string table, long size = 0x400,
            long ramBase = 0x20000000, long ramSize = 0x10000,
            long flashBase = 0, long flashSize = 0x80000) : base(machine, table, size)
        {
            this.ramBase = (ulong)ramBase; this.ramSize = (ulong)ramSize;
            this.flashBase = (ulong)flashBase; this.flashSize = (ulong)flashSize;
            foreach(var name in new[] { "CFG", "CTRL", "DSCR", "HASH", "UIHVAL", "IER", "IDR" })
                Find(name).Flags |= FlagHookPostWrite;
            Find("ISR").Flags |= FlagHookPreRead;
        }

        protected override bool ReadsHaveEffects => true;

        protected override uint PreRead(Reg r, int idx, uint stored, bool sideEffects)
        {
            // Word ISR reads consume the operational flags. URAD, when
            // implemented, is sticky until SWRST. No byte/halfword claim.
            if(r.Name == "ISR" && sideEffects) SetReg32("ISR", stored & 0x01000000u);
            return stored;
        }

        protected override void PostWrite(Reg r, int idx, uint oldValue, uint written, uint we)
        {
            if(r.Name == "CTRL")
            {
                var command = written & we;
                if((command & 4) != 0)
                {
                    // C0 controller SWRST retains CFG/DSCR/HASH/IMR.
                    // Power-on/machine reset still takes the base reset path.
                    SetReg32("SR", 0); SetReg32("ISR", 0); SetReg32("UASR", 0);
                    return;
                }
                if((command & 2) != 0) SetReg32("SR", Reg32("SR") & ~1u);
                if((command & 1) != 0) Calculate();
                if((command & 0xFFF0) != 0) Unsupported("region command");
            }
            else if(r.Name == "UIHVAL") Unsupported("custom initial hash");
            else if(r.Name == "IER" && (written & we & ~0x000F00FFu) != 0)
                Unsupported("RBE/RWC/RSU/URAD interrupt operation");
        }

        protected override bool IrqPending() => (Reg32("ISR") & Reg32("IMR")) != 0;

        private bool Unsupported(string path)
        {
            this.Log(LogLevel.Warning, "ICM: unimplemented {0}; only bounded normal-memory SHA/list behavior is qualified", path);
            return false;
        }

        private bool In(ulong address, ulong length, ulong start, ulong size) =>
            address >= start && length <= size && address - start <= size - length;

        private bool Memory(ulong address, ulong length, bool write = false) =>
            In(address, length, ramBase, ramSize) || (!write && In(address, length, flashBase, flashSize));

        private uint Read(ulong address)
        {
            var master = Peer<IPP_MasterMemory>("mcramc");
            if(master != null && master.Contains(address, 4))
            {
                if(!master.ReadForMaster(address, 4, out var word)) throw new PP_MasterMemoryFault(address);
                return word;
            }
            return machine.SystemBus.ReadDoubleWord(address);
        }

        private void Write(ulong address, uint word)
        {
            var master = Peer<IPP_MasterMemory>("mcramc");
            if(master != null && master.Contains(address, 4))
            {
                if(!master.WriteForMaster(address, 4, word)) throw new PP_MasterMemoryFault(address);
            }
            else machine.SystemBus.WriteDoubleWord(address, word);
        }

        private void Calculate()
        {
            SetReg32("SR", Reg32("SR") | 1);
            if((Reg32("CFG") & ~1u) != 0) { Unsupported("configuration options/continuous monitoring"); return; }
            var dscr = (ulong)Reg32("DSCR"); var output = (ulong)Reg32("HASH");
            if(!Memory(dscr, 64) || !Memory(output, 128, true)) { Unsupported("descriptor/digest bus-error path"); return; }
            try
            {
                for(var rid = 0; rid < 4; rid++)
                {
                    var descriptor = dscr + (ulong)rid * 16;
                    var source = (ulong)Read(descriptor);
                    var cfg = Read(descriptor + 4);
                    var count = (Read(descriptor + 8) & 0xFFFF) + 1;
                    var next = (ulong)Read(descriptor + 12);
                    var algo = (cfg >> 12) & 7;
                    if((cfg & ~0x7135u) != 0 || (algo != 0 && algo != 1 && algo != 4))
                    { Unsupported("region options/algorithm"); return; }
                    var hash = new Sha(algo);
                    var visited = new HashSet<ulong>(); var blocks = 0u;
                    while(true)
                    {
                        if(blocks + count > 4096 || (source & 3) != 0 || !Memory(source, (ulong)count * 64))
                        { Unsupported("source range/alignment or more than 4096 blocks"); return; }
                        for(var b = 0u; b < count; b++)
                        {
                            var words = new uint[16];
                            for(var w = 0; w < 16; w++) words[w] = Swap(Read(source + (ulong)b * 64 + (ulong)w * 4));
                            hash.Compress(words);
                        }
                        blocks += count;
                        if(next == 0) break;
                        if((next & 3) != 0 || !Memory(next, 16) || !visited.Add(next) || visited.Count > 1024)
                        { Unsupported("secondary descriptor range/cycle"); return; }
                        source = Read(next); count = (Read(next + 8) & 0xFFFF) + 1;
                        next = Read(next + 12); // Secondary RCFG cannot replace the region configuration.
                    }
                    var digest = hash.Digest();
                    var compare = (cfg & 1) != 0 || (Reg32("CFG") & 1) != 0;
                    var mismatch = false;
                    for(var w = 0; w < digest.Length; w++)
                    {
                        var address = output + (ulong)rid * 32 + (ulong)w * 4;
                        var word = Swap(digest[w]);
                        if(compare) mismatch |= Read(address) != word;
                        else Write(address, word);
                    }
                    var flags = Reg32("ISR");
                    if((cfg & 0x10) == 0) flags |= 1u << rid;
                    if(mismatch && (cfg & 0x20) == 0) flags |= 1u << (4 + rid);
                    SetReg32("ISR", flags);
                    if((cfg & 4) != 0)
                    {
                        if((cfg & 0x100) == 0) SetReg32("ISR", Reg32("ISR") | (1u << (16 + rid)));
                        SetReg32("SR", Reg32("SR") & ~1u);
                        return;
                    }
                }
                Unsupported("main list without EOM");
            }
            catch(PP_MasterMemoryFault) { Unsupported("master ECC/bus-error status and recovery"); }
        }

        private static uint Swap(uint n) => (n >> 24) | ((n >> 8) & 0xFF00) | ((n << 8) & 0xFF0000) | (n << 24);

        // Direct FIPS 180-4 compression, independent of fixture hashlib.
        // Input is already padded (or raw memory-monitor blocks); do not call
        // a standard hash API that appends an additional padding block.
        private class Sha
        {
            public Sha(uint algorithm)
            {
                algo = algorithm;
                state = algorithm == 0 ? new uint[] { 0x67452301,0xEFCDAB89,0x98BADCFE,0x10325476,0xC3D2E1F0 } :
                    algorithm == 4 ? new uint[] { 0xC1059ED8,0x367CD507,0x3070DD17,0xF70E5939,0xFFC00B31,0x68581511,0x64F98FA7,0xBEFA4FA4 } :
                    new uint[] { 0x6A09E667,0xBB67AE85,0x3C6EF372,0xA54FF53A,0x510E527F,0x9B05688C,0x1F83D9AB,0x5BE0CD19 };
            }
            private static uint Ror(uint n, int s) => (n >> s) | (n << (32-s));
            private static uint Rol(uint n, int s) => (n << s) | (n >> (32-s));
            public void Compress(uint[] input)
            {
                unchecked
                {
                    var words = new uint[80]; Array.Copy(input, words, 16);
                    if(algo == 0)
                    {
                        for(var t=16;t<80;t++) words[t]=Rol(words[t-3]^words[t-8]^words[t-14]^words[t-16],1);
                        var a=state[0];var b=state[1];var c=state[2];var d=state[3];var e=state[4];
                        for(var t=0;t<80;t++)
                        {
                            var f=t<20?((b&c)|(~b&d)):t<40?(b^c^d):t<60?((b&c)|(b&d)|(c&d)):(b^c^d);
                            var k=t<20?0x5A827999u:t<40?0x6ED9EBA1u:t<60?0x8F1BBCDCu:0xCA62C1D6u;
                            var temp=Rol(a,5)+f+e+k+words[t];e=d;d=c;c=Rol(b,30);b=a;a=temp;
                        }
                        state[0]+=a;state[1]+=b;state[2]+=c;state[3]+=d;state[4]+=e;
                    }
                    else
                    {
                        for(var t=16;t<64;t++)
                        {
                            var x=words[t-15];var y=words[t-2];
                            words[t]=words[t-16]+(Ror(x,7)^Ror(x,18)^(x>>3))+words[t-7]+(Ror(y,17)^Ror(y,19)^(y>>10));
                        }
                        var a=state[0];var b=state[1];var c=state[2];var d=state[3];var e=state[4];var f=state[5];var g=state[6];var h=state[7];
                        for(var t=0;t<64;t++)
                        {
                            var t1=h+(Ror(e,6)^Ror(e,11)^Ror(e,25))+((e&f)^(~e&g))+K[t]+words[t];
                            var t2=(Ror(a,2)^Ror(a,13)^Ror(a,22))+((a&b)^(a&c)^(b&c));
                            h=g;g=f;f=e;e=d+t1;d=c;c=b;b=a;a=t1+t2;
                        }
                        state[0]+=a;state[1]+=b;state[2]+=c;state[3]+=d;state[4]+=e;state[5]+=f;state[6]+=g;state[7]+=h;
                    }
                }
            }
            public uint[] Digest()
            {
                var result=new uint[algo==4?7:state.Length];Array.Copy(state,result,result.Length);return result;
            }
            private readonly uint algo;
            private readonly uint[] state;
            private static readonly uint[] K={
                0x428A2F98,0x71374491,0xB5C0FBCF,0xE9B5DBA5,0x3956C25B,0x59F111F1,0x923F82A4,0xAB1C5ED5,
                0xD807AA98,0x12835B01,0x243185BE,0x550C7DC3,0x72BE5D74,0x80DEB1FE,0x9BDC06A7,0xC19BF174,
                0xE49B69C1,0xEFBE4786,0x0FC19DC6,0x240CA1CC,0x2DE92C6F,0x4A7484AA,0x5CB0A9DC,0x76F988DA,
                0x983E5152,0xA831C66D,0xB00327C8,0xBF597FC7,0xC6E00BF3,0xD5A79147,0x06CA6351,0x14292967,
                0x27B70A85,0x2E1B2138,0x4D2C6DFC,0x53380D13,0x650A7354,0x766A0ABB,0x81C2C92E,0x92722C85,
                0xA2BFE8A1,0xA81A664B,0xC24B8B70,0xC76C51A3,0xD192E819,0xD6990624,0xF40E3585,0x106AA070,
                0x19A4C116,0x1E376C08,0x2748774C,0x34B0BCB5,0x391C0CB3,0x4ED8AA4A,0x5B9CCA4F,0x682E6FF3,
                0x748F82EE,0x78A5636F,0x84C87814,0x8CC70208,0x90BEFFFA,0xA4506CEB,0xBEF9A3F7,0xC67178F2};
        }
        private readonly ulong ramBase,ramSize,flashBase,flashSize;
    }
}
