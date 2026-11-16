"""Build the Rotary/OLED example with GNU Arm and the reviewed DFP startup.

The MPLAB/XC32 project remains available. This alternative builds the same
application and Harmony initialization with this repository's GCC startup.
"""
import argparse
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cross', default='arm-none-eabi-')
    args = parser.parse_args()
    firmware = ROOT / 'examples/mplab/rotary_oledc_angle/firmware'
    config = firmware / 'src/config/pic32cm_mc00_curiosity_pro'
    output = firmware / ('pic32cm_mc00_curiosity_pro.X/dist/'
                         'pic32cm_mc00_curiosity_pro/production/'
                         'pic32cm_mc00_curiosity_pro.X.production.elf')
    output.parent.mkdir(parents=True, exist_ok=True)
    startup = ROOT / 'firmware/hello/dfp/startup_pic32cm1216mc00048.c'
    sources = [firmware / 'src/main.c', config / 'initialization.c', startup]
    sources += sorted((config / 'peripheral').glob('*/*.c'))
    # GCC's crti/crtn supply the _init/_fini used by newlib initialization.
    compiler = args.cross + 'gcc'
    architecture = ['-mcpu=cortex-m0plus', '-mthumb']
    crt = [subprocess.check_output([compiler, *architecture,
            '-print-file-name=' + name], text=True).strip()
           for name in ('crti.o', 'crtn.o')]
    command = [compiler, *architecture, '-Os', '-g', '-std=gnu11',
               '-ffunction-sections', '-fdata-sections', '-nostartfiles',
               '--specs=nano.specs', '-Wl,--gc-sections',
               '-Wl,--entry=Reset_Handler',
               '-T' + str(ROOT / 'firmware/hello/dfp/pic32cm1216mc00048_flash.ld')]
    for include in [firmware / 'src', config,
                    firmware / 'src/packs/PIC32CM1216MC00048_DFP',
                    firmware / 'src/packs/CMSIS/CMSIS/Core/Include',
                    firmware / 'src/packs/CMSIS']:
        command += ['-I' + str(include)]
    subprocess.run([*command, crt[0], *map(str, sources), crt[1],
                    '-o', str(output)], check=True)
    print(output)


if __name__ == '__main__':
    main()
