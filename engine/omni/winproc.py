"""Windows process supervision.

Each service runs in its own kill-on-close Job Object and its own windowless
console. The private console matters for stopping: Ctrl+C and Ctrl+Break are
delivered to every process attached to a console, so a separate one per service
means a stop signal can never reach another service or the engine.

CreateProcessW is called through ctypes because pywin32 does not expose
STARTUPINFOEX, which is needed to restrict exactly which handles a child
inherits when several services launch at the same time.
"""

from __future__ import annotations

import ctypes
import msvcrt
import os
import subprocess
import sys
import threading
from ctypes import wintypes
from pathlib import Path

import pywintypes
import win32api
import win32con
import win32event
import win32job
import win32process

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

CREATE_SUSPENDED = 0x4
CREATE_UNICODE_ENVIRONMENT = 0x400
CREATE_NO_WINDOW = 0x08000000
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
STARTF_USESTDHANDLES = 0x100
PROC_THREAD_ATTRIBUTE_HANDLE_LIST = 0x00020002
HANDLE_FLAG_INHERIT = 1


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("lpReserved", wintypes.LPWSTR),
        ("lpDesktop", wintypes.LPWSTR),
        ("lpTitle", wintypes.LPWSTR),
        ("dwX", wintypes.DWORD),
        ("dwY", wintypes.DWORD),
        ("dwXSize", wintypes.DWORD),
        ("dwYSize", wintypes.DWORD),
        ("dwXCountChars", wintypes.DWORD),
        ("dwYCountChars", wintypes.DWORD),
        ("dwFillAttribute", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("wShowWindow", wintypes.WORD),
        ("cbReserved2", wintypes.WORD),
        ("lpReserved2", ctypes.c_void_p),
        ("hStdInput", wintypes.HANDLE),
        ("hStdOutput", wintypes.HANDLE),
        ("hStdError", wintypes.HANDLE),
    ]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("hProcess", wintypes.HANDLE),
        ("hThread", wintypes.HANDLE),
        ("dwProcessId", wintypes.DWORD),
        ("dwThreadId", wintypes.DWORD),
    ]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


kernel32.CreateProcessW.argtypes = [
    wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
    wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p,
    ctypes.POINTER(PROCESS_INFORMATION),
]
kernel32.CreateProcessW.restype = wintypes.BOOL
kernel32.CreatePipe.argtypes = [
    ctypes.POINTER(wintypes.HANDLE), ctypes.POINTER(wintypes.HANDLE),
    ctypes.POINTER(SECURITY_ATTRIBUTES), wintypes.DWORD,
]
kernel32.SetHandleInformation.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.ResumeThread.argtypes = [wintypes.HANDLE]
kernel32.ResumeThread.restype = wintypes.DWORD
kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.CreateFileW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES),
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
kernel32.CreateFileW.restype = wintypes.HANDLE
kernel32.InitializeProcThreadAttributeList.argtypes = [
    ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t),
]
kernel32.UpdateProcThreadAttribute.argtypes = [
    ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t,
    ctypes.c_void_p, ctypes.c_void_p,
]
kernel32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
kernel32.SetConsoleCtrlHandler.argtypes = [ctypes.c_void_p, wintypes.BOOL]


def _check(ok: int) -> None:
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())


def _make_pipe() -> tuple[int, int]:
    """Return (read, write) handles where only the write end is inheritable."""
    attrs = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
    read, write = wintypes.HANDLE(), wintypes.HANDLE()
    _check(kernel32.CreatePipe(ctypes.byref(read), ctypes.byref(write), ctypes.byref(attrs), 1 << 16))
    _check(kernel32.SetHandleInformation(read, HANDLE_FLAG_INHERIT, 0))
    return read.value, write.value


def _open_nul() -> int:
    attrs = SECURITY_ATTRIBUTES(ctypes.sizeof(SECURITY_ATTRIBUTES), None, True)
    handle = kernel32.CreateFileW("NUL", win32con.GENERIC_READ, 3, ctypes.byref(attrs), 3, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        raise ctypes.WinError(ctypes.get_last_error())
    return handle


def _make_job():
    job = win32job.CreateJobObject(None, "")
    info = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, info)
    return job


def _env_block(env: dict[str, str]):
    body = "".join(f"{k}={v}\0" for k, v in sorted(env.items(), key=lambda kv: kv[0].upper()))
    return ctypes.create_unicode_buffer(body + "\0")


