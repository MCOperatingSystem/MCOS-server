# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests that need no internet and no running server."""

import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
TMP = tempfile.mkdtemp()
os.environ["MCOS_SERVER_HOME"] = TMP

from mcos_server import (backups, cloudflare, diagnose, dns, loaders, mcos_mods, modrinth,  # noqa: E402
                         net, paths, phones, players, playit, props, rcon, servers)


def make_server(sid="test", **cfg):
    s = servers.Server(sid)
    s.cfg = {"name": "Test", "kind": "vanilla", "version": "1.21.4", "memory_mb": 2048,
             "java": 21, "launch": ["-jar", "server.jar", "nogui"], **cfg}
    s.save()
    return s


class McosMods(unittest.TestCase):
    REPO = {"full_name": "MCOperatingSystem/FlashClips", "name": "FlashClips", "description": "Clips"}

    @staticmethod
    def release(*names):
        return {"tag_name": "v1.3.0", "assets": [
            {"name": n, "browser_download_url": "https://github.com/dl/" + n} for n in names]}

    def mod(self, side, mc="26.3", loader="fabric", requires=()):
        builds = {"side": side, "builds": [{"minecraft": mc, "loader": loader, "files": [
            {"name": "clips-1.3.0+26.3-fabric.jar", "sha512": "x"}, {"name": "gone.jar"}],
            "modrinth_requires": list(requires)}]}
        return mcos_mods.from_release(self.REPO, self.release("clips-1.3.0+26.3-fabric.jar"), builds)

    def test_tells_mods_from_apps(self):
        self.assertTrue(mcos_mods.is_mod(self.release("a-1.0+26.3-fabric.jar"), []))
        self.assertFalse(mcos_mods.is_mod(self.release("app.rpm", "helper.jar"), []))
        self.assertFalse(mcos_mods.is_mod(self.release("app-1-x86_64.pkg.tar.zst", "a.jar"), []))
        self.assertTrue(mcos_mods.is_mod(self.release("readme.txt"), ["minecraft-mod"]))

    def test_reads_builds_json(self):
        m = self.mod("Both")
        self.assertEqual(m["side"], "both")
        self.assertEqual([f["name"] for f in m["builds"][0]["files"]], ["clips-1.3.0+26.3-fabric.jar"])
        self.assertIsNone(mcos_mods.from_release(self.REPO, self.release(), {"builds": []}))

    def test_list_from_the_store_index(self):
        def item(name, tag):
            return {"full_name": "MCOperatingSystem/" + name, "name": name, "description": None,
                    "builds_tag": tag, "release": self.release("a.jar"),
                    "builds_json": {"side": "server", "builds": [
                        {"minecraft": "26.3", "loader": "fabric", "files": [{"name": "a.jar"}]}]}}
        old = net.get_json, mcos_mods.fetch_from_github
        mcos_mods.fetch_from_github = lambda: ["from GitHub"]
        try:
            net.get_json = lambda url, **_kw: {"mods": [item("no-log-off", "v1.3.0"), item("old", "v1")]}
            self.assertEqual([m["name"] for m in mcos_mods.fetch()], ["no-log-off"])

            def offline(url, **_kw):
                raise net.NetError("no")
            for bad in (offline, lambda url, **_kw: {}, lambda url, **_kw: []):
                net.get_json = bad
                self.assertEqual(mcos_mods.fetch(), ["from GitHub"])
        finally:
            net.get_json, mcos_mods.fetch_from_github = old

    def test_only_server_mods_on_the_right_server(self):
        both, client, unknown = self.mod("both"), self.mod("client"), self.mod(None)
        other = self.mod("server", mc="1.21.11")
        with open(mcos_mods.cache_file(), "w") as f:
            json.dump({"at": time.time(), "mods": [both, client, unknown, other]}, f)
        fabric = make_server("mods-fabric", kind="fabric", version="26.3")
        self.assertEqual(mcos_mods.search(fabric, ""), [both])
        self.assertEqual(mcos_mods.search(fabric, "nothing like it"), [])
        self.assertEqual(mcos_mods.search(make_server("mods-quilt", kind="quilt", version="26.3"), "clip"),
                         [both])
        self.assertEqual(mcos_mods.search(make_server("mods-paper", kind="paper", version="26.3"), ""), [])
        self.assertEqual(mcos_mods.search(make_server("mods-neo", kind="neoforge", version="26.3"), ""), [])

    def test_install_update_remove(self):
        s = make_server("mods-install", kind="fabric", version="26.3")
        got = []

        def download(url, path, sha512=None, **_kw):
            got.append((url, sha512))
            open(path, "w").close()
        installs = []
        old = net.download, modrinth.install
        net.download = download
        modrinth.install = lambda s, pid, title, progress, _seen=None: installs.append(pid) or ["Fabric API"]
        try:
            m = self.mod("both", requires=["P7dR8mSH"])
            self.assertEqual(mcos_mods.install(s, m), ["FlashClips", "Fabric API"])
            self.assertEqual(got, [("https://github.com/dl/clips-1.3.0+26.3-fabric.jar", "x")])
            self.assertEqual(installs, ["P7dR8mSH"])
            self.assertIn("MCOperatingSystem/FlashClips", mcos_mods.installed(s))
            self.assertEqual(modrinth.other_files(s), [])
            self.assertEqual(modrinth.updates(s), {})  # never asks Modrinth about MC OS mods
            got.clear()
            self.assertEqual(mcos_mods.install(s, m), ["Fabric API"])  # same version: no download
            self.assertEqual(got, [])
        finally:
            net.download, modrinth.install = old
        modrinth.remove(s, "mcos:MCOperatingSystem/FlashClips")
        self.assertFalse(os.path.exists(s.path("mods", "clips-1.3.0+26.3-fabric.jar")))
        self.assertEqual(mcos_mods.installed(s), {})


