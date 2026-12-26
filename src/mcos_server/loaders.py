# SPDX-License-Identifier: GPL-3.0-or-later
"""The kinds of server MC OS Server can make, where each one's files come from, and
how each one is started.

  vanilla   Mojang (piston-meta), checked by SHA-1
  fabric    meta.fabricmc.net (the official server launcher jar)
  quilt     meta.quiltmc.org + Quilt's own installer
  neoforge  maven.neoforged.net + NeoForge's own installer
  paper     fill.papermc.io (PaperMC's download service), checked by SHA-256
"""

import glob
import os
import re
import subprocess

from . import java as javamod
from . import net

MOJANG = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
FABRIC = "https://meta.fabricmc.net/v2"
QUILT = "https://meta.quiltmc.org/v3"
NEOFORGE_MAVEN = "https://maven.neoforged.net/releases/net/neoforged/neoforge"
NEOFORGE_VERSIONS = ("https://maven.neoforged.net/api/maven/versions/releases/"
                     "net/neoforged/neoforge")
PAPER = "https://fill.papermc.io/v3/projects/paper"

# (id, name shown, what it's for, what its add-ons are called, Modrinth loader names)
KINDS = [
    ("vanilla", "Vanilla", "Plain Minecraft, exactly like the game. Nothing to set up.",
     None, []),
    ("paper", "Paper", "Plain Minecraft that runs faster, and can use plugins.",
     "plugins", ["paper", "spigot", "bukkit"]),
    ("fabric", "Fabric", "For Fabric mods. Your friends need the same mods.",
     "mods", ["fabric"]),
    ("neoforge", "NeoForge", "For big mod packs (NeoForge mods).",
     "mods", ["neoforge"]),
    ("quilt", "Quilt", "For Quilt mods (most Fabric mods work too).",
     "mods", ["quilt", "fabric"]),
]
KIND = {k[0]: k for k in KINDS}


def kind_name(kind):
    return KIND.get(kind, (kind, kind.capitalize()))[1]


def addon_word(kind):
    """'mods', 'plugins' or None (vanilla)."""
    return KIND.get(kind, (None,) * 4)[3]


def modrinth_loaders(kind):
    return KIND.get(kind, (None,) * 5)[4]


# --- versions ---------------------------------------------------------------------------

_mojang_cache = None


def mojang_versions():
    global _mojang_cache
    if _mojang_cache is None:
        _mojang_cache = net.get_json(MOJANG)["versions"]
    return _mojang_cache


def neoforge_mc(version):
    """The Minecraft version a NeoForge version is for: 21.1.77 -> 1.21.1, 21.0.3 -> 1.21,
    26.1.0.4 -> 26.1, 26.1.2.1 -> 26.1.2."""
    parts = re.split(r"[.-]", version)
    try:
        a, b = int(parts[0]), int(parts[1])
    except (ValueError, IndexError):
        return None
    if a < 25:
        return f"1.{a}" if b == 0 else f"1.{a}.{b}"
    try:
        c = int(parts[2])
    except (ValueError, IndexError):
        c = 0
    return f"{a}.{b}" if c == 0 else f"{a}.{b}.{c}"


def _vkey(v):
    return [int(x) if x.isdigit() else -1 for x in re.split(r"[.-]", v)]


def versions(kind, snapshots=False):
    """Minecraft versions this kind of server has, newest first."""
    order = [v["id"] for v in mojang_versions()
             if v["type"] == "release" or (snapshots and v["type"] == "snapshot")]
    if kind == "vanilla":
        return order
    if kind == "fabric":
        have = {v["version"] for v in net.get_json(f"{FABRIC}/versions/game")
                if v["stable"] or snapshots}
    elif kind == "quilt":
        have = {v["version"] for v in net.get_json(f"{QUILT}/versions/game")
                if v["stable"] or snapshots}
    elif kind == "neoforge":
        have = set()
        for v in net.get_json(NEOFORGE_VERSIONS).get("versions", []):
            if snapshots or "beta" not in v and "alpha" not in v:
                mc = neoforge_mc(v)
                if mc:
                    have.add(mc)
    elif kind == "paper":
        have = set()
        for group in net.get_json(PAPER).get("versions", {}).values():
            have.update(group)
    else:
        raise ValueError(kind)
    return [v for v in order if v in have]


def neoforge_for(mc, snapshots=False):
    """The newest NeoForge version for Minecraft `mc`."""
    best = None
    for v in net.get_json(NEOFORGE_VERSIONS).get("versions", []):
        if neoforge_mc(v) != mc:
            continue
        if not snapshots and ("beta" in v or "alpha" in v):
            continue
        if best is None or _vkey(v) > _vkey(best):
            best = v
    if best is None and not snapshots:
        return neoforge_for(mc, True)  # only betas for a brand new version
    return best


