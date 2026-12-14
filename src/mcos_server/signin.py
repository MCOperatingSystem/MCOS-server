# SPDX-License-Identifier: GPL-3.0-or-later
"""playit.gg's sign-in page in a window of the app (Qt WebEngine), so linking is: sign in,
accept, done. The page is playit.gg's own: the app never sees the password. Without Qt
WebEngine installed, the page opens in the normal web browser instead."""

import os

from PyQt6.QtCore import QUrl
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QDialog, QHBoxLayout, QLabel, QVBoxLayout

from . import paths

try:
    from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
    from PyQt6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # Qt WebEngine isn't installed
    QWebEngineView = None


def available():
    return QWebEngineView is not None


class SignInWindow(QDialog):
    def __init__(self, parent, url):
        super().__init__(parent)
        self.setWindowTitle("Sign in to playit.gg")
        self.resize(1000, 760)
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        info = QLabel("Sign in (or make a free account), then press Accept / Add agent. This "
                      "window closes by itself when it's done.")
        info.setWordWrap(True)
        top.addWidget(info, 1)
        other = QLabel(f'<a href="{url}">Open in my web browser instead</a>')
        other.linkActivated.connect(lambda u: QDesktopServices.openUrl(QUrl(u)))
        top.addWidget(other)
        lay.addLayout(top)
        # the view first: Qt removes it (and its page) before the profile when closing
        self.view = QWebEngineView(self)
        # a profile of its own that remembers the sign-in, kept with playit.gg's files
        self.profile = QWebEngineProfile("mcos-server-playit", self)
        store = os.path.join(paths.playit(), "web")
        self.profile.setPersistentStoragePath(store)
        self.profile.setCachePath(os.path.join(store, "cache"))
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.view.load(QUrl(url))
        lay.addWidget(self.view)

    def done_ok(self):
        self.accept()


def open_signin(parent, url):
    """Shows the sign-in page; returns the window (or None when it opened in the browser)."""
    if not available():
        QDesktopServices.openUrl(QUrl(url))
        return None
    w = SignInWindow(parent, url)
    w.show()
    return w