class Props(unittest.TestCase):
    def test_keeps_other_lines_and_escapes(self):
        p = os.path.join(TMP, "a.properties")
        with open(p, "w") as f:
            f.write("#Minecraft server properties\nmotd=Hi\nlevel-type=minecraft\\:normal\npvp=true\n")
        props.write(p, {"pvp": False, "motd": "A: B", "max-players": 5})
        text = open(p).read()
        self.assertTrue(text.startswith("#Minecraft server properties\n"))
        self.assertIn("level-type=minecraft\\:normal", text)
        self.assertIn("motd=A\\: B", text)
        r = props.read(p)
        self.assertEqual(r["pvp"], "false")
        self.assertEqual(r["motd"], "A: B")
        self.assertEqual(r["level-type"], "minecraft:normal")
        self.assertEqual(r["max-players"], "5")


class NeoForge(unittest.TestCase):
    def test_versions(self):
        self.assertEqual(loaders.neoforge_mc("21.1.77"), "1.21.1")
        self.assertEqual(loaders.neoforge_mc("21.0.3-beta"), "1.21")
        self.assertEqual(loaders.neoforge_mc("20.4.237"), "1.20.4")
        self.assertEqual(loaders.neoforge_mc("26.1.0.4"), "26.1")
        self.assertEqual(loaders.neoforge_mc("26.1.2.1"), "26.1.2")


class Players(unittest.TestCase):
    def test_offline_uuid(self):
        # the id Minecraft gives "Steve" on a server that lets in players without an account
        self.assertEqual(players.offline_uuid("Steve"), "5627dd98-e6be-3c21-b8a8-e92344183641")

    def test_names(self):
        self.assertTrue(players.valid_name("Alex_123"))
        self.assertFalse(players.valid_name("no spaces"))
        self.assertFalse(players.valid_name("a" * 17))

    def test_whitelist_while_stopped(self):
        s = make_server("pl")
        s.set_properties({"online-mode": False})
        s.state = lambda: "stopped"
        players.add(s, "whitelist", "Steve")
        players.add(s, "bans", "Griefer", "rude")
        self.assertEqual([e["name"] for e in players.read(s, "whitelist")], ["Steve"])
        self.assertEqual(players.read(s, "bans")[0]["reason"], "rude")
        players.remove(s, "whitelist", "steve")
        self.assertEqual(players.read(s, "whitelist"), [])


