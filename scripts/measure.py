#!/usr/bin/env python3
"""Runs a command and writes "<wall seconds> <user CPU seconds> <system CPU seconds> <peak resident set size in KB>",
like /usr/bin/time -f '%e %U %S %M', which macOS and Windows do not have (scripts/run-project.sh uses it there).

usage: measure.py <output file> <command> [<argument>...]

Exits with the exit code of the command. The peak memory is "-" on Windows: there is no figure for a process tree that
compares with the one of Linux.
"""
import shutil
import subprocess
import sys
import time


def windows_job():
    """A job object that holds this process and everything it starts; returns a function that gives its CPU seconds."""
    import ctypes
    from ctypes import wintypes

    class Accounting(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        _fields_ = [('user', ctypes.c_longlong), ('kernel', ctypes.c_longlong),
                    ('period_user', ctypes.c_longlong), ('period_kernel', ctypes.c_longlong),
                    ('page_faults', wintypes.DWORD), ('processes', wintypes.DWORD),
                    ('active', wintypes.DWORD), ('terminated', wintypes.DWORD)]

    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel32.QueryInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
                                                   wintypes.LPVOID)
    job = kernel32.CreateJobObjectW(None, None)
    if not job or not kernel32.AssignProcessToJobObject(job, kernel32.GetCurrentProcess()):
        raise ctypes.WinError(ctypes.get_last_error())

    def cpu():
        info = Accounting()
        if not kernel32.QueryInformationJobObject(job, 1, ctypes.byref(info), ctypes.sizeof(info), None):
            raise ctypes.WinError(ctypes.get_last_error())
        return info.user / 1e7, info.kernel / 1e7   # units of 100 ns

    return cpu


def main():
    output, command = sys.argv[1], sys.argv[2:]
    windows = sys.platform == 'win32'
    cpu = windows_job() if windows else None
    # through the PATH: Windows itself looks in System32 first, which has another timeout.exe and another bash.exe
    command[0] = shutil.which(command[0]) or command[0]
    start = time.monotonic()
    code = subprocess.call(command)
    wall = time.monotonic() - start
    if windows:
        (user, system), rss = cpu(), '-'
    else:
        import resource
        usage = resource.getrusage(resource.RUSAGE_CHILDREN)
        user, system = usage.ru_utime, usage.ru_stime
        rss = usage.ru_maxrss // 1024 if sys.platform == 'darwin' else usage.ru_maxrss   # bytes on macOS
    with open(output, 'w') as f:
        f.write(f'{wall:.2f} {user:.2f} {system:.2f} {rss}\n')
    sys.exit(128 - code if code < 0 else code)


if __name__ == '__main__':
    main()
