# SPDX-License-Identifier: GPL-3.0-or-later
"""Sharing a server over the internet with playit.gg (free, no port forwarding).

The official playit.gg programs (playitd and playit-cli, from playit-cloud/playit-agent's
GitHub releases) are downloaded into ~/.local/share/mcos-server/playit; no password or
root is needed. Linking uses playit's claim flow: the player signs in on playit.gg's own
page and accepts this computer, MC OS Server never sees their account. The agent then
runs as the user service mcos-server-playit (`mcos-server --playit`)."""

import json
import os
import platform
import re
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

from . import net, paths, servers, services

RELEASES = "https://github.com/playit-cloud/playit-agent/releases/latest/download"
MAC_PACKAGE = "https://github.com/playit-cloud/playit-agent/releases/download/v2.1.1/playit-2.1.1.pkg"
MAC_SHA256 = "363962c6cef2adf16e32e4cff2871f1cb61671aa1f5bdccddde06a4961b6659d"
API = "https://api.playit.gg"
TUNNELS_PAGE = "https://playit.gg/account/tunnels"
SETTINGS_PAGE = "https://playit.gg/account/settings"
UNIT = "mcos-server-playit.service"


def arch():
    m = platform.machine().lower()
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "aarch64", "arm64": "aarch64",
            "armv7l": "armv7", "i686": "i686"}.get(m, m)


EXE = ".exe" if sys.platform == "win32" else ""


def agent():
    return os.path.join(paths.playit(), "playit" + EXE)


def cli():
    return os.path.join(paths.playit(), "playit-cli" + EXE)


def secret_file():
    return os.path.join(paths.playit(), "secret.toml")


def log_file():
    return os.path.join(paths.playit(), "playit.log")


def installed():
    return os.access(agent(), os.X_OK) and os.access(cli(), os.X_OK)


def linked():
    return read_secret() is not None


def read_secret():
    try:
        with open(secret_file()) as f:
            m = re.search(r'secret_key\s*=\s*"([^"]+)"', f.read())
            return m.group(1) if m else None
    except OSError:
        return None


def running():
    return servers.systemctl("is-active", UNIT).stdout.strip() == "active"


def install(progress=lambda text: None):
    if sys.platform == "darwin":
        return _install_mac(progress)
    a = arch()
    files = ((f"playit-linux-{a}", agent()), (f"playit-cli-linux-{a}", cli()))
    if sys.platform == "win32":     # (Windows on ARM runs these too)
        files = (("playitd-windows-x86_64-signed.exe", agent()), ("playit-windows-x86_64-signed.exe", cli()))
    for name, dest in files:
        progress("Downloading playit.gg…")
        net.download(f"{RELEASES}/{name}", dest)
        os.chmod(dest, 0o755)


def _install_mac(progress):
    """playit.gg has only an installer package for Mac: the two programs are taken out of it."""
    progress("Downloading playit.gg…")
    os.makedirs(paths.playit(), exist_ok=True)
    with tempfile.TemporaryDirectory(dir=paths.playit()) as folder:
        pkg = net.download(MAC_PACKAGE, os.path.join(folder, "playit.pkg"), sha256=MAC_SHA256)
        out = os.path.join(folder, "out")
        subprocess.run(["pkgutil", "--expand-full", pkg, out], check=True, capture_output=True)
        found = {n: os.path.join(d, n) for d, _dirs, names in os.walk(out) for n in names
                 if os.access(os.path.join(d, n), os.X_OK)}
        for name, dest in (("playitd", agent()), ("playit", cli())):
            if name not in found:
                raise RuntimeError("playit.gg's Mac version isn't what it was. Update MC OS Server and try again.")
            os.replace(found[name], dest)


def _run(*args, timeout=60):
    r = subprocess.run([cli(), *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1:] or
                           ["playit.gg didn't answer."])
    return r.stdout.strip()


def claim_start():
    """Returns (code, url): the player opens url and accepts this computer there."""
    code = _run("claim", "generate").split()[-1]
    url = _run("claim", "url", code, "--name", f"MC OS Server ({socket.gethostname()})")
    url = next((w for w in url.split() if w.startswith("https://")), url)
    return code, url