class FakeRcon(threading.Thread):
    def __init__(self, password):
        super().__init__(daemon=True)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(1)
        self.port = self.sock.getsockname()[1]
        self.password = password

    def run(self):
        conn, _ = self.sock.accept()
        with conn:
            for _ in range(2):
                size = struct.unpack("<i", conn.recv(4))[0]
                req_id, kind, body = rcon.parse(conn.recv(size))
                if kind == rcon.LOGIN:
                    ok = body == self.password
                    conn.sendall(rcon.packet(req_id if ok else -1, 2, ""))
                    if not ok:
                        return
                else:
                    conn.sendall(rcon.packet(req_id, 0, f"§aYou said {body}"))


class Rcon(unittest.TestCase):
    def test_command(self):
        srv = FakeRcon("pw")
        srv.start()
        self.assertEqual(rcon.command(srv.port, "pw", "list"), "You said list")

    def test_wrong_password(self):
        srv = FakeRcon("pw")
        srv.start()
        with self.assertRaises(rcon.RconError):
            rcon.command(srv.port, "nope", "list")


class Backups(unittest.TestCase):
    def test_backup_restore_prune(self):
        s = make_server("bk", backup={"every": "daily", "keep": 2})
        s.state = lambda: "stopped"
        s.is_on = lambda: False
        os.makedirs(s.path("world", "region"))
        with open(s.path("world", "level.dat"), "w") as f:
            f.write("v1")
        b1 = backups.backup(s, "manual")
        with open(s.path("world", "level.dat"), "w") as f:
            f.write("v2")
        with open(s.path("world", "new.dat"), "w") as f:
            f.write("x")
        backups.restore(s, b1)
        self.assertEqual(open(s.path("world", "level.dat")).read(), "v1")
        self.assertFalse(os.path.exists(s.path("world", "new.dat")))
        kinds = sorted(b.kind for b in backups.list_backups(s))
        self.assertEqual(kinds, ["before-restore", "manual"])
        for i in range(4):
            name = f"2026-01-0{i + 1}-120000_auto.zip"
            with open(os.path.join(backups.paths.backups(s.id), name), "wb") as f:
                f.write(open(b1.path, "rb").read())
        backups.prune(s)
        autos = [b for b in backups.list_backups(s) if b.kind == "auto"]
        self.assertEqual(len(autos), 2)
        self.assertTrue(any(b.kind == "manual" for b in backups.list_backups(s)))


class Servers(unittest.TestCase):
    def test_ids_and_ports(self):
        self.assertEqual(servers.slug("My Cool Server!"), "my-cool-server")
        make_server("p1", port=25565, rcon_port=25575)
        make_server("p2", port=25566, rcon_port=25576)
        port, rport = servers.free_ports()
        self.assertNotIn(port, (25565, 25566))
        self.assertNotIn(rport, (25575, 25576))

    def test_prepare_sets_console_and_eula(self):
        s = make_server("prep", eula=True, port=25570, rcon_port=25580)
        s.prepare()
        p = s.properties()
        self.assertEqual(p["enable-rcon"], "true")
        self.assertEqual(len(p["rcon.password"]), 32)
        self.assertEqual(p["server-port"], "25570")
        self.assertIn("eula=true", open(s.path("eula.txt")).read())
        pw = p["rcon.password"]
        s.prepare()
        self.assertEqual(s.properties()["rcon.password"], pw)


