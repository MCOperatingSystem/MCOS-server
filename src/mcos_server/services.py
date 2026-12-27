# SPDX-License-Identifier: GPL-3.0-or-later
"""What systemd does on Linux, for Windows and Mac: one background program per person
(`mcos-server --background`) that keeps the servers, playit.gg and the phone service running with
the window closed, restarts what crashed, makes the automatic backups and starts again at sign-in.

The rest of the app asks it with the same words as systemd (servers.systemctl), over a port only
this computer reaches and with a key only this person can read."""

import json
import os
import secrets
import socket
import socketserver
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

from . import paths

WINDOWS = sys.platform == "win32"
MAC = sys.platform == "darwin"
NEEDED = WINDOWS or MAC         # Linux has systemd
STOP_SECONDS = 300              # a mod may hold the stop back, and big worlds save slowly
RESTART_AFTER = 10              # seconds
CRASHES, IN_SECONDS = 3, 600    # a server that crashes this often stays off
LABEL = "io.github.mcoperatingsystem.mcos-server"


def _file(name):
    return os.path.join(paths.root(), "background", name)


def _read(name, other):
    try:
        with open(_file(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return other


def _write(name, data):
    os.makedirs(_file(""), mode=0o700, exist_ok=True)
    tmp = _file(f"{name}.{os.getpid()}.tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(data, f)
    for attempt in range(20):   # Windows: not while somebody reads it
        try:
            return os.replace(tmp, _file(name))
        except PermissionError:
            time.sleep(0.05)
    os.replace(tmp, _file(name))


def own_command(*args):
    """How to start this program with other arguments."""
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "mcos-server"), *args]


# --- asking ----------------------------------------------------------------------------------

def _ask(args, timeout=30):
    at = _read("running.json", None)
    if not at:
        raise OSError("not running")
    with socket.create_connection(("127.0.0.1", at["port"]), timeout=timeout) as s:
        s.sendall(json.dumps({"key": at["key"], "args": list(args)}).encode() + b"\n")
        with s.makefile("rb") as f:
            return json.loads(f.readline())


def start_background():
    """Starts the background program when it isn't running, and waits until it answers."""
    try:
        return _ask(["hello"], 5)
    except (OSError, ValueError):
        pass
    how = {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS \
        else {"start_new_session": True}
    subprocess.Popen(own_command("--background"), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, cwd=os.path.expanduser("~"), **how)
    end = time.time() + 30
    while True:
        try:
            return _ask(["hello"], 5)
        except (OSError, ValueError):
            if time.time() > end:
                raise
            time.sleep(0.2)


ONLY_LOOKS = ("show", "is-active", "is-enabled")


def systemctl(*args):
    """Like `systemctl --user ARGS`: something with .returncode, .stdout and .stderr."""
    try:
        try:
            r = _ask(args)
        except (OSError, ValueError):
            if args[0] in ONLY_LOOKS and not wanted():
                return SimpleNamespace(returncode=3, stdout="", stderr="")      # nothing runs
            start_background()
            r = _ask(args)
        return SimpleNamespace(**r)
    except (OSError, ValueError, KeyError) as e:
        return SimpleNamespace(returncode=1, stdout="", stderr=f"The background part of MC OS Server doesn't answer ({e}).")


def log_tail(unit, lines=15):
    try:
        with open(log_file(unit), "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 20000))
            return "\n".join(f.read().decode("utf-8", "replace").splitlines()[-lines:]).strip()
    except OSError:
        return ""


def log_file(unit):
    return _file(unit.removesuffix(".service") + ".log")


def wanted():
    """True when something is meant to run with the window closed."""
    from . import backups, servers
    kept = _read("units.json", {})
    return bool(kept.get("enabled") or kept.get("resume")
                or any(backups.schedule_of(s) != "off" for s in servers.all_servers()))


def quit_background(wait=STOP_SECONDS + 20):
    """Ends the background program (for an update): the servers save and stop first, and are
    started again with it."""
    try:
        _ask(["quit"], 10)
    except (OSError, ValueError):
        return
    end = time.time() + wait
    while time.time() < end:
        try:
            _ask(["hello"], 5)
        except (OSError, ValueError):
            return
        time.sleep(0.5)


def after_update():
    """Once the app is a newer one than the background program: that starts anew too, unless a server
    runs (then it happens the next time)."""
    from . import servers
    try:
        if _ask(["hello"], 5)["stdout"] == paths.version() or any(s.is_on() for s in servers.all_servers()):
            return
    except (OSError, ValueError, KeyError):
        if not wanted():
            return
    else:
        quit_background()
    start_background()


# --- at sign-in ------------------------------------------------------------------------------

def start_at_sign_in(on=True):
    cmd = own_command("--background")
    if WINDOWS:
        import winreg
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run") as k:
            if on:
                winreg.SetValueEx(k, "MC OS Server", 0, winreg.REG_SZ, subprocess.list2cmdline(cmd))
            else:
                try:
                    winreg.DeleteValue(k, "MC OS Server")
                except OSError:
                    pass
    elif MAC:
        import plistlib
        plist = os.path.expanduser(f"~/Library/LaunchAgents/{LABEL}.plist")
        if on:
            os.makedirs(os.path.dirname(plist), exist_ok=True)
            with open(plist, "wb") as f:
                plistlib.dump({"Label": LABEL, "ProgramArguments": cmd, "RunAtLoad": True,
                               # what it started keeps running when it ends by itself
                               "AbandonProcessGroup": True}, f)
        elif os.path.exists(plist):
            os.remove(plist)


# --- the background program --------------------------------------------------------------------

class Unit:
    """One thing that runs: a server, playit.gg or the phone service."""

    def __init__(self, name):
        self.name = name
        self.proc = None
        self.state, self.result = "inactive", "success"
        self.crashes = []
        self.turn = 0           # goes up with every start and stop: older threads give up
        self.lock = threading.RLock()

    @property
    def server_id(self):
        head, at, rest = self.name.partition("@")
        return rest.removesuffix(".service") if at and head == "mcos-server" else None

    def command(self):
        """(command, folder) to run; a server's Java comes first, when it's missing."""
        if self.server_id:
            from . import java, servers
            s = servers.Server(self.server_id)
            if not s.cfg:
                raise RuntimeError(f"There's no server called {self.server_id}.")
            java.ensure(s.cfg.get("java", 21))
            s.prepare()
            return s.launch_command(), s.folder
        if self.name == "mcos-server-playit.service":
            from . import playit
            return playit.agent_command(), paths.playit()
        if self.name == "mcos-server-phone.service":
            return own_command("--phone"), paths.root()
        raise RuntimeError(f"Unit {self.name} not found.")

    def start(self):
        with self.lock:
            if self.state in ("active", "activating"):
                return
            self.turn += 1
            before, self.state, self.result = self.state, "activating", "success"
            old = self.proc
            threading.Thread(target=self._run, args=(self.turn, old if before == "deactivating" else None),
                             daemon=True).start()

    def _run(self, turn, old=None):
        if old:
            old.wait()
        log = None
        try:
            command, folder = self.command()
            os.makedirs(os.path.dirname(log_file(self.name)), exist_ok=True)
            log = open(log_file(self.name), "wb")
            with self.lock:
                if self.turn != turn:
                    return
                how = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {"start_new_session": True}
                self.proc = proc = subprocess.Popen(command, cwd=folder, stdin=subprocess.PIPE, stdout=log,
                                                    stderr=subprocess.STDOUT, **how)
                self.state = "active"
            if self.name == "mcos-server-playit.service":
                from . import playit
                playit.watch(proc)      # ends it when it's stuck
            code = proc.wait()
        except Exception as e:  # noqa: BLE001 — shown to the person as the server's last words
            code = 1
            with open(log_file(self.name), "ab") as f:
                f.write(f"{e}\n".encode())
        finally:
            if log:
                log.close()
        with self.lock:
            if self.turn != turn:           # stopped or started anew meanwhile
                return
            if self.server_id:
                if code in (0, 130, 143):
                    self.state, self.result = "inactive", "success"
                    return
                now = time.time()
                self.crashes = [t for t in self.crashes if now - t < IN_SECONDS] + [now]
                if len(self.crashes) >= CRASHES:
                    self.state, self.result = "failed", "exit-code"
                    return
            self.state = "activating"
        time.sleep(RESTART_AFTER)
        with self.lock:
            if self.turn == turn:
                self.state = "inactive"
                self.start()

    def stop(self):
        """Asks it to stop and returns at once; it ends by itself or, after five minutes, by force."""
        with self.lock:
            self.turn += 1
            turn, proc = self.turn, self.proc
            if not proc or proc.poll() is not None:
                if self.state != "failed":
                    self.state = "inactive"
                return
            self.state = "deactivating"
        threading.Thread(target=self._end, args=(turn, proc), daemon=True).start()

    def _end(self, turn, proc):
        try:
            if self.server_id:
                proc.stdin.write(b"stop\n")         # Minecraft's own: saves the world and quits
                proc.stdin.flush()
            else:
                proc.terminate()
        except OSError:
            pass
        try:
            proc.wait(STOP_SECONDS if self.server_id else 10)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        with self.lock:
            if self.turn == turn:
                self.state, self.result = "inactive", "success"

    def restart(self):
        self.stop()
        with self.lock:
            if self.state != "deactivating":
                self.state = "inactive"
        self.start()

    def pid(self):
        return self.proc.pid if self.proc and self.proc.poll() is None else 0


class Background:
    def __init__(self):
        self.units = {}
        self.lock = threading.RLock()
        self.quitting = False
        self.kept = {"enabled": [], "resume": [], "backups": {}, **_read("units.json", {})}

    def unit(self, name):
        with self.lock:
            return self.units.setdefault(name, Unit(name))

    def keep(self):
        with self.lock:
            _write("units.json", self.kept)

    def do(self, args):
        """One systemctl command: (exit code, what it prints, what went wrong)."""
        verb, rest = args[0], [a for a in args[1:] if not a.startswith("-")]
        name = rest[0] if rest else ""
        if name and "." not in name.rpartition("@")[2]:
            name += ".service"
        if verb == "hello":
            return 0, paths.version(), ""
        if verb == "daemon-reload" or name.endswith(".timer"):     # (backups: see _backups)
            return 0, "", ""
        if verb == "quit":
            threading.Thread(target=self.quit, daemon=True).start()
            return 0, "", ""
        if self.quitting and verb in ("start", "restart", "enable"):
            return 1, "", "MC OS Server is being updated. Try again in a minute."
        if verb == "show":
            u = self.unit(name)
            shown = {"ActiveState": u.state, "SubState": u.state, "Result": u.result, "MainPID": str(u.pid())}
            want = [args[i + 1] for i, a in enumerate(args[:-1]) if a == "-p"]
            return 0, "\n".join(shown[w] if "--value" in args else f"{w}={shown[w]}" for w in want) + "\n", ""
        if verb == "is-active":
            state = self.unit(name).state
            return 0 if state == "active" else 3, state + "\n", ""
        if verb == "is-enabled":
            on = name in self.kept["enabled"]
            return 0 if on else 1, ("enabled" if on else "disabled") + "\n", ""
        if verb == "reset-failed":
            u = self.unit(name)
            with u.lock:
                u.crashes = []
                if u.state == "failed":
                    u.state, u.result = "inactive", "success"
            return 0, "", ""
        if verb in ("enable", "disable"):
            with self.lock:
                self.kept["enabled"] = [n for n in self.kept["enabled"] if n != name] + ([name] if verb == "enable" else [])
                self.keep()
            if "--now" in args:
                self.unit(name).start() if verb == "enable" else self.unit(name).stop()
            return 0, "", ""
        if verb in ("start", "stop", "restart"):
            u = self.unit(name)
            getattr(u, verb)()
            if verb == "stop" and "--no-block" not in args:
                while u.state == "deactivating":
                    time.sleep(0.1)
            return 0, "", ""
        return 1, "", f"Unknown command {verb}."

    def quit(self):
        """Stops everything, and remembers what ran."""
        with self.lock:
            if self.quitting:
                return
            self.quitting = True
            on = [u for u in self.units.values() if u.state in ("active", "activating")]
            self.kept["resume"] = [u.name for u in on]
            self.keep()
        for u in on:
            u.stop()
        while any(u.state == "deactivating" for u in on):
            time.sleep(0.2)
        try:
            os.remove(_file("running.json"))
        except OSError:
            pass
        os._exit(0)

    def _backups(self):
        """Every server's automatic backup when it's due; one that was missed is made up for."""
        from . import backups, servers
        while not self.quitting:
            for s in servers.all_servers():
                last = self.kept["backups"].get(s.id)
                if last is None:
                    self.kept["backups"][s.id] = time.time()        # a new server: from now on
                    self.keep()
                elif backups.due(backups.schedule_of(s), last, time.time()):
                    self.kept["backups"][s.id] = time.time()
                    self.keep()
                    try:
                        backups.automatic(s)
                    except Exception as e:  # noqa: BLE001 — the next one may work
                        print(f"Backup of {s.id}: {e}", flush=True)
            time.sleep(60)

    def serve(self):
        key = secrets.token_hex(24)
        outer = self

        class Answer(socketserver.StreamRequestHandler):
            timeout = STOP_SECONDS + 30

            def handle(self):
                try:
                    asked = json.loads(self.rfile.readline(1 << 16))
                    if not secrets.compare_digest(str(asked["key"]), key):
                        return
                    code, out, err = outer.do(asked["args"])
                except (OSError, ValueError, KeyError, IndexError, TypeError) as e:
                    code, out, err = 1, "", str(e)
                try:
                    self.wfile.write(json.dumps({"returncode": code, "stdout": out, "stderr": err}).encode() + b"\n")
                except OSError:
                    pass

        class Port(socketserver.ThreadingTCPServer):
            daemon_threads = True

        server = Port(("127.0.0.1", 0), Answer)
        _write("running.json", {"port": server.server_address[1], "key": key, "pid": os.getpid()})
        for name in dict.fromkeys(self.kept["enabled"] + self.kept["resume"]):
            self.unit(name).start()
        self.kept["resume"] = []
        self.keep()
        threading.Thread(target=self._backups, daemon=True).start()
        server.serve_forever()


def _only_one():
    """Holds a lock for as long as this program runs; None when another one has it."""
    os.makedirs(_file(""), mode=0o700, exist_ok=True)
    f = open(_file("lock"), "a")
    try:
        if WINDOWS:
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    os.set_inheritable(f.fileno(), False)
    return f


def background():
    """What `mcos-server --background` runs."""
    lock = _only_one()
    if not lock:
        return 0
    if NEEDED:
        try:
            start_at_sign_in()
        except OSError as e:
            print(f"Can't start at sign-in: {e}", flush=True)
        import signal
        b = Background()
        signal.signal(signal.SIGTERM, lambda *a: threading.Thread(target=b.quit, daemon=True).start())
        b.serve()
    else:
        Background().serve()
    return 0


# --- the computer ------------------------------------------------------------------------------

def total_memory_mb():
    if WINDOWS:
        import ctypes

        class Status(ctypes.Structure):
            _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [
                (n, ctypes.c_uint64) for n in ("total", "free", "page", "page_free", "virtual", "virtual_free", "extended")]
        st = Status(length=ctypes.sizeof(Status))
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
        return st.total >> 20
    return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") >> 20


def usage(pid):
    """(processor seconds, memory MB) of a program, or None."""
    if WINDOWS:
        import ctypes
        kernel = ctypes.WinDLL("kernel32")
        kernel.OpenProcess.restype = ctypes.c_void_p
        handle = ctypes.c_void_p(kernel.OpenProcess(0x1000, False, pid))
        if not handle:
            return None

        class Memory(ctypes.Structure):
            _fields_ = [("size", ctypes.c_uint32), ("faults", ctypes.c_uint32)] + [
                (n, ctypes.c_size_t) for n in ("peak", "now", "a", "b", "c", "d", "page", "peak_page")]
        try:
            times = [ctypes.c_uint64() for _ in range(4)]       # made, ended, system, itself (100 ns each)
            m = Memory(size=ctypes.sizeof(Memory))
            if not kernel.GetProcessTimes(handle, *map(ctypes.byref, times)) or \
                    not kernel.K32GetProcessMemoryInfo(handle, ctypes.byref(m), m.size):
                return None
            return (times[2].value + times[3].value) / 1e7, m.now >> 20
        finally:
            kernel.CloseHandle(handle)
    said = subprocess.run(["ps", "-o", "time=,rss=", "-p", str(pid)], capture_output=True, text=True).stdout.split()
    if len(said) != 2:
        return None
    seconds = 0.0
    days, _, clock = said[0].rpartition("-")
    for part in clock.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds + int(days or 0) * 86400, int(said[1]) // 1024


def trash(path):
    """Moves a folder to the Recycle Bin or the Trash."""
    try:
        if WINDOWS:
            import ctypes
            from ctypes import wintypes

            class Op(ctypes.Structure):
                _fields_ = [("window", wintypes.HWND), ("what", wintypes.UINT), ("source", wintypes.LPCWSTR),
                            ("to", wintypes.LPCWSTR), ("flags", ctypes.c_uint16), ("aborted", wintypes.BOOL),
                            ("names", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]
            source = ctypes.create_unicode_buffer(os.path.abspath(path) + "\0")
            # delete, with undo, no questions, no window
            op = Op(what=3, source=ctypes.cast(source, wintypes.LPCWSTR), flags=0x40 | 0x10 | 0x4 | 0x400)
            ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        else:
            subprocess.run(["osascript", "-e", "on run a", "-e", 'tell application "Finder" to delete (POSIX file (item 1 of a) as alias)',
                            "-e", "end run", path], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return not os.path.exists(path)
