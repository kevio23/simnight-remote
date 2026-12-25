"""Start the app by itself when iRacing starts (Windows, no admin rights).

Turning it on copies a small helper, SimNightAutoStart.exe, to
%LOCALAPPDATA%\\<app>\\autostart and adds one entry for this Windows user under
HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run, so it starts at sign-in.
Every 5 seconds the helper looks through the list of running program names. When
iRacing appears it opens the app once, minimised. That's all it does: it uses no
network, never touches iRacing itself, and writes no files.

The helper runs from its own folder so it never locks the app's folder, and a new
version can be unzipped over the old one while it's running.

Shared by SimNight and SimNight Remote. Standard library only, so the helper
stays small.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HELPER_VERSION = 1          # raise this when the helper changes, so it gets replaced
HELPER_EXE = "SimNightAutoStart.exe"
POLL_SECONDS = 5
GONE_AFTER = 3              # checks in a row without iRacing before it counts as closed
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
RUN_MAX = 260               # Windows' limit for a Run entry
SYNCHRONIZE = 0x00100000
EVENT_MODIFY_STATE = 0x0002
ERROR_ALREADY_EXISTS = 183

_held = []                  # handles kept open for as long as this process lives


def is_iracing(name: str) -> bool:
    """iRacing's own window (iRacingUI.exe) or the sim (iRacingSim64DX11.exe and
    any later variant). Not iRacingService64.exe, which is always running."""
    name = name.lower()
    return name == "iracingui.exe" or (name.startswith("iracingsim") and name.endswith(".exe"))


class Trigger:
    """Says "open the app" once each time iRacing starts. Closing the app while
    iRacing is still open doesn't bring it back."""

    def __init__(self):
        self.up = False
        self.misses = 0

    def update(self, running: bool) -> bool:
        if running:
            self.misses = 0
            started, self.up = not self.up, True
            return started
        self.misses += 1
        if self.misses >= GONE_AFTER:
            self.up = False
        return False


# ------------------------------------------------------------------ Windows
def _k32():
    import ctypes
    from ctypes import wintypes as w
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateMutexW.restype = k.OpenMutexW.restype = w.HANDLE
    k.CreateEventW.restype = k.OpenEventW.restype = w.HANDLE
    k.CreateToolhelp32Snapshot.restype = w.HANDLE
    k.CreateMutexW.argtypes = [w.LPVOID, w.BOOL, w.LPCWSTR]
    k.OpenMutexW.argtypes = k.OpenEventW.argtypes = [w.DWORD, w.BOOL, w.LPCWSTR]
    k.CreateEventW.argtypes = [w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR]
    k.SetEvent.argtypes = k.CloseHandle.argtypes = [w.HANDLE]
    k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k.WaitForSingleObject.restype = w.DWORD
    k.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    return k


def process_names() -> list[str]:
    """Names of the running programs, from Windows' own process list."""
    import ctypes
    from ctypes import wintypes as w

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", w.DWORD),
                    ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD),
                    ("pcPriClassBase", w.LONG), ("dwFlags", w.DWORD),
                    ("szExeFile", w.WCHAR * 260)]
    k = _k32()
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [w.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    snap = k.CreateToolhelp32Snapshot(0x2, 0)           # TH32CS_SNAPPROCESS
    if not snap or snap == w.HANDLE(-1).value:
        return []
    names, entry = [], PROCESSENTRY32W()
    entry.dwSize = ctypes.sizeof(entry)
    try:
        more = k.Process32FirstW(snap, ctypes.byref(entry))
        while more:
            names.append(entry.szExeFile)
            more = k.Process32NextW(snap, ctypes.byref(entry))
    finally:
        k.CloseHandle(snap)
    return names


def _claim_mutex(name: str) -> bool:
    import ctypes
    h = _k32().CreateMutexW(None, False, name)
    err = ctypes.get_last_error()
    if not h:
        return True                                     # can't tell: carry on
    if err == ERROR_ALREADY_EXISTS:
        _k32().CloseHandle(h)
        return False
    _held.append(h)
    return True


def _mutex_exists(name: str) -> bool:
    k = _k32()
    h = k.OpenMutexW(SYNCHRONIZE, False, name)
    if h:
        k.CloseHandle(h)
    return bool(h)


def claim_app(app: str) -> bool:
    """False if this app is already running for this Windows user."""
    return sys.platform != "win32" or _claim_mutex(f"Local\\{app}.App")


def alert(app: str, text: str) -> None:
    """Show a problem when the app was opened minimised, where nobody would see the console."""
    if sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, text.strip(), app, 0x30)     # warning icon


# ------------------------------------------------------------------ on / off
def helper_dir(app: str) -> Path:
    return Path(os.environ["LOCALAPPDATA"]) / app / "autostart"


def _wanted() -> dict:
    return {"version": HELPER_VERSION, "app": str(Path(sys.executable).resolve()), "args": ["--auto"]}


