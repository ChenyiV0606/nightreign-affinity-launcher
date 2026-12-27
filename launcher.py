"""Windows Steam launcher for NIGHTREIGN. Run with --check or --launch."""
import argparse
import ctypes as ct
from ctypes import wintypes as wt
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

APP_ID = "2622380"
WORKER = "EWP_LOW_Single_Clus1"
EXCLUDE = 1 << 2  # zero-based logical processor 2
QUERY = 0x1000
SET_INFORMATION = 0x0200
THREAD_QUERY = 0x0800
LAUNCH_TIMEOUT = 75


class Stop(RuntimeError):
    """A precondition changed, or a step could not be verified."""


def planned_mask(current, system, groups):
    if groups != 1 or not 8 <= system.bit_count() <= 64 or system & 0xE != 0xE:
        raise Stop("Requires one processor group with 8-64 logical CPUs including 1, 2 and 3.")
    if current != system:
        raise Stop("Steam already has custom hard affinity. Leaving it unchanged.")
    return current & ~EXCLUDE


def restore(read, write, original, temporary):
    current = read()
    if current == temporary:
        write(original)
    elif current != original:
        raise Stop("Steam affinity was changed externally. That value was preserved.")
    if read() != original:
        raise Stop("Could not confirm restoration. Check Steam affinity or restart Steam.")


@contextmanager
def temporary_mask(read, write, original, temporary):
    if read() != original:
        raise Stop("Steam affinity changed during preparation.")
    try:
        write(temporary)
        if read() != temporary:
            raise Stop("Steam did not retain the temporary mask.")
        yield
    finally:
        restore(read, write, original, temporary)


class ThreadEntry(ct.Structure):
    _fields_ = [(key, wt.DWORD) for key in
                ("size", "usage", "tid", "pid", "base", "delta", "flags")]


class GroupAffinity(ct.Structure):
    _fields_ = [("mask", ct.c_size_t), ("group", wt.WORD), ("reserved", wt.WORD * 3)]


class ProcessEntry(ct.Structure):
    _fields_ = [("size", wt.DWORD), ("usage", wt.DWORD), ("pid", wt.DWORD),
                ("heap", ct.c_size_t), ("module", wt.DWORD), ("threads", wt.DWORD),
                ("parent", wt.DWORD), ("priority", wt.LONG), ("flags", wt.DWORD),
                ("name", wt.WCHAR * 260)]


def init_windows():
    if sys.platform != "win32" or ct.sizeof(ct.c_void_p) != 8 or sys.version_info < (3, 10):
        raise Stop("Requires 64-bit Python 3.10+ on Windows 10/11.")
    global k
    k = ct.WinDLL("kernel32", use_last_error=True)
    for fn in (k.OpenProcess, k.OpenThread, k.CreateToolhelp32Snapshot, k.CreateMutexW,
               k.LocalFree, k.CreateEventW, k.OpenEventW):
        fn.restype = wt.HANDLE
    k.SetProcessAffinityMask.argtypes = [wt.HANDLE, ct.c_size_t]
    k.GetActiveProcessorGroupCount.restype = wt.WORD
    if not hasattr(k, "GetThreadDescription"):
        raise Stop("This Windows version lacks thread descriptions.")


def require(ok):
    if not ok:
        raise ct.WinError(ct.get_last_error())


@contextmanager
def handle(raw):
    require(raw and raw != wt.HANDLE(-1).value)
    h = wt.HANDLE(raw)
    try:
        yield h
    finally:
        k.CloseHandle(h)


def process_id(name):
    row = ProcessEntry()
    row.size = ct.sizeof(row)
    matches = []
    with handle(k.CreateToolhelp32Snapshot(2, 0)) as snap:
        require(k.Process32FirstW(snap, ct.byref(row)))
        while True:
            if row.name.lower() == name:
                matches.append(row.pid)
            if not k.Process32NextW(snap, ct.byref(row)):
                require(ct.get_last_error() == 18)  # ERROR_NO_MORE_FILES
                break
    if len(matches) > 1:
        raise Stop("Multiple instances of " + name + " found.")
    return matches[0] if matches else None


