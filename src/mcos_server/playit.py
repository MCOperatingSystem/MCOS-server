# SPDX-License-Identifier: GPL-3.0-or-later
"""Sharing a server over the internet with playit.gg (free, no port forwarding).

The official playit.gg programs (playitd and playit-cli, from playit-cloud/playit-agent's
GitHub releases) are downloaded into ~/.local/share/mcos-server/playit; no password or
root is needed. Linking uses playit's claim flow: the player signs in on playit.gg's own
page and accepts this computer, MC OS Server never sees their account. The agent then
runs as the user service mcos-server-playit (`mcos-server --playit`)."""

import os
import platform
import re
import socket
import subprocess

from . import net, paths, servers

RELEASES = "https://github.com/playit-cloud/playit-agent/releases/latest/download"
API = "https://api.playit.gg"
TUNNELS_PAGE = "https://playit.gg/account/tunnels"
UNIT = "mcos-server-playit.service"


def arch():
    m = platform.machine().lower()
    return {"x86_64": "amd64", "amd64": "amd64", "aarch64": "aarch64", "arm64": "aarch64",
            "armv7l": "armv7", "i686": "i686"}.get(m, m)


def agent():
    return os.path.join(paths.playit(), "playit")


def cli():
    return os.path.join(paths.playit(), "playit-cli")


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
    a = arch()
    for name, dest in ((f"playit-linux-{a}", agent()), (f"playit-cli-linux-{a}", cli())):
        progress("Downloading playit.gg…")
        net.download(f"{RELEASES}/{name}", dest)
        os.chmod(dest, 0o755)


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


def exec_agent():
    """What the user service runs (`mcos-server --playit`)."""
    sock = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or paths.playit(),
                        "mcos-server-playit.sock")
    os.execv(agent(), [agent(), "--secret-path", secret_file(), "--socket-path", sock,
                       "-l", log_file()])


HOSTPORT = re.compile(r"^[A-Za-z0-9.-]+\.[A-Za-z]{2,}:\d{1,5}$")


def tunnels():
    """[(address, local port or None, type, direct "host:port" or None)] of this
    computer's playit.gg tunnels. The direct address (with its port) is what a custom
    domain's SRV record points to."""
    key = read_secret()
    if not key:
        return []
    data = net.get_json(f"{API}/v1/agents/rundata", data={},
                        headers={"Authorization": f"Agent-Key {key}"})
    return parse_tunnels(data)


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
