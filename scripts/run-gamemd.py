#!/usr/bin/env python3
import argparse
import logging
import os
import shutil
import signal
import subprocess
import time
import traceback
from pathlib import Path
from threading import Thread

EXIT_HELPER_ENTRY = "exit_game@16"

# TODO: handle missing entries
FILE_PATHS = """\
BINKW32.DLL
spawner.xdp
ra2.mix
ra2md.mix
theme.mix
thememd.mix
langmd.mix
language.mix
expandmd01.mix
expandmd02.mix
expandspawn01.mix
expandspawn02.mix
ecache97.mix
expand97.mix
mapsmd03.mix
maps02.mix
maps01.mix
multimd.mix
MULTI.MIX
RA2MD.ico
Ra2.tlb
ra2md.lcf
yuri.lcf
Ra2.lcf
INI
Maps
RA2.INI
RA2MD.ini
NOTES.ICO
RA2.ICO
ddraw.ini
spawner2.xdp
Blowfish.dll
Blowfish.tlb
ddraw.dll
Syringe.exe
cncnet.fnt
cncnet5.dll
CnCNet-Spawner.dll
cncnet.mix
gamemd.exe
Phobos.dll
Ares.dll
ares.mix
libgcc_s_dw2-1.dll
libra2yrcpp.dll
libstdc++-6.dll
libwinpthread-1.dll
zlib1.dll\
"""


def mklink(dst, src):
    if os.path.islink(dst):
        os.unlink(dst)
    os.symlink(src, dst)


def prun(args, **kwargs):
    cmdline = [str(x) for x in args]
    logging.info("exec: %s", cmdline)
    return subprocess.run(cmdline, **kwargs)


def create_symlinks(instance_dir: Path, game_data_dir: Path, dll_directory=None):
    """Symlink relevant data files for this test instance."""
    # Clear old symlinks
    for fname in os.listdir(instance_dir):
        p = instance_dir / fname
        if p.is_symlink():
            p.unlink()

    sources = {name.lower(): (name, game_data_dir.absolute() / name)
               for name in FILE_PATHS.split()}
    if dll_directory is not None:
        for dll in dll_directory.iterdir():
            if dll.suffix.lower() == ".dll" and dll.is_file():
                key = dll.name.lower()
                name = sources[key][0] if key in sources else dll.name
                sources[key] = (name, dll.absolute())
    for name, src in sources.values():
        mklink(instance_dir / name, src)


def registry_commands(wine_desktop_resolution: str):
    items = {
        r"HKEY_CURRENT_USER\Software\Wine\DllOverrides": [
            ("ddraw", "native,builtin"),
            ("zlib1", "builtin,native"),
        ],
        r"HKEY_CURRENT_USER\Environment": [
            (
                "PATH",
                r"Z:\\usr\\i686-w64-mingw32\\bin;Z:\\usr\\i686-w64-mingw32\\lib",
            )
        ],
        r"HKEY_CURRENT_USER\Software\Wine\Explorer": [("Desktop", "Default")],
        r"HKEY_CURRENT_USER\Software\Wine\Explorer\Desktops": [("Default", wine_desktop_resolution)],
    }
    for k, v in items.items():
        for key, value in v:
            yield ["wine", "reg", "add", k, "/v", key, "/d", value]


def prepare_wine_prefix(wineprefix_dir: Path, wine_desktop_resolution: str):
    if wineprefix_dir.exists():
        logging.info("Reusing existing Wine prefix %s; keeping its desktop resolution", wineprefix_dir)
        return
    cmds = (
        [["wineboot", "-ik"]]
        + list(registry_commands(wine_desktop_resolution))
        + [["wineboot", "-s"], ["wineserver", "-w"]]
    )
    try:
        for c in cmds:
            prun(c, check=True)
    except Exception:
        logging.error("%s", traceback.format_exc())
        shutil.rmtree(wineprefix_dir)
        raise


def _pid_alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    _, _, rest = stat.rpartition(")")
    fields = rest.split()
    return bool(fields) and fields[0] != "Z"


