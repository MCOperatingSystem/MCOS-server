# SPDX-License-Identifier: GPL-3.0-or-later
"""MC OS mods: the mods released on github.com/MCOperatingSystem (the same list the MC OS
launcher shows). A repository is a mod when it has the topic "minecraft-mod", or its newest
release has .jar files and no .rpm/.deb/Arch package (those are apps for the MCOS Store).
The topic "mcos-hidden" hides one.

The release's builds.json says which jar is for which Minecraft version and loader, and
where the mod is meant to run:

  {"mod_version": "1.2.0", "side": "both",
   "builds": [{"minecraft": "26.3", "loader": "fabric",
               "files": [{"name": "NAME-1.2.0+26.3-fabric.jar", "sha512": "..."}],
               "modrinth_requires": ["P7dR8mSH"]}]}

Servers only get mods whose side is "server" or "both": client-only mods (keybind profiles,
screenshot size, ...) do nothing on a server, and a release that doesn't say is left out.
Installed ones are kept in mcos-server.json "addons" under "mcos:OWNER/REPO"."""

import json
import os
import re
import time

from . import loaders, modrinth, net, paths

ORG = "MCOperatingSystem"
API = "https://api.github.com"
PREFIX = "mcos:"
# The MCOS Store's ready-made list, which also holds every mod's newest release and builds.json
INDEX = "https://raw.githubusercontent.com/Kinggregv2/MCOS-store/index/index.json"
CACHE_SECONDS = 10 * 60
GH = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
PACKAGE = re.compile(r"\.(rpm|deb)$|\.pkg\.tar\.(zst|xz|gz)$")


def cache_file():
    return os.path.join(paths.root(), "mcos-mods.json")


def _read_cache():
    try:
        with open(cache_file()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def is_mod(release, topics):
    if "minecraft-mod" in topics:
        return True
    names = [a.get("name", "").lower() for a in release.get("assets", [])]
    if any(PACKAGE.search(n) for n in names):
        return False
    return any(n.endswith(".jar") for n in names)


def from_release(repo, release, builds_json):
    """One mod as the server app keeps it, or None when it has nothing to install."""
    assets = {a.get("name"): a for a in release.get("assets", [])}
    builds = []
    for b in (builds_json or {}).get("builds", []):
        files = []
        for f in b.get("files", []):
            a = assets.get(f.get("name"))
            if a:  # listed but not uploaded: skip
                files.append({"name": a["name"], "url": a["browser_download_url"],
                              "sha512": f.get("sha512")})
        if files and b.get("minecraft"):
            builds.append({"minecraft": b["minecraft"], "loader": (b.get("loader") or "").lower(),
                           "files": files, "modrinth_requires": b.get("modrinth_requires", [])})
    if not builds:
        return None
    return {"repo": repo["full_name"], "name": repo["name"],
            "description": repo.get("description") or "", "version": release.get("tag_name", ""),
            "side": ((builds_json or {}).get("side") or "").lower() or None, "builds": builds}


def from_index(index):
    """The mods in the store's list."""
    mods = []
    for item in index["mods"]:
        release = item.get("release") or {}
        if item.get("builds_tag") != release.get("tag_name"):
            continue  # its builds.json is from another release than its files
        mod = from_release({"full_name": item["full_name"], "name": item["name"],
                            "description": item.get("description")}, release, item.get("builds_json"))
        if mod:
            mods.append(mod)
    return sorted(mods, key=lambda m: m["name"].lower())


def fetch():
    """Every MC OS mod, from the store's list, or from GitHub itself if that can't be used."""
    try:
        mods = from_index(net.get_json(INDEX))
        if mods:
            return mods
    except (net.NetError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return fetch_from_github()


def fetch_from_github():
    """Asks GitHub about each repository. Slow, and GitHub only lets an app without sign-in
    ask 60 times an hour, which one or two looks use up."""
    repos = []
    for page in range(1, 11):
        got = net.get_json(f"{API}/orgs/{ORG}/repos?per_page=100&page={page}", headers=GH)
        repos += got
        if len(got) < 100:
            break
    mods = []
    for repo in repos:
        topics = repo.get("topics") or []
        if repo.get("archived") or repo.get("disabled") or "mcos-hidden" in topics:
            continue
        try:
            release = net.get_json(f"{API}/repos/{repo['full_name']}/releases/latest", headers=GH)
        except net.NetError:
            continue  # no release yet
        if not is_mod(release, topics):
            continue
        builds_json = None
        for a in release.get("assets", []):
            if a.get("name") == "builds.json":
                try:
                    builds_json = net.get_json(a["browser_download_url"])
                except (net.NetError, ValueError):
                    pass
        mod = from_release(repo, release, builds_json)
        if mod:
            mods.append(mod)
    mods.sort(key=lambda m: m["name"].lower())
    return mods


def all_mods(fresh=False):
    """Every MC OS mod; from the copy on disk when it's recent. If GitHub can't be reached
    (or is busy), the last copy is used however old it is."""
    cached = _read_cache()
    if cached and not fresh and time.time() - cached.get("at", 0) < CACHE_SECONDS:
        return cached["mods"]
    try:
        mods = fetch()
    except net.NetError:
        if cached:
            return cached["mods"]
        raise net.NetError("Couldn't get the list of MC OS mods. Check your connection "
                           "and try again in a few minutes.")
    os.makedirs(paths.root(), exist_ok=True)
    tmp = cache_file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"at": time.time(), "mods": mods}, f)
    os.replace(tmp, cache_file())
    return mods


