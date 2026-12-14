# SPDX-License-Identifier: GPL-3.0-or-later
"""Who may play: the whitelist, operators (admins) and bans.

While the server runs, changes go through its console (it updates its own files).
While it's stopped, the files are changed directly; a player's id comes from Mojang
(or, on a server that lets in players without an account, is made the way Minecraft
makes offline ids)."""

import datetime
import hashlib
import json
import re
import uuid

from . import net

LISTS = {"whitelist": "whitelist.json", "ops": "ops.json", "bans": "banned-players.json"}
NAME = re.compile(r"^[A-Za-z0-9_]{1,16}$")


def valid_name(name):
    return bool(NAME.match(name or ""))


def offline_uuid(name):
    md5 = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode()).digest())
    md5[6] = (md5[6] & 0x0F) | 0x30
    md5[8] = (md5[8] & 0x3F) | 0x80
    return str(uuid.UUID(bytes=bytes(md5)))


def mojang_uuid(name):
    try:
        data = net.get_json(f"https://api.mojang.com/users/profiles/minecraft/{name}")
    except net.NetError as e:
        if "answered 404" in str(e) or "answered 204" in str(e):
            raise RuntimeError(f"There's no Minecraft player called {name}.") from e
        raise
    except ValueError as e:  # an empty answer
        raise RuntimeError(f"There's no Minecraft player called {name}.") from e
    raw = data["id"]
    return str(uuid.UUID(raw)), data.get("name", name)


def read(s, which):
    try:
        with open(s.path(LISTS[which])) as f:
            data = json.load(f)
        return [e for e in data if isinstance(e, dict) and e.get("name")]
    except (OSError, ValueError):
        return []


def _write(s, which, entries):
    with open(s.path(LISTS[which]), "w") as f:
        json.dump(entries, f, indent=2)


def online(s):
    """Names of the players on the server now (empty when it's off)."""
    try:
        answer = s.command("list")
    except Exception:  # noqa: BLE001
        return None
    # "There are 2 of a max of 20 players online: Alex, Steve"
    if ":" not in answer:
        return []
    names = answer.split(":", 1)[1].strip()
    return [n.strip() for n in names.split(",") if n.strip()]


def _ident(s, name):
    if s.properties().get("online-mode", "true") == "false":
        return offline_uuid(name), name
    return mojang_uuid(name)


def add(s, which, name, reason=""):
    if not valid_name(name):
        raise RuntimeError("Player names are 1 to 16 letters, numbers or _.")
    if s.state() == "running":
        cmd = {"whitelist": f"whitelist add {name}", "ops": f"op {name}",
               "bans": f"ban {name} {reason}".strip()}[which]
        return s.command(cmd)
    pid, real = _ident(s, name)
    entries = [e for e in read(s, which) if e.get("name", "").lower() != real.lower()]
    entry = {"uuid": pid, "name": real}
    if which == "ops":
        entry.update(level=4, bypassesPlayerLimit=False)
    elif which == "bans":
        now = datetime.datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %z")
        entry.update(created=now, source="MC OS Server", expires="forever",
                     reason=reason or "Banned by an operator.")
    entries.append(entry)
    _write(s, which, entries)
    return f"{real} added."


def remove(s, which, name):
    if s.state() == "running":
        cmd = {"whitelist": f"whitelist remove {name}", "ops": f"deop {name}",
               "bans": f"pardon {name}"}[which]
        return s.command(cmd)
    entries = [e for e in read(s, which) if e.get("name", "").lower() != name.lower()]
    _write(s, which, entries)
    return f"{name} removed."


def kick(s, name, reason=""):
    return s.command(f"kick {name} {reason}".strip())