def find_game_pid() -> int | None:
    try:
        output = subprocess.check_output(["pgrep", "-x", "gamemd[.]exe"], text=True)
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        return None
    pids = [pid for raw in output.split() if _pid_alive(pid := int(raw))]
    if len(pids) > 1:
        logging.getLogger(__name__).warning("Ambiguous pids: %s", pids)
    return pids[0] if len(pids) == 1 else None


def request_graceful_exit(cwd):
    try:
        prun(
            ["wine", "rundll32", f"libra2yrcpp.dll,{EXIT_HELPER_ENTRY}", "gamemd.exe"],
            cwd=cwd,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        logging.getLogger(__name__).exception("Graceful exit helper failed")


class StopRequest:
    def __init__(self):
        self.requested = False
        self.sent = False

    def on_signal(self, _signum, _frame):
        self.requested = True

    def send_if_requested(self, cwd):
        if self.requested and not self.sent:
            self.sent = True
            # Keep discovering the game PID while the helper waits for a window.
            Thread(target=request_graceful_exit, args=(cwd,)).start()


def run_syringe(cwd, stop: StopRequest, cpu_slot=0, timeout=20.0):
    # Ares pins every process to CPU 0 by default. Give each seat one Wine CPU.
    cpu = cpu_slot % min(32, len(os.sched_getaffinity(0)))
    cmdline = ["wine", "Syringe.exe", "gamemd.exe ", "-SPAWN", "-CD", "-LOG", f"-AFFINITY:{1 << cpu}"]
    deadline = time.monotonic() + timeout
    syringe = subprocess.Popen(cmdline, cwd=cwd)
    pid = None
    while True:
        syringe.poll()  # Reap Syringe independently of the game lifetime.
        stop.send_if_requested(cwd)
        if pid is not None:
            if not _pid_alive(pid):
                return
        elif time.monotonic() >= deadline:
            if stop.requested:
                return
            raise RuntimeError("gamemd failed to launch")
        else:
            pid = find_game_pid()
        time.sleep(0.2)


def run_gamemd(a):
    stop = StopRequest()
    previous = {sig: signal.signal(sig, stop.on_signal) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        _launch(a, stop)
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


def _launch(a, stop: StopRequest):
    os.environ["WINEPREFIX"] = str(a.wineprefix_dir.absolute())
    prepare_wine_prefix(a.wineprefix_dir, a.wine_desktop_resolution)
    if stop.requested:
        return
    create_symlinks(a.instance_dir, a.game_data_dir, a.dll_directory)
    cwd = str(a.instance_dir.absolute())

    # Configure postmortem dump capture for Debug builds.
    aedebug = r"HKLM\Software\Microsoft\Windows NT\CurrentVersion\AeDebug"
    debugger = f'winedbg --minidump "Z:{cwd}/crash.mdmp" %ld %ld'
    for name, value in [("Debugger", debugger), ("Auto", "1")]:
        if stop.requested:
            return
        prun(["wine", "reg", "add", aedebug, "/v", name, "/d", value, "/f"], check=True)

    if not stop.requested:
        run_syringe(cwd, stop, cpu_slot=a.cpu_slot)


# TODO: Help string
def parse_args():
    a = argparse.ArgumentParser(
        description="RA2YR game launcher helper",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    a.add_argument("-w", "--wineprefix-dir", type=Path)
    a.add_argument("-i", "--instance-dir", type=Path)
    a.add_argument("-g", "--game-data-dir", type=Path)
    a.add_argument("--dll-directory", type=Path, help="Overlay top-level DLLs for this instance")
    a.add_argument("--cpu-slot", type=int, default=0, help="Seat index for Ares CPU affinity")
    a.add_argument("--wine-desktop-resolution", default="1024x768",
                   help="Wine desktop size for new prefixes in WIDTHxHEIGHT pixels, 1024x768 by default")
    a.set_defaults(func=run_gamemd)
    return a.parse_args()


def main():
    a = parse_args()
    FORMAT = (
        "[%(levelname)s] %(asctime)s %(module)s.%(filename)s:%(lineno)d: %(message)s"
    )
    logging.basicConfig(level=logging.DEBUG, format=FORMAT)
    a.func(a)


if __name__ == "__main__":
    main()
