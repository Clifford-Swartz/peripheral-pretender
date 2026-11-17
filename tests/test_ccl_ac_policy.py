"""The measured AC synchronous-output hold must not propagate to other parts."""
import pytest
from tools.pp_renode.platform import generate


@pytest.mark.parametrize('board,revision,enabled',[
    ('ev29g58a',None,False),('ev29g58a',1,False),('ev29g58a',2,True),
    ('ev81x90a',2,False),('ev15n46a',None,False),('ev10n93a',2,False)])
def test_only_exact_reviewed_c0_ac_gets_sync_hold(tmp_path,board,revision,enabled):
    p=generate(board,tmp_path,revision=revision);text=p.repl.read_text()
    assert text.count('observedSyncOutputHold: true')==int(enabled)
    if enabled:
        ac=text[text.index('\nac:'):].split('\n\n')[0]
        assert 'observedSyncOutputHold: true' in ac and 'Miscellaneous.PP_Ac' in ac
