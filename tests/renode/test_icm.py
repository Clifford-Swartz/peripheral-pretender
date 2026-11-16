"""ICM holdouts outside the firmware's fixed KAT messages."""
import hashlib
import random

from tools.pp.icm_fixture import padded_message
from tools.pp_renode.host import Host, MONITOR_ERROR
from tools.pp_renode.platform import generate
from tools.pp_renode.run import _monitor_path


def test_exact_device_revision_model_selection(tmp_path):
    for board,revision,expected in [('ev29g58a',2,True),('ev29g58a',1,False),('ev29g58a',None,False),('ev81x90a',2,False)]:
        p=generate(board,tmp_path/(board+'-'+str(revision)),revision=revision)
        text=p.repl.read_text()
        assert ('Miscellaneous.PP_Icm @' in text)==expected
        assert any(m.name=='PP_Icm.cs' for m in p.models)==expected


def test_independent_sha_holdouts_and_explicit_unsupported_path(tmp_path):
    p=generate('ev29g58a',tmp_path/'platform',revision=2);host=Host()
    try:
        host.begin(tmp_path/'icm.log')
        def cmd(s):
            said=host.execute(s);assert MONITOR_ERROR not in said,said
            return said
        cmd('mach create "icm-independent-holdouts"');cmd('machine LoadPlatformDescription @'+_monitor_path(p.repl));cmd('cpu IsHalted true')
        def read(a):return int(cmd(f'sysbus ReadDoubleWord {a:#x}').strip(),0)
        def write(a,v):cmd(f'sysbus WriteDoubleWord {a:#x} {v:#x}')
        def words(a,data):
            for n in range(0,len(data),4):write(a+n,int.from_bytes(data[n:n+4],'little'))
        registers=0x42006400;descriptor=0x20001000;source=0x20002000;digest=0x20003000
        rng=random.Random(0x1C002025)
        for length in [1,31,57,65,127,191]:
            message=rng.randbytes(length);padded=padded_message(message);words(source,padded)
            for algorithm,code,size in [('sha1',0,20),('sha224',4,28),('sha256',1,32)]:
                write(registers+4,4)
                words(digest-4,bytes([0xA5])*136)
                words(descriptor,b''.join(x.to_bytes(4,'little') for x in [source,(code<<12)|4,len(padded)//64-1,0]))
                write(registers+48,descriptor);write(registers+52,digest);write(registers+4,1)
                assert read(registers+28)==0x10001
                result=b''.join(read(digest+n).to_bytes(4,'little') for n in range(0,size,4))
                assert result==hashlib.new(algorithm,message).digest()
                assert read(digest-4)==read(digest+128)==0xA5A5A5A5
                assert all(read(digest+n)==0xA5A5A5A5 for n in range(32,128,4))
                assert read(registers+4)==0  # Write-only CTRL retains no command.
                write(registers+4,4);assert read(registers+8)==read(registers+28)==0
        # A register value must not silently claim a continuous-monitor test ran.
        write(registers,0x201);write(registers+4,1)
        assert read(registers+28)==0
        write(registers+4,4)
        # C0 software reset clears controller state, while configuration and
        # pointers are retained (the earlier fixture wrongly assumed POR).
        assert read(registers)==0x201 and read(registers+48)==descriptor and read(registers+52)==digest
        assert read(registers+8)==read(registers+28)==0
        host.end()
        assert 'unimplemented configuration options/continuous monitoring' in (tmp_path/'icm.log').read_text(encoding='utf8')
    finally:host.close()


def test_compare_each_digest_word_and_irq_mask_retention(tmp_path):
    p=generate('ev29g58a',tmp_path/'platform',revision=2);host=Host()
    try:
        host.begin(tmp_path/'compare.log')
        def cmd(s):
            said=host.execute(s);assert MONITOR_ERROR not in said,said
            return said
        cmd('mach create "icm-compare-holdouts"');cmd('machine LoadPlatformDescription @'+_monitor_path(p.repl));cmd('cpu IsHalted true')
        def read(a):return int(cmd(f'sysbus ReadDoubleWord {a:#x}').strip(),0)
        def write(a,v):cmd(f'sysbus WriteDoubleWord {a:#x} {v:#x}')
        def words(a,data):
            for n in range(0,len(data),4):write(a+n,int.from_bytes(data[n:n+4],'little'))
        registers=0x42006400;descriptor=0x20001000;source=0x20002000;digest=0x20003000
        rng=random.Random(0x1C00C026)
        for algorithm,code,size,length in [('sha1',0,20,57),('sha224',4,28,65),('sha256',1,32,127)]:
            message=rng.randbytes(length);padded=padded_message(message);words(source,padded)
            expected=hashlib.new(algorithm,message).digest()
            for forced in [False,True]:
                for corrupt in [-1,*range(0,size,4)]:
                    write(registers+4,4);write(registers,int(forced));write(registers+20,0x1FFFFFF)
                    reference=bytearray(expected+rng.randbytes(128-size))
                    if corrupt>=0:reference[corrupt]^=0x81
                    words(digest,reference)
                    words(descriptor,b''.join(x.to_bytes(4,'little') for x in [source,(code<<12)|4|int(not forced),len(padded)//64-1,0]))
                    write(registers+48,descriptor);write(registers+52,digest);write(registers+4,1)
                    assert read(registers+28)==(0x10011 if corrupt>=0 else 0x10001)
                    assert read(registers+28)==0
                    actual=b''.join(read(digest+n).to_bytes(4,'little') for n in range(0,128,4))
                    assert actual==reference  # Compare must not write any reference/tail/other RID.
        # Current descriptor is SHA256. A mismatch raises IRQ31 only for an
        # enabled matching source; ISR consumption deasserts its level.
        write(descriptor+4,0x1005)  # Explicit compare after the forced-WBDIS holdout.
        for mask in [0x80,0x10]:
            write(registers+4,4);write(registers,0);write(registers+20,0x1FFFFFF)
            write(0xE000E280,0x80000000);write(registers+16,mask);write(registers+4,1)
            assert bool(read(0xE000E200)&0x80000000)==(mask==0x10)
            assert read(registers+28)==0x10011 and read(registers+28)==0
            write(0xE000E280,0x80000000);assert read(0xE000E200)&0x80000000==0
        write(registers+20,0x1FFFFFF);write(registers+16,0x10010);write(registers,0x201);write(registers+4,4)
        assert read(registers)==0x201 and read(registers+24)==0x10010
        assert read(registers+48)==descriptor and read(registers+52)==digest
        assert read(registers+8)==read(registers+28)==read(registers+32)==0
    finally:host.close()