class ManagedProcess:
    """A process tree owned by a private job object."""

    def __init__(self, cmdline: str, cwd: str, env: dict[str, str], application: str | None = None):
        # A new process inherits "ignore Ctrl+C" from its parent. Clear it so
        # services can always be asked to stop politely.
        kernel32.SetConsoleCtrlHandler(None, False)
        self._lock = threading.Lock()
        self._closed = False
        self.job = _make_job()
        out_r = out_w = err_r = err_w = nul = None
        attr_list = None
        pi = PROCESS_INFORMATION()
        try:
            out_r, out_w = _make_pipe()
            err_r, err_w = _make_pipe()
            nul = _open_nul()

            size = ctypes.c_size_t()
            kernel32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
            buffer = ctypes.create_string_buffer(size.value)
            _check(kernel32.InitializeProcThreadAttributeList(buffer, 1, 0, ctypes.byref(size)))
            attr_list = buffer
            handles = (wintypes.HANDLE * 3)(nul, out_w, err_w)
            _check(kernel32.UpdateProcThreadAttribute(
                attr_list, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST, handles, ctypes.sizeof(handles), None, None))

            si = STARTUPINFOEXW()
            si.StartupInfo.cb = ctypes.sizeof(STARTUPINFOEXW)
            si.StartupInfo.dwFlags = STARTF_USESTDHANDLES
            si.StartupInfo.hStdInput = nul
            si.StartupInfo.hStdOutput = out_w
            si.StartupInfo.hStdError = err_w
            si.lpAttributeList = ctypes.cast(attr_list, ctypes.c_void_p)

            _check(kernel32.CreateProcessW(
                application, ctypes.create_unicode_buffer(cmdline), None, None, True,
                CREATE_SUSPENDED | CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT | EXTENDED_STARTUPINFO_PRESENT,
                _env_block(env), cwd, ctypes.byref(si), ctypes.byref(pi)))
            self.pid = pi.dwProcessId
            try:
                win32job.AssignProcessToJobObject(self.job, pi.hProcess)
                if kernel32.ResumeThread(pi.hThread) == 0xFFFFFFFF:
                    raise ctypes.WinError(ctypes.get_last_error())
            except BaseException:
                kernel32.TerminateProcess(pi.hProcess, 1)
                kernel32.CloseHandle(pi.hProcess)
                raise
            finally:
                kernel32.CloseHandle(pi.hThread)
            self._hprocess = pywintypes.HANDLE(pi.hProcess)
            self.stdout = msvcrt.open_osfhandle(out_r, os.O_RDONLY)
            out_r = None
            self.stderr = msvcrt.open_osfhandle(err_r, os.O_RDONLY)
            err_r = None
        except BaseException:
            self.job.Close()
            raise
        finally:
            if attr_list is not None:
                kernel32.DeleteProcThreadAttributeList(attr_list)
            for handle in (out_r, out_w, err_r, err_w, nul):
                if handle:
                    kernel32.CloseHandle(handle)

    # -- state ---------------------------------------------------------------

    def wait(self, seconds: float | None = None) -> bool:
        """Wait for the root process. True once it has exited."""
        ms = win32event.INFINITE if seconds is None else int(seconds * 1000)
        return win32event.WaitForSingleObject(self._hprocess, ms) == win32event.WAIT_OBJECT_0

    @property
    def exited(self) -> bool:
        return self.wait(0)

    @property
    def exit_code(self) -> int | None:
        return win32process.GetExitCodeProcess(self._hprocess) & 0xFFFFFFFF if self.exited else None

    def _query(self, kind):
        with self._lock:
            return None if self._closed else win32job.QueryInformationJobObject(self.job, kind)

    def active(self) -> int:
        """How many processes are still alive in the job."""
        info = self._query(win32job.JobObjectBasicAccountingInformation)
        return info["ActiveProcesses"] if info else 0

    def pids(self) -> list[int]:
        return list(self._query(win32job.JobObjectBasicProcessIdList) or [])

    def cpu_seconds(self) -> float:
        """CPU time used by every process that has ever been in the job."""
        info = self._query(win32job.JobObjectBasicAccountingInformation)
        return (info["TotalUserTime"] + info["TotalKernelTime"]) / 1e7 if info else 0.0

    # -- stopping ------------------------------------------------------------

    def signal(self, kind: str) -> bool:
        """Send ctrl_c or ctrl_break to everything on this service's console."""
        pids = self.pids()
        if not pids:
            return False
        helper = str(Path(__file__).with_name("signal_helper.py"))
        python = getattr(sys, "_base_executable", None) or sys.executable
        # The root may already be gone while children still use its console.
        ordered = ([self.pid] if self.pid in pids else []) + [p for p in pids if p != self.pid]
        try:
            done = subprocess.run(
                [python, "-I", "-S", helper, kind, *map(str, ordered[:20])],
                creationflags=subprocess.DETACHED_PROCESS, timeout=5,
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return done.returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def terminate(self) -> None:
        with self._lock:
            if not self._closed:
                try:
                    win32job.TerminateJobObject(self.job, 1)
                except pywintypes.error:
                    pass

    def close(self) -> None:
        """Release the job. Anything still inside it is killed by Windows."""
        with self._lock:
            if not self._closed:
                self._closed = True
                self.job.Close()


def current_user_sid() -> str:
    import win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    return win32security.ConvertSidToStringSid(win32security.GetTokenInformation(token, win32security.TokenUser)[0])
