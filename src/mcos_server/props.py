# SPDX-License-Identifier: GPL-3.0-or-later
"""server.properties: read it, and change keys while keeping every other line."""

import os


def unescape(v):
    return v.replace("\\:", ":").replace("\\=", "=").replace("\\!", "!").replace("\\#", "#")


def escape(v):
    return str(v).replace("\n", " ").replace("\\", "\\\\").replace(":", "\\:").replace("=", "\\=")


def read(path):
    props = {}
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                s = line.strip()
                if not s or s[0] in "#!" or "=" not in s:
                    continue
                k, v = s.split("=", 1)
                props[k.strip()] = unescape(v.strip()).replace("\\\\", "\\")
    except OSError:
        pass
    return props


def write(path, values):
    """Sets keys in server.properties, keeping every other line as it was."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        lines = []
    left = {k: v for k, v in values.items()}
    for i, line in enumerate(lines):
        s = line.strip()
        if not s or s[0] in "#!" or "=" not in s:
            continue
        k = s.split("=", 1)[0].strip()
        if k in left:
            lines[i] = f"{k}={escape(fmt(left.pop(k)))}"
    lines += [f"{k}={escape(fmt(v))}" for k, v in left.items()]
    tmp = path + ".tmp"
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(tmp, path)


def fmt(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)
