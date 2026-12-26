# SPDX-License-Identifier: GPL-3.0-or-later
"""MC OS Server on your phone: the Android app runs this computer's servers over the home network.

The user service mcos-server-phone (off until "Use from your phone" is pressed) answers on
port 47872 with TLS, using a certificate this computer makes for itself. A phone is let in once,
with a code from the window: from that code and the certificate it sees, both sides work out the
same secret, so somebody in between (with another certificate) can't be let in. The phone then
remembers the certificate and gets its own key, which can be taken away in the window."""

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import socket
import socketserver
import ssl
import subprocess
import sys
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import backups, diagnose, java, loaders, mcos_mods, modrinth, net, paths, players, playit, servers, services

PORT = 47872            # TCP: the phone app; UDP: "which computers have MC OS Server?"
UNIT = "mcos-server-phone.service"
LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_SECONDS, TRIES = 600, 5
_files = threading.RLock()


# --- files ----------------------------------------------------------------------------------

def _path(name):
    return os.path.join(paths.root(), "phone", name)


def _read(name, other):
    try:
        with open(_path(name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return other


def _write(name, data):
    os.makedirs(_path(""), mode=0o700, exist_ok=True)
    tmp = _path(name + ".tmp")
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump(data, f)
    os.replace(tmp, _path(name))


def certificate():
    """This computer's certificate (made the first time)."""
    cert = _path("cert.pem")
    if not os.path.exists(cert):
        os.makedirs(_path(""), mode=0o700, exist_ok=True)
        old = os.umask(0o077)
        try:
            if services.NEEDED:
                _make_certificate(_path("key.pem"), cert + ".tmp")
            else:
                subprocess.run(["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes", "-days", "36500",
                            "-subj", "/CN=MC OS Server", "-keyout", _path("key.pem"), "-out", cert + ".tmp"], check=True, capture_output=True)
        except FileNotFoundError as e:
            raise RuntimeError("The program openssl is missing. Install it with your system's app store, then try again.") from e
        finally:
            os.umask(old)
        os.replace(cert + ".tmp", cert)
    return cert


def _make_certificate(key_file, cert_file):
    """The same as openssl makes, for Windows and Mac, which don't have that program or an old one."""
    import datetime
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "MC OS Server")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=36500))
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    with open(key_file, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    with open(cert_file, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))


def fingerprint():
    with open(certificate()) as f:
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert(f.read())).hexdigest()


# --- letting a phone in -----------------------------------------------------------------------

def secret(code, seen):
    """What both sides work out from the code and the certificate (its fingerprint)."""
    code = re.sub(r"[^A-Z0-9]", "", code.upper())
    return hashlib.scrypt(code.encode(), salt=bytes.fromhex(seen), n=1 << 14, r=8, p=1, dklen=32)


def proof(key, who):
    return hmac.new(key, who.encode(), hashlib.sha256).hexdigest()


def new_code():
    """The code the window shows: works for ten minutes, for one phone."""
    code = "".join(secrets.choice(LETTERS) for _ in range(8))
    _write("code.json", {"code": code, "until": time.time() + CODE_SECONDS, "tries": 0})
    return f"{code[:4]}-{code[4:]}"


def end_code():
    try:
        os.remove(_path("code.json"))
    except OSError:
        pass


def pair(name, given):
    """Gives a phone its key, when it knows the code."""
    with _files:
        c = _read("code.json", None)
        if not c or c["until"] < time.time() or c["tries"] >= TRIES:
            raise RuntimeError("Press \"Use from your phone\" on the computer to get a new code.")
        c["tries"] += 1
        _write("code.json", c)
        key = secret(c["code"], fingerprint())
        if not hmac.compare_digest(proof(key, "phone"), str(given)):
            raise RuntimeError("That code isn't right. Look at the computer again.")
        end_code()
        token = secrets.token_urlsafe(32)
        phones = _read("phones.json", {})
        phones[secrets.token_hex(4)] = {"name": " ".join(str(name).split())[:60] or "A phone", "added": time.time(),
                                        "token": hashlib.sha256(token.encode()).hexdigest()}
        _write("phones.json", phones)
    return {"proof": proof(key, "pc"), "token": token, "pc": pc_name()}


def allowed(token):
    asked = hashlib.sha256(token.encode()).hexdigest()
    return next((i for i, p in _read("phones.json", {}).items() if hmac.compare_digest(p["token"], asked)), None)


