"""The session hub from where the app is: `rdp-kit-client hub connect <ID or name>` (a preview).

The work is freerdp-session-hub's, which the kit's client carries beside sdl-freerdp: it joins, asks
the hub which computer an ID or a name means, and keeps the sealed line. Here are only the commands,
the folder with this device's key (hub/ in config_dir()), and the start of helper and app together.
No Tk: this works in a terminal without a window system's Python.
"""

import argparse
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from rdp_kit_client import transport
from rdp_kit_client.names import config_dir

EXE = ".exe" if sys.platform == "win32" else ""
NAME = "freerdp-session-hub"
CLIENT = Path(__file__).parent / "client"
PORT = 3395  # UDP and TCP, rdp-kit-server's hub.PORT
READY = 15  # seconds the helper has to reach the computer that `find` just called on


def _ours() -> str:
    """How the user starts these commands, for the ones we print: rdp-kit-client when it is a
    `uv tool install`, the README's uvx rdp-kit-client otherwise. On Windows always uvx: a terminal
    waits for uvx, and not for a window program."""
    return ("rdp-kit-client" if "/uv/tools/" in sys.prefix else "uvx rdp-kit-client") + " hub"


OURS = _ours()


class Stop(Exception):
    """Ends the command with one line for the user."""


def folder() -> Path:
    return config_dir() / "hub"


def program(name: str = NAME) -> str:
    """A program of this package; never one from PATH."""
    path = CLIENT / (name + EXE)
    if not path.exists():
        raise Stop("this version of rdp-kit-client has no session hub for this computer.")
    return str(path)


def place(text: str) -> tuple[str, int]:
    """`hub.example`, `192.0.2.7:3391`, `[2001:db8::7]:3395`, `2001:db8::7`: (host, port)."""
    match = re.fullmatch(r"\[([^\]]+)\](?::(\d+))?|([^:\s]+)(?::(\d+))?|([0-9a-fA-F:.%\w]+)", text)
    if not match or text.startswith("-"):
        raise Stop(f"'{text}' is no address of a hub: a name or an address, with :<port> when it isn't {PORT}")
    host, port = match[1] or match[3] or match[5], int(match[2] or match[4] or PORT)
    if not 0 < port < 65536:
        raise Stop(f"'{text}': a port is a number up to 65535")
    return host, port


def _saved() -> tuple[str, str]:
    """The hub this device has joined."""
    try:
        info = json.loads((folder() / "hub.json").read_text(encoding="utf-8"))
        return info["hub"], str(info["port"])
    except (OSError, ValueError, KeyError):
        raise Stop("This device has not joined a hub yet. Ask whoever runs the hub for a code, then run: "
                   f"{OURS} join <hub> <code>") from None


def _command(what: str, *more: str, hub: tuple[str, str] | None = None) -> list[str]:
    host, port = hub or _saved()
    return [program(), "--ours", OURS, what, str(folder()), host, port, *more]


# --- the commands -----------------------------------------------------------------------------


def join(args) -> int:
    program()
    host, port = place(args.hub)
    if (folder() / "hub.json").exists():
        raise Stop(f"this device is in a hub already: {_saved()[0]}. To leave it: {OURS} leave")
    folder().mkdir(mode=0o700, parents=True, exist_ok=True)  # on Windows it is this that keeps others out
    folder().chmod(0o700)
    name = ["-"] if args.no_name else [args.name] if args.name else []
    code = subprocess.call(_command("join", "app", *name, args.code, hub=(host, str(port))))
    if code == 0:
        (folder() / "hub.json").write_text(json.dumps({"hub": host, "port": port}) + "\n", encoding="utf-8")
        print(f"To see your computers: {OURS} list\nTo connect: {OURS} connect <ID or name>\n"
              f"To undo this: {OURS} leave")
    return code


def show(args) -> int:
    return subprocess.call(_command("list"))


def name(args) -> int:
    if bool(args.name) == args.none:
        raise Stop(f"{OURS} name <new name>, or {OURS} name --none")
    return subprocess.call(_command("name", "-" if args.none else args.name))


def leave(args) -> int:
    """The key and what is known about the computers stay: this device gets its ID again when it comes
    back, and a computer that shows another key is still noticed."""
    code = subprocess.call(_command("leave"))
    if code != 0:
        print("The hub was not told. Whoever runs it can take this device off the list: "
              "uvx rdp-kit-server hub remove <ID>", file=sys.stderr)
    for file in ("hub", "hub.json"):
        (folder() / file).unlink(missing_ok=True)
    print("This device has left the hub.")
    return 0


def find(what: str, quiet: bool = False) -> tuple[str, str] | None:
    """(ID, name or "") of a computer that can be reached now; None when not, and the program has said
    why. It asks too when a name leads to another computer than last time."""
    done = subprocess.run(_command("find", what), check=False, stdout=subprocess.PIPE, encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL if quiet else None)
    match = re.fullmatch(r"(\d{9}) (\S+) on\s*", done.stdout)
    if done.returncode != 0 or not match:
        return None
    return match[1], "" if match[2] == "-" else match[2]


def local_port(number: str) -> int:
    """This computer's end of the way to that ID, always the same one: the app remembers a certificate
    by server name and port. Below the ports the system gives to others."""
    return 10000 + int(number) % 20000


