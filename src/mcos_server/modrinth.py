# SPDX-License-Identifier: GPL-3.0-or-later
"""Mods and plugins from Modrinth (api.modrinth.com), for the server's kind and version.
Required dependencies (e.g. Fabric API) come along by themselves. What was installed
from here is remembered in mcos-server.json ("addons"), so it can be updated."""

import json
import os
import urllib.parse

from . import loaders, net

API = "https://api.modrinth.com/v2"


def _q(v):
    return urllib.parse.quote(json.dumps(v, separators=(",", ":")))


def folder(s):
    return s.path(loaders.addon_word(s.kind) or "mods")


def search(s, query, limit=30):
    names = loaders.modrinth_loaders(s.kind)
    if not names:
        return []
    is_plugin = loaders.addon_word(s.kind) == "plugins"
    facets = [[f"project_type:{'plugin' if is_plugin else 'mod'}"],
              [f"categories:{n}" for n in names],
              [f"versions:{s.mc}"]]
    if not is_plugin:  # leave out mods that only work in the game, not on a server
        facets.append(["server_side:required", "server_side:optional"])
    url = (f"{API}/search?query={urllib.parse.quote(query)}&limit={limit}"
           f"&index={'relevance' if query else 'downloads'}&facets={_q(facets)}")
    return net.get_json(url).get("hits", [])


def best_version(s, project_id):
    names = loaders.modrinth_loaders(s.kind)
    url = (f"{API}/project/{project_id}/version?loaders={_q(names)}"
           f"&game_versions={_q([s.mc])}")
    found = net.get_json(url)
    if not found:
        return None
    releases = [v for v in found if v.get("version_type") == "release"]
    return (releases or found)[0]


def installed(s):
    return s.cfg.setdefault("addons", {})


def _primary(version):
    files = version.get("files", [])
    return next((f for f in files if f.get("primary")), files[0] if files else None)


def install(s, project_id, title=None, progress=lambda text: None, _seen=None):
    """Installs a project and its required dependencies. Returns the titles installed."""
    seen = _seen if _seen is not None else set()
    if project_id in seen:
        return []
    seen.add(project_id)
    version = best_version(s, project_id)
    if not version:
        raise RuntimeError(f"{title or 'This'} has no version for "
                           f"{loaders.kind_name(s.kind)} {s.mc}.")
    if not title:
        title = net.get_json(f"{API}/project/{project_id}").get("title", project_id)
    f = _primary(version)
    if not f:
        raise RuntimeError(f"{title} has no file to download.")
    done = []
    have = installed(s).get(project_id)
    if not have or have.get("version_id") != version["id"]:
        progress(f"Downloading {title}…")
        os.makedirs(folder(s), exist_ok=True)
        dest = os.path.join(folder(s), os.path.basename(f["filename"]))
        net.download(f["url"], dest, sha512=f.get("hashes", {}).get("sha512"))
        if have and have.get("file") != f["filename"]:
            try:
                os.remove(os.path.join(folder(s), have["file"]))
            except OSError:
                pass
        installed(s)[project_id] = {"title": title, "file": f["filename"],
                                    "version_id": version["id"],
                                    "version": version.get("version_number", "")}
        s.save()
        done.append(title)
    for dep in version.get("dependencies", []):
        if dep.get("dependency_type") == "required" and dep.get("project_id"):
            if dep["project_id"] not in installed(s):
                done += install(s, dep["project_id"], None, progress, seen)
    return done


def remove(s, project_id):
    """Also removes MC OS mods (ids "mcos:OWNER/REPO"), which can have several files."""
    have = installed(s).pop(project_id, None)
    if have:
        for f in have.get("files") or [have["file"]]:
            try:
                os.remove(os.path.join(folder(s), f))
            except OSError:
                pass
        s.save()


def updates(s):
    """{project_id: newer version} for the installed ones that have one."""
    out = {}
    for pid, have in list(installed(s).items()):
        if have.get("source") == "mcos":
            continue  # see mcos_mods.update_all
        try:
            v = best_version(s, pid)
        except net.NetError:
            continue
        if v and v["id"] != have.get("version_id"):
            out[pid] = v
    return out


def update_all(s, progress=lambda text: None):
    done = []
    for pid in updates(s):
        done += install(s, pid, installed(s)[pid].get("title"), progress)
    return done


def other_files(s):
    """Jar files in the mods/plugins folder that weren't installed from Modrinth or MC OS here."""
    known = {f for a in installed(s).values() for f in (a.get("files") or [a.get("file")])}
    try:
        return sorted(f for f in os.listdir(folder(s)) if f.endswith(".jar") and f not in known)
    except OSError:
        return []
