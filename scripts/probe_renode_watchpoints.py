"""Probe Renode/GDB read, write and access watches using the debugprobe ELF.

This bypasses DAP only to distinguish backend support from adapter support.
It does not qualify the PP chat/UI path or program any physical device.
"""
from __future__ import annotations

import argparse
import ast
import asyncio
import contextlib
import hashlib
import json
import re
import socket
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.pp_renode.run import find_renode
from tools.pp_renode.session import RenodeSession
from tools.pp_renode.assembly import key as model_key, renode_id
from tools.pp_web import process_guard

PREFIX = 'PP_WATCH_JSON:'
SCRIPT = r'''
set confirm off
set pagination off
set remotetimeout 10
target remote __ENDPOINT__
break debugprobe_checkpoint
continue
python
import gdb,json
stops=[]
def capture(event):
    stops.append(dict(event=type(event).__name__,breakpoints=[dict(number=b.number,type=b.type) for b in getattr(event,'breakpoints',[])]))
def state():
    return dict(pc=int(gdb.selected_frame().read_register('pc')),iteration=int(gdb.parse_and_eval('debug_iteration')),value=int(gdb.parse_and_eval('debug_value')),visits=int(gdb.parse_and_eval('debug_visits')))
result=dict(gdb_version=gdb.VERSION,gate=state(),did=int(gdb.parse_and_eval('*(unsigned int*)__DID_ADDRESS__')),expected_type=dict(write=gdb.BP_HARDWARE_WATCHPOINT,read=gdb.BP_READ_WATCHPOINT,readWrite=gdb.BP_ACCESS_WATCHPOINT)['__ACCESS__'])
gdb.events.stop.connect(capture)
end
delete breakpoints
__WATCH__ debug_value
python result['installed']=[dict(number=b.number,type=b.type) for b in gdb.breakpoints()]
continue
python result['first']=dict(state=state(),event=stops[-1]);result['watchpoints']=gdb.execute('info breakpoints',to_string=True)
__SECOND__
delete breakpoints
python result['after_removal']=[dict(number=b.number,type=b.type) for b in (gdb.breakpoints() or [])]
break debugprobe_checkpoint
continue
python result['negative']=dict(state=state(),event=stops[-1]);result['stop_count']=len(stops);print('PP_WATCH_JSON:'+json.dumps(result,sort_keys=True))
delete breakpoints
detach
quit
'''


