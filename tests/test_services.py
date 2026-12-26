# SPDX-License-Identifier: GPL-3.0-or-later
"""The background program that Windows and Mac have instead of systemd, really running (on Linux too).
Its "Minecraft server" is a few lines of Java that stop the way Minecraft does."""

import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("MCOS_SERVER_HOME", tempfile.mkdtemp())

from mcos_server import backups, java, paths, servers, services  # noqa: E402

JAVA = shutil.which("java")
MAJOR = java.major_of(JAVA) if JAVA else None
FAKE = """
import java.io.*;
import java.nio.file.*;
class Fake {
    public static void main(String[] a) throws Exception {
        System.out.println("fake server says hello");
        if (Files.exists(Path.of("crash"))) { System.out.println("it broke"); System.exit(1); }
        BufferedReader in = new BufferedReader(new InputStreamReader(System.in));
        for (String line; (line = in.readLine()) != null; )
            if (line.equals("stop")) { Files.writeString(Path.of("saved"), "yes"); System.exit(0); }
    }
}
"""


@unittest.skipUnless(MAJOR and MAJOR >= 11, "needs Java 11 or newer")
class Background(unittest.TestCase):
    def setUp(self):
        self.was, services.NEEDED = services.NEEDED, True
        self.sign_in, services.start_at_sign_in = services.start_at_sign_in, lambda on=True: None
        self.s = s = servers.Server("fake")
        s.cfg = {"name": "Fake", "kind": "vanilla", "version": "1.21.4", "memory_mb": 1024, "java": MAJOR,
                 "launch": ["Fake.java"], "eula": True, "backup": {"every": "off"}}
        s.save()
        with open(s.path("Fake.java"), "w") as f:
            f.write(FAKE)

    def tearDown(self):
        services.quit_background(60)
        services.NEEDED, services.start_at_sign_in = self.was, self.sign_in
        for d in (self.s.folder, os.path.join(paths.root(), "background")):
            shutil.rmtree(d, ignore_errors=True)

    def wait(self, state, seconds=40):
        end = time.time() + seconds
        while self.s.state() != state:
            self.assertLess(time.time(), end, f"still {self.s.state()}, not {state}: {self.s.last_error()}")
            time.sleep(0.2)

    def test_start_stop_restart(self):
        self.assertEqual(self.s.state(), "stopped")
        self.assertIsNone(self.s.usage())
        self.s.start()
        self.wait("running")
        end = time.time() + 30
        while "hello" not in self.s.last_error():
            self.assertLess(time.time(), end)
            time.sleep(0.2)
        cpu, memory = self.s.usage()
        self.assertGreater(memory, 10)
        first = self.s.main_pid()
        self.s.restart()
        end = time.time() + 40
        while self.s.main_pid() in (None, first):
            self.assertLess(time.time(), end)
            time.sleep(0.2)
        self.wait("running")
        self.s.stop()
        self.wait("stopped")
        self.assertTrue(os.path.exists(self.s.path("saved")))
        self.assertIsNone(self.s.main_pid())

    def test_crashes(self):
        after, tries = services.RESTART_AFTER, services.CRASHES
        self.assertEqual((after, tries), (10, 3))
        open(self.s.path("crash"), "w").close()
        self.s.start()
        self.wait("crashed", 90)
        self.assertIn("it broke", self.s.last_error())
        os.remove(self.s.path("crash"))
        self.s.start()
        self.wait("running")

    def test_goes_on_after_an_update(self):
        self.s.set_autostart(True)
        self.assertTrue(self.s.autostart())
        self.s.set_autostart(False)
        self.assertFalse(self.s.autostart())
        self.s.start()
        self.wait("running")
        services.quit_background(60)
        self.assertTrue(os.path.exists(self.s.path("saved")))
        services.start_background()
        self.wait("running")

    def test_only_one(self):
        services.start_background()
        pid = services._read("running.json", {})["pid"]
        import subprocess
        self.assertEqual(subprocess.run(services.own_command("--background"), timeout=60).returncode, 0)
        self.assertEqual(services._read("running.json", {})["pid"], pid)


class Times(unittest.TestCase):
    @staticmethod
    def at(*t):
        return time.mktime((*t, 0, 0, 0, -1)[:9])

    def test_due(self):
        now = self.at(2026, 12, 23, 13, 30)     # a Wednesday
        for every, just_before, after in (("hourly", (23, 12, 59), (23, 13, 1)), ("6h", (23, 11, 59), (23, 12, 1)),
                                          ("daily", (22, 23, 59), (23, 0, 1)), ("weekly", (20, 23, 59), (21, 0, 1))):
            self.assertTrue(backups.due(every, self.at(2026, 12, *just_before), now), every)
            self.assertFalse(backups.due(every, self.at(2026, 12, *after), now), every)
        self.assertFalse(backups.due("off", 0, now))

    def test_the_computer(self):
        self.assertGreater(services.total_memory_mb(), 500)
        cpu, memory = services.usage(os.getpid())
        self.assertGreater(memory, 5)


if __name__ == "__main__":
    unittest.main()