def all_phones():
    return _read("phones.json", {})


def forget(phone):
    with _files:
        phones = _read("phones.json", {})
        phones.pop(phone, None)
        _write("phones.json", phones)


def pc_name():
    return socket.gethostname().split(".")[0] or "Computer"


# --- on and off -------------------------------------------------------------------------------

def is_on():
    return servers.systemctl("is-active", UNIT).stdout.strip() == "active"


def turn_on():
    certificate()
    r = servers.systemctl("enable", "--now", UNIT)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or "It couldn't be started.")


def turn_off():
    end_code()
    servers.systemctl("disable", "--now", UNIT)


def firewall():
    """Which firewall keeps phones out: "ufw", "firewalld" or None."""
    try:
        with open("/etc/ufw/ufw.conf") as f:
            on = re.search(r"^ENABLED=yes", f.read(), re.M)
        if on:
            try:
                with open("/etc/ufw/applications.d/mcos-server-phone"):
                    return None
            except OSError:
                return "ufw"
    except OSError:
        pass
    if shutil.which("firewall-cmd"):
        def ask(*a):
            return subprocess.run(["firewall-cmd", *a], capture_output=True, text=True, timeout=10).stdout.split()
        try:
            if ask("--state") == ["running"]:
                for p in ask("--list-ports"):
                    low, _, high = p.partition("/")[0].partition("-")
                    if p.endswith("/tcp") and int(low) <= PORT <= int(high or low):
                        return None
                return "firewalld"
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
    return None


def open_firewall():
    """Lets phones through (the system asks for the password)."""
    which = firewall()
    do = {"ufw": f"printf '[mcos-server-phone]\\ntitle=MC OS Server\\ndescription=MC OS Server on your phone\\nports={PORT}\\n'"
                 " > /etc/ufw/applications.d/mcos-server-phone && ufw allow mcos-server-phone",
          "firewalld": f"firewall-cmd --permanent --add-port={PORT}/tcp --add-port={PORT}/udp && firewall-cmd --reload"}.get(which)
    if do and subprocess.run(["pkexec", "sh", "-c", do], capture_output=True).returncode:
        raise RuntimeError("The firewall wasn't changed. Without it your phone can't reach this computer.")


# --- what a phone can do ------------------------------------------------------------------------
# Every function here can be called by a phone that was let in, by its name.

class Work:
    """Something that takes a while: the phone asks how it's going."""
    all = {}

    def __init__(self, fn):
        self.text, self.done, self.result, self.problem, self.at = "", False, None, None, time.time()
        self.id = secrets.token_hex(6)
        for i in [i for i, w in Work.all.items() if w.done and time.time() - w.at > 3600]:
            del Work.all[i]
        Work.all[self.id] = self
        threading.Thread(target=self.run, args=(fn,), daemon=True).start()

    def run(self, fn):
        try:
            self.result = fn(lambda text: setattr(self, "text", text))
        except Exception as e:  # noqa: BLE001 (shown on the phone)
            self.problem = str(e) or e.__class__.__name__
        self.at, self.done = time.time(), True


def _server(id):  # noqa: A002
    s = servers.Server(id) if re.fullmatch(r"[a-z0-9-]{1,64}", str(id)) else None
    if not s or not s.cfg:
        raise RuntimeError("This server isn't on the computer any more.")
    return s


def _address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))     # (sends nothing: only picks the network address)
            return s.getsockname()[0]
    except OSError:
        return pc_name()


def _short(s):
    return {"id": s.id, "name": s.name, "kind": loaders.kind_name(s.kind), "mc": s.mc, "state": s.state()}


