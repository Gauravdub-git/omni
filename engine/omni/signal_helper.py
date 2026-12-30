"""Deliver Ctrl+C or Ctrl+Break to one service's private console.

Runs as a short-lived, console-less process: attach to the service's console,
raise the event there, exit. Usage: signal_helper.py ctrl_c|ctrl_break PID...
"""

import ctypes
import sys
import time


def main() -> int:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    event = {"ctrl_c": 0, "ctrl_break": 1}[sys.argv[1]]
    handler = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_uint)(lambda _event: 1)
    kernel32.FreeConsole()
    for pid in sys.argv[2:]:
        if kernel32.AttachConsole(int(pid)):
            kernel32.SetConsoleCtrlHandler(handler, 1)
            sent = kernel32.GenerateConsoleCtrlEvent(event, 0)
            time.sleep(0.05)
            kernel32.FreeConsole()
            return 0 if sent else 2
    return 1


sys.exit(main())
