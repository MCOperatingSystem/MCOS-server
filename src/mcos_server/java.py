# SPDX-License-Identifier: GPL-3.0-or-later
"""Java for the servers. Nobody has to install it: when this computer has no Java of
the version a Minecraft version wants, the Eclipse Temurin runtime (Adoptium) for it is
downloaded into MC OS Server's own folder."""

import glob
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import zipfile

from . import net, paths

ADOPTIUM = "https://api.adoptium.net/v3"
OS = {"win32": "windows", "darwin": "mac"}.get(sys.platform, "linux")
JAVA = "java.exe" if OS == "windows" else "java"


def arch():
    m = platform.machine().lower()
    return {"x86_64": "x64", "amd64": "x64", "aarch64": "aarch64", "arm64": "aarch64"}.get(m, m)


def major_of(java):
    """The major version of a java binary (8 for 1.8.x), or None."""
    try:
        r = subprocess.run([java, "-XshowSettings:properties", "-version"],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in r.stderr.splitlines():
        if "java.specification.version" in line:
            v = line.split("=", 1)[1].strip()
            try:
                return int(v.split(".")[1] if v.startswith("1.") else v.split(".")[0])
            except (ValueError, IndexError):
                return None
    return None


def managed(major):
    """Our own downloaded Java of this major version, or None."""
    home = glob.glob(os.path.join(glob.escape(paths.java()), str(major), "*"))
    if OS == "mac":
        home = [os.path.join(h, "Contents", "Home") for h in home]
    for java in sorted(os.path.join(h, "bin", JAVA) for h in home):
        if os.access(java, os.X_OK):
            return java
    return None


def system_candidates():
    found = []
    if shutil.which("java") and OS != "mac":    # (Mac's own only asks to install one)
        found.append(os.path.realpath(shutil.which("java")))
    for java in glob.glob("/Library/Java/JavaVirtualMachines/*/Contents/Home/bin/java") + \
            glob.glob("/usr/lib/jvm/*/bin/java") + glob.glob("/usr/lib64/jvm/*/bin/java"):
        java = os.path.realpath(java)
        if java not in found:
            found.append(java)
    return found


def find(major):
    """A java binary of exactly this major version (what Minecraft was made for)."""
    major = int(major or 21)
    java = managed(major)
    if java:
        return java
    for java in system_candidates():
        if major_of(java) == major:
            return java
    return None


def install(major, progress=lambda text: None):
    """Downloads Eclipse Temurin JRE `major` (checked by its SHA-256); returns its java."""
    major = int(major or 21)
    progress(f"Getting Java {major} (needed to run this Minecraft version)…")
    assets = []
    # some versions have no JRE build: take the full JDK instead. Old ones aren't made for Windows
    # and Mac on ARM, which run the Intel/AMD one too.
    for cpu in dict.fromkeys([arch(), "x64" if OS != "linux" else arch()]):
        for image in ("jre", "jdk"):
            assets = assets or net.get_json(f"{ADOPTIUM}/assets/latest/{major}/hotspot?architecture={cpu}"
                                            f"&image_type={image}&os={OS}&vendor=eclipse")
    if not assets:
        raise RuntimeError(f"No Java {major} for this kind of computer ({arch()}).")
    pkg = assets[0]["binary"]["package"]
    dest = os.path.join(paths.java(), str(major))
    os.makedirs(dest, exist_ok=True)
    archive = os.path.join(dest, pkg["name"])

    def pct(done, total):
        progress(f"Downloading Java {major}… {done * 100 // total}%")

    net.download(pkg["link"], archive, sha256=pkg.get("checksum"), progress=pct)
    progress(f"Unpacking Java {major}…")
    if archive.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
    else:
        with tarfile.open(archive) as t:
            t.extractall(dest, filter="data")
    os.remove(archive)
    java = managed(major)
    if not java:
        raise RuntimeError(f"Java {major} didn't unpack properly.")
    return java


def ensure(major, progress=lambda text: None):
    return find(major) or install(major, progress)