class Playit(unittest.TestCase):
    def test_address_for(self):
        found = [("a.joinmc.link", 25565, "minecraft-java", None),
                 ("b.joinmc.link", 25566, "minecraft-java", None)]
        self.assertEqual(playit.address_for(25566, found), "b.joinmc.link")
        self.assertIsNone(playit.address_for(25570, found))
        self.assertEqual(playit.address_for(25565, [("c.joinmc.link", None, "minecraft-java", None)]),
                         "c.joinmc.link")

    def test_parse_tunnels(self):
        data = {"status": "success", "data": {"tunnels": [
            {"display_address": "cool.joinmc.link", "tunnel_type": "minecraft-java",
             "alloc": {"assigned_srv": "abc.gl.at.ply.gg:12345"},
             "agent_config": {"local_ip": "127.0.0.1", "local_port": 25565}}]}}
        self.assertEqual(playit.parse_tunnels(data),
                         [("cool.joinmc.link", 25565, "minecraft-java", "abc.gl.at.ply.gg:12345")])

    def test_secret(self):
        os.makedirs(os.path.dirname(playit.secret_file()), exist_ok=True)
        with open(playit.secret_file(), "w") as f:
            f.write('secret_key = "abc123"\n')
        self.assertEqual(playit.read_secret(), "abc123")


class PlayitStuck(unittest.TestCase):
    LINE = "2026-12-27T13:00:00Z ERROR maintained_control: failed to authenticate error=Timeout\n"

    def test_stuck_only_when_it_goes_on(self):
        c = playit.StuckCheck()
        self.assertFalse(any(c.stuck(self.LINE, t) for t in range(0, 56, 7)))
        self.assertTrue(c.stuck(self.LINE, 63))

    def test_getting_back_by_itself_is_fine(self):
        c = playit.StuckCheck()
        for start in (0, 300, 600):
            self.assertFalse(any(c.stuck(self.LINE, start + t) for t in range(0, 50, 7)))
            self.assertFalse(c.stuck("INFO all good\n", start + 200))

    def test_watch_ends_a_stuck_agent_and_ignores_old_lines(self):
        os.makedirs(paths.playit(), exist_ok=True)
        with open(playit.log_file(), "w") as f:
            f.write(self.LINE * 50)
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        seconds, playit.StuckCheck.SECONDS = playit.StuckCheck.SECONDS, 0
        try:
            t = threading.Thread(target=playit.watch, args=(proc, 0.05), daemon=True)
            t.start()
            time.sleep(0.5)
            self.assertIsNone(proc.poll())
            with open(playit.log_file(), "a") as f:
                f.write(self.LINE * 5)
            t.join(10)
            self.assertIsNotNone(proc.wait(10))
        finally:
            playit.StuckCheck.SECONDS = seconds
            proc.kill()


class PlayitReach(unittest.TestCase):
    def setUp(self):
        os.makedirs(paths.playit(), exist_ok=True)
        self.real = playit.reachable, playit.rundata, playit.running, servers.systemctl, playit.services.NEEDED
        self.tearDownFile()

    def tearDownFile(self):
        for name in ("restarted.json", "started-by"):
            if os.path.exists(os.path.join(paths.playit(), name)):
                os.remove(os.path.join(paths.playit(), name))

    def tearDown(self):
        playit.reachable, playit.rundata, playit.running, servers.systemctl, playit.services.NEEDED = self.real
        self.tearDownFile()

    def says(self, *answers):
        left = list(answers)
        playit.reachable = lambda: left.pop(0)

    def test_three_misses_in_a_row(self):
        c = playit.ReachCheck()
        self.says(False, False, True, False, None, False, False, False)
        self.assertEqual([c.stuck() for _ in range(8)], [False] * 7 + [True])

    def test_waits_longer_when_it_does_not_help(self):
        playit.reachable = lambda: False
        waits = []
        for _ in range(6):
            c = playit.ReachCheck()
            self.assertEqual([c.stuck() for _ in range(3)], [False, False, True])
            again = playit.ReachCheck()     # the new playit doesn't get through either
            self.assertFalse(any(again.stuck() for _ in range(5)))
            with open(c._file()) as f:
                last = json.load(f)
            waits.append(last["wait"])
            last["at"] -= last["wait"]
            with open(c._file(), "w") as f:
                json.dump(last, f)
        self.assertEqual(waits, [600, 1200, 2400, 4800, 7200, 7200])
        self.says(True)
        c.stuck()
        self.assertFalse(os.path.exists(c._file()))

    def test_reachable_needs_the_server_to_answer_here(self):
        s = socket.create_server(("127.0.0.1", 0))
        s.settimeout(5)
        port = s.getsockname()[1]
        dead = socket.create_server(("127.0.0.1", 0))
        gone = dead.getsockname()[1]
        dead.close()

        def answer():
            while True:
                try:
                    c, _ = s.accept()
                except OSError:
                    return
                with c:
                    if c.recv(100):
                        c.sendall(b"\x05\x00\x03{} ")
        threading.Thread(target=answer, daemon=True).start()

        def tunnel(local, out):
            playit.rundata = lambda: {"tunnels": [{"assigned_domain": "localhost", "port": {"from": out},
                                                   "local_port": local, "tunnel_type": "minecraft-java"}]}
            return playit.reachable()
        try:
            self.assertIs(tunnel(port, port), True)
            self.assertIs(tunnel(port, gone), False)
            self.assertIsNone(tunnel(gone, gone))       # the server is off
        finally:
            s.close()

        def offline():
            raise net.NetError("no internet")
        playit.rundata = offline
        self.assertIsNone(playit.reachable())

    def test_restart_after_update_once(self):
        calls = []
        playit.services.NEEDED, playit.running = False, lambda: True
        servers.systemctl = lambda *a, **k: calls.append(a) or subprocess.CompletedProcess(a, 0, "", "")
        self.assertTrue(playit.restart_after_update())
        self.assertIn(("restart", playit.UNIT), calls)
        with open(os.path.join(paths.playit(), "started-by"), "w") as f:
            f.write(paths.version())
        self.assertFalse(playit.restart_after_update())


