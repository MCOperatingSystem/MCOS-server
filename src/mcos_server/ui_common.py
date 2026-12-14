# SPDX-License-Identifier: GPL-3.0-or-later
"""Small pieces the windows share: background work, app settings, the look."""

import json
import os
import socket

from PyQt6.QtCore import QThread, pyqtSignal
from PyQt6.QtWidgets import QFrame, QLabel, QMessageBox, QPushButton, QSizePolicy

from . import paths

STYLE = """
QWidget { font-size: 11pt; }
QPushButton { padding: 7px 16px; border-radius: 6px; border: 1px solid palette(mid);
              background: palette(button); }
QPushButton:hover { background: palette(midlight); }
QPushButton:focus { border: 2px solid palette(highlight); }
QPushButton[primary="true"] { background: #2e7d32; color: white; font-weight: bold;
                              border: 1px solid #1b5e20; }
QPushButton[primary="true"]:hover { background: #388e3c; }
QPushButton[primary="true"]:disabled { background: #6c8f6e; color: #e0e0e0; }
QPushButton[danger="true"] { color: #c62828; }
QFrame[card="true"] { border: 1px solid palette(mid); border-radius: 10px; }
QLabel[muted="true"] { color: palette(placeholder-text); }
QLabel[status="running"] { color: #2e7d32; font-weight: bold; }
QLabel[status="starting"], QLabel[status="stopping"] { color: #ef6c00; font-weight: bold; }
QLabel[status="crashed"] { color: #c62828; font-weight: bold; }
QLabel[status="stopped"] { font-weight: bold; }
"""

STATE_TEXT = {"running": "● Running", "starting": "● Starting…", "stopping": "● Stopping…",
              "stopped": "○ Stopped", "crashed": "● Stopped because of a problem"}


class Worker(QThread):
    """Runs fn(progress) away from the window, so it never freezes."""
    progress = pyqtSignal(str)
    failed = pyqtSignal(str)
    done = pyqtSignal(object)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn(self.progress.emit))
        except Exception as e:  # noqa: BLE001 — shown to the player
            self.failed.emit(str(e) or e.__class__.__name__)


_running = set()


def background(fn, done=None, failed=None, progress=None):
    """Starts fn(progress) in the background; done(result) / failed(message) afterwards."""
    w = Worker(fn)
    if done:
        w.done.connect(done)
    if failed:
        w.failed.connect(failed)
    if progress:
        w.progress.connect(progress)
    _running.add(w)
    w.finished.connect(lambda: _running.discard(w))
    w.start()
    return w


# --- app settings (Advanced mode) --------------------------------------------------------

def load_settings():
    try:
        with open(paths.app_settings()) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(s):
    os.makedirs(paths.root(), exist_ok=True)
    with open(paths.app_settings(), "w") as f:
        json.dump(s, f, indent=2)


# --- widgets -----------------------------------------------------------------------------

def button(text, slot=None, primary=False, danger=False, tip=None):
    b = QPushButton(text)
    if primary:
        b.setProperty("primary", True)
    if danger:
        b.setProperty("danger", True)
    if slot:
        b.clicked.connect(slot)
    if tip:
        b.setToolTip(tip)
    return b


def title(text, size=16):
    lab = QLabel(text)
    lab.setStyleSheet(f"font-size: {size}pt; font-weight: bold;")
    lab.setWordWrap(True)
    return lab


def note(text="", muted=True):
    lab = QLabel(text)
    lab.setWordWrap(True)
    if muted:
        lab.setProperty("muted", True)
    lab.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
    return lab


def card():
    f = QFrame()
    f.setProperty("card", True)
    return f


def restyle(w):
    w.style().unpolish(w)
    w.style().polish(w)


def set_status(label, state, extra=""):
    label.setText(STATE_TEXT.get(state, state) + extra)
    label.setProperty("status", state)
    restyle(label)


def ask(parent, title_text, text, yes="Yes", no="Cancel", danger=False):
    box = QMessageBox(parent)
    box.setWindowTitle(title_text)
    box.setText(text)
    box.setIcon(QMessageBox.Icon.Warning if danger else QMessageBox.Icon.Question)
    y = box.addButton(yes, QMessageBox.ButtonRole.AcceptRole)
    box.addButton(no, QMessageBox.ButtonRole.RejectRole)
    box.exec()
    return box.clickedButton() == y


def tell(parent, text, title_text="MC OS Server"):
    QMessageBox.information(parent, title_text, text)


def local_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))  # sends nothing: only picks the network address
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def size_text(mb):
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb} MB"
