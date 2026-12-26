# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes a real Minecraft server on this Windows PC or Mac, plays its part for a minute and removes it.
Needs the internet: python tests/real_server.py"""
import os
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
os.environ["MCOS_SERVER_HOME"] = tempfile.mkdtemp()

from mcos_server import backups, java, paths, phones, playit, servers, services  # noqa: E402

services.start_at_sign_in = lambda on=True: None
java.system_candidates = lambda: []             # the Java it downloads, not the one that's here


def say(text):
    print(text, flush=True)


def wait(what, check, seconds=300):
    end = time.time() + seconds
    while not check():
        if time.time() > end:
            sys.exit(f"{what}: not after {seconds} s\n{s.state()}\n{s.last_error()}")
        time.sleep(1)
    say(f"{what}: yes")


s = servers.create("Test", "vanilla", "1.21.11", 2048, {"online-mode": False, "level-type": "minecraft\\:flat"}, say)
try:
    s.start()
    wait("The server runs", s.ready)
    say(s.command("list"))
    say(f"Uses {s.usage()}")
    b = backups.backup(s)
    say(f"Backup: {b.size} bytes")
    s.stop()
    wait("It stopped by itself", lambda: s.state() == "stopped")
    if "Saving worlds" not in s.last_error() + open(s.path("logs", "latest.log"), encoding="utf-8").read():
        sys.exit("it didn't save the world")
    backups.restore(s, b)
    servers.delete(s)
    assert not os.path.exists(s.folder)

    playit.install(say)
    subprocess.run([playit.agent(), "--help"], check=True, stdout=subprocess.DEVNULL)
    code, url = playit.claim_start()
    assert url.startswith("https://playit.gg/"), url
    phones.turn_on()
    end = time.time() + 40
    while phones.PORT and time.time() < end:
        import socket
        try:
            socket.create_connection(("127.0.0.1", phones.PORT), 2).close()
            break
        except OSError:
            time.sleep(1)
    else:
        sys.exit("the phone service doesn't answer: " + services.log_tail(phones.UNIT))
    say(f"The phone service answers, as {phones.fingerprint()[:16]}…")
finally:
    services.quit_background(60)
    shutil.rmtree(paths.root(), ignore_errors=True)
say("A real server works here.")
