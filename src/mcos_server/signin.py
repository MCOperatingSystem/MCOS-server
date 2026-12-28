# SPDX-License-Identifier: GPL-3.0-or-later
"""playit.gg's sign-in page in a window of the app (Qt WebEngine), so linking is: sign in,
accept, done. The page is playit.gg's own: the app never sees the password. Without Qt
WebEngine installed, the page opens in the normal web browser instead."""

import os
import sys

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtGui import QDesktopServices, QImage
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout

from . import paths

if sys.platform.startswith("linux"):
    # some graphics drivers leave the page white, and a sign-in page doesn't need the graphics card
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

try:
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PyQt6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # Qt WebEngine isn't installed
    QWebEngineView = None


def available():
    return QWebEngineView is not None


PLAYIT_INFO = ("Sign in (or make a free account with an email you can open), then press Accept / "
               "Add agent. This window closes by itself when it's done.")


BLANK = ("<b>Is the page empty?</b> Press Open in my web browser and sign in there. Keep MC OS "
         "Server open while you do.")


def is_blank(image):
    """Whether a picture of the page is one single colour: nothing was drawn."""
    if image.isNull():
        return True
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    first = image.pixel(0, 0)
    return all(image.pixel(x, y) == first for y in range(0, image.height(), 3)
               for x in range(0, image.width(), 3))


class SignInWindow(QDialog):
    """`on_browser` is called when the player goes on in their own web browser."""

    CHECK_MS = 6000

    def __init__(self, parent, url, title="Sign in to playit.gg", text=PLAYIT_INFO, on_browser=None):
        super().__init__(parent)
        self.url, self.on_browser = url, on_browser
        self.setWindowTitle(title)
        self.resize(1000, 760)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        top = QHBoxLayout()
        top.setContentsMargins(10, 6, 10, 6)
        info = QLabel(text)
        info.setWordWrap(True)
        # a thin bar: the page gets all the room
        info.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        top.addWidget(info, 1)
        other = QPushButton("Open in my web browser")
        other.setAutoDefault(False)
        other.clicked.connect(self.use_browser)
        top.addWidget(other)
        lay.addLayout(top, 0)
        self.blank_note = QLabel(BLANK)
        self.blank_note.setWordWrap(True)
        self.blank_note.setContentsMargins(10, 6, 10, 10)
        self.blank_note.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.blank_note.hide()
        lay.addWidget(self.blank_note)
        # the view first: Qt removes it (and its page) before the profile when closing
        self.view = QWebEngineView(self)
        # a profile of its own that remembers the sign-in, kept with playit.gg's files
        self.profile = QWebEngineProfile("mcos-server-signin", self)
        store = os.path.join(paths.playit(), "web")
        self.profile.setPersistentStoragePath(store)
        self.profile.setCachePath(os.path.join(store, "cache"))
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.view.load(QUrl(url))
        lay.addWidget(self.view, 1)
        self.timer = None
        self.blank_timer = QTimer(self)
        self.blank_timer.timeout.connect(self.check_blank)
        self.blank_timer.start(self.CHECK_MS)

    def check_blank(self):
        if self.isVisible():
            self.blank_note.setVisible(is_blank(self.view.grab().toImage()))

    def use_browser(self):
        QDesktopServices.openUrl(QUrl(self.url))
        self.close()
        if self.on_browser:
            self.on_browser()

    def done(self, r):
        for t in (self.timer, self.blank_timer):
            if t:
                t.stop()
        super().done(r)

    def watch(self, js, callback, every_ms=2000):
        """Runs js in the page every so often and hands its result to callback."""
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.view.page().runJavaScript(js, callback))
        self.timer.start(every_ms)

    def done_ok(self):
        self.accept()


def open_signin(parent, url, **kw):
    """Shows the sign-in page; returns the window (or None when it opened in the browser)."""
    if not available():
        QDesktopServices.openUrl(QUrl(url))
        return None
    w = SignInWindow(parent, url, **kw)
    w.show()
    return w