def claim_finish(code, wait=900):
    """Waits until the player accepted on playit.gg; saves the key and starts sharing."""
    out = _run("claim", "exchange", code, "--wait", str(wait), timeout=wait + 30)
    key = next((w for w in reversed(out.split()) if re.fullmatch(r"[0-9a-fA-F]{32,}", w)), None)
    if not key:
        raise RuntimeError("playit.gg didn't finish linking. Try again.")
    os.makedirs(paths.playit(), exist_ok=True)
    fd = os.open(secret_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(f'secret_key = "{key}"\n')
    start()


def start():
    servers.systemctl("reset-failed", UNIT)
    servers.systemctl("enable", "--now", UNIT)
    servers.systemctl("restart", UNIT)


def stop():
    servers.systemctl("disable", "--now", UNIT)


def unlink():
    stop()
    try:
        os.remove(secret_file())
    except OSError:
        pass


def run_agent():
    """What the user service runs (`mcos-server --playit`). systemd starts it again when it ends."""
    note = os.path.join(paths.playit(), "started-by")
    with open(note, "w") as f:        # (see restart_after_update)
        f.write(paths.version())
    proc = subprocess.Popen(agent_command())
    signal.signal(signal.SIGTERM, lambda *_: proc.terminate())
    watch(proc)
    return proc.wait()


class StuckCheck:
    """Notices in playit's log that it lost playit.gg and can't get back.

    After a network change (router restart, new IP address) playit up to 2.1.1 keeps using its
    old, dead connection for ever, while everything looks fine. Only starting it again helps
    (playit-cloud/playit-agent#248)."""
    LINE = "failed to authenticate"     # every few seconds while it's stuck
    TIMES, SECONDS, GAP = 5, 60, 30

    def __init__(self):
        self.seen = []

    def stuck(self, text, now):
        for _ in range(text.count(self.LINE)):
            if self.seen and now - self.seen[-1] > self.GAP:
                self.seen = []          # it got back by itself in between
            self.seen.append(now)
        return (len(self.seen) >= self.TIMES and now - self.seen[-1] <= self.GAP
                and self.seen[-1] - self.seen[0] >= self.SECONDS)


def answers(host, port, timeout=8):
    """Whether a Minecraft server answers there, the way the game's server list asks."""
    def number(n):
        out = b""
        while n > 127:
            out, n = out + bytes([n & 127 | 128]), n >> 7
        return out + bytes([n])

    name = host.encode()
    hello = b"\0" + number(767) + number(len(name)) + name + port.to_bytes(2, "big") + b"\1"
    try:
        with socket.create_connection((host, port), timeout) as c:
            c.settimeout(timeout)
            c.sendall(number(len(hello)) + hello + b"\1\0")
            return bool(c.recv(1))
    except (OSError, UnicodeError):
        return False


def reachable():
    """Whether friends get through playit.gg to this computer's servers: True, False (the server
    answers here, but not at its playit.gg address) or None (can't be told now)."""
    found = None
    try:
        for t in rundata().get("tunnels", []):
            port, direct = t.get("local_port"), _info(t)[1]
            if t.get("tunnel_type") != "minecraft-java" or not port or not direct \
                    or not answers("127.0.0.1", port):
                continue
            host, _, out = direct.rpartition(":")
            if answers(host, int(out)):
                return True
            found = False
    except (PlayitError, net.NetError, OSError, ValueError, AttributeError, TypeError):
        return None                     # no internet, or playit.gg itself is away
    return found


class ReachCheck:
    """Asks every minute whether friends get through. playit can lose its place at playit.gg
    without noticing: it runs, writes no error, and nobody can join until it's started again.

    When starting it again doesn't help (then it's playit.gg's own trouble), it waits longer
    each time, as that also throws out whoever is still playing."""
    EVERY, FAILS, WAIT, MOST = 60, 3, 600, 7200

    def __init__(self):
        self.fails = 0

    @staticmethod
    def _file():
        return os.path.join(paths.playit(), "restarted.json")

    def _last(self):
        try:
            with open(self._file()) as f:
                last = json.load(f)
            return float(last["at"]), float(last["wait"])
        except (OSError, ValueError, KeyError, TypeError):
            return 0, 0

    def stuck(self):
        ok = reachable()
        if ok:
            self.fails = 0
            try:
                os.remove(self._file())
            except OSError:
                pass
        elif ok is None:
            self.fails = 0
        else:
            self.fails += 1
        if self.fails < self.FAILS:
            return False
        (at, wait), now = self._last(), time.time()
        if at <= now < at + wait:
            return False
        with open(self._file(), "w") as f:
            json.dump({"at": now, "wait": min(self.MOST, wait * 2 or self.WAIT)}, f)
        return True

    def run(self, proc, found):
        while True:
            try:
                proc.wait(self.EVERY)
                return
            except subprocess.TimeoutExpired:
                pass
            try:
                if self.stuck():
                    found.set()
                    return
            except Exception as e:  # noqa: BLE001 (the next one may work)
                print("Couldn't check the playit.gg address:", e, flush=True)


def restart_after_update():
    """After an update of MC OS Server, playit still runs the way the old version started it.
    Starts it again, unless somebody is playing (then at the next chance). Linux only: the
    background program of the others starts anew by itself."""
    from . import players
    if services.NEEDED or not running():
        return False
    try:
        with open(os.path.join(paths.playit(), "started-by")) as f:
            if f.read() == paths.version():
                return False
    except OSError:
        pass
    if any(s.state() == "running" and players.online(s) != [] for s in servers.all_servers()):
        return False
    servers.systemctl("restart", UNIT)
    return True


def watch(proc, every=5):
    """Follows the agent `proc` until it ends, and ends it when it's stuck: whoever started it
    then starts a new one."""
    unreachable = threading.Event()
    threading.Thread(target=ReachCheck().run, args=(proc, unreachable), daemon=True).start()

    def size():
        try:
            return os.path.getsize(log_file())
        except OSError:
            return 0

    check, at = StuckCheck(), size()
    while True:
        try:
            proc.wait(every)
            return
        except subprocess.TimeoutExpired:
            pass
        if size() < at:                 # playit began a new log file
            at = 0
        try:
            with open(log_file(), "rb") as f:
                f.seek(at)
                new = f.read()
        except OSError:
            new = b""
        new = new[:new.rfind(b"\n") + 1]    # only whole lines
        at += len(new)
        lost = check.stuck(new.decode("utf-8", "replace"), time.monotonic())
        if lost or unreachable.is_set():
            print("playit.gg lost its connection and can't get it back: starting it again." if lost else
                  "Nobody can join through playit.gg: starting it again.", flush=True)
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
            return


def agent_command():
    if sys.platform == "win32":
        sock = r"\\.\pipe\mcos-server-playit"
    elif sys.platform == "darwin":      # (a socket's path has little room there, and paths.playit() is long)
        sock = os.path.join(tempfile.gettempdir(), "mcos-server-playit.sock")
    else:
        sock = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or paths.playit(), "mcos-server-playit.sock")
    return [agent(), "--secret-path", secret_file(), "--socket-path", sock, "-l", log_file()]


