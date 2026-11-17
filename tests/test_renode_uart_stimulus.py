from pathlib import Path
import pytest
from tools.pp_renode.run import run


@pytest.mark.parametrize('data,delay',[
    (b'',0.01),(b'x'*1025,0.01),('not bytes',0.01),(b'x',True),
    (b'x',-1),(b'x',1),(b'x',float('nan')),(b'x',float('inf')),
])
def test_invalid_uart_schedule_is_refused_before_starting_renode(data,delay,monkeypatch):
    from tools.pp_renode import host
    monkeypatch.setattr(host,'Host',lambda:pytest.fail('Invalid input must not start Renode'))
    with pytest.raises(ValueError):run(Path('never-executed.elf'),seconds=1,uart_input=data,uart_input_delay_s=delay)


def test_uart_and_analog_require_a_reviewed_combined_schedule(monkeypatch):
    from tools.pp_renode import host
    monkeypatch.setattr(host,'Host',lambda:pytest.fail('Invalid combined schedule must not start Renode'))
    with pytest.raises(ValueError,match='combined schedule'):
        run(Path('never-executed.elf'),seconds=1,uart_input=b'x',circuit='not-opened.cir')
