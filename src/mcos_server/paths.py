# SPDX-License-Identifier: GPL-3.0-or-later
"""Where MC OS Server keeps things. Everything is in the player's home folder."""

import os
import sys

APP_ID = "mcos-server"


def data_home():
    return os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")


def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")


def root():
    return os.environ.get("MCOS_SERVER_HOME") or os.path.join(data_home(), APP_ID)


def servers():
    return os.path.join(root(), "servers")


def server(sid):
    return os.path.join(servers(), sid)


def backups(sid):
    return os.path.join(root(), "backups", sid)


def java():
    return os.path.join(root(), "java")


def playit():
    return os.path.join(root(), "playit")


def app_settings():
    return os.path.join(root(), "settings.json")


def user_units():
    return os.path.join(config_home(), "systemd", "user")


# the server that MC OS's built-in version (mcos-core, before this app) made
OLD_SERVER = os.path.join(data_home(), "mcos", "server")


def version():
    for p in ("/usr/share/mcos-server/version", os.path.join(getattr(sys, "_MEIPASS", ""), "VERSION"),
              os.path.join(os.path.dirname(__file__), "..", "..", "VERSION")):
        try:
            with open(p) as f:
                return f.read().strip() or "dev"
        except OSError:
            pass
    return "dev"
