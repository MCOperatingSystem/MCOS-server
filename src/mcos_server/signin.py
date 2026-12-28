# SPDX-License-Identifier: GPL-3.0-or-later
"""playit.gg's sign-in page in a window of the app (Qt WebEngine), so linking is: sign in,
accept, done. The page is playit.gg's own: the app never sees the password. Without Qt
WebEngine installed, the page opens in the normal web browser instead."""

import os

from PyQt6.QtCore import QTimer, QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout

from . import paths

try:
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PyQt6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # Qt WebEngine isn't installed
    QWebEngineView = None


def available():
    return QWebEngineView is not None


PLAYIT_INFO = ("Sign in (or make a free account with an email you can open), then press Accept / "
               "Add agent. This window closes by itself when it's done.")


class SignInWindow(QDialog):
    def __init__(self, parent, url, title="Sign in to playit.gg", text=PLAYIT_INFO):
        super().__init__(parent)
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
        other = QLabel(f'<a href="{url}">Open in my web browser instead</a>')
        other.linkActivated.connect(lambda u: QDesktopServices.openUrl(QUrl(u)))
        top.addWidget(other)
        lay.addLayout(top, 0)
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
