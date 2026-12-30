"""Create Omni.lnk in the Omni folder: a double-click launcher with no terminal window."""

import sys
from pathlib import Path

import pythoncom
from win32com.shell import shell

HOME = Path(__file__).resolve().parents[1]


def make(name: str, arguments: str, description: str) -> Path:
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    link.SetPath(str(HOME / ".venv" / "Scripts" / "pythonw.exe"))
    link.SetArguments(arguments)
    # The engine package is found through the working folder.
    link.SetWorkingDirectory(str(HOME / "engine"))
    link.SetIconLocation(str(HOME / "scripts" / "omni.ico"), 0)
    link.SetDescription(description)
    target = HOME / name
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(target), True)
    return target


if __name__ == "__main__":
    print("Created", make("Omni.lnk", "-m omni.launcher", "Open Omni"))
    sys.exit(0)
