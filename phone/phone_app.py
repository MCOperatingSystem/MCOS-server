# SPDX-License-Identifier: GPL-3.0-or-later
"""The phone app's side of MC OS Server: finds the computers at home, is let in with their code,
and passes on what the screens ask for. What a computer answers is in src/mcos_server/phones.py."""

import hashlib
import hmac
import http.client
import json
import os
import re
import socket
import ssl
import threading
import time

import phone

PORT = 47872
STATE = os.path.join(phone.files, "computers.json")
_lock = threading.RLock()
_pcs = {}           # the certificate's fingerprint: {"name", "host", "port", "token"}
_now = None         # the one the screens show
_seen = {}          # what answered on the network: fingerprint: {"pc", "host", "port"}


def _save():
    with open(STATE + ".new", "w") as f:
        json.dump({"pcs": _pcs, "now": _now}, f)
    os.replace(STATE + ".new", STATE)


def start():
    global _now
    if not _pcs:
        try:
            with open(STATE) as f:
                got = json.load(f)
            _pcs.update(got["pcs"])
            _now = got["now"]
        except (OSError, ValueError, KeyError):
            pass
    return computers()


def computers():
    return {"now": _now, "all": [{"id": i, "name": p["name"]} for i, p in _pcs.items()]}


def choose(id):  # noqa: A002
    global _now
    _now = id
    _save()
    return computers()


# ---- the network -------------------------------------------------------------------------------

def look(seconds=1.5):
    """Asks everyone on the Wi-Fi which of them is a computer with MC OS Server."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    to = {"255.255.255.255"} | {p["host"] for p in _pcs.values()}
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as me:
            me.connect(("192.0.2.1", 9))        # (sends nothing: only picks this phone's address)
            to.add(me.getsockname()[0].rpartition(".")[0] + ".255")
    except OSError:
        pass
    found = {}
    with s:
        for turn in range(2):
            for host in to:
                try:
                    s.sendto(b"mcos-server?", (host, PORT))
                except OSError:
                    pass
            end = time.time() + seconds / 2
            while (left := end - time.time()) > 0:
                s.settimeout(left)
                try:
                    data, at = s.recvfrom(2000)
                    m = json.loads(data)
                    if m.get("mcos-server") == 1 and re.fullmatch("[0-9a-f]{64}", str(m["id"])) and 0 < int(m["port"]) < 65536:
                        found[m["id"]] = {"pc": str(m["pc"])[:60], "host": at[0], "port": int(m["port"])}
                except (OSError, ValueError, KeyError, TypeError):
                    pass
    _seen.update(found)
    with _lock:
        for i, f in found.items():
            if i in _pcs and (_pcs[i]["host"], _pcs[i]["port"]) != (f["host"], f["port"]):
                _pcs[i].update(host=f["host"], port=f["port"])      # (it got a new address)
                _save()
    return [{"id": i, "name": f["pc"], "host": f["host"], "port": f["port"], "known": i in _pcs} for i, f in found.items()]


def _ask(host, port, path, body, token="", want=None, wait=20):
    """One question to a computer: (the certificate it showed, its answer)."""
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.check_hostname = False
    tls.verify_mode = ssl.CERT_NONE         # (it's its own certificate: compared with the one remembered)
    c = http.client.HTTPSConnection(host, port, timeout=6, context=tls)
    try:
        c.connect()
        seen = hashlib.sha256(c.sock.getpeercert(binary_form=True)).hexdigest()
        if want and seen != want:
            raise phone.Problem("Another computer answered in its place. Connect to your computer again to be safe.")
        c.sock.settimeout(wait)
        c.request("POST", path, json.dumps(body(seen) if callable(body) else body), {"Content-Type": "application/json", "Authorization": "Bearer " + token})
        r = c.getresponse()
        return seen, r.status, json.loads(r.read())
    finally:
        c.close()


# ---- being let in --------------------------------------------------------------------------------

def _name():
    if not phone.android():
        return "My phone"
    from java import jclass
    name = jclass("android.provider.Settings$Global").getString(phone.android().getContentResolver(), "device_name")
    return str(name or jclass("android.os.Build").MODEL)


def pair(host, code, port=PORT):
    """The code proves the computer to the phone and the phone to the computer."""
    global _now
    code = re.sub(r"[^A-Z0-9]", "", code.upper())
    if len(code) != 8:
        raise phone.Problem("The code has 8 letters and numbers, like ABCD-2345.")
    host = host.strip()
    if m := re.fullmatch(r"([^:]+):(\d+)", host):
        host, port = m.group(1), int(m.group(2))
    key = None

    def body(seen):
        nonlocal key
        key = hashlib.scrypt(code.encode(), salt=bytes.fromhex(seen), n=1 << 14, r=8, p=1, dklen=32)
        return {"name": _name(), "proof": hmac.new(key, b"phone", hashlib.sha256).hexdigest()}
    try:
        seen, _status, got = _ask(host, port, "/pair", body)
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise phone.Problem("No answer from that computer. Is the phone on the same Wi-Fi, and is \"Use from your phone\" on there?") from e
    if "ok" not in got:
        raise phone.Problem(got.get("problem", "The computer said no."))
    if not hmac.compare_digest(hmac.new(key, b"pc", hashlib.sha256).hexdigest(), str(got["ok"].get("proof"))):
        raise phone.Problem("That computer didn't know its own code. Nothing was connected.")
    with _lock:
        _pcs[seen] = {"name": str(got["ok"]["pc"])[:60], "host": host, "port": port, "token": got["ok"]["token"]}
        _now = seen
        _save()
    return computers()


def forget(id):  # noqa: A002
    """Also takes this phone off the computer's list, when it's there to hear it."""
    global _now
    p = _pcs.pop(id)
    if _now == id:
        _now = next(iter(_pcs), None)
    _save()
    try:
        _ask(p["host"], p["port"], "/do", {"do": "leave"}, p["token"], id, 4)
    except (OSError, http.client.HTTPException, ValueError, phone.Problem):
        pass
    return computers()


# ---- asking ----------------------------------------------------------------------------------------

def pc(do, **args):
    """What the screens want from the computer. {"away": True} when it isn't there."""
    id = _now  # noqa: A001
    if id not in _pcs:
        raise phone.Problem("Connect a computer first.")
    for turn in range(2):
        p = _pcs[id]
        try:
            _seen_, status, got = _ask(p["host"], p["port"], "/do", {"do": do, **args}, p["token"], id, 45)
            break
        except (OSError, http.client.HTTPException, ValueError) as e:
            print("No answer:", repr(e))
            # (maybe the router gave it another address)
            if turn or not any(f["id"] == id for f in look()):
                return {"away": True}
    if status == 401:
        return {"away": True, "gone": True}
    if "problem" in got:
        raise phone.Problem(got["problem"])
    return got
