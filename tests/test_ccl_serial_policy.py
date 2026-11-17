"""Measured transmit cells must not change unrelated device/revision defaults."""
import pytest
from tools.pp_renode.platform import generate


@pytest.mark.parametrize('board,revision,enabled',[
    ('ev29g58a',None,False),('ev29g58a',1,False),('ev29g58a',2,True),
    ('ev81x90a',2,False),('ev15n46a',None,False),('ev10n93a',2,False),
    ('chip-pic32cm5164jh01048-qfn48',2,True)])
def test_only_exact_reviewed_c0_gets_internal_transmit_cells(tmp_path,board,revision,enabled):
    text=generate(board,tmp_path,revision=revision).repl.read_text()
    assert text.count('observedCclTransmit: true')==(6 if enabled else 0)
    assert text.count('sercomCount: 6')==int(enabled)
    if enabled:
        for n in range(6):
            block=text[text.index(f'\nsercom{n}:'):].split('\n\n')[0]
            assert 'observedCclTransmit: true' in block and 'Miscellaneous.PP_Sercom' in block
        ccl=text[text.index('\nccl:'):].split('\n\n')[0]
        assert 'sercomCount: 6' in ccl and 'Miscellaneous.PP_Ccl' in ccl