def java_for(mc):
    """The Java major version Mojang made Minecraft `mc` for."""
    for v in mojang_versions():
        if v["id"] == mc:
            return net.get_json(v["url"]).get("javaVersion", {}).get("majorVersion", 8)
    return 21


# --- install ----------------------------------------------------------------------------

def install(kind, mc, folder, progress=lambda text: None):
    """Puts the server files of `kind` for Minecraft `mc` into `folder`.
    Returns {"java": major, "launch": [args after java and memory], "loader_version": ...}."""
    os.makedirs(folder, exist_ok=True)
    progress(f"Looking up Minecraft {mc}…")
    java_major = java_for(mc)
    info = {"java": java_major, "loader_version": None}

    def pct(name):
        return lambda done, total: progress(f"Downloading {name}… {done * 100 // total}%")

    if kind == "vanilla":
        meta = next(v for v in mojang_versions() if v["id"] == mc)
        server = net.get_json(meta["url"]).get("downloads", {}).get("server")
        if not server:
            raise RuntimeError(f"Minecraft {mc} has no server download.")
        net.download(server["url"], os.path.join(folder, "server.jar"), sha1=server.get("sha1"),
                     progress=pct(f"Minecraft {mc}"))
        info["launch"] = ["-jar", "server.jar", "nogui"]

    elif kind == "fabric":
        loader = net.get_json(f"{FABRIC}/versions/loader/{mc}")[0]["loader"]["version"]
        installer = next(i["version"] for i in net.get_json(f"{FABRIC}/versions/installer")
                         if i["stable"])
        net.download(f"{FABRIC}/versions/loader/{mc}/{loader}/{installer}/server/jar",
                     os.path.join(folder, "fabric-server-launch.jar"), progress=pct("Fabric"))
        info.update(launch=["-jar", "fabric-server-launch.jar", "nogui"], loader_version=loader)

    elif kind == "paper":
        builds = net.get_json(f"{PAPER}/versions/{mc}/builds")
        build = next((b for b in builds if b.get("channel") == "STABLE"), None) or builds[0]
        dl = build["downloads"]["server:default"]
        net.download(dl["url"], os.path.join(folder, "paper.jar"),
                     sha256=dl.get("checksums", {}).get("sha256"), progress=pct("Paper"))
        info.update(launch=["-jar", "paper.jar", "nogui"], loader_version=str(build.get("id")))

    elif kind in ("quilt", "neoforge"):
        java = javamod.ensure(java_major, progress)
        if kind == "quilt":
            inst = net.get_json(f"{QUILT}/versions/installer")[0]
            jar = os.path.join(folder, "quilt-installer.jar")
            net.download(inst["url"], jar, progress=pct("the Quilt installer"))
            progress("Installing Quilt (this can take a minute)…")
            args = [java, "-jar", jar, "install", "server", mc, "--download-server",
                    f"--install-dir={folder}"]
            launch = ["-jar", "quilt-server-launch.jar", "nogui"]
            loader = None
        else:
            loader = neoforge_for(mc)
            if not loader:
                raise RuntimeError(f"NeoForge has no version for Minecraft {mc}.")
            jar = os.path.join(folder, "neoforge-installer.jar")
            net.download(f"{NEOFORGE_MAVEN}/{loader}/neoforge-{loader}-installer.jar", jar,
                         progress=pct("the NeoForge installer"))
            progress("Installing NeoForge (this can take a few minutes)…")
            args = [java, "-jar", jar, "--installServer", folder]
            launch = None
        r = subprocess.run(args, cwd=folder, capture_output=True, text=True)
        try:
            os.remove(jar)
        except OSError:
            pass
        if r.returncode != 0:
            tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-8:])
            raise RuntimeError(f"The {kind_name(kind)} installer failed:\n{tail}")
        if kind == "neoforge":
            argfile = glob.glob(os.path.join(folder, "libraries", "net", "neoforged", "neoforge",
                                             loader, "win_args.txt" if os.name == "nt" else "unix_args.txt"))
            if not argfile:
                raise RuntimeError("NeoForge installed, but its start file is missing.")
            launch = ["@" + os.path.relpath(argfile[0], folder).replace(os.sep, "/"), "nogui"]
            for f in ("run.sh", "run.bat", "user_jvm_args.txt"):
                # MC OS Server starts it itself (memory is set in its settings)
                if f != "user_jvm_args.txt" and os.path.exists(os.path.join(folder, f)):
                    os.remove(os.path.join(folder, f))
        info.update(launch=launch, loader_version=loader)
    else:
        raise ValueError(kind)

    if addon_word(kind):
        os.makedirs(os.path.join(folder, addon_word(kind)), exist_ok=True)
    return info
