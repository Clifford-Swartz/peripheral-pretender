"""Check MCC-generated PA00 direction in an isolated MC00 simulator."""
import argparse
import asyncio
import hashlib
import json
import re
from pathlib import Path

from tools.pp_web.session import Session


async def verify(elf, output):
    session = Session('pic32cm-mc00-cpro', elf, lambda event: None, trace=False)
    report = {'elf': str(elf.resolve()), 'elf_sha256': hashlib.sha256(elf.read_bytes()).hexdigest()}
    try:
        await session.start()
        deadline = asyncio.get_running_loop().time() + 10
        while True:
            # PIC32CM1216MC00048 device header: PORT base 0x41000000, GROUP[0].DIR offset 0.
            memory = await session.qmp.execute('human-monitor-command', **{'command-line': 'xp /1wx 0x41000000'})
            match = re.search(r':\s*0x([0-9a-fA-F]+)', memory)
            direction = int(match[1], 16) if match else 0
            if direction & 1:
                break
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError(f'PA00 was not configured as output: {memory}')
            await asyncio.sleep(.1)
        report.update(ok=True, pin='PA00', direction='output', port_dir_address='0x41000000', port_dir=hex(direction), qmp_memory=memory)
    except Exception as error:
        report.update(ok=False, error=repr(error))
        raise
    finally:
        await session.stop()
        output.write_text(json.dumps(report, indent=2), encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('elf', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    asyncio.run(verify(args.elf, args.output))
