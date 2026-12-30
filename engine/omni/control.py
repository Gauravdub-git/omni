"""The private channel between the launcher and the engine.

A named pipe that only the signed-in Windows user can open. The launcher checks
who owns the pipe before trusting the answer, so a one-time sign-in token is
never requested from, or sent to, an unknown program.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from typing import Callable

import pywintypes
import win32api
import win32con
import win32event
import win32file
import win32pipe
import win32security
import winerror

from . import paths
from .winproc import current_user_sid

log = logging.getLogger("omni")


def _name() -> str:
    return rf"\\.\pipe\omni-{paths.INSTANCE}-{current_user_sid()}"


def acquire_single_instance():
    """A per-user mutex. Returns its handle, or None if an engine is already running."""
    handle = win32event.CreateMutex(None, False, f"Global\\omni-{paths.INSTANCE}-{current_user_sid()}")
    if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
        win32api.CloseHandle(handle)
        return None
    return handle


def _only_me() -> pywintypes.SECURITY_ATTRIBUTES:
    sid = current_user_sid()
    attrs = pywintypes.SECURITY_ATTRIBUTES()
    attrs.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"O:{sid}D:P(A;;GA;;;{sid})", win32security.SDDL_REVISION_1)
    return attrs


class ControlServer:
    def __init__(self, handler: Callable[[dict], dict]):
        self._handler = handler
        self._first = True
        self._pipe = self._create()  # fails here if something else owns the name
        threading.Thread(target=self._serve, name="control", daemon=True).start()

    def _create(self):
        mode = win32con.PIPE_ACCESS_DUPLEX if hasattr(win32con, "PIPE_ACCESS_DUPLEX") else win32pipe.PIPE_ACCESS_DUPLEX
        if self._first:
            mode |= 0x00080000  # FILE_FLAG_FIRST_PIPE_INSTANCE
            self._first = False
        return win32pipe.CreateNamedPipe(
            _name(), mode,
            win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | 0x8,  # reject remote clients
            4, 4096, 4096, 2000, _only_me())

    def _serve(self) -> None:
        pipe = self._pipe
        while True:
            try:
                try:
                    win32pipe.ConnectNamedPipe(pipe, None)
                except pywintypes.error as error:
                    if error.winerror != winerror.ERROR_PIPE_CONNECTED:
                        raise
                following = self._create()  # keep the name ours between clients
                threading.Thread(target=self._answer, args=(pipe,), daemon=True).start()
                pipe = following
            except pywintypes.error:
                log.exception("Control channel error")
                time.sleep(0.5)
                try:
                    win32pipe.DisconnectNamedPipe(pipe)
                except pywintypes.error:
                    pass

    def _answer(self, pipe) -> None:
        try:
            _, raw = win32file.ReadFile(pipe, 4096)
            reply = self._handler(json.loads(raw))
            win32file.WriteFile(pipe, json.dumps(reply).encode())
            win32file.FlushFileBuffers(pipe)
        except (pywintypes.error, ValueError, KeyError):
            pass
        finally:
            try:
                win32pipe.DisconnectNamedPipe(pipe)
                win32file.CloseHandle(pipe)
            except pywintypes.error:
                pass


def ask(command: str, timeout: float = 5) -> dict | None:
    """Send one command to the running engine. None if there isn't one."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            pipe = win32file.CreateFile(
                _name(), win32con.GENERIC_READ | win32con.GENERIC_WRITE, 0, None, win32con.OPEN_EXISTING,
                0x00100000, None)  # SECURITY_SQOS_PRESENT | anonymous: the server can't act as us
            break
        except pywintypes.error as error:
            if error.winerror == winerror.ERROR_PIPE_BUSY and time.monotonic() < deadline:
                time.sleep(0.1)
                continue
            return None
    try:
        owner = win32security.GetSecurityInfo(
            pipe, win32security.SE_KERNEL_OBJECT, win32security.OWNER_SECURITY_INFORMATION).GetSecurityDescriptorOwner()
        if win32security.ConvertSidToStringSid(owner) != current_user_sid():
            return None
        win32pipe.SetNamedPipeHandleState(pipe, win32pipe.PIPE_READMODE_MESSAGE, None, None)
        win32file.WriteFile(pipe, json.dumps({"command": command}).encode())
        _, raw = win32file.ReadFile(pipe, 4096)
        return json.loads(raw)
    except (pywintypes.error, ValueError):
        return None
    finally:
        win32file.CloseHandle(pipe)
