"""Real MC00 Nano firmware, ngspice RC and ADC feedback against analytic bounds."""
import pytest
from tools.pp import RunOptions, run
from tools.pp_analog.ngspice import available
from tools.validate_pwm_rc_adc import ELF, CIRCUIT, analyze


@pytest.mark.qemu
def test_mc00_nano_pwm_filter_adc(qemu_path, qemu_machines):
    if not available() or not ELF.is_file() or 'pic32cm-mc00-cnano' not in qemu_machines:
        pytest.skip('Build pwm_rc_adc and install ngspice/QEMU; strict validator does not skip')
    result=run(RunOptions(elf=ELF,machine='pic32cm-mc00-cnano',qemu=qemu_path,
                          timeout_s=120,circuit=CIRCUIT))
    assert result.exit_code==0,result.uart
    assert result.analog and not result.analog['errors']
    assert not result.unimplemented_summary['total']
    assert len(analyze(result.uart))==3
