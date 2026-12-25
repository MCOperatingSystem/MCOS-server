# SPDX-License-Identifier: GPL-3.0-or-later
"""MC OS Server's window: the list of servers, making a new one, and each server's page."""

import os
import sys

from PyQt6.QtCore import Qt, QTimer, QUrl
from PyQt6.QtGui import QAction, QDesktopServices, QIcon
from PyQt6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFormLayout,
                             QHBoxLayout, QLineEdit, QMainWindow, QMenu, QProgressBar,
                             QRadioButton, QScrollArea, QSpinBox, QStackedWidget, QToolButton,
                             QVBoxLayout, QWidget)

from . import cloudflare, loaders, paths, playit, servers
from . import signin  # Qt WebEngine must be loaded before the QApplication is made
from .dark_mode import apply_color_scheme
from .ui_common import (STYLE, ask, background, button, card, load_settings, note,
                        save_settings, set_status, tell, title)

EULA = "https://aka.ms/MinecraftEULA"


class HomePage(QWidget):
    """Your servers: one card each, and New server."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(title("Your servers", 20))
        top.addStretch()
        top.addWidget(button("+  New server", win.show_create, primary=True))
        lay.addLayout(top)
        self.empty = note("You don't have a server yet. Press New server: it takes about a "
                          "minute, and you only pick a name and a Minecraft version.",
                          muted=False)
        lay.addWidget(self.empty)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.list_box = QWidget()
        self.list_lay = QVBoxLayout(self.list_box)
        self.list_lay.setContentsMargins(0, 0, 0, 0)
        scroll.setWidget(self.list_box)
        lay.addWidget(scroll)
        self.cards = {}

    def refresh(self):
        found = [s for s in servers.all_servers() if s.id not in self.win.deleting]
        ids = [s.id for s in found]
        if ids != list(self.cards):
            for w in self.cards.values():
                w.setParent(None)
            self.cards = {}
            while self.list_lay.count():
                self.list_lay.takeAt(0)
            for s in found:
                self.cards[s.id] = self.make_card(s)
                self.list_lay.addWidget(self.cards[s.id])
            self.list_lay.addStretch()
        self.empty.setVisible(not found)
        for s in found:
            c = self.cards[s.id]
            state = s.state()
            set_status(c.status, state)
            c.start.setVisible(state in ("stopped", "crashed"))
            c.stop.setVisible(state in ("running", "starting"))

    def make_card(self, s):
        c = card()
        lay = QHBoxLayout(c)
        text = QVBoxLayout()
        text.addWidget(title(s.name, 14))
        text.addWidget(note(f"{loaders.kind_name(s.kind)} · Minecraft {s.mc}"))
        c.status = note("", muted=False)
        text.addWidget(c.status)
        lay.addLayout(text)
        lay.addStretch()
        c.start = button("Start", lambda: self.win.start_server(s.id), primary=True)
        c.stop = button("Stop", lambda: servers.Server(s.id).stop())
        lay.addWidget(c.start)
        lay.addWidget(c.stop)
        lay.addWidget(button("Open", lambda: self.win.show_server(s.id)))
        lay.addWidget(button("Delete…", lambda: self.win.delete_server(s.id), danger=True))
        return c


class CreatePage(QWidget):
    """New server: name, kind, version and the EULA. Everything else has a good default."""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.loading = None
        outer = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(button("← Back", win.show_home))
        top.addWidget(title("New server", 20))
        top.addStretch()
        outer.addLayout(top)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body = QWidget()
        lay = QVBoxLayout(body)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        lay.addWidget(title("Name", 12))
        self.name = QLineEdit("My server")
        self.name.setMaxLength(40)
        lay.addWidget(self.name)

        lay.addWidget(title("What kind of server?", 12))
        self.kind_group = QButtonGroup(self)
        for i, (kid, name, desc, _w, _l) in enumerate(loaders.KINDS):
            r = QRadioButton(f"{name}: {desc}")
            r.kind = kid
            self.kind_group.addButton(r, i)
            lay.addWidget(r)
            if kid == "vanilla":
                r.setChecked(True)
        self.kind_group.idToggled.connect(lambda _i, on: on and self.load_versions())

        lay.addWidget(title("Minecraft version", 12))
        row = QHBoxLayout()
        self.version = QComboBox()
        self.version.setMinimumWidth(200)
        row.addWidget(self.version)
        self.snapshots = QCheckBox("Show snapshots (test versions)")
        self.snapshots.toggled.connect(self.load_versions)
        row.addWidget(self.snapshots)
        row.addStretch()
        lay.addLayout(row)
        lay.addWidget(note("Pick the same version your friends play. The newest one is "
                           "picked for you."))

        lay.addWidget(title("Game", 12))
        form = QFormLayout()
        self.gamemode = QComboBox()
        for label, v in (("Survival", "survival"), ("Creative", "creative"),
                         ("Adventure", "adventure")):
            self.gamemode.addItem(label, v)
        self.difficulty = QComboBox()
        for label, v in (("Easy", "easy"), ("Normal", "normal"), ("Hard", "hard"),
                         ("Peaceful (no monsters)", "peaceful")):
            self.difficulty.addItem(label, v)
        form.addRow("Game mode", self.gamemode)
        form.addRow("Difficulty", self.difficulty)
        self.hardcore = QCheckBox("Hardcore (one life)")
        form.addRow("", self.hardcore)
        lay.addLayout(form)

        self.advanced = QWidget()
        adv = QFormLayout(self.advanced)
        adv.setContentsMargins(0, 0, 0, 0)
        self.seed = QLineEdit()
        self.seed.setPlaceholderText("Random")
        self.world_type = QComboBox()
        for label, v in (("Normal", "minecraft:normal"), ("Flat", "minecraft:flat"),
                         ("Large biomes", "minecraft:large_biomes"),
                         ("Amplified", "minecraft:amplified")):
            self.world_type.addItem(label, v)
        self.memory = QSpinBox()
        self.memory.setRange(1, servers.max_memory_gb())
        self.memory.setSuffix(" GB")
        self.memory.setValue(servers.default_memory_mb() // 1024)
        adv.addRow("World seed", self.seed)
        adv.addRow("World type", self.world_type)
        adv.addRow("Memory for the server", self.memory)
        lay.addWidget(self.advanced)

        self.share = QCheckBox("Let friends join over the internet (playit.gg, free)")
        self.share.setChecked(True)
        lay.addWidget(self.share)
        self.eula = QCheckBox("I accept the Minecraft End User License Agreement")
        lay.addWidget(self.eula)
        link = note(f'<a href="{EULA}">Read the Minecraft EULA</a>', muted=False)
        link.setOpenExternalLinks(True)
        lay.addWidget(link)
        lay.addStretch()

        bottom = QHBoxLayout()
        self.status = note("", muted=False)
        bottom.addWidget(self.status, 1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setMaximumWidth(160)
        self.bar.hide()
        bottom.addWidget(self.bar)
        self.create_btn = button("Make server", self.create, primary=True)
        bottom.addWidget(self.create_btn)
        outer.addLayout(bottom)

    def kind(self):
        b = self.kind_group.checkedButton()
        return b.kind if b else "vanilla"

    def reset(self, advanced):
        n = len(servers.all_servers())
        self.name.setText("My server" if n == 0 else f"My server {n + 1}")
        self.eula.setChecked(False)
        self.share.setChecked(True)
        self.status.setText("")
        self.create_btn.setEnabled(True)
        self.advanced.setVisible(advanced)
        self.snapshots.setVisible(advanced)
        if not advanced:
            self.snapshots.setChecked(False)
        self.load_versions()

    def load_versions(self):
        kind, snaps = self.kind(), self.snapshots.isChecked()
        self.version.clear()
        self.version.addItem("Loading versions…")
        self.version.setEnabled(False)
        token = object()
        self.loading = token

        def done(found):
            if self.loading is not token:
                return
            if self.status.text().endswith("Trying again by itself in a few seconds…"):
                self.status.setText("")
            self.version.clear()
            for v in found:
                self.version.addItem(v)
            self.version.setEnabled(bool(found))
            if not found:
                self.version.addItem("None available")

        def failed(msg):
            if self.loading is token:
                self.version.clear()
                self.version.addItem("Couldn't load versions")
                self.status.setText(msg + " Trying again by itself in a few seconds…")
                # no dead end: keep trying while this page is open (e.g. Wi-Fi coming back)
                QTimer.singleShot(8000, lambda: self.loading is token and self.isVisible()
                                  and self.load_versions())

        background(lambda _p: loaders.versions(kind, snaps), done, failed)

    def create(self):
        name = self.name.text().strip() or "My server"
        mc = self.version.currentText() if self.version.isEnabled() else None
        if not mc:
            self.status.setText("Wait until the versions have loaded.")
            return
        if not self.eula.isChecked():
            self.status.setText("To run a Minecraft server you need to accept the "
                                "Minecraft EULA (the tick box above).")
            return
        settings = {"gamemode": self.gamemode.currentData(),
                    "difficulty": self.difficulty.currentData(),
                    "hardcore": self.hardcore.isChecked()}
        if self.advanced.isVisible():
            if self.seed.text().strip():
                settings["level-seed"] = self.seed.text().strip()
            settings["level-type"] = self.world_type.currentData()
        memory = (self.memory.value() * 1024 if self.advanced.isVisible()
                  else servers.default_memory_mb())
        kind = self.kind()
        share = self.share.isChecked()
        self.create_btn.setEnabled(False)
        self.bar.show()

        def done(s):
            self.bar.hide()
            self.win.show_server(s.id)
            if share:
                self.win.server_page.auto_share()

        def failed(msg):
            self.bar.hide()
            self.create_btn.setEnabled(True)
            self.status.setText("Couldn't make the server: " + msg)

        background(lambda p: servers.create(name, kind, mc, memory, settings, p), done, failed,
                   self.status.setText)


class Window(QMainWindow):
    def __init__(self, fullscreen=False):
        super().__init__()
        self.setWindowTitle("MC OS Server")
        self.setWindowIcon(QIcon.fromTheme("network-server"))
        self.resize(1000, 720)
        self.settings = load_settings()
        self.deleting = set()

        central = QWidget()
        outer = QVBoxLayout(central)
        bar = QHBoxLayout()
        bar.addStretch()
        menu_btn = QToolButton()
        menu_btn.setText("☰")
        menu_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(menu_btn)
        self.adv_action = QAction("Advanced mode (more settings)", menu, checkable=True)
        self.adv_action.setChecked(bool(self.settings.get("advanced")))
        self.adv_action.toggled.connect(self.set_advanced)
        menu.addAction(self.adv_action)
        menu.addAction("Open the servers folder", lambda: QDesktopServices.openUrl(
            QUrl.fromLocalFile(paths.servers())))
        menu.addAction("Report a problem", lambda: QDesktopServices.openUrl(
            QUrl("https://github.com/MCOperatingSystem/MCOS-server/issues")))
        menu.addSeparator()
        menu.addAction(f"MC OS Server {paths.version()}").setEnabled(False)
        menu_btn.setMenu(menu)
        bar.addWidget(menu_btn)
        if fullscreen:  # MC OS's Minecraft session has no title bar to close it with
            bar.addWidget(button("Back to menu", self.close))
        outer.addLayout(bar)

        self.stack = QStackedWidget()
        self.home = HomePage(self)
        self.create_page = CreatePage(self)
        self.stack.addWidget(self.home)
        self.stack.addWidget(self.create_page)
        self.server_page = None
        outer.addWidget(self.stack)
        self.setCentralWidget(central)

        if not servers.all_servers() and os.path.exists(paths.OLD_SERVER):
            try:
                servers.import_old()
            except OSError:
                pass
        self.show_home()
        if not servers.all_servers():
            self.show_create()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(2000)

    @property
    def advanced(self):
        return self.adv_action.isChecked()

    def set_advanced(self, on):
        self.settings["advanced"] = on
        save_settings(self.settings)
        if self.server_page:
            self.server_page.set_advanced(on)
        self.create_page.advanced.setVisible(on and self.stack.currentWidget() is
                                             self.create_page)
        self.create_page.snapshots.setVisible(on)

    def show_home(self):
        self.drop_server_page()
        self.home.refresh()
        self.stack.setCurrentWidget(self.home)

    def show_create(self):
        self.drop_server_page()
        self.create_page.reset(self.advanced)
        self.stack.setCurrentWidget(self.create_page)

    def show_server(self, sid):
        from .server_page import ServerPage
        self.drop_server_page()
        self.server_page = ServerPage(self, servers.Server(sid))
        self.stack.addWidget(self.server_page)
        self.stack.setCurrentWidget(self.server_page)

    def drop_server_page(self):
        if self.server_page:
            self.stack.removeWidget(self.server_page)
            self.server_page.deleteLater()
            self.server_page = None

    def delete_server(self, sid):
        """Asks, then stops the server and deletes it (in the background: stopping can take
        a moment while the world is saved)."""
        s = servers.Server(sid)
        if not ask(self, "Delete server", f"Delete {s.name}, its world, its backups and its internet address?\n\n"
                                          "They go to the trash, if this computer has one.",
                   yes="Delete", danger=True):
            return
        self.show_home()
        self.deleting.add(sid)
        self.home.refresh()

        def work(_p):
            # its own address on Cloudflare and its playit.gg tunnel go too
            left = []
            try:
                cloudflare.remove_for(s.cfg.get("custom"))
            except Exception as e:  # noqa: BLE001 - deleting the server matters more
                left.append(f"its address on Cloudflare ({e})")
            try:
                playit.remove_tunnel(s.port)
            except Exception as e:  # noqa: BLE001
                left.append(f"its playit.gg tunnel ({e})")
            servers.delete(s)
            return left

        def done(left):
            self.deleting.discard(sid)
            self.home.refresh()
            if left:
                tell(self, "The server is deleted, but the app couldn't remove "
                           + " or ".join(left) + ".")

        def failed(msg):
            self.deleting.discard(sid)
            self.home.refresh()
            tell(self, "Couldn't delete the server: " + msg)

        background(work, done, failed)

    def start_server(self, sid, then=None):
        """Starts a server; gets the Java it needs first if this computer lacks it."""
        from . import java
        s = servers.Server(sid)

        def go(_):
            try:
                s.start()
            except RuntimeError as e:
                    tell(self, f"The server didn't start: {e}")
            if then:
                then()

        if java.find(s.cfg.get("java", 21)):
            go(None)
        else:
            background(lambda p: java.ensure(s.cfg.get("java", 21), p), go,
                       lambda m: tell(self, "Couldn't get Java for this server: " + m))

    def tick(self):
        if self.stack.currentWidget() is self.home:
            self.home.refresh()
        elif self.server_page and self.stack.currentWidget() is self.server_page:
            self.server_page.tick()


def main(fullscreen=False):
    if signin.available():
        QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    apply_color_scheme(app)
    app.setApplicationName("MC OS Server")
    app.setDesktopFileName("mcos-server")
    app.setStyleSheet(STYLE)
    w = Window(fullscreen)
    if fullscreen:
        w.showFullScreen()
    else:
        w.show()
    return app.exec()