HOSTPORT = re.compile(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}:\d{1,5}$")
ERRORS = {
    "RequiresVerifiedAccount": "Confirm your email address first: playit.gg sent you an "
                               "email. Then press Try again.",
    "AgentOverLimit": "Your playit.gg account has too many agents. Remove an old one on "
                      "playit.gg, then press Try again.",
    "AgentNotFound": "playit.gg doesn't know this computer anymore. Press Stop sharing, "
                     "then Share with friends again.",
}


class PlayitError(RuntimeError):
    pass


def api(path, body=None):
    """Calls playit.gg's API as this computer's agent (its secret key)."""
    key = read_secret()
    if not key:
        raise PlayitError("playit.gg isn't linked yet.")
    r = net.get_json(f"{API}{path}", data=body or {},
                     headers={"Authorization": f"Agent-Key {key.strip()}"})
    if isinstance(r, dict) and r.get("status") in ("fail", "error"):
        detail = r.get("data")
        code = detail if isinstance(detail, str) else (
            (detail or {}).get("type") or (detail or {}).get("message") or str(detail))
        raise PlayitError(ERRORS.get(code, f"playit.gg said: {code}"))
    return r.get("data", r) if isinstance(r, dict) else r


def rundata():
    return api("/agents/rundata")


def _info(t):
    """(address players type, direct host:port) of a tunnel from rundata."""
    domain = t.get("assigned_domain") or ""
    port = (t.get("port") or {}).get("from")
    direct = f"{domain}:{port}" if domain and port else None
    return (t.get("custom_domain") or domain or direct), direct


