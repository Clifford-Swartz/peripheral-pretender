"""Private hardware worker job, controlled over its parent's stdio pipes.

The controller stays outside the job. A bootstrap first joins the job, closes
its inherited handle, then starts Code. Thus a controller crash cannot strand
an unassigned suspended Code process. No profile scan or PID-based kill is used.
"""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import subprocess
import sys
import time

PROTOCOL = 1
TICKS_1601 = 504911232000000000  # FILETIME -> .NET DateTime ticks, no rounding
LIMIT = 1024 * 1024
IDENTITY_EXIT_WAIT_MS = 25


class Basic(c.Structure):
    _fields_ = [('PerProcessUserTimeLimit', c.c_longlong),
                ('PerJobUserTimeLimit', c.c_longlong), ('LimitFlags', w.DWORD),
                ('MinimumWorkingSetSize', c.c_size_t), ('MaximumWorkingSetSize', c.c_size_t),
                ('ActiveProcessLimit', w.DWORD), ('Affinity', c.c_size_t),
                ('PriorityClass', w.DWORD), ('SchedulingClass', w.DWORD)]


class IO(c.Structure):
    _fields_ = [(n, c.c_ulonglong) for n in
                ['ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                 'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount']]


class Extended(c.Structure):
    _fields_ = [('BasicLimitInformation', Basic), ('IoInfo', IO),
                ('ProcessMemoryLimit', c.c_size_t), ('JobMemoryLimit', c.c_size_t),
                ('PeakProcessMemoryUsed', c.c_size_t), ('PeakJobMemoryUsed', c.c_size_t)]


def api():
    if os.name != 'nt':
        raise RuntimeError('Windows hardware jobs require Windows')
    k = c.WinDLL('kernel32', use_last_error=True)
    signatures = {
        'CreateJobObjectW': ([c.c_void_p, w.LPCWSTR], w.HANDLE),
        'SetInformationJobObject': ([w.HANDLE, c.c_int, c.c_void_p, w.DWORD], w.BOOL),
        'QueryInformationJobObject': ([w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.c_void_p], w.BOOL),
        'AssignProcessToJobObject': ([w.HANDLE, w.HANDLE], w.BOOL),
        'IsProcessInJob': ([w.HANDLE, w.HANDLE, c.POINTER(w.BOOL)], w.BOOL),
        'TerminateJobObject': ([w.HANDLE, w.UINT], w.BOOL),
        'GetCurrentProcess': ([], w.HANDLE),
        'DuplicateHandle': ([w.HANDLE, w.HANDLE, w.HANDLE, c.POINTER(w.HANDLE), w.DWORD, w.BOOL, w.DWORD], w.BOOL),
        'CloseHandle': ([w.HANDLE], w.BOOL),
        'OpenProcess': ([w.DWORD, w.BOOL, w.DWORD], w.HANDLE),
        'WaitForSingleObject': ([w.HANDLE, w.DWORD], w.DWORD),
        'GetProcessTimes': ([w.HANDLE] + [c.POINTER(w.FILETIME)] * 4, w.BOOL),
        'QueryFullProcessImageNameW': ([w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)], w.BOOL),
    }
    for name, (args, result) in signatures.items():
        fn = getattr(k, name);fn.argtypes = args;fn.restype = result
    return k


def checked(value, operation=None):
    if not value:
        error = c.WinError(c.get_last_error())
        if operation:
            error.strerror = f'{operation}: {error.strerror}'
            error.operation = operation
        raise error
    return value


def identity_error(operation, pid):
    error = c.WinError(c.get_last_error())
    error.strerror = f'{operation}(pid={pid}): {error.strerror}'
    error.operation = operation
    error.pid = pid
    return error


def identity(k, pid, job=None):
    if type(pid) is not int or not 0 < pid <= 0xffffffff:
        raise ValueError('Invalid process ID')
    handle = k.OpenProcess(0x1000 | 0x100000, False, pid)  # query + synchronize
    if not handle:
        if c.get_last_error() == 87:  # exited between enumeration and open
            return None
        raise identity_error('OpenProcess', pid)
    try:
        state = k.WaitForSingleObject(handle, 0)
        if state == 0:
            return None
        if state != 258:  # WAIT_TIMEOUT means the process is still running
            raise identity_error('WaitForSingleObject', pid)
        try:
            if job:
                member = w.BOOL()
                if not k.IsProcessInJob(handle, job, c.byref(member)):
                    raise identity_error('IsProcessInJob', pid)
                if not member.value:  # PID was reused outside our job; never adopt it
                    return None
            stamps = [w.FILETIME() for _ in range(4)]
            if not k.GetProcessTimes(handle, *(c.byref(t) for t in stamps)):
                raise identity_error('GetProcessTimes', pid)
            created = (stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime
            size = w.DWORD(32768);name = c.create_unicode_buffer(size.value)
            if not k.QueryFullProcessImageNameW(handle, 0, name, c.byref(size)):
                raise identity_error('QueryFullProcessImageNameW', pid)
            return dict(pid=pid, birth=str(created + TICKS_1601), name=Path(name.value).name)
        except OSError as error:
            # Exit can race a successful initial liveness check. Only a
            # signaled instance of this already-open process handle proves
            # it exited; a denied query or a fresh PID lookup cannot do so.
            state = k.WaitForSingleObject(handle, IDENTITY_EXIT_WAIT_MS)
            if state == 0:
                return None
            error.process_wait_state = state
            error.strerror += f' (process wait state=0x{state:08X})'
            raise
    finally:
        k.CloseHandle(handle)


def process_ids(k, job):
    capacity = 64
    while capacity <= 16384:
        class Pids(c.Structure):
            _fields_ = [('assigned', w.DWORD), ('count', w.DWORD), ('pids', c.c_size_t * capacity)]
        value = Pids()
        ok = k.QueryInformationJobObject(job, 3, c.byref(value), c.sizeof(value), None)
        if ok and value.count == value.assigned:
            return [int(pid) for pid in value.pids[:value.count]]
        if not ok and c.get_last_error() != 234:  # ERROR_MORE_DATA
            raise c.WinError(c.get_last_error())
        capacity = max(capacity * 2, value.assigned + 16)
    raise RuntimeError('Hardware job process list exceeded its bound')


def snapshot(k, job, root_pid=None):
    rows = [row for pid in process_ids(k, job) if (row := identity(k, pid, job))]
    return dict(protocol=PROTOCOL, kind='windows-job', supervisor_pid=os.getpid(),
                supervisor_birth=identity(k, os.getpid())['birth'],
                root_pid=root_pid, processes=rows)


def send(value):
    sys.stdout.write(json.dumps(value, separators=(',', ':')) + '\n');sys.stdout.flush()


def read():
    line = sys.stdin.buffer.readline(LIMIT + 1)
    if not line:
        return None
    if len(line) > LIMIT or not line.endswith(b'\n'):
        raise ValueError('Hardware job control frame exceeded its bound')
    return json.loads(line)


def bootstrap(raw_handle):
    k = api();handle = int(raw_handle)
    try:
        checked(k.AssignProcessToJobObject(handle, k.GetCurrentProcess()), 'AssignProcessToJobObject')
    finally:
        # If the controller has died, this closes the last handle and kills us
        # before any Code child can start. Otherwise its private handle owns us.
        k.CloseHandle(handle)
    data = read()
    if data is None:
        return
    argv = data.get('argv')
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and '\0' not in a for a in argv):
        raise ValueError('Supply literal hardware worker arguments')
    info = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESHOWWINDOW, wShowWindow=0)
    child = subprocess.Popen(argv, cwd=data.get('cwd'), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             startupinfo=info, creationflags=subprocess.CREATE_NO_WINDOW,
                             close_fds=True)
    send(dict(root_pid=child.pid))
    child.wait()