class PlayitEmail(unittest.TestCase):
    def test_unverified_email(self):
        real = playit.rundata, playit.read_secret
        playit.read_secret = lambda: "k"
        try:
            for status, want in (("email-not-verified", True), ("ready", False), (None, False)):
                playit.rundata = lambda: {"account_status": status}
                self.assertIs(playit.email_unverified(), want)
        finally:
            playit.rundata, playit.read_secret = real


class PlayitTunnel(unittest.TestCase):
    def test_creates_tunnel_then_returns_address(self):
        calls = []
        state = {"tunnels": []}

        def fake_api(path, body=None):
            calls.append((path, body))
            if path == "/agents/rundata":
                return {"agent_id": "agent-1", "tunnels": list(state["tunnels"]), "pending": []}
            if path == "/tunnels/create":
                state["tunnels"].append({"assigned_domain": "fun-cat.joinmc.link",
                                         "port": {"from": 4321, "to": 4322},
                                         "local_port": body["origin"]["data"]["local_port"],
                                         "tunnel_type": "minecraft-java", "custom_domain": None})
                return {"id": "t1"}
            raise AssertionError(path)

        real_api, real_sleep = playit.api, playit.time.sleep
        playit.api, playit.time.sleep = fake_api, lambda _s: None
        try:
            addr = playit.ensure_tunnel(25566, "MC OS Server: Test")
        finally:
            playit.api, playit.time.sleep = real_api, real_sleep
        self.assertEqual(addr, ("fun-cat.joinmc.link", "fun-cat.joinmc.link:4321"))
        create = [b for p, b in calls if p == "/tunnels/create"][0]
        self.assertEqual(create["tunnel_type"], "minecraft-java")
        self.assertEqual(create["origin"], {"type": "agent", "data": {
            "agent_id": "agent-1", "local_ip": "127.0.0.1", "local_port": 25566}})


class PlayitRemove(unittest.TestCase):
    def test_removes_only_this_servers_tunnel(self):
        calls = []

        def fake_api(path, body=None):
            calls.append((path, body))
            return {"tunnels": [
                {"id": "a", "local_port": 25565, "tunnel_type": "minecraft-java"},
                {"id": "b", "local_port": 25566, "tunnel_type": "minecraft-java"}]}

        real_api, real_secret = playit.api, playit.read_secret
        playit.api, playit.read_secret = fake_api, lambda: "k"
        try:
            self.assertTrue(playit.remove_tunnel(25566))
            self.assertFalse(playit.remove_tunnel(30000))
        finally:
            playit.api, playit.read_secret = real_api, real_secret
        self.assertIn(("/tunnels/delete", {"tunnel_id": "b"}), calls)
        self.assertEqual(len([c for c in calls if c[0] == "/tunnels/delete"]), 1)