class Do:
    _cpu, _tunnels, _asked = {}, [], 0

    @staticmethod
    def home():
        return {"pc": pc_name(), "version": paths.version(), "servers": [_short(s) for s in servers.all_servers()]}

    @staticmethod
    def server(id):  # noqa: A002
        s = _server(id)
        out = _short(s)
        port = "" if s.port == 25565 else f":{s.port}"
        use, now = s.usage() if out["state"] in ("running", "starting") else None, time.monotonic()
        cpu = None
        if use:
            was = Do._cpu.get(id)
            if was and now > was[0]:
                cpu = max(0, min(100, round(100 * (use[0] - was[1]) / (now - was[0]) / (os.cpu_count() or 1))))
            Do._cpu[id] = (now, use[0])
        if playit.linked() and time.monotonic() - Do._asked > 20:
            Do._asked = time.monotonic()
            threading.Thread(target=Do._look_at_tunnels, daemon=True).start()
        internet = playit.address_for(s.port, Do._tunnels) if playit.linked() else None
        own = (s.cfg.get("custom") or {}).get("address")
        out.update(lan=_address() + port, internet=(own or internet) if internet else None, linked=playit.linked(), sharing=playit.linked() and playit.running(),
                   cpu=cpu, memory=use and use[1], limit=int(s.cfg.get("memory_mb", 4096)), most=int(s.properties().get("max-players") or 20),
                   online=players.online(s) if out["state"] == "running" else None, addons=loaders.addon_word(s.kind),
                   backups=len(backups.list_backups(s)), every=backups.schedule_of(s))
        if out["state"] == "crashed":
            log = s.last_error()
            out.update(log=log, hint=diagnose.crash_hint(log))
        return out

    @staticmethod
    def _look_at_tunnels():
        try:
            Do._tunnels = playit.tunnels()
        except Exception as e:  # noqa: BLE001 (no internet: the last answer stays)
            print("playit.gg:", e)

    @staticmethod
    def start(id):  # noqa: A002
        s = _server(id)

        def go(progress):
            java.ensure(s.cfg.get("java", 21), progress)
            s.start()
        return Work(go)

    @staticmethod
    def stop(id):  # noqa: A002
        _server(id).stop()

    @staticmethod
    def restart(id):  # noqa: A002
        _server(id).restart()

    # --- console ---
    @staticmethod
    def log(id, file=None, at=0):  # noqa: A002
        """What was added to the log since `at` (everything, when it's another file by now)."""
        path = _server(id).path("logs", "latest.log")
        try:
            with open(path, "rb") as f:
                st = os.fstat(f.fileno())
                fresh = file != st.st_ino or st.st_size < at
                f.seek(max(0, st.st_size - 60_000) if fresh else max(at, st.st_size - 200_000))
                text = f.read(400_000)
                return {"file": st.st_ino, "at": f.tell(), "fresh": fresh, "text": text.decode("utf-8", "replace")}
        except OSError:
            return {"file": None, "at": 0, "fresh": True, "text": ""}

    @staticmethod
    def command(id, text):  # noqa: A002
        return _server(id).command(str(text).strip().replace("\n", " "))

    # --- players ---
    @staticmethod
    def people(id):  # noqa: A002
        s = _server(id)
        return {"online": players.online(s) if s.state() == "running" else None, "only": s.properties().get("white-list", "false") == "true",
                **{which: [e["name"] for e in players.read(s, which)] for which in players.LISTS}}

    @staticmethod
    def person(id, name, which, on):  # noqa: A002
        """which: whitelist, ops or bans; or kick."""
        s = _server(id)
        if not players.valid_name(name):
            raise RuntimeError("Player names are 1 to 16 letters, numbers or _.")
        if which == "kick":
            return players.kick(s, name)
        if which not in players.LISTS:
            raise RuntimeError("Unknown list")
        return (players.add if on else players.remove)(s, which, name)

    @staticmethod
    def only(id, on):  # noqa: A002
        s = _server(id)
        s.set_properties({"white-list": bool(on), "enforce-whitelist": bool(on)})
        if s.state() == "running":
            s.command("whitelist on" if on else "whitelist off")

    # --- backups ---
    @staticmethod
    def backups(id):  # noqa: A002
        s = _server(id)
        return {"every": backups.schedule_of(s), "choices": [[k, name] for k, name, _c in backups.SCHEDULES],
                "list": [{"file": b.file, "at": b.time, "kind": b.kind_label, "size": b.size} for b in backups.list_backups(s)]}

    @staticmethod
    def _backup(s, file):
        b = next((b for b in backups.list_backups(s) if b.file == file), None)
        if not b:
            raise RuntimeError("That backup isn't there any more.")
        return b

    @staticmethod
    def back_up(id):  # noqa: A002
        s = _server(id)
        return Work(lambda p: backups.backup(s, "manual", p) and None)

    @staticmethod
    def restore(id, file):  # noqa: A002
        s = _server(id)
        b = Do._backup(s, file)
        return Work(lambda p: backups.restore(s, b, p))

    @staticmethod
    def remove_backup(id, file):  # noqa: A002
        os.remove(Do._backup(_server(id), file).path)

    @staticmethod
    def every(id, how):  # noqa: A002
        s = _server(id)
        if how not in [k for k, _n, _c in backups.SCHEDULES]:
            raise RuntimeError("Unknown choice")
        s.cfg.setdefault("backup", {})["every"] = how
        s.save()
        backups.apply_schedule(s)

    # --- mods and plugins ---
    @staticmethod
    def addons(id):  # noqa: A002
        s = _server(id)
        return [{"id": i, "name": a["title"], "version": a.get("version", ""), "ours": a.get("source") == "mcos"}
                for i, a in sorted(modrinth.installed(s).items(), key=lambda x: x[1]["title"].lower())] \
            + [{"id": "file:" + f, "name": f, "version": "", "ours": False} for f in modrinth.other_files(s)]

    @staticmethod
    def find_addons(id, text):  # noqa: A002
        s = _server(id)
        out, problem = [], None
        try:
            out += [{"id": mcos_mods.PREFIX + m["repo"], "name": m["name"], "about": m["description"], "ours": True} for m in mcos_mods.search(s, text)]
        except net.NetError as e:
            problem = e
        try:
            out += [{"id": h["project_id"], "name": h["title"], "about": h.get("description", ""), "icon": h.get("icon_url"), "downloads": h.get("downloads", 0)}
                    for h in modrinth.search(s, text)]
        except net.NetError as e:
            problem = e
        if problem and not out:
            raise problem
        return out

    @staticmethod
    def add_addon(id, addon, name=None):  # noqa: A002
        s = _server(id)

        def go(progress):
            if addon.startswith(mcos_mods.PREFIX):
                mod = next((m for m in mcos_mods.all_mods() if mcos_mods.PREFIX + m["repo"] == addon), None)
                if not mod:
                    raise RuntimeError("That mod isn't there any more.")
                return mcos_mods.install(s, mod, progress)
            return modrinth.install(s, addon, name, progress)
        return Work(go)

    @staticmethod
    def remove_addon(id, addon):  # noqa: A002
        s = _server(id)
        if not addon.startswith("file:"):
            modrinth.remove(s, addon)
        elif addon[5:] in modrinth.other_files(s):
            os.remove(os.path.join(modrinth.folder(s), addon[5:]))

    @staticmethod
    def update_addons(id):  # noqa: A002
        s = _server(id)
        return Work(lambda p: mcos_mods.update_all(s, p) + modrinth.update_all(s, p))

    # --- settings ---
    @staticmethod
    def settings(id):  # noqa: A002
        s = _server(id)
        p = s.properties()
        return {"name": s.name, "motd": p.get("motd", ""), "gamemode": p.get("gamemode", "survival"), "difficulty": p.get("difficulty", "easy"),
                "max-players": int(p.get("max-players") or 20), "view-distance": int(p.get("view-distance") or 10),
                **{k: p.get(k, d) == "true" for k, d in (("pvp", "true"), ("hardcore", "false"), ("allow-flight", "false"))},
                "memory": max(1, int(s.cfg.get("memory_mb", 4096)) // 1024), "most_memory": servers.max_memory_gb(), "autostart": s.autostart()}

    @staticmethod
    def set(id, **values):  # noqa: A002
        s = _server(id)
        keys = {"motd": str, "gamemode": str, "difficulty": str, "max-players": int, "view-distance": int, "pvp": bool, "hardcore": bool, "allow-flight": bool}
        s.set_properties({k: keys[k](v) for k, v in values.items() if k in keys})
        if str(values.get("name", "")).strip():
            s.cfg["name"] = str(values["name"]).strip()[:40]
        if "memory" in values:
            s.cfg["memory_mb"] = max(1, min(int(values["memory"]), servers.max_memory_gb())) * 1024
        s.save()
        if "autostart" in values:
            s.set_autostart(bool(values["autostart"]))

    # --- friends over the internet ---
    @staticmethod
    def share(id, on):  # noqa: A002
        s = _server(id)
        if not on:
            playit.stop()
            return None
        if not playit.linked():
            raise RuntimeError("Do this once on the computer: open the server there, then Play with friends.")

        def go(progress):
            playit.start()
            playit.ensure_tunnel(s.port, f"MC OS Server: {s.name}"[:60], progress)
            Do._asked = 0
        return Work(go)

    # --- new and gone ---
    @staticmethod
    def kinds():
        return {"kinds": [[k, name, about] for k, name, about, _w, _l in loaders.KINDS], "name": f"My server {n + 1}" if (n := len(servers.all_servers())) else "My server"}

    @staticmethod
    def versions(kind):
        return loaders.versions(kind)

    @staticmethod
    def create(name, kind, mc, gamemode, difficulty, hardcore, eula):
        if eula is not True:
            raise RuntimeError("To run a Minecraft server you need to accept the Minecraft EULA.")
        if kind not in loaders.KIND or mc not in loaders.versions(kind):
            raise RuntimeError("Pick a version from the list.")

        def go(progress):
            s = servers.create(str(name).strip()[:40] or "My server", kind, mc, servers.default_memory_mb(),
                               {"gamemode": gamemode, "difficulty": difficulty, "hardcore": bool(hardcore)}, progress)
            if playit.linked():
                progress("Making its internet address…")
                try:
                    playit.start()
                    playit.ensure_tunnel(s.port, f"MC OS Server: {s.name}"[:60], progress)
                    Do._asked = 0
                except Exception as e:  # noqa: BLE001 (the server itself is there)
                    print("playit.gg:", e)
            return s.id
        return Work(go)

    @staticmethod
    def work(work):
        w = Work.all.get(work)
        if not w:
            raise RuntimeError("The computer was restarted meanwhile. Look if it's done, or try again.")
        return {"text": w.text, "done": w.done, "result": w.result, "problem": w.problem}

    @staticmethod
    def leave():
        """The phone forgets this computer."""


# --- answering ------------------------------------------------------------------------------------

class Answer(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *_):
        pass

    def setup(self):
        # (here and not when it connects, so that a slow phone doesn't hold up the others)
        self.request.settimeout(15)
        self.request = self.server.tls.wrap_socket(self.request, server_side=True)
        super().setup()

    def say(self, code, data):
        body = json.dumps(data, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        size = int(self.headers.get("Content-Length") or 0)
        if size > 1_000_000:
            self.close_connection = True
            return self.say(413, {"problem": "Too much"})
        try:
            asked = json.loads(self.rfile.read(size))
            if self.path == "/pair":
                return self.say(200, {"ok": pair(asked.get("name"), asked.get("proof"))})
            phone = allowed(self.headers.get("Authorization", "").removeprefix("Bearer "))
            if not phone:
                return self.say(401, {"problem": "The computer doesn't know this phone any more. Connect it again."})
            what = str(asked.pop("do", ""))
            if self.path != "/do" or what.startswith("_") or what not in vars(Do):
                return self.say(200, {"problem": "MC OS Server on the computer is too old for this. Update it there."})
            got = getattr(Do, what)(**asked)
            if what == "leave":
                forget(phone)
            return self.say(200, {"work": got.id} if isinstance(got, Work) else {"ok": got})
        except (RuntimeError, OSError) as e:
            return self.say(200, {"problem": str(e) or e.__class__.__name__})
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            return self.say(200, {"problem": "Something went wrong on the computer.", "details": f"{type(e).__name__}: {e}"})


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # (HTTPServer asks the network for this computer's full name here: on a Mac that can take a minute)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "", self.server_address[1]

    def handle_error(self, request, client_address):
        pass        # (a phone that went away, or something that isn't our app)


def _found():
    """Tells phones on the network that this computer is here."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", PORT))
    while True:
        try:
            data, at = s.recvfrom(200)
            if data == b"mcos-server?":
                s.sendto(json.dumps({"mcos-server": 1, "pc": pc_name(), "port": PORT, "id": fingerprint()}).encode(), at)
        except OSError:
            time.sleep(1)


def _updated():
    """Ends after an update of the app, so that systemd starts the new one."""
    if getattr(sys, "frozen", False):       # Windows and Mac: the installer ends it itself
        return
    was = os.stat(__file__).st_mtime
    while True:
        time.sleep(30)
        try:
            if os.stat(__file__).st_mtime != was and all(w.done for w in Work.all.values()):
                os._exit(0)
        except OSError:
            pass


def serve():
    """What the service runs."""
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    tls.minimum_version = ssl.TLSVersion.TLSv1_2
    tls.load_cert_chain(certificate(), _path("key.pem"))
    server = Server(("0.0.0.0", PORT), Answer)
    server.tls = tls
    threading.Thread(target=_found, daemon=True).start()
    threading.Thread(target=_updated, daemon=True).start()
    print(f"MC OS Server answers phones on port {PORT}", flush=True)
    server.serve_forever()