def verify(wait_seconds=0):
    """Read-only verification after the controller exits unexpectedly."""
    k = api();rows = read()
    if not isinstance(rows, list) or len(rows) > 16384:
        raise ValueError('Invalid hardware identity history')
    for row in rows:
        if not isinstance(row, dict) or not isinstance(row.get('birth'), str) or not row['birth'].isdigit() or not isinstance(row.get('name'), str):
            raise ValueError('Invalid hardware process identity')
    started = time.monotonic();deadline = started + wait_seconds;polls = 0;first_pending = None
    while True:
        remaining = [];errors = [];polls += 1
        for row in rows:
            try:
                live = identity(k, row.get('pid'))
                if live and live['birth'] == row['birth'] and live['name'].casefold() == row['name'].casefold():
                    remaining.append(live)
            except OSError as error:
                # A terminating process can temporarily refuse inspection.
                # It stays unconfirmed until exact inspection succeeds or the
                # bounded wait expires; access denial is never a death proof.
                errors.append(dict(pid=row['pid'], error=str(error)))
        if first_pending is None:
            first_pending = dict(remaining=remaining[:], errors=errors[:])
        if (not remaining and not errors) or time.monotonic() >= deadline:
            send(dict(protocol=PROTOCOL, remaining=remaining, errors=errors, polls=polls,
                      waited_ms=round((time.monotonic()-started)*1000), first_pending=first_pending))
            return
        time.sleep(.025)


