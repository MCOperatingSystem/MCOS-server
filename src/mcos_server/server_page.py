# SPDX-License-Identifier: GPL-3.0-or-later
"""One server's page: Overview, Console, Players, Mods/Plugins, Backups, Play with
friends, Settings."""

import os
import shutil
import time

from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtGui import QDesktopServices, QFont, QGuiApplication, QTextCursor
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
                             QGridLayout, QFormLayout, QHBoxLayout,
                             QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QPlainTextEdit, QProgressBar, QScrollArea,
                             QSpinBox, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                             QWidget)

from . import (backups, cloudflare, diagnose, dns, loaders, mcos_mods, modrinth, net, players,
               playit, servers, signin)
from .ui_common import (ask, background, button, card, local_address, note, set_status,
                        size_text, tell, title)


def scrolled(widget):
    s = QScrollArea()
    s.setWidgetResizable(True)
    s.setFrameShape(QScrollArea.Shape.NoFrame)
    s.setWidget(widget)
    return s


def copy_row(label_text):
    """A line with an address and a Copy button."""
    row = QHBoxLayout()
    lab = QLabel(label_text)
    lab.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    lab.setStyleSheet("font-size: 14pt; font-weight: bold;")
    row.addWidget(lab)
    b = button("Copy", lambda: QGuiApplication.clipboard().setText(lab.text()))
    row.addWidget(b)
    row.addStretch()
    return row, lab, b


def others_records(s):
    """Cloudflare records that other servers on this PC still use: they stay."""
    return [r.get("id") for o in servers.all_servers() if o.id != s.id
            for r in ((o.cfg.get("custom") or {}).get("cloudflare") or {}).get("records", [])]


class CustomAddressDialog(QDialog):
    """Your own address (domain) for the server: set up on Cloudflare by the app after you
    sign in there, or the records to add yourself."""

    def __init__(self, parent, s, direct):
        super().__init__(parent)
        self.s = s
        self.setWindowTitle("Use my own address")
        self.resize(680, 640)
        self.signin_window = None
        lay = QVBoxLayout(self)
        lay.addWidget(title("Use your own address", 14))
        lay.addWidget(note("Friends can then type an address like play.example.com. You need "
                           "a domain on Cloudflare (for example bought on Cloudflare "
                           "Registrar)."))
        form = QFormLayout()
        c = s.cfg.get("custom", {})
        self.sub = QLineEdit(c.get("sub", "play"))
        self.sub.setPlaceholderText("empty: the domain itself")
        self.target = QLineEdit(direct or c.get("target", ""))
        self.target.setPlaceholderText("abc.gl.at.ply.gg:12345")
        form.addRow("In front of your domain", self.sub)
        form.addRow("playit.gg address", self.target)
        lay.addLayout(form)
        if not direct:
            lay.addWidget(note("The playit.gg address with its port number is on playit.gg's "
                               "page of your tunnel (it ends in ply.gg:NUMBERS)."))

        # --- automatic, with Cloudflare sign-in ---
        auto = card()
        al = QVBoxLayout(auto)
        al.addWidget(title("Set it up for me", 12))
        self.cf_out = QWidget()
        ol = QVBoxLayout(self.cf_out)
        ol.setContentsMargins(0, 0, 0, 0)
        ol.addWidget(note("Sign in to Cloudflare: a window opens with Cloudflare's own page. "
                          "Press Continue to summary, then Create Token. The app does the "
                          "rest (it can only change your domains' DNS records)."))
        row = QHBoxLayout()
        row.addWidget(button("Sign in to Cloudflare", self.cf_signin, primary=True))
        row.addStretch()
        ol.addLayout(row)
        prow = QHBoxLayout()
        self.paste = QLineEdit()
        self.paste.setPlaceholderText("Or paste the token Cloudflare showed you")
        self.paste.setEchoMode(QLineEdit.EchoMode.Password)
        prow.addWidget(self.paste)
        prow.addWidget(button("Use it", lambda: self.cf_try_tokens([self.paste.text().strip()])))
        ol.addLayout(prow)
        al.addWidget(self.cf_out)
        self.cf_in = QWidget()
        il = QVBoxLayout(self.cf_in)
        il.setContentsMargins(0, 0, 0, 0)
        srow = QHBoxLayout()
        srow.addWidget(QLabel("Signed in to Cloudflare ✓"))
        srow.addStretch()
        srow.addWidget(button("Sign out", self.cf_sign_out))
        il.addLayout(srow)
        zrow = QHBoxLayout()
        zrow.addWidget(QLabel("Domain"))
        self.zone = QComboBox()
        self.zone.setMinimumWidth(240)
        self.zone.currentTextChanged.connect(self.zone_picked)
        zrow.addWidget(self.zone)
        zrow.addStretch()
        self.setup_btn = button("Set it up for me", self.cf_setup, primary=True)
        zrow.addWidget(self.setup_btn)
        il.addLayout(zrow)
        al.addWidget(self.cf_in)
        self.cf_status = note("", muted=False)
        al.addWidget(self.cf_status)
        lay.addWidget(auto)

        # --- by hand ---
        lay.addWidget(title("Or add it yourself in Cloudflare", 12))
        drow = QHBoxLayout()
        drow.addWidget(QLabel("Your domain"))
        self.domain = QLineEdit(c.get("domain", ""))
        self.domain.setPlaceholderText("example.com")
        drow.addWidget(self.domain)
        lay.addLayout(drow)
        lay.addWidget(note("Your domain → DNS → Records → Add record, and fill it in like "
                           "this:"))
        self.records_box = QWidget()
        self.grid = QGridLayout(self.records_box)
        lay.addWidget(self.records_box)
        self.result = note("", muted=False)
        lay.addWidget(self.result)
        lay.addStretch()
        buttons = QDialogButtonBox()
        buttons.addButton("Save", QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("Cancel", QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.save)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)
        for w in (self.domain, self.sub, self.target):
            w.textChanged.connect(self.update_records)
        self.full = None
        self.update_records()
        self.cf_refresh()

    # --- Cloudflare ---
    def cf_refresh(self):
        signed_in = cloudflare.read_token() is not None
        self.cf_out.setVisible(not signed_in)
        self.cf_in.setVisible(signed_in)
        if signed_in and not self.zone.count():
            self.cf_status.setText("Loading your domains…")
            background(lambda _p: cloudflare.zones(), self.got_zones,
                       lambda m: self.cf_status.setText(m))

    def got_zones(self, found):
        self.zone.clear()
        for name, zid in found:
            self.zone.addItem(name, zid)
        want = self.s.cfg.get("custom", {}).get("domain")
        if want and self.zone.findText(want) >= 0:
            self.zone.setCurrentText(want)
        self.cf_status.setText("" if found else "This Cloudflare account has no domains yet.")
        self.setup_btn.setEnabled(bool(found))

    def zone_picked(self, name):
        if name:
            self.domain.setText(name)

    def cf_signin(self):
        self.cf_status.setText("Sign in in the Cloudflare window, then press Continue to "
                               "summary → Create Token.")
        self.signin_window = signin.open_signin(
            self, cloudflare.TOKEN_PAGE, title="Sign in to Cloudflare",
            text="Sign in to Cloudflare, then press Continue to summary and Create Token. This "
                 "window closes by itself when it's done.", on_browser=self.cf_in_browser)
        if self.signin_window:
            self.signin_window.watch(cloudflare.FIND_TOKEN_JS, self.cf_try_tokens)
        else:
            self.cf_in_browser()

    def cf_in_browser(self):
        self.signin_window = None
        self.cf_status.setText("Cloudflare opened in your web browser: sign in, press "
                               "Continue to summary → Create Token, then copy the token "
                               "into the box above and press Use it.")

    def cf_try_tokens(self, candidates):
        candidates = [c for c in (candidates or []) if c]
        if not candidates or getattr(self, "_checking", False):
            return
        self._checking = True

        def check(_p):
            for c in candidates:
                if cloudflare.verify(c):
                    return c
            return None

        def done(token):
            self._checking = False
            if not token:
                if self.paste.text().strip():
                    self.cf_status.setText("That token didn't work. Copy it again from "
                                           "Cloudflare.")
                return
            cloudflare.save_token(token)
            self.paste.clear()
            if self.signin_window:
                self.signin_window.done_ok()
                self.signin_window = None
            self.cf_status.setText("")
            self.cf_refresh()

        background(check, done, lambda m: setattr(self, "_checking", False))

    def cf_sign_out(self):
        cloudflare.sign_out()
        self.zone.clear()
        self.cf_refresh()

    def cf_setup(self):
        name, zid = self.zone.currentText(), self.zone.currentData()
        sub, target = self.sub.text(), self.target.text()
        if not zid:
            return
        self.setup_btn.setEnabled(False)
        self.cf_status.setText("Setting it up on Cloudflare…")

        def done(answer):
            full, self.cf_kept = answer
            self.setup_btn.setEnabled(True)
            self.domain.setText(name)
            self.update_records()
            self.save()
            tell(self.parentWidget(), f"Done! Your friends can type {full} in Multiplayer. "
                                      "It can take a few minutes before it works.")

        def failed(msg):
            self.setup_btn.setEnabled(True)
            self.cf_status.setText(msg)

        old = self.s.cfg.get("custom", {}).get("cloudflare")
        keep = others_records(self.s)
        background(lambda _p: cloudflare.set_up(name, zid, sub, target, old, keep),
                   done, failed)

    # --- by hand ---
    def update_records(self):
        while self.grid.count():
            w = self.grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.full = None
        if not self.domain.text().strip():
            self.result.setText("")
            return
        try:
            full, recs = dns.records(self.domain.text(), self.sub.text(), self.target.text())
        except ValueError as e:
            self.result.setText(str(e))
            return
        row = 0
        for rec in recs:
            for field, value in rec.items():
                self.grid.addWidget(QLabel(field), row, 0)
                v = QLabel(value)
                v.setStyleSheet("font-weight: bold;")
                v.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                self.grid.addWidget(v, row, 1)
                if field not in ("Type", "TTL", "Proxy status"):
                    self.grid.addWidget(button("Copy", lambda _=False, t=value:
                                               QGuiApplication.clipboard().setText(t)), row, 2)
                row += 1
        self.full = full
        self.result.setText(f"Then your friends type {full} in Multiplayer. It can take a few "
                            "minutes before it works.")

    def save(self):
        if self.full:
            self.s.cfg["custom"] = {"domain": dns.clean_domain(self.domain.text()),
                                    "sub": dns.clean_domain(self.sub.text()),
                                    "target": self.target.text().strip(),
                                    "address": self.full}
            kept = getattr(self, "cf_kept", None) or self.s.cfg.get("custom", {}).get(
                "cloudflare")
            if kept:
                self.s.cfg["custom"]["cloudflare"] = kept
        else:
            self.s.cfg.pop("custom", None)
        self.s.save()
        self.accept()

    def done(self, r):
        if self.signin_window:
            self.signin_window.close()
            self.signin_window = None
        super().done(r)


