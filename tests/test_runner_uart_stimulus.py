from pathlib import Path
from types import SimpleNamespace
import pytest
from tools.pp.runner import RunOptions,RunnerError,_check_options,_run_renode


@pytest.mark.parametrize('kwargs',[
    dict(engine='qemu',uart_input=b'x'),dict(uart_input=b''),dict(uart_input=b'x'*1025),
    dict(uart_input='x'),dict(uart_input=b'x',uart_input_delay_s=True),
    dict(uart_input=b'x',uart_input_delay_s=float('nan')),dict(uart_input=b'x',uart_input_delay_s=-1),
    dict(uart_input=b'x',circuit='unreviewed.cir'),
])
def test_runner_rejects_invalid_uart_schedules_before_launch(kwargs):
    with pytest.raises(RunnerError):_check_options(RunOptions(elf='never-executed.elf',**{'engine':'renode',**kwargs}))


def test_runner_keeps_legacy_no_input_and_propagates_only_explicit_stimulus(monkeypatch):
    import tools.pp_renode.run as module
    from tools.pp_renode import cosim
    observed=[];receipt=dict(bytes=1,sha256='a'*64,delay_s=.02,transport='Renode console WriteChar queue')
    def run(*args,**kwargs):
        observed.append(kwargs)
        return SimpleNamespace(uart='PASS\n',firmware_exit=0,analog=None,diagnostics=None,uart_stimulus=receipt if 'uart_input' in kwargs else None)
    monkeypatch.setattr(module,'run',run);monkeypatch.setattr(cosim,'board_of_machine',lambda _: 'ev29g58a')
    legacy=_run_renode(RunOptions(elf='never.elf',engine='renode'),Path('never.elf'))
    assert 'uart_input' not in observed[-1] and 'uart_stimulus' not in legacy.to_dict()
    explicit=_run_renode(RunOptions(elf='never.elf',engine='renode',uart_input=b'x',uart_input_delay_s=.02),Path('never.elf'))
    assert observed[-1]['uart_input']==b'x' and observed[-1]['uart_input_delay_s']==.02
    assert explicit.to_dict()['uart_stimulus']==receipt
    with pytest.raises(RunnerError,match='not on the Renode engine'):
        _run_renode(RunOptions(elf='never.elf',engine='renode',input_text=b'x'),Path('never.elf'))
