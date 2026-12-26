"""A computer with MC OS Server for the test. The app's own code answers the phone; systemd, Java and
the Minecraft server are pretend (a console that answers, a log that grows). Prints the code."""
import json, os, socketserver, struct, sys, tempfile, threading, time
root = tempfile.mkdtemp(prefix="mcos-server-")
os.environ["MCOS_SERVER_HOME"] = root
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from mcos_server import backups, java, loaders, mcos_mods, modrinth, net, phones, players, servers  # noqa: E402

state, online = {}, ["Alex", "Steve"]
phones.pc_name = lambda: "gaming-pc"


class Said:
    def __init__(self, out="", code=0):
        self.stdout, self.stderr, self.returncode = out, "", code


def systemctl(*a, check=False):
    unit = a[-1] if a[0] != "show" else a[1]
    if a[0] in ("start", "restart"):
        state[unit] = "active"
        s = servers.Server(unit.split("@")[1].split(".")[0]) if "@" in unit else None
        if s:
            os.makedirs(s.path("logs"), exist_ok=True)
            os.makedirs(s.path("world"), exist_ok=True)
            open(s.path("world", "level.dat"), "w").write("world")
            with open(s.path("logs", "latest.log"), "a") as f:
                f.write("[12:00:01] [Server thread/INFO]: Starting minecraft server version 1.21.11\n[12:00:09] [Server thread/INFO]: Done (7.3s)! For help, type \"help\"\n")
    elif a[0] == "stop":
        state[unit] = "inactive"
    if a[0] == "show":
        return Said(str(os.getpid()) if "MainPID" in a else f"ActiveState={state.get(unit, 'inactive')}\nResult=success\n")
    return Said("disabled")


class Console(socketserver.StreamRequestHandler):
    def handle(self):
        while len(n := self.rfile.read(4)) == 4:
            data = self.rfile.read(struct.unpack("<i", n)[0])
            i, kind, body = struct.unpack("<ii", data[:8]) + (data[8:-2].decode(),)
            say = "" if kind == 3 else f"There are {len(online)} of a max of 20 players online: {', '.join(online)}" if body == "list" else ""
            if kind == 2 and body.startswith("kick "):
                online.remove(body.split()[1]); say = "Kicked " + body.split()[1]
            if kind == 2 and body.startswith("say "):
                for s in servers.all_servers():
                    open(s.path("logs", "latest.log"), "a").write("[12:01:00] [Server thread/INFO]: [Rcon] " + body[4:] + "\n")
            out = struct.pack("<ii", i, 0) + say.encode() + b"\0\0"
            self.wfile.write(struct.pack("<i", len(out)) + out)


def install(kind, mc, folder, progress=lambda t: None):
    progress("Downloading Minecraft… 60%")
    time.sleep(1.5)
    return {"java": 21, "launch": ["-jar", "server.jar", "nogui"]}


servers.systemctl = systemctl
servers.Server.usage = lambda s: (time.time() / 3, 1900) if s.state() == "running" else None
java.ensure = lambda *a: "java"
backups.apply_schedule = lambda s: None
loaders.versions = lambda kind, snapshots=False: ["26.4", "1.21.11", "1.21.4"]
loaders.install = install
mcos_mods.all_mods = lambda fresh=False: []
modrinth.search = lambda s, q, limit=30: [{"project_id": "lithium", "title": "Lithium", "description": "Makes servers faster without changing the game.", "downloads": 90_000_000}] if q.lower() in "lithium" else []


def add(s, pid, title=None, progress=lambda t: None, _seen=None):
    time.sleep(1)
    modrinth.installed(s)[pid] = {"title": title, "file": pid + ".jar", "version_id": "1", "version": "0.21.1"}
    s.save()
    return [title]


modrinth.install = add
socketserver.ThreadingTCPServer.allow_reuse_address = True
s = servers.create("Family world", "fabric", "1.21.11", 4096, {"max-players": 20})
console = socketserver.ThreadingTCPServer(("127.0.0.1", s.rcon_port()), Console)
threading.Thread(target=console.serve_forever, daemon=True).start()
threading.Thread(target=phones.serve, daemon=True).start()
time.sleep(.5)
print(phones.new_code(), flush=True)
time.sleep(3600)