def app_args(number: str, called: str, port: int, more: list[str]) -> list[str]:
    """The app's own command line. The ID never as nine bare digits: programs read those as an address.
    No /cert: the app asks about a certificate it doesn't know. With /cert:tofu it would take the first one
    silently, and that question is what protects the user from a hub that leads to a wrong computer."""
    dashed = f"{number[:3]}-{number[3:6]}-{number[6:]}"
    spaced = f"{number[:3]} {number[3:6]} {number[6:]}"
    title = f"{called} ({spaced})" if called else spaced
    return ["/v:127.0.0.1", f"/port:{port}", f"/server-name:{dashed}", f"/title:{title}",
            transport.ARG + transport.DEFAULT, "/size:1600x900", "/dynamic-resolution", "+clipboard", "/sound", "+auto-reconnect", *more]


def helper_start(command: list[str]) -> tuple[subprocess.Popen, int]:
    """The helper, and our end of a pipe. It runs only while that end is open: it says goodbye when we close
    it, and also when this program was killed and can close nothing itself."""
    theirs, ours = os.pipe()
    more = {}
    number = theirs
    if sys.platform == "win32":
        import msvcrt
        number = msvcrt.get_osfhandle(theirs)
        os.set_handle_inheritable(number, True)
        more["startupinfo"] = subprocess.STARTUPINFO(lpAttributeList={"handle_list": [number]})
    else:
        more["pass_fds"] = (theirs,)
    try:
        # its options stand in front of the command
        helper = subprocess.Popen([command[0], "--while", str(number), *command[1:]], stdout=subprocess.PIPE,
                                  encoding="utf-8", errors="replace", **more)
    except BaseException:
        os.close(ours)
        raise
    finally:
        os.close(theirs)
    return helper, ours


def connect(args) -> int:
    app = program("sdl-freerdp")
    words = list(args.computer)
    # the ID may come as three words; what begins with / + or - is for the app
    first = next((i for i, w in enumerate(words) if w[:1] in "/+-"), len(words))
    what, more = " ".join(words[:first]), words[first:]
    found = find(what)
    if not found:
        return 1
    number, called = found
    port = local_port(number)
    with socket.socket() as probe:
        if sys.platform != "win32":  # there it would share the port with whoever has it
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            raise Stop(f"port {port} of this computer is taken: is a connection to {called or what} open "
                       "already? Close it first.") from None
    # the helper asks about a key it sees for the first time: here, in the terminal, before anything is sent
    helper, held = helper_start(_command("app", number, str(port)))
    ready, asked, reached = threading.Event(), threading.Event(), []

    def listen() -> None:
        for line in helper.stdout:
            if "the user is asked" in line:
                asked.set()
                continue
            print(line, end="", flush=True)
            if "the hub says: ready" in line:
                reached.append(True)
                ready.set()
        ready.set()  # it has ended

    threading.Thread(target=listen, daemon=True).start()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    try:
        while not ready.wait(READY) and asked.is_set():
            pass  # a person takes the time it takes
        if ready.is_set() and not reached:
            return helper.wait() or 1  # it has ended, and said why
        if not reached:  # then its key was not checked either: the app doesn't start
            raise Stop(f"{called or what} was not reached within {READY} seconds. Try again.")
        code = subprocess.call([app, *app_args(number, called, port, more)])
    except KeyboardInterrupt:
        return 130
    finally:
        os.close(held)
        try:
            helper.wait(5)
        except subprocess.TimeoutExpired:
            helper.kill()
    if code != 0:  # what the hub knows about it: off, removed, no answer
        time.sleep(0.2)
        if find(number, quiet=True):
            print(f"The app ended with an error ({code}). The hub still reaches {called or what}.", file=sys.stderr)
    return code


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=OURS, allow_abbrev=False,
        description="Reach your computers by an ID or a name, through a hub of your own (a preview).")
    sub = p.add_subparsers(dest="command", required=True, metavar="join | list | connect | name | leave")
    j = sub.add_parser("join", help="let this device in, with a code from whoever runs the hub", allow_abbrev=False)
    j.add_argument("hub", help=f"the hub's address, with :<port> when it isn't {PORT}")
    j.add_argument("code")
    names = j.add_mutually_exclusive_group()
    names.add_argument("--name", help="this device's name in the hub (default: its host name)")
    names.add_argument("--no-name", action="store_true", help="no name, only the ID")
    j.set_defaults(run=join)
    sub.add_parser("list", help="your computers, and which are on").set_defaults(run=show)
    c = sub.add_parser("connect", help="open a computer's desktop", prefix_chars="\0")
    c.add_argument("computer", nargs="+", metavar="ID or name [the app's own options, as /u:me]")
    c.set_defaults(run=connect)
    n = sub.add_parser("name", help="another name for this device", allow_abbrev=False)
    n.add_argument("name", nargs="?")
    n.add_argument("--none", action="store_true", help="take the name away")
    n.set_defaults(run=name)
    sub.add_parser("leave", help="take this device out of the hub").set_defaults(run=leave)
    return p


def main(argv: list[str]) -> int:
    os.umask(0o077)
    args = parser().parse_args(argv)
    try:
        return args.run(args)
    except Stop as e:
        print(f"rdp-kit-client: {e}" if str(e)[0].islower() else e, file=sys.stderr)
        return 2