def _installed(app: str) -> dict:
    try:
        data = json.loads((helper_dir(app) / "watch.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, KeyError):
        return {}


def _reg_value(key: str, name: str):
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _run_name(app: str) -> str:
    return f"{app} auto-start"


def available() -> bool:
    return sys.platform == "win32" and bool(getattr(sys, "frozen", False))


def enabled(app: str) -> bool:
    return available() and _reg_value(RUN_KEY, _run_name(app)) is not None


def _switched_off_in_windows(app: str) -> bool:
    """Someone switched it off in Settings > Apps > Startup (or Task Manager)."""
    v = _reg_value(APPROVED_KEY, _run_name(app))
    return isinstance(v, bytes) and len(v) > 0 and bool(v[0] & 1)


def _stop_helper(app: str) -> bool:
    """Ask a running helper to finish. True if one was running."""
    k = _k32()
    if not _mutex_exists(f"Local\\{app}.AutoStart"):
        return False
    h = k.OpenEventW(EVENT_MODIFY_STATE, False, f"Local\\{app}.AutoStartStop")
    if h:
        k.SetEvent(h)
        k.CloseHandle(h)
    for _ in range(50):
        if not _mutex_exists(f"Local\\{app}.AutoStart"):
            return True
        time.sleep(0.1)
    raise RuntimeError("the auto-start helper is still running; restart the PC and try again")


def _remove_helper_files(app: str) -> None:
    folder = helper_dir(app)
    for attempt in range(20):           # Windows can hold the files for a moment after it exits
        if not folder.exists():
            return
        try:
            shutil.rmtree(folder)
            return
        except OSError:
            if attempt == 19:
                raise
            time.sleep(0.25)


def _child_env() -> dict:
    env = dict(os.environ)
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"      # the other exe is its own app, not part of this one
    return env


def _spawn(cmd: list[str], cwd: str, **kw):
    import ctypes
    ctypes.windll.kernel32.SetDllDirectoryW(None)   # don't pass our DLL folder on (PyInstaller docs)
    return subprocess.Popen(cmd, cwd=cwd, env=_child_env(), close_fds=True, **kw)


def _install(app: str, start: bool) -> None:
    import winreg
    bundled = Path(sys.executable).resolve().parent / "autostart"
    if not (bundled / HELPER_EXE).exists():
        raise RuntimeError(f"{bundled / HELPER_EXE} is missing. Unzip the whole download again.")
    folder = helper_dir(app)
    command = f'"{folder / HELPER_EXE}"'
    if len(command) > RUN_MAX:
        raise RuntimeError("the Windows user folder's path is too long for a startup entry")
    _stop_helper(app)
    _remove_helper_files(app)
    shutil.copytree(bundled, folder)
    (folder / "watch.json").write_text(json.dumps({"name": app, **_wanted()}, indent=2), encoding="utf-8")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, _run_name(app), 0, winreg.REG_SZ, command)
    if start:
        _spawn([str(folder / HELPER_EXE)], str(folder))


def turn_on(app: str) -> None:
    _install(app, start=True)


def turn_off(app: str) -> None:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
            winreg.DeleteValue(k, _run_name(app))
    except FileNotFoundError:
        pass
    _stop_helper(app)
    _remove_helper_files(app)


def refresh(app: str) -> None:
    """After an upgrade or a move, point auto-start at the copy that's running now.
    Does nothing when auto-start is off."""
    try:
        if not enabled(app):
            return
        have = _installed(app)
        if all(have.get(k) == v for k, v in _wanted().items()):
            return
        _install(app, start=_mutex_exists(f"Local\\{app}.AutoStart"))
        print("  auto-start now opens this version")
    except Exception as e:              # never stop the app over this
        print(f"! couldn't update auto-start: {e}")


def command(app: str, choice: str) -> int:
    """--autostart on / off"""
    if not available():
        print(f"Auto-start only works with the packaged {app}.exe on Windows.")
        return 1
    try:
        if choice == "on":
            turn_on(app)
            print(f"Auto-start is ON: {app} opens by itself, minimised, whenever iRacing starts.")
            if _switched_off_in_windows(app):
                print("Windows has it switched off at sign-in. Go to Settings > Apps > Startup and "
                      f'switch on "{HELPER_EXE[:-4]}".')
        else:
            turn_off(app)
            print(f"Auto-start is OFF. Open {app}.exe yourself from now on.")
        return 0
    except Exception as e:
        print(f"Couldn't change auto-start: {e}")
        return 1


# ------------------------------------------------------------------ the helper
def _open_app(cfg: dict) -> None:
    exe = Path(cfg.get("app") or "")
    if not exe.is_file():               # the app's folder was deleted or moved
        return
    si = subprocess.STARTUPINFO()
    si.dwFlags = subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 7                  # SW_SHOWMINNOACTIVE: minimised, iRacing keeps the focus
    _spawn([str(exe), *map(str, cfg.get("args") or [])], str(exe.parent), startupinfo=si,
           creationflags=subprocess.CREATE_NEW_CONSOLE)


def helper_main() -> int:
    """SimNightAutoStart.exe"""
    if sys.platform != "win32":
        return 1
    here = Path(sys.executable).resolve().parent / "watch.json"

    def config() -> dict:
        try:
            return json.loads(here.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    app = config().get("name")
    if app not in ("SimNight", "SimNightRemote") or not _claim_mutex(f"Local\\{app}.AutoStart"):
        return 1
    k = _k32()
    stop = k.CreateEventW(None, True, False, f"Local\\{app}.AutoStartStop")
    if not stop:
        return 1
    import ctypes
    k.SetPriorityClass(ctypes.c_void_p(-1), 0x00004000)     # this process: BELOW_NORMAL_PRIORITY_CLASS
    trigger = Trigger()
    while True:
        if trigger.update(any(map(is_iracing, process_names()))) and not _mutex_exists(f"Local\\{app}.App"):
            try:
                _open_app(config())
            except OSError:
                pass                    # blocked or half-unzipped: try again next time iRacing starts
        if k.WaitForSingleObject(stop, POLL_SECONDS * 1000) == 0:
            return 0