class ServerPage(QWidget):
    def __init__(self, win, server):
        super().__init__()
        self.win = win
        self.s = server
        self.state = None
        self.log_id = None
        self.log_pos = 0
        self.cpu_last = None
        self.tunnels = []
        self.tunnels_checked = 0
        self.history, self.hist_pos = [], 0

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(button("← Servers", win.show_home))
        top.addWidget(title(server.name, 20))
        top.addStretch()
        self.status = note("", muted=False)
        top.addWidget(self.status)
        self.start_btn = button("Start", self.start, primary=True)
        self.stop_btn = button("Stop", self.stop)
        self.restart_btn = button("Restart", self.restart)
        for b in (self.start_btn, self.stop_btn, self.restart_btn):
            top.addWidget(b)
        lay.addLayout(top)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.make_overview(), "Overview")
        self.tabs.addTab(self.make_console(), "Console")
        self.tabs.addTab(self.make_players(), "Players")
        word = loaders.addon_word(server.kind)
        self.addons_tab = self.make_addons()
        self.tabs.addTab(self.addons_tab, (word or "mods").capitalize())
        self.tabs.addTab(self.make_backups(), "Backups")
        self.tabs.addTab(self.make_share(), "Play with friends")
        self.tabs.addTab(self.make_settings(), "Settings")
        self.tabs.currentChanged.connect(self.tab_changed)
        lay.addWidget(self.tabs)
        self.set_advanced(win.advanced)
        self.tick()

    # --- common ---------------------------------------------------------------------------
    def set_advanced(self, on):
        self.adv = on
        for w in (self.adv_settings, self.add_jar_btn, self.keep_row,
                  self.usage_disk):
            if w is not None:
                w.setVisible(on)
        self.refresh_net_address()

    def tab_changed(self, i):
        w = self.tabs.widget(i)
        if w is self.players_tab:
            self.refresh_players()
        elif w is self.addons_tab:
            self.refresh_addons()
        elif w is self.backups_tab:
            self.refresh_backups()
        elif w is self.share_tab:
            self.refresh_share(check_tunnels=True)
        elif w is self.settings_tab:
            self.load_settings()

    def tick(self):
        state = self.s.state()
        if state != self.state:
            self.state = state
            set_status(self.status, state)
            on = state in ("running", "starting", "stopping")
            self.start_btn.setVisible(not on)
            self.stop_btn.setVisible(on)
            self.stop_btn.setEnabled(state != "stopping")
            self.restart_btn.setVisible(state == "running")
            self.refresh_overview_static()
            if state == "stopped" and self.tabs.currentWidget() is self.players_tab:
                self.refresh_players()
        self.follow_log()
        self.refresh_usage()
        if self.tabs.currentWidget() is self.share_tab:
            self.refresh_share()

    def start(self):
        if self.s.cfg.get("eula") is not True:
            tell(self, "Accept the Minecraft EULA in Settings first.")
            return
        self.start_btn.setEnabled(False)
        self.win.start_server(self.s.id, then=lambda: self.start_btn.setEnabled(True))
        self.status.setText("● Getting ready…")

    def stop(self):
        self.s.stop()
        set_status(self.status, "stopping")

    def restart(self):
        self.s.restart()
        set_status(self.status, "starting")

    # --- overview -------------------------------------------------------------------------
    def make_overview(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.ov_what = note("", muted=False)
        lay.addWidget(self.ov_what)
        self.crash_box = card()
        cl = QVBoxLayout(self.crash_box)
        cl.addWidget(title("The server stopped because of a problem", 12))
        self.crash_hint = note("", muted=False)
        self.crash_hint.setWordWrap(True)
        cl.addWidget(self.crash_hint)
        self.crash_text = QPlainTextEdit()
        self.crash_text.setReadOnly(True)
        self.crash_text.setMaximumHeight(160)
        cl.addWidget(self.crash_text)
        cl.addWidget(note("Often a mod that doesn't fit this Minecraft version, or not enough "
                          "memory. The Console tab has the whole story."))
        lay.addWidget(self.crash_box)

        join = card()
        jl = QVBoxLayout(join)
        jl.addWidget(title("How to join", 13))
        jl.addWidget(note("In Minecraft: Multiplayer → Add Server, and type this address."))
        jl.addWidget(note("Same Wi-Fi or network as this computer:", muted=False))
        row, self.lan_addr, _ = copy_row("")
        jl.addLayout(row)
        jl.addWidget(note("On this computer:", muted=False))
        row, self.local_addr, _ = copy_row("")
        jl.addLayout(row)
        jl.addWidget(note("Over the internet:", muted=False))
        row, self.net_addr, self.net_copy = copy_row("")
        jl.addLayout(row)
        row, self.own_addr, self.own_copy = copy_row("")
        jl.addLayout(row)
        self.share_btn = button("Set up playing with friends over the internet",
                                lambda: self.tabs.setCurrentWidget(self.share_tab))
        jl.addWidget(self.share_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        lay.addWidget(join)

        usage = card()
        ul = QFormLayout(usage)
        self.usage_players = QLabel("–")
        self.usage_cpu = QProgressBar()
        self.usage_cpu.setFormat("%p%")
        self.usage_mem = QProgressBar()
        self.usage_disk = QLabel("")
        ul.addRow("Players online", self.usage_players)
        ul.addRow("Processor", self.usage_cpu)
        ul.addRow("Memory", self.usage_mem)
        ul.addRow("", self.usage_disk)
        lay.addWidget(usage)
        lay.addStretch()
        return scrolled(w)

    def refresh_overview_static(self):
        s = self.s.reload()
        lv = f" (loader {s.cfg['loader_version']})" if s.cfg.get("loader_version") else ""
        self.ov_what.setText(f"{loaders.kind_name(s.kind)} server, Minecraft {s.mc}{lv}. "
                             f"Memory: {size_text(int(s.cfg.get('memory_mb', 4096)))}.")
        port = s.port
        suffix = "" if port == 25565 else f":{port}"
        self.lan_addr.setText(local_address() + suffix)
        self.local_addr.setText("localhost" + suffix)
        crashed = self.state == "crashed"
        self.crash_box.setVisible(crashed)
        if crashed:
            log = s.last_error()
            self.crash_text.setPlainText(log or "No details.")
            hint = diagnose.crash_hint(log)
            self.crash_hint.setText(f"<b>What to do:</b> {hint}" if hint else "")
            self.crash_hint.setVisible(bool(hint))
        self.usage_disk.setText(f"Uses {size_text(s.disk_mb())} of disk space")
        self.refresh_net_address()

    def refresh_net_address(self):
        addr = playit.address_for(self.s.port, self.tunnels) if playit.linked() else None
        own = self.s.cfg.get("custom", {}).get("address") if playit.linked() else None
        # your own address replaces playit.gg's (still shown in Advanced mode)
        self.net_addr.setText(own or addr or "")
        self.net_addr.setVisible(bool(own or addr))
        self.net_copy.setVisible(bool(own or addr))
        extra = bool(own and addr and self.adv)
        self.own_addr.setText(f"playit.gg address: {addr}" if extra else "")
        self.own_addr.setVisible(extra)
        self.own_copy.setVisible(False)
        self.share_btn.setVisible(not addr and not own)

    def refresh_usage(self):
        u = self.s.usage() if self.state in ("running", "starting") else None
        if not u:
            self.cpu_last = None
            self.usage_cpu.setValue(0)
            self.usage_mem.setValue(0)
            self.usage_mem.setFormat("–")
            self.usage_players.setText("– (the server is off)")
            return
        cpu, rss = u
        now = time.monotonic()
        if self.cpu_last:
            t0, c0 = self.cpu_last
            cores = os.cpu_count() or 1
            pct = int(100 * (cpu - c0) / max(0.001, (now - t0)) / cores)
            self.usage_cpu.setValue(max(0, min(100, pct)))
        self.cpu_last = (now, cpu)
        limit = int(self.s.cfg.get("memory_mb", 4096))
        self.usage_mem.setRange(0, limit)
        self.usage_mem.setValue(min(rss, limit))
        self.usage_mem.setFormat(f"{size_text(rss)} of {size_text(limit)}")
        if self.state == "running":
            def show(names):
                if names is None:
                    self.usage_players.setText("Starting…")
                else:
                    mx = self.s.properties().get("max-players", "20")
                    self.usage_players.setText(f"{len(names)} of {mx}" +
                                               (f": {', '.join(names)}" if names else ""))
            background(lambda _p: players.online(self.s), show)

    # --- console --------------------------------------------------------------------------
    def make_console(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMaximumBlockCount(5000)
        self.console.setFont(QFont("monospace", 10))
        lay.addWidget(self.console)
        row = QHBoxLayout()
        self.cmd = QLineEdit()
        self.cmd.setPlaceholderText("Type a command, e.g.  say Hello  ·  time set day  ·  "
                                    "gamemode creative Steve")
        self.cmd.returnPressed.connect(self.send)
        self.cmd.installEventFilter(self)
        row.addWidget(self.cmd)
        row.addWidget(button("Send", self.send))
        lay.addLayout(row)
        quick = QHBoxLayout()
        for text, cmd in (("Save the world", "save-all"), ("Make it day", "time set day"),
                          ("Clear weather", "weather clear")):
            quick.addWidget(button(text, lambda _=False, c=cmd: self.send(c)))
        quick.addStretch()
        lay.addLayout(quick)
        return w

    def eventFilter(self, obj, e):
        if obj is self.cmd and e.type() == e.Type.KeyPress and self.history:
            if e.key() == Qt.Key.Key_Up:
                self.hist_pos = max(0, self.hist_pos - 1)
                self.cmd.setText(self.history[self.hist_pos])
                return True
            if e.key() == Qt.Key.Key_Down:
                self.hist_pos = min(len(self.history), self.hist_pos + 1)
                self.cmd.setText(self.history[self.hist_pos]
                                 if self.hist_pos < len(self.history) else "")
                return True
        return super().eventFilter(obj, e)

    def send(self, cmd=None):
        typed = not isinstance(cmd, str)
        cmd = (self.cmd.text() if typed else cmd).strip().lstrip("/")
        if not cmd:
            return
        if typed:
            self.cmd.clear()
            self.history.append(cmd)
            self.hist_pos = len(self.history)
        self.console.appendPlainText(f"> {cmd}")

        def answer(text):
            if text:
                self.console.appendPlainText(text)

        background(lambda _p: self.s.command(cmd), answer,
                   lambda e: self.console.appendPlainText(
                       f"(Couldn't send it: {e} Is the server running?)"))

    def follow_log(self):
        path = self.s.path("logs", "latest.log")
        try:
            st = os.stat(path)
        except OSError:
            return
        ident = (st.st_ino, st.st_dev)
        if ident != self.log_id or st.st_size < self.log_pos:
            self.log_id, self.log_pos = ident, max(0, st.st_size - 200_000)
            self.console.clear()
        if st.st_size > self.log_pos:
            with open(path, "rb") as f:
                f.seek(self.log_pos)
                text = f.read().decode("utf-8", errors="replace")
                self.log_pos = f.tell()
            bar = self.console.verticalScrollBar()
            at_end = bar.value() >= bar.maximum() - 4
            cur = self.console.textCursor()
            cur.movePosition(QTextCursor.MoveOperation.End)
            cur.insertText(text)
            if at_end:
                bar.setValue(bar.maximum())

    # --- players --------------------------------------------------------------------------
    def make_players(self):
        w = QWidget()
        self.players_tab = w
        lay = QVBoxLayout(w)
        self.pl_note = note("")
        lay.addWidget(self.pl_note)
        self.only_list = QCheckBox("Only players on the list below can join (recommended "
                                   "when you share your server on the internet)")
        self.only_list.toggled.connect(self.set_whitelist)
        lay.addWidget(self.only_list)

        grid = QHBoxLayout()
        self.pl_lists = {}
        for which, head, add_text, rm_text in (
                ("online", "Online now", None, None),
                ("whitelist", "Allowed players", "Add player…", "Remove"),
                ("ops", "Admins (can use commands)", "Make admin…", "Remove admin"),
                ("bans", "Banned", "Ban player…", "Unban")):
            col = QVBoxLayout()
            col.addWidget(title(head, 12))
            lst = QListWidget()
            col.addWidget(lst)
            if which == "online":
                for text, fn in (("Kick", self.kick), ("Ban", self.ban_online),
                                 ("Make admin", self.op_online)):
                    col.addWidget(button(text, fn))
            else:
                col.addWidget(button(add_text, lambda _=False, wh=which: self.add_player(wh)))
                col.addWidget(button(rm_text, lambda _=False, wh=which: self.remove_player(wh)))
            self.pl_lists[which] = lst
            grid.addLayout(col)
        lay.addLayout(grid)
        return w

    def refresh_players(self):
        s = self.s
        running = self.state == "running"
        self.pl_note.setText("Changes happen right away." if running else
                             "The server is off: changes are saved and used when it starts.")
        self.only_list.blockSignals(True)
        self.only_list.setChecked(s.properties().get("white-list", "false") == "true")
        self.only_list.blockSignals(False)
        for which in ("whitelist", "ops", "bans"):
            lst = self.pl_lists[which]
            lst.clear()
            for e in players.read(s, which):
                lst.addItem(e["name"])

        def show(names):
            lst = self.pl_lists["online"]
            lst.clear()
            for n in names or []:
                lst.addItem(n)
            if names is None:
                lst.addItem("(the server is off)")
        background(lambda _p: players.online(s) if running else None, show)

    def set_whitelist(self, on):
        self.s.set_properties({"white-list": on, "enforce-whitelist": on})
        if self.state == "running":
            background(lambda _p: self.s.command("whitelist on" if on else "whitelist off"))
        if on and not players.read(self.s, "whitelist"):
            tell(self, "Now add yourself and your friends to Allowed players, or nobody can "
                       "join.")

    def selected(self, which):
        item = self.pl_lists[which].currentItem()
        return item.text() if item and not item.text().startswith("(") else None

    def player_job(self, fn):
        def done(msg):
            self.refresh_players()
            if msg and self.state == "running":
                self.console.appendPlainText(str(msg))

        background(lambda _p: fn(), done, lambda m: (tell(self, m), self.refresh_players()))

    def add_player(self, which):
        label = {"whitelist": "Who may play? (Minecraft name)",
                 "ops": "Who should be an admin? (Minecraft name)",
                 "bans": "Who should be banned? (Minecraft name)"}[which]
        name, ok = QInputDialog.getText(self, "MC OS Server", label)
        name = name.strip()
        if ok and name:
            self.player_job(lambda: players.add(self.s, which, name))

    def remove_player(self, which):
        name = self.selected(which)
        if name:
            self.player_job(lambda: players.remove(self.s, which, name))

    def kick(self):
        name = self.selected("online")
        if name:
            self.player_job(lambda: players.kick(self.s, name))

    def ban_online(self):
        name = self.selected("online")
        if name and ask(self, "Ban", f"Ban {name}? They can't come back until you unban them."):
            self.player_job(lambda: players.add(self.s, "bans", name))

    def op_online(self):
        name = self.selected("online")
        if name:
            self.player_job(lambda: players.add(self.s, "ops", name))

    # --- mods / plugins -------------------------------------------------------------------
    def make_addons(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        word = loaders.addon_word(self.s.kind)
        if not word:
            lay.addWidget(title("Vanilla servers can't use mods or plugins", 13))
            lay.addWidget(note("Make a new server of the kind Paper (for plugins) or Fabric "
                               "(for mods) to use them. Your world can be copied over in "
                               "Advanced mode."))
            lay.addStretch()
            self.add_jar_btn = None
            return w
        self.word = word
        lay.addWidget(note(f"{word.capitalize()} from " + ("MC OS and " if word == "mods" else "")
                           + f"Modrinth that work on a {loaders.kind_name(self.s.kind)} {self.s.mc} "
                           "server. "
                           + ("Players may need the same mods in their game to join, except for "
                              "the ones marked server only." if word == "mods" else "Players don't need anything extra.")))
        cols = QHBoxLayout()
        left = QVBoxLayout()
        left.addWidget(title(f"Installed {word}", 12))
        self.addon_list = QListWidget()
        left.addWidget(self.addon_list)
        row = QHBoxLayout()
        row.addWidget(button("Remove", self.remove_addon))
        self.update_btn = button("Update all", self.update_addons)
        row.addWidget(self.update_btn)
        left.addLayout(row)
        self.add_jar_btn = button("Add a .jar file…", self.add_jar)
        left.addWidget(self.add_jar_btn)
        cols.addLayout(left, 1)

        right = QVBoxLayout()
        right.addWidget(title(f"Find {word}", 12))
        srow = QHBoxLayout()
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText(("Search MC OS mods and Modrinth, e.g. " if word == "mods"
                                            else "Search Modrinth, e.g. ") +
                                           ("Lithium" if word == "mods" else "EssentialsX"))
        self.search_box.returnPressed.connect(self.search)
        srow.addWidget(self.search_box)
        srow.addWidget(button("Search", self.search))
        right.addLayout(srow)
        self.results = QListWidget()
        self.results.setWordWrap(True)
        self.results.itemDoubleClicked.connect(lambda _i: self.install_addon())
        right.addWidget(self.results)
        self.install_btn = button("Install", self.install_addon, primary=True)
        right.addWidget(self.install_btn, alignment=Qt.AlignmentFlag.AlignRight)
        cols.addLayout(right, 2)
        lay.addLayout(cols)
        self.addon_status = note("", muted=False)
        lay.addWidget(self.addon_status)
        self.searched = False
        return w

    def refresh_addons(self):
        if not loaders.addon_word(self.s.kind):
            return
        self.s.reload()
        self.addon_list.clear()
        for pid, a in sorted(modrinth.installed(self.s).items(), key=lambda x: x[1]["title"]):
            mark = "  · MC OS mod" if a.get("source") == "mcos" else ""
            item = QListWidgetItem(f"{a['title']}  ({a.get('version', '')}){mark}")
            item.setData(Qt.ItemDataRole.UserRole, ("modrinth", pid))
            self.addon_list.addItem(item)
        for f in modrinth.other_files(self.s):
            item = QListWidgetItem(f"{f}  (added by hand)")
            item.setData(Qt.ItemDataRole.UserRole, ("file", f))
            self.addon_list.addItem(item)
        if not self.searched:
            self.searched = True
            self.search()

    def addon_job(self, fn, busy):
        self.addon_status.setText(busy)

        def done(names):
            self.refresh_addons()
            if names:
                msg = "Installed: " + ", ".join(names) + "."
            else:
                msg = "Done."
            if self.state in ("running", "starting"):
                msg += " Restart the server to use the changes."
            self.addon_status.setText(msg)

        background(lambda p: fn(p), done, lambda m: self.addon_status.setText(m),
                   self.addon_status.setText)

    def search(self):
        q = self.search_box.text().strip()
        self.results.clear()
        self.results.addItem("Searching…")

        def find(_p):
            try:  # MC OS's own mods first; Modrinth still works when GitHub doesn't answer
                ours = mcos_mods.search(self.s, q)
                problem = None
            except net.NetError as e:
                ours, problem = [], str(e)
            try:
                hits = modrinth.search(self.s, q)
            except net.NetError as e:
                if not ours:
                    raise
                hits, problem = [], str(e)
            return ours, hits, problem

        def show(found):
            ours, hits, problem = found
            self.results.clear()
            if problem:
                self.results.addItem(problem)
            elif not ours and not q and self.word == "mods":
                self.results.addItem(f"There are no MC OS mods for {loaders.kind_name(self.s.kind)} "
                                     f"{self.s.mc} servers yet.")
            for m in ours:
                only = "  ·  server only" if m["side"] == "server" else ""
                item = QListWidgetItem(f"{m['name']}  ·  MC OS mod{only}\n{m['description']}")
                item.setData(Qt.ItemDataRole.UserRole, ("mcos", m, m["name"]))
                self.results.addItem(item)
            for h in hits:
                dl = h.get("downloads", 0)
                dl = f"{dl / 1e6:.1f}M" if dl >= 1e6 else f"{dl // 1000}k" if dl >= 1000 else dl
                item = QListWidgetItem(f"{h['title']}  ·  {dl} downloads\n{h.get('description', '')}")
                item.setData(Qt.ItemDataRole.UserRole, ("modrinth", h["project_id"], h["title"]))
                self.results.addItem(item)
            if not ours and not hits and not problem:
                self.results.addItem("Nothing found for this version.")

        background(find, show, lambda m: (self.results.clear(), self.results.addItem(m)))

    def install_addon(self):
        item = self.results.currentItem()
        data = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not data:
            return
        source, ref, name = data
        if source == "mcos":
            self.addon_job(lambda p: mcos_mods.install(self.s, ref, p), f"Installing {name}…")
        else:
            self.addon_job(lambda p: modrinth.install(self.s, ref, name, p), f"Installing {name}…")

    def remove_addon(self):
        item = self.addon_list.currentItem()
        if not item:
            return
        kind, ref = item.data(Qt.ItemDataRole.UserRole)
        if kind == "modrinth":
            modrinth.remove(self.s, ref)
        else:
            try:
                os.remove(os.path.join(modrinth.folder(self.s), ref))
            except OSError:
                pass
        self.refresh_addons()
        self.addon_status.setText("Removed." + (" Restart the server to use the changes."
                                                if self.state == "running" else ""))

    def update_addons(self):
        self.addon_job(lambda p: (mcos_mods.update_all(self.s, p) + modrinth.update_all(self.s, p))
                       or ["nothing (all up to date)"],
                       "Looking for updates…")

    def add_jar(self):
        files, _ = QFileDialog.getOpenFileNames(self, "Add a .jar file", os.path.expanduser("~"),
                                                "Java files (*.jar)")
        os.makedirs(modrinth.folder(self.s), exist_ok=True)
        for f in files:
            shutil.copy2(f, modrinth.folder(self.s))
        self.refresh_addons()

    # --- backups --------------------------------------------------------------------------
    def make_backups(self):
        w = QWidget()
        self.backups_tab = w
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        row.addWidget(QLabel("Back up automatically:"))
        self.schedule = QComboBox()
        for k, label, _c in backups.SCHEDULES:
            self.schedule.addItem(label, k)
        self.schedule.currentIndexChanged.connect(self.set_schedule)
        row.addWidget(self.schedule)
        row.addStretch()
        row.addWidget(button("Back up now", self.backup_now, primary=True))
        lay.addLayout(row)
        self.keep_row = QWidget()
        kl = QHBoxLayout(self.keep_row)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.addWidget(QLabel("Keep this many automatic backups:"))
        self.keep = QSpinBox()
        self.keep.setRange(1, 200)
        self.keep.valueChanged.connect(self.set_keep)
        kl.addWidget(self.keep)
        kl.addStretch()
        lay.addWidget(self.keep_row)
        lay.addWidget(note("Automatic backups only happen when the world changed. Backups you "
                           "make yourself are kept until you delete them."))
        self.backup_list = QListWidget()
        lay.addWidget(self.backup_list)
        row = QHBoxLayout()
        row.addWidget(button("Restore this backup…", self.restore))
        row.addWidget(button("Show file", self.show_backup))
        row.addStretch()
        row.addWidget(button("Delete", self.delete_backup, danger=True))
        lay.addLayout(row)
        self.backup_status = note("", muted=False)
        lay.addWidget(self.backup_status)
        return w

    def refresh_backups(self):
        s = self.s.reload()
        self.schedule.blockSignals(True)
        self.schedule.setCurrentIndex(max(0, self.schedule.findData(backups.schedule_of(s))))
        self.schedule.blockSignals(False)
        self.keep.blockSignals(True)
        self.keep.setValue(int(s.cfg.get("backup", {}).get("keep", 10)))
        self.keep.blockSignals(False)
        self.backup_list.clear()
        for b in backups.list_backups(s):
            item = QListWidgetItem(f"{b.label}   ·   {b.kind_label}   ·   "
                                   f"{size_text(max(1, b.size // (1024 * 1024)))}")
            item.setData(Qt.ItemDataRole.UserRole, b)
            self.backup_list.addItem(item)
        if not self.backup_list.count():
            self.backup_list.addItem("No backups yet.")

    def set_schedule(self):
        self.s.cfg.setdefault("backup", {})["every"] = self.schedule.currentData()
        self.s.save()
        background(lambda _p: backups.apply_schedule(self.s))

    def set_keep(self, n):
        self.s.cfg.setdefault("backup", {})["keep"] = n
        self.s.save()

    def chosen_backup(self):
        item = self.backup_list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def backup_now(self):
        self.backup_status.setText("Making a backup…")
        background(lambda p: backups.backup(self.s, "manual", p),
                   lambda _b: (self.backup_status.setText("Backup made."), self.refresh_backups()),
                   lambda m: self.backup_status.setText(m))

    def restore(self):
        b = self.chosen_backup()
        if not b:
            return
        if self.state != "stopped" and self.state != "crashed":
            tell(self, "Stop the server first, then restore.")
            return
        if not ask(self, "Restore", f"Put the world back to how it was on {b.label}?\n\n"
                                    "The world as it is now is backed up first, so you can "
                                    "go back."):
            return
        self.backup_status.setText("Restoring…")
        background(lambda p: backups.restore(self.s, b, p),
                   lambda _r: (self.backup_status.setText("Restored."), self.refresh_backups()),
                   lambda m: self.backup_status.setText(m), self.backup_status.setText)

    def show_backup(self):
        b = self.chosen_backup()
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(b.path) if b else
                                                    backups.paths.backups(self.s.id)))

    def delete_backup(self):
        b = self.chosen_backup()
        if b and ask(self, "Delete backup", f"Delete the backup from {b.label}?",
                     yes="Delete", danger=True):
            os.remove(b.path)
            self.refresh_backups()

    # --- play with friends (playit.gg) ----------------------------------------------------
    def make_share(self):
        w = QWidget()
        self.share_tab = w
        lay = QVBoxLayout(w)
        lay.addWidget(title("Let friends join over the internet", 14))
        lay.addWidget(note("MC OS Server uses playit.gg: free, and no router settings. You "
                           "only sign in to playit.gg (or make a free account), the rest "
                           "happens by itself."))
        self.share_steps = note("", muted=False)
        lay.addWidget(self.share_steps)
        self.claim_link = QLabel()
        self.claim_link.setOpenExternalLinks(True)
        self.claim_link.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        lay.addWidget(self.claim_link)
        row, self.share_addr, self.share_copy = copy_row("")
        lay.addLayout(row)
        self.share_bar = QProgressBar()
        self.share_bar.setRange(0, 0)
        self.share_bar.setMaximumWidth(200)
        self.share_bar.hide()
        lay.addWidget(self.share_bar)
        self.verify_note = note("<b>Your email address isn't verified on playit.gg.</b> Friends may "
                                "not be able to join until it is. Sign in with the account you use for "
                                "sharing, open Security → Verify Email and type the code you get. "
                                "Can't open that email? Use another account.", muted=False)
        self.moved_note = note("<b>Your own address still leads to your old playit.gg address,</b> so "
                               "friends can't join with it. Press Change my own address, then Set it "
                               "up for me.", muted=False)
        self.moved_note.hide()
        self.following = False
        self.follow_tried = None
        lay.addWidget(self.moved_note)
        lay.addWidget(self.verify_note)
        vrow = QHBoxLayout()
        self.verify_btn = button("Verify my email", self.verify_email, primary=True)
        self.relink_btn = button("Use another playit.gg account…", self.use_other_account)
        vrow.addWidget(self.verify_btn)
        vrow.addWidget(self.relink_btn)
        vrow.addStretch()
        lay.addLayout(vrow)
        self.unverified = False
        brow = QHBoxLayout()
        self.share_go = button("", self.share_step, primary=True)
        self.retry_btn = button("Try again", lambda: self.make_tunnel(force=True))
        self.custom_btn = button("Use my own address (custom domain)…", self.custom_address)
        self.uncustom_btn = button("Go back to the playit.gg address", self.remove_custom)
        self.tunnels_btn = button("Open playit.gg", lambda: QDesktopServices.openUrl(
            QUrl(playit.TUNNELS_PAGE)))
        for b in (self.share_go, self.retry_btn, self.custom_btn, self.uncustom_btn,
                  self.tunnels_btn):
            brow.addWidget(b)
        brow.addStretch()
        self.unlink_btn = button("Stop sharing", self.share_stop, danger=True)
        brow.addWidget(self.unlink_btn)
        lay.addLayout(brow)
        self.share_busy = False
        self.tunnel_busy = False
        self.tunnel_error = None
        self.tunnel_tried = 0
        self.signin_window = None
        lay.addStretch()
        return w

    def refresh_share(self, check_tunnels=False):
        if self.share_busy:
            return
        port = self.s.port
        linked = playit.linked()
        addr = playit.address_for(port, self.tunnels) if linked else None
        own = self.s.cfg.get("custom", {}).get("address")
        self.claim_link.clear()
        # your own address replaces playit.gg's
        self.share_addr.setText((own or addr) if addr else "")
        self.share_addr.setVisible(bool(addr))
        self.share_copy.setVisible(bool(addr))
        self.unlink_btn.setVisible(linked)
        for x in (self.verify_note, self.verify_btn, self.relink_btn):
            x.setVisible(linked and self.unverified)
        self.custom_btn.setVisible(bool(addr))
        self.custom_btn.setText("Change my own address…" if own else
                                "Use my own address (custom domain)…")
        self.uncustom_btn.setVisible(bool(addr and own))
        self.tunnels_btn.setVisible(linked and self.adv)
        self.share_bar.setVisible(self.tunnel_busy)
        self.retry_btn.setVisible(linked and not addr and bool(self.tunnel_error)
                                  and not self.tunnel_busy)
        if not linked:
            self.share_steps.setText((self.tunnel_error + "\n\n" if self.tunnel_error else "") +
                                     "Press the button and sign in to playit.gg (or make a "
                                     "free account). That's all.")
            self.share_go.setText("Share with friends")
            self.share_go.show()
        elif addr:
            on = playit.running()
            self.share_steps.setText(
                "Your friends type this address in Multiplayer → Add Server:" if on else
                "Sharing is paused. Press Resume sharing so friends can join again.")
            self.share_go.setText("Resume sharing")
            self.share_go.setVisible(not on)
        else:
            self.share_go.hide()
            self.share_steps.setText(self.tunnel_error or "Making your server's internet "
                                                          "address…")
            if not playit.running():
                playit.start()
            self.make_tunnel()
        if linked and (check_tunnels or time.monotonic() - self.tunnels_checked > 15):
            self.tunnels_checked = time.monotonic()

            def got(found):
                self.tunnels, self.unverified = found
                self.follow_tunnel()
                self.refresh_share()
                self.refresh_net_address()
            background(lambda _p: (playit.tunnels(), playit.email_unverified()), got,
                       lambda _m: None)

    def follow_tunnel(self):
        """When playit.gg gave the server a new address, your own address goes along."""
        t = playit.tunnel_for(self.s.port, self.tunnels)
        direct = t[3] if t else None
        custom = self.s.cfg.get("custom")
        gone = cloudflare.moved(custom, direct)
        self.moved_note.setVisible(gone and not self.following)
        if not gone or self.following or (self.follow_tried and time.monotonic() - self.follow_tried < 600):
            return
        self.following, self.follow_tried = True, time.monotonic()
        self.moved_note.hide()

        def done(new):
            self.following = False
            if new and self.s.cfg.get("custom") == custom:      # not changed by hand meanwhile
                self.s.cfg["custom"] = new
                self.s.save()
            self.follow_tunnel()

        def failed(_m):
            self.following = False
            self.follow_tunnel()

        background(lambda _p: cloudflare.follow(custom, direct, others_records(self.s)), done, failed)

    def verify_email(self):
        signin.open_signin(self, playit.SETTINGS_PAGE, title="Verify your email on playit.gg",
                           text="Open Security → Verify Email and type the code playit.gg sent you. "
                                "Then close this window.")

    def use_other_account(self):
        if ask(self, "Use another account", "Link this computer to another playit.gg account? Your "
                                            "servers get new playit.gg addresses, and the old ones "
                                            "stop working.", yes="Use another account"):
            playit.unlink()
            self.tunnels, self.unverified = [], False
            self.share_step()

    def make_tunnel(self, force=False):
        """Has playit.gg make this server's Minecraft tunnel (no clicking on playit.gg)."""
        if self.tunnel_busy or (not force and self.tunnel_error and
                                time.monotonic() - self.tunnel_tried < 60):
            return
        self.tunnel_busy = True
        self.tunnel_error = None
        self.tunnel_tried = time.monotonic()
        name = f"MC OS Server: {self.s.name}"[:60]

        def done(_r):
            self.tunnel_busy = False
            self.refresh_share(check_tunnels=True)

        def failed(msg):
            self.tunnel_busy = False
            self.tunnel_error = msg
            self.refresh_share()

        background(lambda p: playit.ensure_tunnel(self.s.port, name, p), done, failed)
        self.share_bar.show()

    def share_step(self):
        if playit.linked():
            playit.start()
            self.refresh_share(check_tunnels=True)
            return
        self.share_busy = True
        self.tunnel_error = None
        self.share_go.setEnabled(False)
        self.share_bar.show()
        self.share_steps.setText("Getting playit.gg ready…")

        def work(progress):
            if not playit.installed():
                playit.install(progress)
            code, url = playit.claim_start()
            progress("@@" + url)
            playit.claim_finish(code)
            progress("@@done")
            return playit.ensure_tunnel(self.s.port, f"MC OS Server: {self.s.name}"[:60],
                                        progress)

        def prog(text):
            if text == "@@done":
                if self.signin_window:
                    self.signin_window.done_ok()
                    self.signin_window = None
                self.claim_link.clear()
            elif text.startswith("@@"):
                url = text[2:]
                self.share_steps.setText("Sign in to playit.gg in the window that opened, and "
                                         "accept this computer. No window? Open this link:")
                self.claim_link.setText(f'<a href="{url}">{url}</a>')
                self.signin_window = signin.open_signin(self, url)
            else:
                self.share_steps.setText(text)

        def end(msg=None):
            self.share_busy = False
            self.share_go.setEnabled(True)
            self.share_bar.hide()
            if self.signin_window:
                self.signin_window.close()
                self.signin_window = None
            if isinstance(msg, str):
                self.tunnel_error = msg
                self.tunnel_tried = time.monotonic()
            self.refresh_share(check_tunnels=True)

        background(work, lambda _r: end(), end, prog)

    def custom_address(self):
        t = playit.tunnel_for(self.s.port, self.tunnels)
        if CustomAddressDialog(self, self.s, t[3] if t else None).exec():
            self.refresh_share()
            self.refresh_net_address()

    def remove_custom(self):
        custom = self.s.cfg.pop("custom", None)
        self.s.save()
        self.refresh_share()
        self.refresh_net_address()
        # its records on Cloudflare go too (when the app can reach them)
        background(lambda _p: cloudflare.remove_for(custom), lambda _r: None,
                   lambda m: tell(self, "Couldn't remove the address on Cloudflare: " + m))

    def auto_share(self):
        """New servers are shared through playit.gg by default."""
        self.tabs.setCurrentWidget(self.share_tab)
        if playit.linked():
            if not playit.running():
                playit.start()
            self.refresh_share(check_tunnels=True)
        else:
            self.share_step()

    def share_stop(self):
        if ask(self, "Stop sharing", "Stop sharing? Friends can't join over the internet "
                                     "until you press Resume sharing.", yes="Stop sharing"):
            playit.stop()
            self.refresh_share()

    # --- settings -------------------------------------------------------------------------
    def make_settings(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        form = QFormLayout()
        self.f_name = QLineEdit()
        self.f_motd = QLineEdit()
        self.f_mode = QComboBox()
        for label, v in (("Survival", "survival"), ("Creative", "creative"),
                         ("Adventure", "adventure"), ("Spectator", "spectator")):
            self.f_mode.addItem(label, v)
        self.f_diff = QComboBox()
        for label, v in (("Peaceful (no monsters)", "peaceful"), ("Easy", "easy"),
                         ("Normal", "normal"), ("Hard", "hard")):
            self.f_diff.addItem(label, v)
        self.f_max = QSpinBox()
        self.f_max.setRange(1, 500)
        self.f_pvp = QCheckBox("Players can hurt each other (PvP)")
        self.f_hardcore = QCheckBox("Hardcore (one life)")
        self.f_flight = QCheckBox("Allow flying (some mods need this)")
        self.f_auto = QCheckBox("Start this server by itself when I log in")
        form.addRow("Name (only here)", self.f_name)
        form.addRow("Message in the server list", self.f_motd)
        form.addRow("Game mode", self.f_mode)
        form.addRow("Difficulty", self.f_diff)
        form.addRow("Most players at once", self.f_max)
        form.addRow("", self.f_pvp)
        form.addRow("", self.f_hardcore)
        form.addRow("", self.f_flight)
        form.addRow("", self.f_auto)
        lay.addLayout(form)

        self.adv_settings = QWidget()
        al = QVBoxLayout(self.adv_settings)
        al.setContentsMargins(0, 0, 0, 0)
        aform = QFormLayout()
        self.f_mem = QSpinBox()
        self.f_mem.setRange(1, servers.max_memory_gb())
        self.f_mem.setSuffix(" GB")
        self.f_port = QSpinBox()
        self.f_port.setRange(1024, 65535)
        self.f_view = QSpinBox()
        self.f_view.setRange(2, 32)
        self.f_cracked = QCheckBox("Let in players without a Minecraft account (unsafe: anyone "
                                   "can use anyone's name)")
        self.f_jvm = QLineEdit()
        self.f_jvm.setPlaceholderText("Extra Java options (leave empty if unsure)")
        aform.addRow("Memory", self.f_mem)
        aform.addRow("Port", self.f_port)
        aform.addRow("View distance (chunks)", self.f_view)
        aform.addRow("", self.f_cracked)
        aform.addRow("Java options", self.f_jvm)
        al.addLayout(aform)
        al.addWidget(title("Every setting (server.properties)", 12))
        self.all_props = QTableWidget(0, 2)
        self.all_props.setHorizontalHeaderLabels(["Setting", "Value"])
        self.all_props.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.ResizeToContents)
        self.all_props.horizontalHeader().setSectionResizeMode(
            1, QHeaderView.ResizeMode.Stretch)
        self.all_props.verticalHeader().hide()
        self.all_props.setMinimumHeight(220)
        al.addWidget(self.all_props)
        arow = QHBoxLayout()
        arow.addWidget(button("Change Minecraft version…", self.change_version))
        arow.addWidget(button("Open server folder", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(self.s.folder))))
        arow.addStretch()
        al.addLayout(arow)
        lay.addWidget(self.adv_settings)

        row = QHBoxLayout()
        self.settings_note = note("")
        row.addWidget(self.settings_note, 1)
        row.addWidget(button("Save", self.save_settings, primary=True))
        lay.addLayout(row)
        lay.addSpacing(20)
        drow = QHBoxLayout()
        drow.addStretch()
        drow.addWidget(button("Delete this server…", self.delete_server, danger=True))
        lay.addLayout(drow)
        lay.addStretch()
        self.settings_tab = scrolled(w)
        return self.settings_tab

    def load_settings(self):
        s = self.s.reload()
        p = s.properties()
        self.f_name.setText(s.name)
        self.f_motd.setText(p.get("motd", ""))
        self.f_mode.setCurrentIndex(max(0, self.f_mode.findData(p.get("gamemode", "survival"))))
        self.f_diff.setCurrentIndex(max(0, self.f_diff.findData(p.get("difficulty", "easy"))))
        self.f_max.setValue(int(p.get("max-players") or 20))
        self.f_pvp.setChecked(p.get("pvp", "true") == "true")
        self.f_hardcore.setChecked(p.get("hardcore", "false") == "true")
        self.f_flight.setChecked(p.get("allow-flight", "false") == "true")
        self.f_auto.setChecked(s.autostart())
        self.f_mem.setValue(max(1, int(s.cfg.get("memory_mb", 4096)) // 1024))
        self.f_port.setValue(s.port)
        self.f_view.setValue(int(p.get("view-distance") or 10))
        self.f_cracked.setChecked(p.get("online-mode", "true") == "false")
        self.f_jvm.setText(s.cfg.get("jvm_args", ""))
        hidden = {"rcon.password", "rcon.port", "enable-rcon", "broadcast-rcon-to-ops"}
        keys = [k for k in sorted(p) if k not in hidden]
        self.all_props.setRowCount(len(keys))
        for i, k in enumerate(keys):
            key = QTableWidgetItem(k)
            key.setFlags(key.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self.all_props.setItem(i, 0, key)
            self.all_props.setItem(i, 1, QTableWidgetItem(p[k]))
        self.settings_note.setText("")

    def save_settings(self):
        s = self.s
        before = s.properties()
        values = {}
        if self.adv:  # the table first, so the fields above win
            for i in range(self.all_props.rowCount()):
                k = self.all_props.item(i, 0).text()
                v = self.all_props.item(i, 1).text()
                if before.get(k) != v:
                    values[k] = v
        values.update({
            "motd": self.f_motd.text(),
            "gamemode": self.f_mode.currentData(),
            "difficulty": self.f_diff.currentData(),
            "max-players": self.f_max.value(),
            "pvp": self.f_pvp.isChecked(),
            "hardcore": self.f_hardcore.isChecked(),
            "allow-flight": self.f_flight.isChecked(),
        })
        if self.adv:
            port = self.f_port.value()
            if port != s.port and port in {o.port for o in servers.all_servers() if o.id != s.id}:
                tell(self, f"Another of your servers uses port {port}. Pick another one.")
                return
            values.update({"server-port": port, "view-distance": self.f_view.value(),
                           "online-mode": not self.f_cracked.isChecked()})
            s.cfg["memory_mb"] = self.f_mem.value() * 1024
            s.cfg["jvm_args"] = self.f_jvm.text().strip()
            s.cfg["port"] = port
        s.cfg["name"] = self.f_name.text().strip() or s.name
        s.save()
        s.set_properties(values)
        if self.f_auto.isChecked() != s.autostart():
            s.set_autostart(self.f_auto.isChecked())
        self.load_settings()
        if self.state == "running":
            self.settings_note.setText("Saved. The server uses the changes after a restart.")
            if ask(self, "Restart", "Restart the server now so the changes are used? Players "
                                    "on it are disconnected for a moment.", yes="Restart"):
                self.restart()
        else:
            self.settings_note.setText("Saved.")
        self.refresh_overview_static()

    def change_version(self):
        if self.state not in ("stopped", "crashed"):
            tell(self, "Stop the server first.")
            return
        self.settings_note.setText("Loading versions…")

        def pick(found):
            self.settings_note.setText("")
            v, ok = QInputDialog.getItem(self, "Change Minecraft version",
                                         "A backup is made first. Going to an older version "
                                         "can break the world.", found, 0, False)
            if not ok or v == self.s.mc:
                return
            self.settings_note.setText("Changing version…")
            background(lambda p: servers.change_version(self.s, v, p),
                       lambda _r: (self.settings_note.setText(f"Now Minecraft {v}."),
                                   self.refresh_overview_static()),
                       lambda m: self.settings_note.setText(m), self.settings_note.setText)

        background(lambda _p: loaders.versions(self.s.kind), pick,
                   lambda m: self.settings_note.setText(m))

    def delete_server(self):
        self.win.delete_server(self.s.id)
