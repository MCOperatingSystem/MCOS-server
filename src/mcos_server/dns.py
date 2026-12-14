# SPDX-License-Identifier: GPL-3.0-or-later
"""A custom address (your own domain, e.g. play.example.com) for a server shared through
playit.gg: the DNS records to add, written the way Cloudflare's "Add record" form asks
for them (Cloudflare: your domain → DNS → Records → Add record)."""

import re

DOMAIN = re.compile(r"^(?=.{1,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
LABEL = re.compile(r"^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)*$")


def clean_domain(text):
    d = (text or "").strip().lower()
    d = re.sub(r"^[a-z]+://", "", d).split("/")[0].rstrip(".")
    return d


def split_target(text):
    """'abc.gl.at.ply.gg:12345' -> ('abc.gl.at.ply.gg', 12345); no port -> 25565."""
    t = clean_domain(text)
    host, _, port = t.partition(":")
    try:
        port = int(port) if port else 25565
    except ValueError:
        port = 0
    return host, port


def records(domain, sub, target):
    """The records for players to join at SUB.DOMAIN (or DOMAIN when sub is empty).

    Returns (address players type, [record dicts with Cloudflare's field names]).
    Raises ValueError with a message the player can act on."""
    domain = clean_domain(domain)
    sub = clean_domain(sub)
    if not DOMAIN.match(domain):
        raise ValueError("Type your domain like example.com.")
    if sub and not LABEL.match(sub):
        raise ValueError("The part before your domain can only have letters, numbers and -.")
    host, port = split_target(target)
    if not DOMAIN.match(host) or not 0 < port < 65536:
        raise ValueError("Type the playit.gg address like abc.gl.at.ply.gg:12345 (it's on "
                         "playit.gg's tunnel page).")
    full = f"{sub}.{domain}" if sub else domain
    if port == 25565:
        # Minecraft's own port: a plain name is enough
        name = sub or "@"
        return full, [{"Type": "CNAME", "Name": name, "Target": host,
                       "Proxy status": "DNS only (grey cloud)", "TTL": "Auto"}]
    name = f"_minecraft._tcp.{sub}" if sub else "_minecraft._tcp"
    return full, [{"Type": "SRV", "Name": name, "Priority": "0", "Weight": "5",
                   "Port": str(port), "Target": host, "TTL": "Auto"}]


def api_records(domain, sub, target):
    """The same records as Cloudflare's API wants them: (address, [record bodies])."""
    full, recs = records(domain, sub, target)
    out = []
    for r in recs:
        if r["Type"] == "SRV":
            out.append({"type": "SRV", "name": f"{r['Name']}.{clean_domain(domain)}"
                        if r["Name"] != "@" else clean_domain(domain), "ttl": 1,
                        "data": {"priority": int(r["Priority"]), "weight": int(r["Weight"]),
                                 "port": int(r["Port"]), "target": r["Target"]}})
        else:
            out.append({"type": "CNAME", "name": full, "content": r["Target"],
                        "proxied": False, "ttl": 1})
    return full, out