def steam_path():
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
        path = Path(winreg.QueryValueEx(key, "SteamExe")[0])
    if not path.drive or path.drive.startswith("\\") or not path.is_absolute():
        raise Stop("Steam must be installed on a local drive.")
    if path.name.lower() != "steam.exe" or not path.is_file():
        raise Stop("Check your Steam installation and sign in first.")
    return path


def image(h):
    length = wt.DWORD(32768)
    buf = ct.create_unicode_buffer(length.value)
    require(k.QueryFullProcessImageNameW(h, 0, buf, ct.byref(length)))
    return Path(buf.value)


def created(h):
    a, b, c, d = (ct.c_uint64() for _ in range(4))
    require(k.GetProcessTimes(h, ct.byref(a), ct.byref(b), ct.byref(c), ct.byref(d)))
    return a.value


def masks(h):
    current, system = ct.c_size_t(), ct.c_size_t()
    require(k.GetProcessAffinityMask(h, ct.byref(current), ct.byref(system)))
    return current.value, system.value


@contextmanager
def steam_handle(pid, path, writable):
    access = QUERY | SET_INFORMATION if writable else QUERY
    with handle(k.OpenProcess(access, False, pid)) as h:
        if image(h) != path:
            raise Stop("Running Steam differs from the registered Steam installation.")
        yield h


def steam_io(h):
    def read():
        return masks(h)[0]

    def write(value):
        require(k.SetProcessAffinityMask(h, value))

    return read, write


def worker_mask(pid):
    """Query only a matching game's thread descriptions and affinity."""
    row = ThreadEntry()
    row.size = ct.sizeof(row)
    with handle(k.CreateToolhelp32Snapshot(4, 0)) as snap:
        require(k.Thread32First(snap, ct.byref(row)))
        while True:
            if row.pid == pid:
                raw = k.OpenThread(THREAD_QUERY, False, row.tid)
                if raw:
                    with handle(raw) as thread:
                        label = ct.c_void_p()
                        if (k.GetProcessIdOfThread(thread) == pid and
                                k.GetThreadDescription(thread, ct.byref(label)) >= 0):
                            try:
                                if label.value and ct.wstring_at(label) == WORKER:
                                    group = GroupAffinity()
                                    require(k.GetThreadGroupAffinity(thread, ct.byref(group)))
                                    return group.mask
                            finally:
                                k.LocalFree(label)
            if not k.Thread32Next(snap, ct.byref(row)):
                require(ct.get_last_error() == 18)
                return None


def game_masks(pid):
    with handle(k.OpenProcess(QUERY, False, pid)) as h:
        if image(h).name.lower() != "nightreign.exe":
            raise Stop("Game process changed.")
        return masks(h)[0], worker_mask(pid)


def watch(pid, stamp, parent, token):
    """Hold an independent handle to this exact Steam instance until disarmed."""
    name = "Local\\NightreignAffinity-" + uuid.UUID(token).hex
    with handle(k.OpenEventW(2, False, name + "-ready")) as ready, \
            handle(k.OpenEventW(0x100000, False, name + "-done")) as done, \
            handle(k.OpenProcess(0x100000, False, parent)) as owner, \
            steam_handle(pid, steam_path(), True) as steam:
        if created(steam) != stamp:
            raise Stop("Steam restarted.")
        original, system = masks(steam)
        temporary = planned_mask(original, system, k.GetActiveProcessorGroupCount())
        require(k.SetEvent(ready))
        signals = (wt.HANDLE * 2)(done.value, owner.value)
        k.WaitForMultipleObjects(2, signals, False, 100000)
        # Normal exit is a no-op. Recover if the parent died before its finally.
        restore(*steam_io(steam), original, temporary)


