"""Verify rebuilt rotary/OLED firmware on an isolated QEMU board (no hardware)."""
import argparse
import asyncio
import base64
import hashlib
import json
from pathlib import Path

from tools.pp_web.session import Session


async def verify(elf: Path, output: Path):
    events = []
    session = Session('pic32cm-mc00-cpro,ext1=rotaryg,ext2=oledb', elf, events.append, trace=False)
    report = {'elf': str(elf.resolve()), 'elf_sha256': hashlib.sha256(elf.read_bytes()).hexdigest()}
    frames = {}

    async def frame_until(label, predicate):
        end = asyncio.get_running_loop().time() + 10
        while asyncio.get_running_loop().time() < end:
            encoded = await session.qmp.execute('qom-get', path='/machine/ext2-click', property='frame')
            frame = base64.b64decode(encoded)
            if len(frame) == 96 * 39 * 2 and predicate(frame):
                frames[label] = frame
                return frame
            await asyncio.sleep(.1)
        raise AssertionError(f'OLED {label} did not arrive')

    try:
        await session.start()
        initial = await frame_until('initial', lambda f: any(f))
        for position in (1, 2, 3):
            await session.set_click('ext1', 'position', position)
            await asyncio.sleep(.15)
        rotated = await frame_until('rotated', lambda f: any(f) and f != initial)
        await session.set_click('ext1', 'pressed', True)
        await frame_until('reset', lambda f: f == initial)
        await session.set_click('ext1', 'pressed', False)
        uart = ''.join(e['data'] for e in events if e.get('type') == 'uart')
        assert 'angle 36' in uart, uart
        report.update(ok=True, uart=uart, dimensions=[96, 39], frame_sha256={k: hashlib.sha256(v).hexdigest() for k, v in frames.items()})
        from PIL import Image
        for name, frame in frames.items():
            pixels = []
            for i in range(0, len(frame), 2):
                value = (frame[i] << 8) | frame[i+1]
                pixels.append((((value >> 11) & 31) * 255 // 31, ((value >> 5) & 63) * 255 // 63, (value & 31) * 255 // 31))
            image = Image.new('RGB', (96, 39))
            image.putdata(pixels)
            image.resize((576, 234), Image.Resampling.NEAREST).save(output.with_name(output.stem + '-' + name + '.png'))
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