def tunnels():
    """[(address, local port or None, type, direct "host:port" or None)] of this
    computer's playit.gg tunnels. The direct address (with its port) is what a custom
    domain's SRV record points to."""
    if not read_secret():
        return []
    try:
        rd = rundata()
        out = []
        for t in rd.get("tunnels", []):
            addr, direct = _info(t)
            if addr:
                out.append((addr, t.get("local_port"), t.get("tunnel_type") or "", direct))
        return out
    except (PlayitError, net.NetError, AttributeError, TypeError):
        # playit's newer API, which has fewer details
        return parse_tunnels(api("/v1/agents/rundata"))


def email_unverified():
    """Whether the player still has to confirm their email address on playit.gg. Until then
    playit.gg may let nobody through, without saying why."""
    if not read_secret():
        return False
    try:
        return rundata().get("account_status") == "email-not-verified"
    except (PlayitError, net.NetError, AttributeError):
        return False


def ensure_tunnel(port, name, progress=lambda text: None, wait=90):
    """Makes sure a Minecraft Java tunnel leads to local port `port` (creating it on
    playit.gg when there's none), and returns its (address, direct host:port)."""
    progress("Making your server's internet address…")
    rd = rundata()

    def mine(data):
        for t in data.get("tunnels", []):
            if t.get("local_port") == port and t.get("tunnel_type") in (None, "minecraft-java"):
                return t
        return None

    t = mine(rd)
    if t:
        return _info(t)
    pending = [p for p in rd.get("pending", []) if p.get("name") == name]
    if not pending:
        api("/tunnels/create", {
            "name": name, "tunnel_type": "minecraft-java", "port_type": "tcp",
            "port_count": 1, "enabled": True, "alloc": None, "firewall_id": None,
            "proxy_protocol": None,
            "origin": {"type": "agent", "data": {"agent_id": rd.get("agent_id"),
                                                 "local_ip": "127.0.0.1",
                                                 "local_port": port}}})
    for _ in range(wait // 3):
        time.sleep(3)
        t = mine(rundata())
        if t:
            return _info(t)
    raise PlayitError("playit.gg is still making the address. Press Try again in a minute.")


def remove_tunnel(port):
    """Deletes this computer's playit.gg tunnel to local port `port`, if there's one."""
    if not read_secret():
        return False
    for t in rundata().get("tunnels", []):
        if t.get("local_port") == port and t.get("tunnel_type") in (None, "minecraft-java") \
                and t.get("id"):
            try:
                api("/tunnels/delete", {"tunnel_id": t["id"]})
            except PlayitError as e:
                if "TunnelNotFound" not in str(e):
                    raise
            return True
    return False


def parse_tunnels(data):
    found = []

    def port_in(d):
        for k, v in d.items():
            if k == "local_port" and isinstance(v, int):
                return v
            if isinstance(v, dict):
                p = port_in(v)
                if p:
                    return p
        return None

    def hostport_in(x):
        if isinstance(x, str):
            return x if HOSTPORT.match(x) else None
        items = x.values() if isinstance(x, dict) else x if isinstance(x, list) else []
        for v in items:
            hp = hostport_in(v)
            if hp:
                return hp
        return None

    def walk(x):
        if isinstance(x, dict):
            if isinstance(x.get("display_address"), str):
                found.append((x["display_address"], port_in(x), x.get("tunnel_type") or "",
                              hostport_in(x)))
                return
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk(data)
    return found


def tunnel_for(port, found):
    """The tunnel that leads to local port `port`, if there's one."""
    for t in found:
        if t[1] == port:
            return t
    mc = [t for t in found if t[1] is None and "minecraft" in str(t[2]).lower()]
    return mc[0] if len(mc) == 1 else None


def address_for(port, found):
    t = tunnel_for(port, found)
    return t[0] if t else None