class CloudflareFollow(unittest.TestCase):
    def test_own_address_follows_the_tunnel(self):
        custom = {"domain": "example.com", "sub": "", "target": "old.tun.ply.gg:1111", "address": "example.com",
                  "cloudflare": {"zone_id": "z", "records": [{"id": "r1", "type": "SRV"}]}}
        self.assertFalse(cloudflare.moved(custom, "old.tun.ply.gg:1111"))
        self.assertFalse(cloudflare.moved(custom, None))
        self.assertFalse(cloudflare.moved(None, "new.tun.ply.gg:2222"))
        self.assertTrue(cloudflare.moved(custom, "new.tun.ply.gg:2222"))
        calls, real = [], (cloudflare.api, cloudflare.read_token)

        def fake(path, method="GET", body=None, token=None):
            calls.append((method, path, body))
            return [{"id": "r1", "type": "SRV", "name": "_minecraft._tcp.example.com"}] if method == "GET" else {"id": "r1"}
        cloudflare.api, cloudflare.read_token = fake, lambda: "t"
        try:
            new = cloudflare.follow(custom, "new.tun.ply.gg:2222")
            put = [c for c in calls if c[0] == "PUT"]
            self.assertEqual(len(put), 1)
            self.assertEqual(put[0][1], "/zones/z/dns_records/r1")
            self.assertEqual((put[0][2]["data"]["target"], put[0][2]["data"]["port"]), ("new.tun.ply.gg", 2222))
            self.assertFalse([c for c in calls if c[0] == "DELETE"])
            self.assertEqual((new["target"], new["address"]), ("new.tun.ply.gg:2222", "example.com"))
            self.assertFalse(cloudflare.moved(new, "new.tun.ply.gg:2222"))
            self.assertIsNone(cloudflare.follow({**custom, "cloudflare": None}, "new.tun.ply.gg:2222"))
            cloudflare.read_token = lambda: None
            self.assertIsNone(cloudflare.follow(custom, "new.tun.ply.gg:2222"))
        finally:
            cloudflare.api, cloudflare.read_token = real


