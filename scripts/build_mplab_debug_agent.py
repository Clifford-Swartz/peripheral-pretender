"""Build PP's small, exact-class MPLAB instruction-breakpoint correction.

Use a JDK 21 javac, or --java plus a local Eclipse ECJ 3.40 compiler jar.
The compiler is a build input, not distributed with PP. The resulting agent
uses the reviewed backend's Java 21 runtime and its bundled ASM implementation.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
import zipfile


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--javac', default='javac')
    ap.add_argument('--java')
    ap.add_argument('--ecj', type=Path)
    args = ap.parse_args()
    if bool(args.ecj) != bool(args.java):
        ap.error('--java and --ecj must be supplied together')
    root = Path(__file__).resolve().parents[1]
    source = root/'vscode/hardware-worker/java/InstructionBreakpointFix.java'
    cause = source.with_name('NativeWatchpointCause.java')
    output = source.parents[1]/'instruction-breakpoint-fix.jar'
    with tempfile.TemporaryDirectory(prefix='pp-mplab-agent-') as build:
        command = ([args.java, '-jar', str(args.ecj)] if args.ecj else [args.javac])
        command += ['-source', '21', '-target', '21', '--add-exports',
                    'java.base/jdk.internal.org.objectweb.asm=ALL-UNNAMED', '-d', build, str(source), str(cause)]
        subprocess.run(command, check=True)
        with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            files = {'META-INF/MANIFEST.MF': b'Manifest-Version: 1.0\nPremain-Class: pp.mplab.InstructionBreakpointFix\n\n'}
            files.update({p.relative_to(build).as_posix(): p.read_bytes() for p in Path(build).rglob('*.class')})
            for name, data in sorted(files.items()):
                entry = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
                entry.compress_type = zipfile.ZIP_DEFLATED
                archive.writestr(entry, data)
    manifest = dict(id='mplab-debugger-fixes-5', backend='0.4.1065', java=21,
                    device='PIC32CM5164JH01048',
                    original_class_sha256='ae4a977a95d0eeb105b1e6bdd4a508d39311ec43dfc86f9fa20bab3d63e2a883',
                    data_handler_sha256='edc2cf48873463caac49533a45d15af8a412087bcdedaeb8ec78ef27436281ab',
                    dwarf_subprogram_sha256='080d05e6ea50243762a121293333e4cb071072c601e4c4b587d6ded8f08a672b',
                    dwarf_aranges_sha256='34aca3cf60bfb65ee6b7a4806970b9d580ff3627e6324bb897c6530e22ef0a13',
                    dwarf_line_machine_sha256='450a2ddaab32ce1f5c510c298e1b902d17a4bbe47430f81c9a7d9de03eaa6b9c',
                    run_loop_sha256='6322b5ba163e946447813189cec8e58b50c4ed1b81f1a984ec442e66b770d740',
                    debugger_state_sha256='6be655c7e1e6cac51ba26d705f83d0a7b959bd6aabecf4c628a1e1564d8bcf72',
                    debug_handler_sha256='9e202d7f20e9abb63e9041ed785e7360ed203627382ee3c6c747ff4ef896f67b',
                    debug_adapter_sha256='72ea4ed536a9725f535973b4e91112b29923b69cd15e5025fd31714cec995529',
                    cause_source_sha256=hashlib.sha256(cause.read_bytes()).hexdigest(),
                    source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
                    jar_sha256=hashlib.sha256(output.read_bytes()).hexdigest())
    output.with_suffix('.json').write_text(json.dumps(manifest, indent=2)+'\n', encoding='utf8')
    print(json.dumps(manifest))


if __name__ == '__main__':
    main()
