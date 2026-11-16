"""Keep this CLI engine and its descendants in an owned Windows job.

Only the CLI calls install(), before any emulator starts. Imports and embedded
test servers never change their host's process lifetime. The unnamed job handle
is non-inheritable and deliberately lives until OS process teardown.
"""
import os

_job = None


def status():
    return dict(kind='windows-job' if os.name == 'nt' else 'platform-default',
                active=_job is not None, owner_pid=os.getpid())


def install():
    global _job
    if os.name != 'nt' or _job is not None:
        return status()
    import ctypes as c
    from ctypes import wintypes as w

    class Basic(c.Structure):
        _fields_ = [('PerProcessUserTimeLimit', c.c_longlong),
                    ('PerJobUserTimeLimit', c.c_longlong), ('LimitFlags', w.DWORD),
                    ('MinimumWorkingSetSize', c.c_size_t), ('MaximumWorkingSetSize', c.c_size_t),
                    ('ActiveProcessLimit', w.DWORD), ('Affinity', c.c_size_t),
                    ('PriorityClass', w.DWORD), ('SchedulingClass', w.DWORD)]

    class IO(c.Structure):
        _fields_ = [(name, c.c_ulonglong) for name in
                    ['ReadOperationCount', 'WriteOperationCount', 'OtherOperationCount',
                     'ReadTransferCount', 'WriteTransferCount', 'OtherTransferCount']]

    class Extended(c.Structure):
        _fields_ = [('BasicLimitInformation', Basic), ('IoInfo', IO),
                    ('ProcessMemoryLimit', c.c_size_t), ('JobMemoryLimit', c.c_size_t),
                    ('PeakProcessMemoryUsed', c.c_size_t), ('PeakJobMemoryUsed', c.c_size_t)]

    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [c.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, c.c_int, c.c_void_p, w.DWORD]
    kernel.SetInformationJobObject.restype = w.BOOL
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.AssignProcessToJobObject.restype = w.BOOL
    kernel.CloseHandle.argtypes = [w.HANDLE]
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    limits = Extended()
    limits.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    try:
        if not kernel.SetInformationJobObject(handle, 9, c.byref(limits), c.sizeof(limits)):
            raise c.WinError(c.get_last_error())
        if not kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess()):
            raise c.WinError(c.get_last_error())
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    _job = handle
    return status()
