"""The reference oracle rejects plausible but broken ADC paths."""
import math
import pytest
from tools.validate_pwm_rc_adc import analyze


def transcript():
    lines=['PP PWM_RC_ADC v1 test']
    for duty in (25,50,75):
        a=math.exp(-.01*duty/100/.1004)
        b=math.exp(-.01*(1-duty/100)/.1004)
        high=(1-a)/(1-a*b);low=high*b
        for n in range(40):
            code=round((low+(high-low)*(n%10)/9)*4095)
            lines.append(f'pwm_adc duty={duty} sample={n} code={code}')
    return '\n'.join(lines)+'\nPP:EXIT 0\n'


def test_analytic_envelopes_accept_nominal_response():
    assert len(analyze(transcript()))==3


@pytest.mark.parametrize('fault',['missing','duplicate','wrong_voltage','constant','firmware_failure'])
def test_broken_paths_fail(fault):
    text=transcript()
    lines=text.splitlines()
    if fault=='missing':lines.pop(1)
    if fault=='duplicate':lines[2]=lines[1]
    if fault=='wrong_voltage':lines[1]=lines[1].split('code=')[0]+'code=4000'
    if fault=='constant':
        lines=[line.split('code=')[0]+'code='+str(round(int(line.split('duty=')[1].split()[0])*4095/100)) if 'code=' in line else line for line in lines]
    if fault=='firmware_failure':lines[-1]='PP:EXIT 1'
    with pytest.raises(ValueError):analyze('\n'.join(lines))
