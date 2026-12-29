"""The app replaced by a newer version, after a press on Update now or `rdp-kit-client update`.

First the new version is fetched, checked and started once in a folder of its own (updates.get);
until then nothing that is installed has changed. Then, by the way it was installed:
- uv tool install: a program can't be replaced while it runs (Windows holds its files), so the
  window closes and the new version, out of that folder, waits for that, puts itself in place
  (updates.put) and starts the window again. That helper is this module's finish().
- uvx: nothing is installed; the new version goes into uv's cache and is what starts from then on.
- any other way: only the command is shown.
"""

from __future__ import annotations

import errno
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from rdp_kit_client import __version__, updates
from rdp_kit_client.names import ENV
from rdp_kit_client.sessionlog import logs_dir

FINISH = "_finish-update"  # start.py hands it to finish()
RESULT = ENV + "UPDATED"  # how it ended, for the window that starts after it: "from <old>" or "failed <why>"
WAIT_WINDOW = 60.0  # and for the new window to come
WAIT_FREE = 60.0  # seconds for Windows to let go of the old program's files


def can() -> bool:
    """The button is there only where it can do what it says."""
    return updates.way()[0] in (updates.TOOL, updates.UVX) and updates.uv() is not None


def session_runs() -> bool:
    """A session of any window runs the client this package carries (that one is replaced too). A
    program that runs can't be opened for writing on Linux and Windows; nothing is written."""
    program = updates.CARRIED / ("sdl-freerdp.exe" if sys.platform == "win32" else "sdl-freerdp")
    if sys.platform == "darwin":
        try:
            listed = subprocess.run(["/bin/ps", "-axo", "comm="], capture_output=True, encoding="utf-8",
                                    errors="replace", timeout=10).stdout.splitlines()
        except (OSError, subprocess.SubprocessError):
            return False
        return str(program) in listed
    try:
        with program.open("r+b"):
            return False
    except OSError as e:
        return e.errno == errno.ETXTBSY or (sys.platform == "win32" and isinstance(e, PermissionError))


def prepare(newer: updates.Newer) -> Path:
    """The new version fetched, checked and tried; Failed when not, and then nothing has changed."""
    folder = updates.new_folder(logs_dir().parent)
    try:
        updates.get(newer, folder)
        if updates.way()[0] == updates.UVX:  # into the cache uvx starts from, held against the same SHA-256
            updates.fetched(newer, folder)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return folder


def hand_over(newer: updates.Newer, folder: Path, window: bool = True) -> subprocess.Popen:
    """Starts what goes on once this program has ended: it waits for the end of its stdin, which
    comes with the end of this process, however that comes."""
    env = os.environ | {RESULT: f"from {__version__}"}
    options = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "start_new_session": True,
               "creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)}
    if updates.way()[0] == updates.UVX:
        shutil.rmtree(folder, ignore_errors=True)
        return subprocess.Popen([updates.uv(), "tool", "run", "--from", f"{updates.NAME}=={newer.version}",
                                 updates.NAME], stdin=subprocess.DEVNULL, env=env, **options)
    helper = subprocess.Popen([updates.uv(), *updates.new_version(newer, folder, FINISH)], stdin=subprocess.PIPE,
                              **options)
    # through the pipe, not on the command line, where every user of this computer could read it
    work = {"version": newer.version, "have": __version__, "folder": str(folder), "prefix": sys.prefix,
            "window": window, "env": dict(os.environ)}
    helper.stdin.write(json.dumps(work).encode("utf-8"))
    helper.stdin.flush()
    return helper


def _free(prefix: Path) -> bool:
    """Windows: nothing runs out of this installation any more, so uv can replace it."""
    if os.name != "nt":
        return True
    end = time.monotonic() + WAIT_FREE
    while True:
        try:
            for program in [*(prefix / "Scripts").glob("*.exe"), *prefix.glob("Lib/site-packages/*/client/*.exe")]:
                with program.open("r+b"):
                    pass
            return True
        except PermissionError:
            if time.monotonic() > end:
                return False
            time.sleep(0.5)


def _open(prefix: Path, env: dict) -> subprocess.Popen | None:
    scripts = prefix / ("Scripts" if os.name == "nt" else "bin")
    program = scripts / (updates.NAME + (".exe" if os.name == "nt" else ""))
    try:
        return subprocess.Popen([str(program)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, start_new_session=True, env=env)
    except OSError:
        return None


def _opens(prefix: Path, env: dict) -> bool:
    """The new window, and it is there: then it removes the old version (updates.settled). False when it
    ends with a fault before that; the person may close it at once. One that only takes long is left alone,
    and the old version with it."""
    window = _open(prefix, env)
    end = time.monotonic() + WAIT_WINDOW
    while window and updates.waits(prefix) and time.monotonic() < end:
        if window.poll() is not None:
            return window.returncode == 0 or not updates.waits(prefix)
        time.sleep(0.2)
    return window is not None


def finish() -> int:
    """The helper: the new version, out of its folder, once the old one has ended. Older versions
    write what it reads here, so a later version still takes all of these fields."""
    work = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    prefix, folder = Path(work["prefix"]), Path(work["folder"])
    result = f"from {work['have']}"
    try:
        if not _free(prefix):
            raise updates.Failed("another window of the app is still open")
        updates.put(updates.Newer(work["version"]), folder, prefix, work["have"])
        if work["window"] and not _opens(prefix, work["env"] | {RESULT: result}):
            updates.undo(folder, prefix, work["have"], f"the window of version {work['version']} doesn't open")
    except Exception as e:  # noqa: BLE001 (whatever it was: the window comes back and says it)
        result = f"failed {updates.plain(str(e), 400)}"
        if work["window"]:
            _open(prefix, work["env"] | {RESULT: result})
    if os.name != "nt":  # Windows holds the files this runs from: the next update removes them
        shutil.rmtree(folder, ignore_errors=True)
    return 0


def back_to(have: str) -> str:
    """One step back by hand, the way this copy was installed."""
    return (f"uv tool install {updates.NAME}=={have}" if updates.way()[0] == updates.TOOL
            else f"uvx {updates.NAME}@{have}")


def main() -> int:
    """`rdp-kit-client update`: the button, at a terminal."""
    def say(line: str) -> None:
        if sys.stdout is not None:  # a window program on Windows has no terminal
            print(line, flush=True)

    kind, command = updates.way()
    untouched = " Nothing was changed."
    try:
        newer = updates.look(__version__)
        if not newer:
            say(f"You have the newest version for this system ({__version__}).")
            return 0
        say(updates.said(newer, __version__))
        if not can():
            say(updates.how(command))
            return 1
        if session_runs():
            say("Not now: a connection is open. End it, then run this again. Nothing was changed.")
            return 1
        say("Getting it and checking it…")
        folder = prepare(newer)
        if kind == updates.TOOL and os.name == "nt":  # this very program is in the way
            hand_over(newer, folder, window=False)
            say(f"Version {newer.version} is checked, and is put in place once this command has ended. In a minute "
                f"`{updates.NAME} --version` says which one is there; if it is still {__version__}, it did not work.")
            return 0
        if kind == updates.TOOL:
            untouched = ""  # put says itself which version is there
            updates.put(newer, folder, Path(sys.prefix), __version__)
        shutil.rmtree(folder, ignore_errors=True)
    except updates.Failed as e:
        say(f"Not updated: {e}.{untouched}")
        return 1
    say(f"Version {newer.version} starts from now on; a window that is open stays the old one until you close it.\n"
        f"One step back: {back_to(__version__)}")
    return 0
