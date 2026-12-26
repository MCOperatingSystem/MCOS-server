# SPDX-License-Identifier: GPL-3.0-or-later
"""Backups of a server's world: zip files in ~/.local/share/mcos-server/backups/ID.

Automatic backups run from the systemd user timer mcos-server-backup@ID (shipped in the
package; how often is a drop-in written here), so they happen with the window closed.
While the server runs, saving is paused for the copy (save-off / save-all / save-on)."""

import os
import shutil
import time
import zipfile

from . import paths, servers, services

# how often: (id, shown, systemd OnCalendar)
SCHEDULES = [
    ("off", "Never", None),
    ("hourly", "Every hour", "hourly"),
    ("6h", "Every 6 hours", "*-*-* 00/6:00:00"),
    ("daily", "Every day", "daily"),
    ("weekly", "Every week", "weekly"),
]
KINDS = {"auto": "Automatic", "manual": "Made by you", "before-restore": "Before a restore",
         "before-update": "Before a version change"}
TIMER = "mcos-server-backup@{}.timer"
# besides the world: who may play (settings are left as they are on a restore)
EXTRA_FILES = ["whitelist.json", "ops.json", "banned-players.json",
               "banned-ips.json"]


class Backup:
    def __init__(self, path):
        self.path = path
        self.file = os.path.basename(path)
        stem = self.file[:-4]
        stamp, _, kind = stem.partition("_")
        self.kind = kind or "manual"
        try:
            self.time = time.mktime(time.strptime(stamp, "%Y-%m-%d-%H%M%S"))
        except ValueError:
            self.time = os.path.getmtime(path)
        self.size = os.path.getsize(path)

    @property
    def label(self):
        return time.strftime("%a %d %b %Y, %H:%M", time.localtime(self.time))

    @property
    def kind_label(self):
        return KINDS.get(self.kind, self.kind)


def list_backups(s):
    folder = paths.backups(s.id)
    try:
        names = [n for n in os.listdir(folder) if n.endswith(".zip")]
    except OSError:
        return []
    return sorted((Backup(os.path.join(folder, n)) for n in names), key=lambda b: -b.time)


def _quiet(s, cmd):
    try:
        return s.command(cmd)
    except Exception:  # noqa: BLE001 — not running / not ready: nothing to pause
        return None


def backup(s, kind="manual", progress=lambda text: None):
    """Zips the world (and player lists); returns the Backup."""
    folders = s.world_folders()
    if not folders:
        raise RuntimeError("This server has no world yet: start it once first.")
    os.makedirs(paths.backups(s.id), exist_ok=True)
    stamp = time.strftime("%Y-%m-%d-%H%M%S")
    dest = os.path.join(paths.backups(s.id), f"{stamp}_{kind}.zip")
    tmp = dest + ".part"
    paused = s.state() == "running" and _quiet(s, "save-off") is not None
    if paused:
        _quiet(s, "save-all flush")
        time.sleep(2)
    try:
        progress("Making a backup…")
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for folder in folders:
                for dirpath, _dirs, files in os.walk(s.path(folder)):
                    for f in files:
                        if f == "session.lock":
                            continue
                        full = os.path.join(dirpath, f)
                        try:
                            z.write(full, os.path.relpath(full, s.folder))
                        except (OSError, ValueError):
                            pass  # a file that vanished while copying
            for f in EXTRA_FILES:
                if os.path.exists(s.path(f)):
                    z.write(s.path(f), f)
        os.replace(tmp, dest)
    finally:
        if paused:
            _quiet(s, "save-on")
        if os.path.exists(tmp):
            os.remove(tmp)
    return Backup(dest)


def prune(s):
    """Keeps the newest `keep` automatic backups; ones made by hand are never deleted."""
    keep = int(s.cfg.get("backup", {}).get("keep", 10))
    autos = [b for b in list_backups(s) if b.kind == "auto"]
    for b in autos[keep:]:
        os.remove(b.path)


def world_changed_since_last(s):
    last = next((b for b in list_backups(s)), None)
    if not last:
        return True
    if s.is_on():
        return True
    newest = 0.0
    for folder in s.world_folders():
        for dirpath, _dirs, files in os.walk(s.path(folder)):
            for f in files:
                try:
                    newest = max(newest, os.path.getmtime(os.path.join(dirpath, f)))
                except OSError:
                    pass
    return newest > last.time


def automatic(s):
    """What the timer runs: a backup when the world changed since the last one."""
    if not s.world_folders() or not world_changed_since_last(s):
        return None
    b = backup(s, "auto")
    prune(s)
    return b


def restore(s, b, progress=lambda text: None):
    """Puts a backup's world back. The server must be stopped. The world as it is now is
    backed up first, so a restore can be undone."""
    if s.is_on():
        raise RuntimeError("Stop the server first.")
    if s.world_folders():
        progress("Backing up the world as it is now…")
        backup(s, "before-restore")
    progress("Putting the backup back…")
    with zipfile.ZipFile(b.path) as z:
        tops = {n.split("/", 1)[0] for n in z.namelist()}
        for top in tops:
            target = s.path(top)
            if os.path.isdir(target):
                shutil.rmtree(target)
        for member in z.infolist():
            dest = os.path.realpath(os.path.join(s.folder, member.filename))
            if not dest.startswith(os.path.realpath(s.folder) + os.sep):
                continue  # never write outside the server's folder
            z.extract(member, s.folder)


# --- schedule -----------------------------------------------------------------------------

def schedule_of(s):
    return s.cfg.get("backup", {}).get("every", "daily")


def due(every, last, now):
    """True when an automatic backup should have been made since `last` (Windows and Mac, where
    services.py looks every minute; the times are the ones systemd uses)."""
    if every not in ("hourly", "6h", "daily", "weekly"):
        return False
    t = time.localtime(now)
    hour = {"hourly": t.tm_hour, "6h": t.tm_hour // 6 * 6}.get(every, 0)
    day = t.tm_mday - (t.tm_wday if every == "weekly" else 0)
    return last < time.mktime((t.tm_year, t.tm_mon, day, hour, 0, 0, 0, 0, -1))


def apply_schedule(s):
    """Turns the server's backup timer on or off, at the chosen interval."""
    if services.NEEDED:         # it reads the interval itself
        if schedule_of(s) != "off":
            servers.systemctl("daemon-reload")          # (starts the background program)
        return
    every = schedule_of(s)
    timer = TIMER.format(s.id)
    calendar = dict((k, c) for k, _l, c in SCHEDULES).get(every)
    dropin = os.path.join(paths.user_units(), timer + ".d")
    if not calendar:
        servers.systemctl("disable", "--now", timer)
        shutil.rmtree(dropin, ignore_errors=True)
        servers.systemctl("daemon-reload")
        return
    os.makedirs(dropin, exist_ok=True)
    with open(os.path.join(dropin, "schedule.conf"), "w") as f:
        f.write("# made by MC OS Server\n[Timer]\nOnCalendar=\n"
                f"OnCalendar={calendar}\n")
    servers.systemctl("daemon-reload")
    servers.systemctl("enable", "--now", timer)
    servers.systemctl("restart", timer)


def remove_schedule(s):
    if services.NEEDED:
        return
    timer = TIMER.format(s.id)
    servers.systemctl("disable", "--now", timer)
    shutil.rmtree(os.path.join(paths.user_units(), timer + ".d"), ignore_errors=True)
    servers.systemctl("daemon-reload")
