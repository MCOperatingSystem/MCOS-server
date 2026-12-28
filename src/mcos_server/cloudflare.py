# SPDX-License-Identifier: GPL-3.0-or-later
"""Your own address on a Cloudflare domain, set up by the app.

Signing in makes a Cloudflare API token that can only read your domains and edit their
DNS records (Cloudflare's own token page, filled in by the app, in a window of the app).
The token is kept in ~/.local/share/mcos-server/cloudflare.json (only you can read it)."""

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import dns, net, paths

API = "https://api.cloudflare.com/client/v4"
PERMISSIONS = [{"key": "dns", "type": "edit"}, {"key": "zone", "type": "read"}]
TOKEN_PAGE = ("https://dash.cloudflare.com/profile/api-tokens?permissionGroupKeys="
              + urllib.parse.quote(json.dumps(PERMISSIONS, separators=(",", ":")))
              + "&accountId=*&zoneId=all&name=" + urllib.parse.quote("MC OS Server"))

# run in Cloudflare's page: a freshly made token is shown once, in a field or code block
FIND_TOKEN_JS = r"""
(function () {
  var seen = [];
  var els = document.querySelectorAll('input, textarea, code, pre, span, div');
  for (var i = 0; i < els.length; i++) {
    var e = els[i];
    var t = (e.value !== undefined && e.value) ? e.value
          : (e.children.length === 0 ? e.textContent : '');
    t = (t || '').trim();
    if (/^[A-Za-z0-9_-]{40,}$/.test(t) && seen.indexOf(t) < 0) seen.push(t);
  }
  return seen;
})()
"""


class CloudflareError(RuntimeError):
    pass


def token_file():
    return os.path.join(paths.root(), "cloudflare.json")


def read_token():
    try:
        with open(token_file()) as f:
            return json.load(f).get("token")
    except (OSError, ValueError):
        return None


def save_token(token):
    os.makedirs(paths.root(), exist_ok=True)
    fd = os.open(token_file(), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"token": token}, f)


def sign_out():
    try:
        os.remove(token_file())
    except OSError:
        pass