class Cloudflare(unittest.TestCase):
    def test_set_up_adds_or_updates(self):
        calls = []
        have = {"srv": []}

        def fake(path, method="GET", body=None, token=None):
            calls.append((method, path, body))
            if method == "GET":
                return have["srv"]
            return {"id": "r1"}

        real = cloudflare.api
        cloudflare.api = fake
        try:
            full, kept = cloudflare.set_up("example.com", "z1", "play",
                                           "abc.gl.at.ply.gg:12345")
            have["srv"] = [{"id": "old", "type": "SRV"}]
            _f, kept2 = cloudflare.set_up("example.com", "z1", "play", "abc.gl.at.ply.gg:12345",
                                          old=kept)
        finally:
            cloudflare.api = real
        self.assertEqual(full, "play.example.com")
        self.assertEqual(kept["records"][0]["id"], "r1")
        writes = [(m, p) for m, p, _b in calls if m != "GET"]
        # the second time, the record made the first time ("r1") is replaced by "old"
        self.assertEqual(writes, [("POST", "/zones/z1/dns_records"),
                                  ("PUT", "/zones/z1/dns_records/old"),
                                  ("DELETE", "/zones/z1/dns_records/r1")])
        self.assertEqual(kept2, {"zone_id": "z1", "records": [
            {"id": "old", "type": "SRV", "name": "_minecraft._tcp.play.example.com"}]})

    def test_set_up_deletes_other_minecraft_srv_records(self):
        zone = [{"id": "a", "type": "SRV", "name": "_minecraft._tcp.test.example.com"},
                {"id": "b", "type": "SRV", "name": "_minecraft._tcp.server.example.com"},
                {"id": "c", "type": "SRV", "name": "_sip._tcp.example.com"},
                {"id": "mine", "type": "SRV", "name": "_minecraft._tcp.play.example.com"}]
        deleted = []

        def fake(path, method="GET", body=None, token=None):
            if method == "DELETE":
                deleted.append(path.rsplit("/", 1)[1])
                return {}
            if method == "GET":
                if "type=SRV&per_page" in path:
                    return zone
                return [zone[3]] if "play" in path else []
            return {"id": "mine"}

        real = cloudflare.api
        cloudflare.api = fake
        try:
            cloudflare.set_up("example.com", "z1", "play", "abc.gl.at.ply.gg:12345",
                              keep_ids=["b"])
        finally:
            cloudflare.api = real
        # the new record, another server's record and non-Minecraft records stay
        self.assertEqual(deleted, ["a"])

    def test_remove_for_old_servers_only_takes_matching_records(self):
        calls = []
        found = [
            {"id": "mine", "data": {"priority": 0, "weight": 5, "port": 12345,
                                    "target": "abc.gl.at.ply.gg"}},
            {"id": "theirs", "data": {"priority": 0, "weight": 5, "port": 25565,
                                      "target": "elsewhere.example.net"}}]

        def fake(path, method="GET", body=None, token=None):
            calls.append((method, path))
            if path.startswith("/zones?"):
                return [{"name": "example.com", "id": "z1"}]
            return found if method == "GET" else {"id": path.rsplit("/", 1)[1]}

        real, real_token = cloudflare.api, cloudflare.read_token
        cloudflare.api, cloudflare.read_token = fake, lambda: "t"
        try:
            cloudflare.remove_for({"domain": "example.com", "sub": "play",
                                   "target": "abc.gl.at.ply.gg:12345"})
            cloudflare.remove_for({"cloudflare": {"zone_id": "z2", "records": [{"id": "x"}]}})
        finally:
            cloudflare.api, cloudflare.read_token = real, real_token
        deletes = [p for m, p in calls if m == "DELETE"]
        self.assertEqual(deletes, ["/zones/z1/dns_records/mine", "/zones/z2/dns_records/x"])

    def test_token_file_is_private(self):
        cloudflare.save_token("t" * 40)
        self.assertEqual(cloudflare.read_token(), "t" * 40)
        if os.name != "nt":     # (Windows keeps other people out of the home folder instead)
            self.assertEqual(os.stat(cloudflare.token_file()).st_mode & 0o777, 0o600)
        cloudflare.sign_out()
        self.assertIsNone(cloudflare.read_token())


class Dns(unittest.TestCase):
    def test_srv_for_playit_port(self):
        full, recs = dns.records("Example.com", "play", "abc.gl.at.ply.gg:12345")
        self.assertEqual(full, "play.example.com")
        self.assertEqual(recs, [{"Type": "SRV", "Name": "_minecraft._tcp.play", "Priority": "0",
                                 "Weight": "5", "Port": "12345", "Target": "abc.gl.at.ply.gg",
                                 "TTL": "Auto"}])

    def test_cname_on_default_port_and_root(self):
        full, recs = dns.records("https://example.com/", "", "abc.joinmc.link")
        self.assertEqual(full, "example.com")
        self.assertEqual(recs[0]["Type"], "CNAME")
        self.assertEqual(recs[0]["Name"], "@")

    def test_api_records(self):
        full, recs = dns.api_records("example.com", "play", "abc.gl.at.ply.gg:12345")
        self.assertEqual(recs, [{"type": "SRV", "name": "_minecraft._tcp.play.example.com",
                                 "ttl": 1, "data": {"priority": 0, "weight": 5, "port": 12345,
                                                    "target": "abc.gl.at.ply.gg"}}])
        full, recs = dns.api_records("example.com", "mc", "abc.joinmc.link")
        self.assertEqual(recs[0], {"type": "CNAME", "name": "mc.example.com",
                                   "content": "abc.joinmc.link", "proxied": False, "ttl": 1})

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            dns.records("not a domain", "play", "abc.gl.at.ply.gg:1")
        with self.assertRaises(ValueError):
            dns.records("example.com", "play", "abc.gl.at.ply.gg:99999")