@contextmanager
def watchdog(pid, steam):
    token = uuid.uuid4().hex
    name = "Local\\NightreignAffinity-" + token
    with handle(k.CreateEventW(None, True, False, name + "-ready")) as ready, \
            handle(k.CreateEventW(None, True, False, name + "-done")) as done:
        cmd = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--watch",
               str(pid), str(created(steam)), str(os.getpid()), token]
        child = subprocess.Popen(cmd, creationflags=subprocess.CREATE_NO_WINDOW,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            if k.WaitForSingleObject(ready, 8000) != 0 or child.poll() is not None:
                raise Stop("Recovery helper unavailable. No changes applied.")
            yield
        finally:
            require(k.SetEvent(done))
            if child.wait(timeout=5) != 0 and masks(steam)[0] != masks(steam)[1]:
                raise Stop("Check Steam affinity manually. Recovery could not be confirmed.")


def wait_for_game(read, expected, timeout=LAUNCH_TIMEOUT):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if read() != expected:
            raise Stop("Steam affinity changed during launch.")
        pid = process_id("nightreign.exe")
        if pid:
            return pid
        time.sleep(0.2)
    raise Stop("Launch timed out. Check Steam and the game before trying again.")


def launch(path, pid, steam, original, temporary):
    with watchdog(pid, steam):
        if process_id("nightreign.exe"):
            raise Stop("The game is already running.")
        read, write = steam_io(steam)
        print("Starting NIGHTREIGN via Steam. Keep this window open.", flush=True)
        with temporary_mask(read, write, original, temporary):
            subprocess.Popen([str(path), "-applaunch", APP_ID], cwd=path.parent)
            game = wait_for_game(read, temporary)
    print("Steam process affinity restored.", flush=True)
    return game


def run(check_only):
    pid = process_id("steam.exe")
    if not pid:
        raise Stop("Open Steam, sign in and try again.")
    path = steam_path()
    game = process_id("nightreign.exe")
    if game and not check_only:
        raise Stop("NIGHTREIGN is already running. No changes applied.")
    with steam_handle(pid, path, not check_only) as steam:
        original, system = masks(steam)
        target = planned_mask(original, system, k.GetActiveProcessorGroupCount())
        print(f"Steam {original:#x} | proposed game mask {target:#x} "
              f"({target.bit_count()} logical CPUs)")
        if check_only:
            if not game:
                print("Read-only check passed. Game is closed. No changes applied.")
                return
        else:
            game = launch(path, pid, steam, original, target)
    if not check_only:
        time.sleep(12)
    current, worker = game_masks(game)
    print(f"Game {current:#x} | {WORKER} "
          + (hex(worker) if worker is not None else "unavailable"))
    if current != target or worker != target:
        raise Stop("Could not verify both masks. Use Check.cmd later. Do not relaunch now.")
    print("Verified both masks. This check does not measure FPS.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="Inspect without making changes")
    mode.add_argument("--launch", action="store_true", help="Start NIGHTREIGN through Steam")
    mode.add_argument("--watch", nargs=4, help=argparse.SUPPRESS)
    args = parser.parse_args()
    init_windows()
    if args.watch:
        pid, stamp, parent, token = args.watch
        watch(int(pid), int(stamp), int(parent), token)
    elif args.check:
        run(True)
    else:
        ct.set_last_error(0)
        lock = k.CreateMutexW(None, False, r"Local\NightreignAffinityLauncher")
        exists = ct.get_last_error() == 183
        with handle(lock):
            if exists:
                raise Stop("Another launch is in progress.")
            run(False)


if __name__ == "__main__":
    try:
        main()
    except (OSError, Stop, subprocess.SubprocessError, KeyboardInterrupt) as exc:
        print("Stopped:", str(exc) or "interrupted")
        sys.exit(1)
