# SPDX-License-Identifier: GPL-3.0-or-later
"""Turns the end of a crashed server's log into one plain sentence: what went wrong and
what to do about it. Unknown problems give None (the log is still shown)."""
import re

# (pattern in the log, advice). First match wins, so the most specific come first.
HINTS = [
    (r"failed to bind to port|address already in use|bindexception",
     "Another program is already using this server's port. Usually it's this same server "
     "still running in the background, another server, or a game opened to LAN. Close "
     "that, or restart the computer, then press Start again."),
    (r"outofmemoryerror|java heap space|gc overhead limit exceeded|could not reserve enough space",
     "The server ran out of memory. In Settings, give it more memory (or remove some "
     "mods), then press Start again."),
    (r"unsupportedclassversionerror|has been compiled by a more recent version of the java|"
     r"requires java \d+|java version .* is not supported",
     "The server was set up with the wrong Java for this Minecraft version. Close MC OS "
     "Server, open it again and press Start. If it still happens, make a new server with "
     "the same Minecraft version."),
    (r"incompatible mods? (found|set)|requires (version|any version) .* of|"
     r"mod resolution failed|missing or unsupported mandatory dependencies|"
     r"is not compatible with|depends on .* which is missing",
     "One of the mods doesn't fit this server (wrong Minecraft version, or it needs "
     "another mod). In the Mods (or Plugins) tab, remove the newest one you added, then press Start again."),
    (r"you need to agree to the eula",
     "The Minecraft EULA hasn't been accepted for this server. Tick it in Settings, then "
     "press Start again."),
    (r"no space left on device|disk quota exceeded",
     "The disk is full. Free up some space (delete old backups or worlds you don't need), "
     "then press Start again."),
    (r"failed to load level|exception reading .*level\.dat|corrupt|"
     r"failed to read level|chunk .* is corrupt|region file",
     "The world's files look damaged. In the Backups tab, bring back the newest backup, "
     "then press Start again."),
    (r"session\.lock|already locked|unable to obtain lock",
     "The world is already open somewhere else (another copy of this server, or the same "
     "world in Minecraft). Close that, then press Start again."),
    (r"(no such file|unable to access jarfile|could not find or load main class)",
     "Some of the server's files are missing. Press Start again. If it keeps happening, make "
     "a new server with the same Minecraft version."),
]


def crash_hint(log):
    text = (log or "").lower()
    for pattern, advice in HINTS:
        if re.search(pattern, text):
            return advice
    return None