def digest(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def require(condition, detail):
    if not condition:
        raise ValueError(detail)


def validate_observations(observed, access, expected_did):
    """Reject plausible values without the correct registered watch and stop order."""
    require(access in ('write', 'read', 'readWrite'), 'Unknown access mode')
    require(observed['did'] == expected_did, 'Exact device/revision DID mismatch')
    gate = observed['gate']
    require(gate['iteration'] == 1 and gate['visits'] == 0 and gate['value'] == 0, 'Not at first checkpoint')
    installed = observed['installed']
    require(len(installed) == 1 and type(installed[0]['number']) is int and installed[0]['number'] > 0,
            'Expected one registered GDB watchpoint')
    require(installed[0]['type'] == observed['expected_type'], 'Wrong GDB watchpoint access type')
    require(observed['stop_count'] == (3 if access == 'readWrite' else 2), 'Unexpected stop count')
    require(observed['after_removal'] == [], 'Watchpoint removal was incomplete')
    for name, visits in [('first', 1 if access == 'read' else 0)] + ([('second', 1)] if access == 'readWrite' else []):
        halt = observed[name]
        require(halt['event']['event'] == 'BreakpointEvent' and halt['event']['breakpoints'] == installed,
                'Stop did not name the actual registered watchpoint')
        state = halt['state']
        require(state['iteration'] == 1 and state['value'] == 0x50500001 and state['visits'] == visits,
                'Stop occurred at the wrong firmware access phase')
        require(type(state['pc']) is int and state['pc'] > 0 and state['pc'] != gate['pc'], 'Watch PC did not move from the gate')
    if access == 'readWrite':
        require(observed['first']['state']['pc'] != observed['second']['state']['pc'], 'Write and read must be distinct instructions')
    negative = observed['negative']
    state = negative['state']
    require(state == dict(pc=gate['pc'], iteration=2, value=0x50500001, visits=1), 'Unexpected stop after watch removal')
    event = negative['event']
    require(event['event'] == 'BreakpointEvent' and len(event['breakpoints']) == 1,
            'Negative control did not hit the second checkpoint')
    require(event['breakpoints'][0]['number'] != installed[0]['number'] and event['breakpoints'][0]['type'] != observed['expected_type'],
            'Removed watchpoint appeared in negative-control stop')


def did_identity(descriptor, revision):
    require(type(revision) is int and revision in descriptor['core']['revisions'].values(), 'Revision is not declared for this device')
    dsu = next(i for i in descriptor['instances'] if i['name'] == 'DSU')
    did = next(r for view in descriptor['ips'][dsu['ip']]['views'] for r in view['registers'] if r['name'] == 'DID')
    core = descriptor['core']
    revision_mask = (~core['dsu_did_mask']) & 0xffffffff
    unit = revision_mask & -revision_mask
    require(unit != 0 and revision * unit <= revision_mask, 'Revision does not fit the descriptor DID mask')
    return dict(address=dsu['base'] + did['offset'], value=(core['dsu_did_signature'] & core['dsu_did_mask']) | revision * unit)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


async def case(args, board, access, root, identity):
    events = []
    session = RenodeSession(board, args.elf, lambda e: events.append(e) if len(events) < 200 else None,
                            cpu_hz=48_000_000, hold=True, pace=False, revision=args.revision,
                            before_start=('cpu MaximumBlockSize 1',))
    row = dict(access=access, scope='Owned Renode process and direct GDB; no DAP or physical programming')
    process = owned_renode = None
    try:
        await asyncio.wait_for(session.start(), args.timeout)
        owned_renode = session.proc
        row['renode_pid'] = session.proc.pid
        endpoint = await asyncio.wait_for(session.start_gdb(free_port()), 15)
        require(re.fullmatch(r'127\.0\.0\.1:\d+', endpoint), 'Endpoint was not loopback')
        await session.release()
        row['endpoint'] = endpoint
        generated = Path(session._tmp.name)
        row['generated_inputs'] = {p.name: dict(sha256=digest(p), text=p.read_text(encoding='utf8'))
                                   for p in sorted(generated.iterdir()) if p.suffix in ('.resc', '.repl', '.py')}
        loaded = [Path(ast.literal_eval(match.group(1))) for p in row['generated_inputs'].values()
                  for match in re.finditer(r'^Assembly\.LoadFrom\((.+)\)$', p['text'], re.M)]
        row['loaded_model_files'] = {str(p): digest(p) for p in loaded}
        second = "continue\npython result['second']=dict(state=state(),event=stops[-1])" if access == 'readWrite' else ''
        script = SCRIPT.replace('__ENDPOINT__', endpoint).replace('__WATCH__', dict(write='watch', read='rwatch', readWrite='awatch')[access]).replace('__SECOND__', second).replace('__ACCESS__', access).replace('__DID_ADDRESS__', hex(identity['address']))
        command_file = root / (access + '.gdb')
        command_file.write_text(script, encoding='utf8')
        row['commands_sha256'] = digest(command_file)
        process = await asyncio.create_subprocess_exec(str(args.gdb), '--batch', '--nx', '--quiet', '-se', str(args.elf), '-x', str(command_file),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        row['gdb_pid'] = process.pid
        stdout, stderr = await asyncio.wait_for(process.communicate(), args.timeout)
        row.update(exit_code=process.returncode, stdout=stdout.decode('utf8', errors='replace'), stderr=stderr.decode('utf8', errors='replace'))
        lines = [line[len(PREFIX):] for line in row['stdout'].splitlines() if line.startswith(PREFIX)]
        require(process.returncode == 0 and len(lines) == 1, 'GDB failed or omitted its single structured result')
        row['observed'] = json.loads(lines[0])
        validate_observations(row['observed'], access, identity['value'])
        row['ok'] = True
    except Exception as error:
        row.update(ok=False, error=repr(error))
    finally:
        if process and process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
        if session._tmp:
            target = Path(session._tmp.name).resolve()
            require(target.parent == Path(tempfile.gettempdir()).resolve() and target.name.startswith('pp-renode-'), 'Unsafe temporary cleanup path')
        owned_renode = owned_renode or session.proc
        await session.stop()
        row['renode_returncode'] = owned_renode.returncode if owned_renode else None
        row['gdb_returncode'] = process.returncode if process else None
        row['cleanup_completed'] = (owned_renode is None or owned_renode.returncode is not None) and (process is None or process.returncode is not None)
        row['ok'] = row.get('ok', False) and row['cleanup_completed']
    return row


async def run(args):
    board_file = ROOT/'tools/pp_web/boards'/args.board/'board.json'
    board = json.loads(board_file.read_text(encoding='utf8'))
    require(board['id'] == args.board and re.fullmatch(r'[a-z0-9_-]+', board['device']), 'Invalid catalog device identity')
    device_file = ROOT/'devices'/(board['device']+'.json')
    descriptor = json.loads(device_file.read_text(encoding='utf8'))
    require(descriptor['device']['name'].lower() == board['device'], 'Catalog/descriptor device mismatch')
    identity = did_identity(descriptor, args.revision)
    renode = find_renode()
    inputs = [Path(__file__), board_file, device_file, *sorted((ROOT/'tools/pp_renode').glob('*.py')), *sorted((ROOT/'tools/pp_renode/models').glob('*.cs'))]
    report = dict(schema='pp-renode-watchpoint-probe/1', ok=False, scope='Direct Renode/GDB backend qualification, not PP DAP/UI acceptance', board=args.board,
                  device=board['device'], revision=args.revision, identity=identity,
                  started_utc=datetime.now(timezone.utc).isoformat(), elf=str(args.elf), elf_sha256=digest(args.elf),
                  gdb=str(args.gdb), gdb_sha256=digest(args.gdb), renode=str(renode), renode_runtime_id=renode_id(renode),
                  runtime_sha256={str(p): digest(p) for p in [renode, renode.parent/'Renode.dll', renode.parent/'Infrastructure.dll']},
                  model_key=model_key(renode), source_sha256={str(p.relative_to(ROOT)): digest(p) for p in inputs},
                  process_guard=process_guard.status(), cases=[])
    with tempfile.TemporaryDirectory(prefix='pp-watch-probe-') as folder:
        root = Path(folder).resolve()
        require(root.parent == Path(tempfile.gettempdir()).resolve() and root.name.startswith('pp-watch-probe-'), 'Unsafe command cleanup path')
        for access in ['write', 'read', 'readWrite']:
            row = await case(args, board, access, root, identity)
            report['cases'].append(row)
            args.report.write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
            print(json.dumps(dict(access=access, ok=row['ok'], error=row.get('error'))), flush=True)
    report['inputs_unchanged'] = digest(args.elf) == report['elf_sha256'] and digest(args.gdb) == report['gdb_sha256'] and all(digest(ROOT/p) == sha for p,sha in report['source_sha256'].items()) and renode_id(renode) == report['renode_runtime_id']
    report['inputs_unchanged'] = report['inputs_unchanged'] and all(digest(Path(p)) == sha for p,sha in report['runtime_sha256'].items()) and all(digest(Path(p)) == sha for row in report['cases'] for p,sha in row.get('loaded_model_files', {}).items())
    report.update(ok=report['inputs_unchanged'] and all(c['ok'] and c['cleanup_completed'] for c in report['cases']), finished_utc=datetime.now(timezone.utc).isoformat())
    args.report.write_text(json.dumps(report, indent=2)+'\n', encoding='utf8')
    return 0 if report['ok'] else 1


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--board', required=True)
    ap.add_argument('--revision', type=int, required=True)
    ap.add_argument('--elf', type=Path, required=True)
    ap.add_argument('--gdb', type=Path, required=True)
    ap.add_argument('--report', type=Path, required=True)
    ap.add_argument('--timeout', type=int, default=40)
    args = ap.parse_args()
    args.elf = args.elf.resolve()
    args.gdb = args.gdb.resolve()
    if not re.fullmatch(r'[a-z0-9-]+', args.board) or not (ROOT/'tools/pp_web/boards'/args.board/'board.json').is_file() or not args.elf.is_file() or not args.gdb.is_file() or args.report.exists() or not args.report.parent.is_dir() or not 5 <= args.timeout <= 120:
        ap.error('Use an existing board/ELF/GDB, a fresh report and a bounded timeout')
    process_guard.install()
    return asyncio.run(run(args))


if __name__ == '__main__':
    raise SystemExit(main())