def for_server(mod):
    return mod.get("side") in ("server", "both")


def find_build(s, mod):
    for loader in loaders.modrinth_loaders(s.kind):
        for b in mod["builds"]:
            if b["minecraft"] == s.mc and b["loader"] == loader:
                return b
    return None


def search(s, query, fresh=False):
    """The MC OS mods meant for servers that have a build for this server, matching query."""
    if loaders.addon_word(s.kind) != "mods":
        return []
    q = query.strip().lower()
    return [m for m in all_mods(fresh) if for_server(m) and find_build(s, m)
            and (not q or q in m["name"].lower() or q in m["description"].lower())]


def installed(s):
    return {k[len(PREFIX):]: v for k, v in modrinth.installed(s).items() if k.startswith(PREFIX)}


def install(s, mod, progress=lambda text: None):
    """Installs (or updates to) the mod's build for this server, plus the Modrinth mods it
    needs (like Fabric API). Returns the names installed."""
    build = find_build(s, mod)
    if not build:
        raise RuntimeError(f"{mod['name']} has no version for "
                           f"{loaders.kind_name(s.kind)} {s.mc}.")
    folder = modrinth.folder(s)
    os.makedirs(folder, exist_ok=True)
    key = PREFIX + mod["repo"]
    have = modrinth.installed(s).get(key)
    done = []
    if not have or have.get("version") != mod["version"]:
        progress(f"Downloading {mod['name']}…")
        for f in build["files"]:
            net.download(f["url"], os.path.join(folder, f["name"]), sha512=f.get("sha512"))
        new = [f["name"] for f in build["files"]]
        for old in (have or {}).get("files", []):
            if old not in new:
                try:
                    os.remove(os.path.join(folder, old))
                except OSError:
                    pass
        modrinth.installed(s)[key] = {"title": mod["name"], "files": new, "file": new[0],
                                      "version": mod["version"], "source": "mcos"}
        s.save()
        done.append(mod["name"])
    for pid in build.get("modrinth_requires", []):
        if pid not in modrinth.installed(s):
            done += modrinth.install(s, pid, None, progress)
    return done


def update_all(s, progress=lambda text: None):
    have = installed(s)
    if not have:
        return []
    done = []
    for mod in all_mods(fresh=True):
        old = have.get(mod["repo"])
        if old and old.get("version") != mod["version"] and find_build(s, mod):
            done += install(s, mod, progress)
    return done