def controller():
    k = api();job = checked(k.CreateJobObjectW(None, None), 'CreateJobObjectW');child = None;root_pid = None
    try:
        limits = Extended();limits.BasicLimitInformation.LimitFlags = 0x2000
        checked(k.SetInformationJobObject(job, 9, c.byref(limits), c.sizeof(limits)), 'SetInformationJobObject')
        send(dict(event='ready', protocol=PROTOCOL, supervisor_pid=os.getpid(),
                  supervisor_birth=identity(k, os.getpid())['birth']))
        while (request := read()) is not None:
            request_id = request.get('id')
            if type(request_id) is not int or not 0 < request_id < 2**31:
                raise ValueError('Invalid hardware control request ID')
            try:
                command = request.get('command')
                if command == 'launch':
                    if child is not None:
                        raise ValueError('Hardware job already launched')
                    inherited = w.HANDLE()
                    checked(k.DuplicateHandle(k.GetCurrentProcess(), job, k.GetCurrentProcess(),
                                              c.byref(inherited), 0, True, 2), 'DuplicateHandle')
                    try:
                        info = subprocess.STARTUPINFO(lpAttributeList={'handle_list': [inherited.value]})
                        child = subprocess.Popen([sys.executable, '-X', 'utf8', __file__, '--bootstrap', str(inherited.value)],
                                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                                 startupinfo=info, creationflags=subprocess.CREATE_NO_WINDOW, close_fds=True)
                    finally:
                        k.CloseHandle(inherited)
                    child.stdin.write((json.dumps(request['config']) + '\n').encode('utf8'));child.stdin.close()
                    # Bootstrap does only local job assignment and process creation.
                    # Its stderr cannot be filled by Code (Code uses DEVNULL).
                    line = child.stdout.readline(LIMIT + 1)
                    if not line or len(line) > LIMIT:
                        try:
                            child.wait(timeout=1)
                            detail = child.stderr.read(8192).decode('utf8', errors='replace')
                        except subprocess.TimeoutExpired:
                            detail = 'Bootstrap is still running; stderr is unconfirmed.'
                        raise RuntimeError('Hardware bootstrap did not start its owned worker: ' + detail)
                    root_pid = json.loads(line)['root_pid']
                    result = snapshot(k, job, root_pid)
                elif command == 'snapshot':
                    result = snapshot(k, job, root_pid)
                    required = request.get('required_pid')
                    if required is not None and not any(p['pid'] == required for p in result['processes']):
                        raise RuntimeError('Hardware worker is not a live member of the owned job')
                elif command == 'stop':
                    checked(k.TerminateJobObject(job, 1), 'TerminateJobObject')
                    deadline = time.monotonic() + 5
                    while process_ids(k, job) and time.monotonic() < deadline:
                        time.sleep(.02)
                    if process_ids(k, job):
                        raise RuntimeError('Owned hardware job processes did not exit; probe remains reserved')
                    send(dict(id=request_id, result=dict(snapshot(k, job, root_pid), stopped=True)))
                    break
                else:
                    raise ValueError('Unknown hardware job command')
                send(dict(id=request_id, result=result))
            except Exception as error:
                send(dict(id=request_id, error=f'Windows hardware job {command}: {error}'))
    finally:
        # EOF, malformed frames, parent loss and exceptions close the only job
        # handle after the bootstrap has joined; KILL_ON_JOB_CLOSE owns the tree.
        k.CloseHandle(job)
        if child is not None:
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass  # no PID-based fallback: parent quarantines failed cleanup


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--bootstrap':
        bootstrap(sys.argv[2])
    elif sys.argv[1:] == ['--verify']:
        verify()
    elif sys.argv[1:] == ['--verify-wait']:
        verify(5)
    elif not sys.argv[1:]:
        controller()
    else:
        raise SystemExit('Invalid private hardware job invocation')
