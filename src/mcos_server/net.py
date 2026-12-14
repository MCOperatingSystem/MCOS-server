# SPDX-License-Identifier: GPL-3.0-or-later
"""Downloads: JSON from the web and files checked by their checksum."""

import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import paths

UA = {"User-Agent": f"MCOS-Server/{paths.version()} "
                    "(+https://github.com/MCOperatingSystem/MCOS-server)"}


class NetError(RuntimeError):
    pass


def _open(url, data=None, headers=None, timeout=30):
    h = dict(UA)
    h.update(headers or {})
    if data is not None and not isinstance(data, bytes):
        data = json.dumps(data).encode()
        h.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=h)
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        raise NetError(f"{urllib.parse.urlsplit(url).netloc} answered {e.code}") from e
    except (urllib.error.URLError, OSError) as e:
        raise NetError("Couldn't reach the internet. Check your connection and try again.") from e


def get_json(url, data=None, headers=None):
    with _open(url, data, headers) as r:
        return json.load(r)


def download(url, path, sha1=None, sha256=None, sha512=None, progress=None):
    """Downloads url to path; raises if a given checksum doesn't match."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".part"
    want = [(hashlib.sha1(), sha1), (hashlib.sha256(), sha256), (hashlib.sha512(), sha512)]
    want = [(h, v.lower()) for h, v in want if v]
    with _open(url, timeout=60) as r, open(tmp, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done, shown = 0, -1
        while chunk := r.read(1 << 16):
            for h, _ in want:
                h.update(chunk)
            f.write(chunk)
            done += len(chunk)
            if progress and total and done * 100 // total != shown:
                shown = done * 100 // total
                progress(done, total)
    for h, v in want:
        if h.hexdigest() != v:
            os.remove(tmp)
            raise NetError("The download was damaged (its checksum didn't match). Try again.")
    os.replace(tmp, path)
    return path
