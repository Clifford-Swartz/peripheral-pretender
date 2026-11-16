"""The initial MCAN integration must stay within its reviewed target/revision."""
import pytest
import json
from pathlib import Path

from tools.pp_renode.platform import generate


@pytest.mark.parametrize('revision,model',[(None,'PP_RegBlock'),(1,'PP_RegBlock'),(2,'PP_Can')])
def test_exact_jh01_c0_only_and_actual_sram_connection(tmp_path,revision,model):
    platform=generate('ev29g58a',tmp_path,revision=revision)
    text=platform.repl.read_text(encoding='utf8')
    for name,address,irq in [('can0','0x42001C00',15),('can1','0x42002000',16)]:
        block=text[text.index('\n'+name+':'):].split('\n\n')[0]
        assert f'{name}: Miscellaneous.{model} @ sysbus {address}' in block
        assert f'IRQ -> nvic@{irq}' in block
        assert ('messageRAM: dram' in block)==(revision==2)
    assert ('PP_Can.cs' in {p.name for p in platform.models})==(revision==2)


@pytest.mark.parametrize('board',['ev81x90a','ev15n46a','ev10n93a'])
def test_existing_other_parts_do_not_get_c0_can_model(tmp_path,board):
    platform=generate(board,tmp_path,revision=2)
    assert 'Miscellaneous.PP_Can ' not in platform.repl.read_text(encoding='utf8')
    assert 'PP_Can.cs' not in {p.name for p in platform.models}


@pytest.mark.parametrize('field,value',[('base',0x21000000),('size',0x8000)])
def test_incompatible_message_ram_is_refused(tmp_path,monkeypatch,field,value):
    from tools import store
    original=store.path
    relative='devices/pic32cm5164jh01048.json'
    descriptor=json.loads(original(relative).read_text(encoding='utf8'))
    ram=next(m for m in descriptor['memory'] if m['type']=='ram')
    ram[field]=value
    injected=tmp_path/'device.json';injected.write_text(json.dumps(descriptor))
    monkeypatch.setattr(store,'path',lambda p:injected if p==relative else original(p))
    with pytest.raises(ValueError,match='exact 64-KB SRAM'):
        generate('ev29g58a',tmp_path/'platform',revision=2)
