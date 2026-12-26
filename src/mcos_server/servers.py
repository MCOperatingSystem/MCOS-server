# SPDX-License-Identifier: GPL-3.0-or-later
"""The player's servers. Each one is a folder in ~/.local/share/mcos-server/servers/ID
with the server's own files and mcos-server.json (what MC OS Server set up).

A server runs as the systemd user service mcos-server@ID (shipped in the package), so it
keeps running when the window is closed and while the player plays. The service runs
`mcos-server --run ID`, which starts Java with the server's settings. Windows and Mac have
no systemd: there services.py does its part."""

import json
import os
import re
import secrets
import shutil
import subprocess
import time

from . import java as javamod
from . import paths, props, services

CONFIG = "mcos-server.json"
FIRST_PORT, FIRST_RCON = 25565, 25575
UNIT = "mcos-server@{}.service"


def slug(name):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:24] or "server"
    return s


def new_id(name):
    base = slug(name)
    sid = base
    while os.path.exists(paths.server(sid)):
        sid = f"{base}-{secrets.token_hex(2)}"
    return sid


def total_memory_mb():
    if services.NEEDED:
        return services.total_memory_mb()
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except OSError:
        pass
    return 8192


def max_memory_gb():
    """The most a server may be given: the computer keeps at least 2 GB (and a quarter)
    for itself and Minecraft, so a too-big number can't freeze the whole computer."""
    total = total_memory_mb() // 1024
    return max(2, min(total - 2, total * 3 // 4))


def default_memory_mb():
    """Half the computer's memory, between 2 and 6 GB, in whole GB."""
    gb = max(2, min(6, total_memory_mb() // 1024 // 2))
    return gb * 1024


def systemctl(*args, check=False):
    if services.NEEDED:
        return services.systemctl(*args)
    return subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True,
                          check=check)


class Server:
    def __init__(self, sid):
        self.id = sid
        self.folder = paths.server(sid)
        self.cfg = {}
        self.reload()

    # --- config ---
    def reload(self):
        try:
            with open(os.path.join(self.folder, CONFIG)) as f:
                self.cfg = json.load(f)
        except (OSError, ValueError):
            self.cfg = {}
        return self

    def save(self):
        os.makedirs(self.folder, exist_ok=True)
        tmp = os.path.join(self.folder, CONFIG + ".tmp")
        with open(tmp, "w") as f:
            json.dump(self.cfg, f, indent=2)
        os.replace(tmp, os.path.join(self.folder, CONFIG))

    @property
    def name(self):
        return self.cfg.get("name") or self.id

    @property
    def kind(self):
        return self.cfg.get("kind", "vanilla")

    @property
    def mc(self):
        return self.cfg.get("version", "?")

    @property
    def port(self):
        return int(self.properties().get("server-port") or self.cfg.get("port") or FIRST_PORT)

    @property
    def unit(self):
        return UNIT.format(self.id)

    def path(self, *p):
        return os.path.join(self.folder, *p)

    def properties(self):
        return props.read(self.path("server.properties"))

    def set_properties(self, values):
        props.write(self.path("server.properties"), values)

    def world_name(self):
        return self.properties().get("level-name") or "world"

    def world_folders(self):
        """The world's folders (Paper keeps the Nether and End beside it)."""
        w = self.world_name()
        return [d for d in (w, f"{w}_nether", f"{w}_the_end") if os.path.isdir(self.path(d))]

    # --- state ---
    def state(self):
        """'running', 'starting', 'stopping', 'stopped' or 'crashed'."""
        r = systemctl("show", self.unit, "-p", "ActiveState", "-p", "SubState", "-p", "Result")
        info = dict(line.split("=", 1) for line in r.stdout.splitlines() if "=" in line)
        active = info.get("ActiveState", "inactive")
        if active == "active":
            return "running"
        if active in ("activating", "reloading"):
            return "starting"
        if active == "deactivating":
            return "stopping"
        if active == "failed" or info.get("Result", "success") not in ("success", ""):
            return "crashed"
        return "stopped"

    def is_on(self):
        return self.state() in ("running", "starting", "stopping")

    def main_pid(self):
        r = systemctl("show", self.unit, "-p", "MainPID", "--value")
        try:
            pid = int(r.stdout.strip())
        except ValueError:
            return None
        return pid or None

    def ready(self):
        """True once the server has finished starting (it answers on RCON)."""
        from . import rcon
        if self.state() != "running":
            return False
        try:
            rcon.command(self.rcon_port(), self.rcon_password(), "list", timeout=1)
            return True
        except rcon.RconError:
            return False

    def last_error(self):
        if services.NEEDED:
            return services.log_tail(self.unit)
        r = subprocess.run(["journalctl", "--user", "-u", self.unit, "-n", "15", "-o", "cat",
                            "--no-pager"], capture_output=True, text=True)
        return r.stdout.strip()

    # --- running ---
    def rcon_port(self):
        return int(self.properties().get("rcon.port") or self.cfg.get("rcon_port") or FIRST_RCON)

    def rcon_password(self):
        return self.properties().get("rcon.password", "")

    def command(self, cmd):
        from . import rcon
        return rcon.command(self.rcon_port(), self.rcon_password(), cmd.lstrip("/"))

    def prepare(self):
        """Makes sure the console (RCON) is on with a private password, and the EULA is
        recorded as accepted (the player accepted it when making the server)."""
        p = self.properties()
        self.set_properties({
            "server-port": p.get("server-port") or self.cfg.get("port", FIRST_PORT),
            "enable-rcon": True,
            "rcon.port": p.get("rcon.port") or self.cfg.get("rcon_port", FIRST_RCON),
            "rcon.password": p.get("rcon.password") or secrets.token_hex(16),
            "broadcast-rcon-to-ops": False,
        })
        if self.cfg.get("eula"):
            with open(self.path("eula.txt"), "w") as f:
                f.write("# accepted by the player in MC OS Server\neula=true\n")

    def start(self):
        systemctl("reset-failed", self.unit)
        r = systemctl("start", "--no-block", self.unit)
        if r.returncode != 0:
            raise RuntimeError(r.stderr.strip() or "The server didn't start.")

    def stop(self):
        systemctl("stop", "--no-block", self.unit)

    def restart(self):
        systemctl("reset-failed", self.unit)
        systemctl("restart", "--no-block", self.unit)

    def autostart(self):
        return systemctl("is-enabled", self.unit).stdout.strip() == "enabled"

    def set_autostart(self, on):
        systemctl("enable" if on else "disable", self.unit)

    def launch_command(self):
        """The full command `mcos-server --run` starts."""
        java = javamod.find(self.cfg.get("java", 21))
        if not java:
            raise RuntimeError(f"Java {self.cfg.get('java')} is missing. Open MC OS Server "
                               "and start the server from there: it gets Java by itself.")
        mem = int(self.cfg.get("memory_mb", 4096))
        extra = (self.cfg.get("jvm_args") or "").split()
        return [java, f"-Xms{min(mem, 1024)}M", f"-Xmx{mem}M", *extra,
                *self.cfg.get("launch", ["-jar", "server.jar", "nogui"])]

    # --- usage ---
    def usage(self):
        """(cpu seconds, memory MB) of the running server, or None."""
        pid = self.main_pid()
        if not pid:
            return None
        if services.NEEDED:
            return services.usage(pid)
        try:
            with open(f"/proc/{pid}/stat") as f:
                fields = f.read().rsplit(")", 1)[1].split()
            ticks = os.sysconf("SC_CLK_TCK")
            cpu = (int(fields[11]) + int(fields[12])) / ticks
            rss = 0
            with open(f"/proc/{pid}/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        rss = int(line.split()[1]) // 1024
            return cpu, rss
        except (OSError, IndexError, ValueError):
            return None

    def disk_mb(self):
        total = 0
        for dirpath, _dirs, files in os.walk(self.folder):
            for f in files:
                try:
                    total += os.lstat(os.path.join(dirpath, f)).st_size
                except OSError:
                    pass
        return total // (1024 * 1024)


def all_servers():
    try:
        ids = sorted(os.listdir(paths.servers()))
    except OSError:
        return []
    out = [Server(i) for i in ids if os.path.exists(os.path.join(paths.server(i), CONFIG))]
    return sorted(out, key=lambda s: s.cfg.get("created", 0))


def free_ports():
    """A game port and console port no other server uses."""
    used = set()
    for s in all_servers():
        used.add(s.port)
        used.add(s.rcon_port())
    port = FIRST_PORT
    while port in used:
        port += 1
    rport = FIRST_RCON
    while rport in used or rport == port:
        rport += 1
    return port, rport


def create(name, kind, mc, memory_mb, settings, progress=lambda text: None):
    """Makes a new server: downloads it, writes its settings. Returns the Server."""
    from . import loaders
    sid = new_id(name)
    folder = paths.server(sid)
    os.makedirs(folder)
    try:
        info = loaders.install(kind, mc, folder, progress)
        javamod.ensure(info["java"], progress)
        port, rport = free_ports()
        s = Server(sid)
        s.cfg = {"name": name, "kind": kind, "version": mc, "memory_mb": memory_mb,
                 "port": port, "rcon_port": rport, "eula": True, "created": time.time(),
                 "backup": {"every": "daily", "keep": 10}, **info}
        s.save()
        values = {"motd": name, "server-port": port, "rcon.port": rport}
        values.update(settings)
        s.set_properties(values)
        s.prepare()
        from . import backups
        backups.apply_schedule(s)
        return s
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def change_version(s, mc, progress=lambda text: None):
    """Puts another Minecraft version into an existing server (after a backup)."""
    from . import backups, loaders
    progress("Making a backup first…")
    backups.backup(s, "before-update")
    info = loaders.install(s.kind, mc, s.folder, progress)
    javamod.ensure(info["java"], progress)
    s.cfg.update(version=mc, **info)
    s.save()


def import_old():
    """Moves the server MC OS's built-in server app made (~/.local/share/mcos/server) in."""
    old = paths.OLD_SERVER
    try:
        with open(os.path.join(old, "mcos-server.json")) as f:
            o = json.load(f)
    except (OSError, ValueError):
        return None
    systemctl("stop", "mcos-minecraft-server")  # the old app's server, if it's running
    sid = new_id("my-server")
    os.makedirs(paths.servers(), exist_ok=True)
    shutil.move(old, paths.server(sid))
    s = Server(sid)  # its old mcos-server.json is replaced below
    kind = o.get("kind", "vanilla")
    launch = ["-jar", "server.jar", "nogui"]
    p = s.properties()
    s.cfg = {"name": p.get("motd") or "My server", "kind": kind, "version": o.get("version", "?"),
             "memory_mb": int(o.get("memory_gb", 4)) * 1024, "java": o.get("java") or 21,
             "port": int(p.get("server-port") or FIRST_PORT),
             "rcon_port": int(p.get("rcon.port") or FIRST_RCON), "eula": True,
             "created": time.time(), "launch": launch, "backup": {"every": "daily", "keep": 10}}
    s.save()
    return s


def delete(s):
    """Stops a server and moves its folder (and backups) to the trash when possible."""
    from . import backups
    s.set_autostart(False)
    systemctl("stop", s.unit)
    backups.remove_schedule(s)
    for folder in (s.folder, paths.backups(s.id)):
        if os.path.exists(folder) and not trash(folder):
            shutil.rmtree(folder, ignore_errors=True)
        if os.path.exists(folder):  # the trash said yes but kept it, or a file was locked
            shutil.rmtree(folder, ignore_errors=True)
    if os.path.exists(s.folder):
        raise RuntimeError(f"Couldn't delete {s.folder}. Is a file in it open somewhere?")


def trash(path):
    if services.NEEDED:
        return services.trash(path)
    for tool in (["gio", "trash"], ["kioclient", "move"]):
        if shutil.which(tool[0]):
            args = tool + [path] + (["trash:/"] if tool[0] == "kioclient" else [])
            try:
                if subprocess.run(args, capture_output=True, timeout=60).returncode == 0 \
                        and not os.path.exists(path):
                    return True
            except subprocess.TimeoutExpired:
                pass
    return False