def api(path, method="GET", body=None, token=None):
    token = token or read_token()
    if not token:
        raise CloudflareError("Sign in to Cloudflare first.")
    headers = {"Authorization": f"Bearer {token}"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(API + path, data=data, headers={**net.UA, **headers},
                                 method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            answer = json.load(r)
    except urllib.error.HTTPError as e:
        try:
            answer = json.load(e)
        except ValueError:
            raise CloudflareError(f"Cloudflare answered {e.code}.") from e
    except (urllib.error.URLError, OSError) as e:
        raise CloudflareError("Couldn't reach Cloudflare. Check your internet.") from e
    if not answer.get("success"):
        errs = "; ".join(e.get("message", "") for e in answer.get("errors", [])) or "unknown"
        raise CloudflareError(f"Cloudflare said: {errs}")
    return answer.get("result")


def verify(token):
    """True when the token works (Cloudflare says it's active)."""
    try:
        return (api("/user/tokens/verify", token=token) or {}).get("status") == "active"
    except CloudflareError:
        return False


def zones():
    """Your domains on Cloudflare: [(name, id)]."""
    out = []
    page = 1
    while True:
        found = api(f"/zones?per_page=50&page={page}&status=active") or []
        out += [(z["name"], z["id"]) for z in found]
        if len(found) < 50:
            return sorted(out)
        page += 1


def set_up(zone_name, zone_id, sub, target, old=None, keep_ids=()):
    """Adds (or updates) the records that send SUB.ZONE to the playit.gg address.
    Returns (the address players type, what to keep so they can be removed again).
    `old` is what an earlier set_up returned: its records that aren't used now go.
    Every other Minecraft SRV record (_minecraft._tcp...) on the domain goes too, so
    old addresses don't keep pointing at dead tunnels, except the ids in `keep_ids`
    (records other servers on this PC still use)."""
    full, records = dns.api_records(zone_name, sub, target)
    made = []
    for rec in records:
        q = urllib.parse.urlencode({"type": rec["type"], "name": rec["name"]})
        existing = api(f"/zones/{zone_id}/dns_records?{q}") or []
        # a plain name can't be both a CNAME and something else: those go first
        if rec["type"] == "CNAME":
            for other in api(f"/zones/{zone_id}/dns_records?" +
                             urllib.parse.urlencode({"name": rec["name"]})) or []:
                if other["type"] != "CNAME":
                    raise CloudflareError(f"{rec['name']} is already used by a "
                                          f"{other['type']} record. Pick another name.")
        if existing:
            api(f"/zones/{zone_id}/dns_records/{existing[0]['id']}", "PUT", rec)
            rid = existing[0]["id"]
        else:
            rid = (api(f"/zones/{zone_id}/dns_records", "POST", rec) or {}).get("id")
        made.append({"id": rid, "type": rec["type"], "name": rec["name"]})
    kept = {"zone_id": zone_id, "records": made}
    if old:
        ids = {r["id"] for r in made}
        stale = [r for r in old.get("records", []) if r.get("id") not in ids]
        if stale:
            try:
                remove({"zone_id": old.get("zone_id"), "records": stale})
            except CloudflareError:
                pass  # the new address works; an old record left over does no harm
    keep = {r["id"] for r in made} | set(keep_ids)
    try:
        remove({"zone_id": zone_id, "records": [
            r for r in old_srv_records(zone_id) if r["id"] not in keep]})
    except CloudflareError:
        pass  # the new address works; an old record left over does no harm
    return full, kept


def moved(custom, direct):
    """Whether a server's own address (its "custom" setting) leads to an older playit.gg address
    than `direct`, the one its tunnel has now."""
    return bool(custom and direct and custom.get("target")
                and dns.split_target(custom["target"]) != dns.split_target(direct))


def follow(custom, direct, keep_ids=()):
    """Points the own address at the new playit.gg address `direct`. Returns the new "custom"
    setting, or None when the app can't: it didn't make the records, or isn't signed in."""
    kept = custom.get("cloudflare") or {}
    if not kept.get("zone_id") or not read_token():
        return None
    full, made = set_up(custom["domain"], kept["zone_id"], custom.get("sub", ""), direct, kept, keep_ids)
    return {**custom, "target": direct, "address": full, "cloudflare": made}


def old_srv_records(zone_id):
    """All Minecraft SRV records on a domain: [{"id", "name"}]."""
    out = []
    page = 1
    while True:
        found = api(f"/zones/{zone_id}/dns_records?type=SRV&per_page=100&page={page}") or []
        out += [{"id": r["id"], "name": r.get("name", "")} for r in found
                if r.get("name", "").startswith("_minecraft._tcp")]
        if len(found) < 100:
            return out
        page += 1


def remove(kept):
    """Deletes the records set_up made (what it returned)."""
    zid = kept.get("zone_id")
    for rec in kept.get("records", []):
        if not (zid and rec.get("id")):
            continue
        try:
            api(f"/zones/{zid}/dns_records/{rec['id']}", "DELETE")
        except CloudflareError as e:
            if "not exist" not in str(e).lower() and "not found" not in str(e).lower():
                raise


def remove_for(custom):
    """Deletes a server's own-address records on Cloudflare. `custom` is the server's
    "custom" setting. Older versions didn't keep the record ids: then only records whose
    name and target are exactly what the app would have made go."""
    if not custom or not read_token():
        return
    if custom.get("cloudflare"):
        remove(custom["cloudflare"])
        return
    domain, target = custom.get("domain"), custom.get("target")
    if not (domain and target):
        return
    try:
        _full, records = dns.api_records(domain, custom.get("sub", ""), target)
    except ValueError:
        return
    zid = dict(zones()).get(dns.clean_domain(domain))
    if not zid:
        return
    made = []
    for rec in records:
        q = urllib.parse.urlencode({"type": rec["type"], "name": rec["name"]})
        for found in api(f"/zones/{zid}/dns_records?{q}") or []:
            same = (found.get("content") == rec.get("content") if rec["type"] == "CNAME"
                    else all((found.get("data") or {}).get(k) == v
                             for k, v in rec["data"].items()))
            if same:
                made.append({"id": found["id"]})
    remove({"zone_id": zid, "records": made})