class CrashHints(unittest.TestCase):
    def test_known_problems(self):
        cases = {
            "[Server thread/WARN]: **** FAILED TO BIND TO PORT!": "port",
            "java.lang.OutOfMemoryError: Java heap space": "memory",
            "UnsupportedClassVersionError: net/minecraft/server/Main has been compiled by a more recent version": "Java",
            "Incompatible mods found!": "mods",
            "You need to agree to the EULA in order to run the server.": "EULA",
            "java.io.IOException: No space left on device": "disk is full",
            "net.minecraft.util.SessionLock: session.lock: already locked": "already open",
        }
        for log, words in cases.items():
            self.assertIn(words, diagnose.crash_hint(log) or "", log)
        self.assertIsNone(diagnose.crash_hint("Stopping server"))
        self.assertIsNone(diagnose.crash_hint(None))

    def test_memory_cap(self):
        from unittest import mock
        for total_gb, most in ((4, 2), (8, 6), (16, 12), (32, 24), (2, 2)):
            with mock.patch.object(servers, "total_memory_mb", return_value=total_gb * 1024):
                self.assertEqual(servers.max_memory_gb(), most, total_gb)


class Phones(unittest.TestCase):
    """The phone's own code (phone/phone_app.py) against the service, over TLS."""

    @classmethod
    def setUpClass(cls):
        import types
        cls.dir = tempfile.mkdtemp()
        kit = types.ModuleType("phone")
        kit.files, kit.Problem, kit.android = cls.dir, type("Problem", (Exception,), {}), lambda: None
        sys.modules["phone"] = kit
        sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "phone"))
        import phone_app
        cls.app, cls.Problem = phone_app, kit.Problem
        threading.Thread(target=phones.serve, daemon=True).start()
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", phones.PORT)).close()
                break
            except OSError:
                time.sleep(.05)

    def test_only_with_the_code(self):
        with self.assertRaises(self.Problem):
            self.app.pair("127.0.0.1", "ABCDEFGH")             # no code was made
        code = phones.new_code()
        for _ in range(phones.TRIES):
            with self.assertRaises(self.Problem):
                self.app.pair("127.0.0.1", "ABCD-EFGH")
        with self.assertRaises(self.Problem):
            self.app.pair("127.0.0.1", code)                    # too many tries
        code = phones.new_code()
        self.app.pair("127.0.0.1", code.lower())
        with self.assertRaises(self.Problem):
            self.app.pair("127.0.0.1", code)                    # once only
        self.assertEqual(self.app.pc("home")["ok"]["pc"], phones.pc_name())
        self.assertNotIn(self.app._pcs[self.app._now]["token"], open(phones._path("phones.json")).read())
        self.assertIn(self.app._now, [f["id"] for f in self.app.look()])

    def test_what_a_phone_may_do(self):
        make_server("phoned")
        self.app.pair("127.0.0.1", phones.new_code())
        self.app.pc("set", id="phoned", name="From the phone", difficulty="hard")
        self.assertEqual(self.app.pc("settings", id="phoned")["ok"]["difficulty"], "hard")
        self.assertEqual(servers.Server("phoned").name, "From the phone")
        for what, args in (("_server", {"id": "phoned"}), ("mro", {}), ("server", {"id": "../phoned"}), ("remove_backup", {"id": "phoned", "file": "../x"})):
            with self.assertRaises(self.Problem):
                self.app.pc(what, **args)
        for pid in phones.all_phones():
            phones.forget(pid)
        self.assertEqual(self.app.pc("home"), {"away": True, "gone": True})

    def test_another_computer_in_its_place(self):
        self.app.pair("127.0.0.1", phones.new_code())
        me = self.app._now
        self.app._pcs["0" * 64] = self.app._pcs[me]
        self.app._now = "0" * 64
        with self.assertRaises(self.Problem):
            self.app.pc("home")
        self.app._now = me
        self.app.forget("0" * 64)
        self.app.forget(me)
        self.assertEqual(phones.all_phones(), {})


if __name__ == "__main__":
    unittest.main()
